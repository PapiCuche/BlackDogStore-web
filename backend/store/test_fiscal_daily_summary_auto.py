"""
FISCAL-SUMMARY-AUTO — the scheduled Resumen Diario (`fiscal_daily_summary_auto`, 23:30 Lima).

Pinned here:
- It walks the companies that operate SUNAT PRODUCTION (BETA only with `--include-beta`, for rehearsals), and
  in production it needs `FISCAL_SUMMARY_AUTO_ACK=resumen-diario-automatico-<slug>`; without it, nothing.
- It informs every date still inside the 7-day deadline, oldest first, one summary per date (500-line split),
  after polling what is already waiting at SUNAT. Past the deadline it does NOT send: it alerts (rc 5).
- An uncertain, interrupted or in-progress summary blocks only its own date. A rejected summary's boletas are
  not sent again by the machine.
- `--sign-generated` signs paid production boletas left GENERATED, with the panel's service, audited.
- One run per company at a time (PostgreSQL advisory lock, shared with the manual command): rc 75 «ocupado».
- Attribution: no actor, `via: fiscal_daily_summary_auto`, like the other scheduled jobs.
- `ops_status` says «ATENCIÓN resumen diario» for what the run should have taken care of.

No test talks to SUNAT: every provider is a fake.
"""
import itertools
import os
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connections
from django.test import override_settings
from django.utils import timezone

import store.test_fiscal_daily_summary_command as manual
import store.test_fiscal_prod02 as p02
import store.test_ops_status as ops_tests
from store.fiscal.provider import ProviderOutcome, SummaryOutcome, SummarySubmissionResult, TicketStatus
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import get_or_create_fiscal_document
from store.fiscal_summary_services import SUMMARY_RUN_LOCK_CLASS
from store.models import (
    AdminAuditLog, FiscalDailySummary, FiscalDocument, FiscalDocumentStatus, FiscalEnvironment,
    FiscalSummaryStatus, Order,
)
from store.tests import _ticket_result

RUC = manual.RUC
_TICKETS = itertools.count(1)


class _Sunat:
    """sendSummary hands out a fresh ticket; getStatus answers by `mode` for the summary holding that ticket."""

    def __init__(self, mode='accept', send='ticket'):
        self.mode, self.send = mode, send
        self.submit_calls = self.poll_calls = 0

    def send_summary(self, *, filename, zip_bytes):
        self.submit_calls += 1
        if self.send == 'unknown':
            return SummarySubmissionResult(outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout')
        if self.send == 'error':
            return SummarySubmissionResult(outcome=SummaryOutcome.TRANSPORT_ERROR, safe_message='connect')
        return SummarySubmissionResult(outcome=SummaryOutcome.TICKET, ticket=f'AUTO-{next(_TICKETS)}')

    def get_ticket_status(self, *, ticket):
        self.poll_calls += 1
        if self.mode == 'processing':
            return manual._processing()
        summary = FiscalDailySummary.objects.get(ticket=ticket)
        if self.mode == 'reject':
            return _ticket_result(ref_id=summary.identifier, receiver=RUC, outcome=ProviderOutcome.REJECTED,
                                  response_code='2283', ticket_status=TicketStatus.ERROR)
        return _ticket_result(ref_id=summary.identifier, receiver=RUC)


def _run_auto(*args, provider=None, ack=None):
    out, err = StringIO(), StringIO()
    rc = 0
    if ack is not None:
        os.environ['FISCAL_SUMMARY_AUTO_ACK'] = ack
    patcher = mock.patch('store.fiscal_config.resolve_provider', return_value=provider) if provider is not None \
        else mock.patch('store.fiscal_config.resolve_provider', side_effect=AssertionError('no debía hablar con SUNAT'))
    with patcher:
        try:
            call_command('fiscal_daily_summary_auto', '--interval', '0', *args, stdout=out, stderr=err)
        except CommandError as exc:
            rc = exc.returncode
            err.write(str(exc))
    return rc, out.getvalue() + err.getvalue()


def _done(output):
    lines = [line for line in output.splitlines() if line.startswith('SUMMARY_AUTO_DONE ')]
    assert len(lines) == 1, output
    return lines[0]


class _Auto(manual._Base):
    def setUp(self):
        super().setUp()
        os.environ.pop('FISCAL_SUMMARY_AUTO_ACK', None)
        self.today = timezone.localdate()

    def ago(self, days):
        return self.today - timedelta(days=days)

    def auto(self, *args, provider=None, ack=None):
        return _run_auto('--include-beta', '--company', self.company.slug, *args, provider=provider, ack=ack)


class PicksUpEveryDateInsideTheDeadlineTest(_Auto):
    def test_oldest_first_one_summary_per_date_and_the_overdue_one_alerts(self):
        for days in (0, 3, 7, 8):
            self.boleta(day=self.ago(days))
        provider = _Sunat()
        rc, output = self.auto(provider=provider)

        self.assertEqual(rc, 5, output)  # boletas past the deadline: alert, not «done»
        summaries = list(FiscalDailySummary.objects.order_by('pk'))
        self.assertEqual([s.reference_date for s in summaries], [self.ago(7), self.ago(3), self.ago(0)])
        self.assertTrue(all(s.status == FiscalSummaryStatus.ACCEPTED for s in summaries))
        self.assertIn('ATENCIÓN', output)
        self.assertIn('B001-4', output)  # the overdue boleta, named
        overdue = FiscalDocument.objects.get(number=4)
        self.assertFalse(FiscalDailySummary.objects.filter(lines__document=overdue).exists())
        done = _done(output)
        for part in ('rc=5', 'companies=1', 'summaries=3', 'accepted=3', 'pending=0', 'uncertain=0',
                     'overdue=1', 'signed=0'):
            self.assertIn(part, done)

    def test_audits_are_attributed_to_the_scheduled_run(self):
        self.boleta(day=self.ago(1))
        rc, output = self.auto(provider=_Sunat())
        self.assertEqual(rc, 0, output)
        entries = AdminAuditLog.objects.filter(target_type='fiscal_daily_summary')
        self.assertEqual(sorted(set(entries.values_list('action', flat=True))),
                         ['fiscal_summary_generated', 'fiscal_summary_polled', 'fiscal_summary_submitted'])
        for entry in entries:
            self.assertIsNone(entry.actor_id)
            self.assertEqual(entry.company_id, self.company.pk)
            self.assertEqual(entry.metadata['via'], 'fiscal_daily_summary_auto')

    def test_a_waiting_summary_is_polled_before_anything_new(self):
        self.boleta(day=self.ago(1))
        manual_rc, _ = self.apply(manual._SequenceProvider(submit=manual._ticket(), answers=[manual._processing()]),
                                  '--poll', '1')
        self.assertEqual(manual_rc, 3)
        provider = _Sunat()
        provider_ticket = FiscalDailySummary.objects.get().ticket
        self.assertTrue(provider_ticket)
        rc, output = self.auto(provider=provider)
        self.assertEqual(rc, 0, output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertEqual(FiscalDailySummary.objects.get().status, FiscalSummaryStatus.ACCEPTED)
        self.assertIn('accepted=1', _done(output))


class IdempotentTest(_Auto):
    def test_running_twice_sends_nothing_new(self):
        self.boleta(day=self.ago(1)); self.boleta(day=self.ago(2))
        rc, _ = self.auto(provider=_Sunat())
        self.assertEqual(rc, 0)
        second = _Sunat()
        rc, output = self.auto(provider=second)
        self.assertEqual(rc, 0, output)
        self.assertEqual(second.submit_calls, 0)
        self.assertEqual(FiscalDailySummary.objects.count(), 2)
        self.assertIn('summaries=0', _done(output))

    def test_a_pending_run_marks_nothing_informed_and_the_next_one_only_polls(self):
        boleta = self.boleta(day=self.ago(1))
        rc, output = self.auto('--poll', '2', provider=_Sunat(mode='processing'))
        self.assertEqual(rc, 3, output)
        self.assertIn('pending=1', _done(output))
        boleta.refresh_from_db()
        self.assertEqual(boleta.status, FiscalDocumentStatus.SIGNED)  # never «accepted» before the CDR
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMITTED)
        self.assertFalse(summary.lines.filter(superseded=True).exists())
        again = _Sunat()
        rc, output = self.auto(provider=again)
        self.assertEqual(rc, 0, output)
        self.assertEqual(again.submit_calls, 0)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.ACCEPTED)


class BlockedDatesTest(_Auto):
    def test_an_uncertain_summary_blocks_only_its_own_date(self):
        self.boleta(day=self.day)
        self.apply(manual._SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[manual._processing()]))
        uncertain = FiscalDailySummary.objects.get()
        late = self.boleta(day=self.day)  # same date: blocked
        other = self.boleta(day=self.ago(3))  # another date: goes
        provider = _Sunat()
        rc, output = self.auto(provider=provider)

        self.assertEqual(rc, 4, output)
        self.assertIn(uncertain.identifier, output)
        self.assertEqual(provider.submit_calls, 1)
        self.assertTrue(FiscalDailySummary.objects.filter(lines__document=other,
                                                          status=FiscalSummaryStatus.ACCEPTED).exists())
        self.assertFalse(FiscalDailySummary.objects.filter(lines__document=late).exists())
        uncertain.refresh_from_db()
        self.assertEqual(uncertain.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)  # never resent
        self.assertIn('uncertain=1', _done(output))

    def test_uncertain_outranks_a_refusal_in_the_exit_code(self):
        """Review of #505: something may be at SUNAT — that is the story rc tells, even next to a refusal."""
        self.boleta(day=self.day)
        self.apply(manual._SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[manual._processing()]))
        self.boleta(day=self.ago(3))
        rc, output = self.auto(provider=_Sunat(send='error'))  # the other date is not transmitted: a refusal
        self.assertIn('NO se transmitió', output)
        self.assertEqual(rc, 4, output)

    def test_a_send_in_progress_from_the_panel_blocks_its_date_as_pending(self):
        from store.fiscal_summary_services import generate_and_sign_daily_summaries

        self.boleta(day=self.day)
        summary = generate_and_sign_daily_summaries(self.company, self.day, FiscalEnvironment.BETA,
                                                    key_pem=manual.KEY, cert_pem=manual.CERT)[0]
        FiscalDailySummary.objects.filter(pk=summary.pk).update(submitting_since=timezone.now())
        provider = _Sunat()
        rc, output = self.auto(provider=provider)
        self.assertEqual(rc, 3, output)
        self.assertEqual(provider.submit_calls, 0)

    def test_a_rejected_summary_is_not_sent_again_by_the_machine(self):
        self.boleta(day=self.ago(1))
        rc, _ = self.auto(provider=_Sunat(mode='reject'))
        self.assertEqual(rc, 2)
        again = _Sunat()
        rc, output = self.auto(provider=again)
        self.assertEqual(rc, 2, output)
        self.assertEqual(again.submit_calls, 0)
        self.assertIn('ATENCIÓN', output)
        self.assertEqual(FiscalDailySummary.objects.count(), 1)


class OneRunAtATimeTest(_Auto):
    def hold_the_lock(self):
        other = connections.create_connection('default')
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [SUMMARY_RUN_LOCK_CLASS, self.company.pk])
            self.assertTrue(cursor.fetchone()[0])

    def test_a_second_run_is_busy_and_does_nothing(self):
        self.boleta(day=self.ago(1))
        self.hold_the_lock()
        provider = _Sunat()
        rc, output = self.auto(provider=provider)
        self.assertEqual(rc, 75, output)
        self.assertIn('ocupado', output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertFalse(FiscalDailySummary.objects.exists())

    def test_the_manual_command_respects_the_same_lock(self):
        self.boleta()
        self.hold_the_lock()
        provider = manual._SequenceProvider(submit=manual._ticket(), answers=[manual._processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 75, output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertFalse(FiscalDailySummary.objects.exists())


class ProductionNeedsItsAckTest(_Auto):
    def production(self):
        return mock.patch('store.fiscal_config.resolve_environment',
                          side_effect=lambda company=None: FiscalEnvironment.PRODUCTION
                          if company is not None and company.pk == self.company.pk else FiscalEnvironment.BETA)

    def credentials(self):
        return mock.patch('store.fiscal_config.resolve_credentials', return_value={
            'ruc': RUC, 'sol_user': 'X', 'sol_password': 'Y', 'key_pem': manual.KEY, 'cert_pem': manual.CERT,
            'environment': FiscalEnvironment.PRODUCTION})

    def test_without_the_ack_nothing_is_written(self):
        self.boleta(day=self.ago(1), environment=FiscalEnvironment.PRODUCTION)
        audits = AdminAuditLog.objects.count()
        for ack in (None, 'resumen-diario-automatico', 'resumen-diario-automatico-otra'):
            os.environ.pop('FISCAL_SUMMARY_AUTO_ACK', None)
            with self.subTest(ack=ack), self.production(), self.credentials():
                rc, output = _run_auto(ack=ack)
                self.assertEqual(rc, 1, output)
                self.assertIn('FISCAL_SUMMARY_AUTO_ACK', output)
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertEqual(AdminAuditLog.objects.count(), audits)

    def test_with_the_ack_production_is_informed_and_beta_is_left_alone(self):
        self.boleta(day=self.ago(1), environment=FiscalEnvironment.PRODUCTION)
        provider = _Sunat()
        with self.production(), self.credentials():
            rc, output = _run_auto(provider=provider, ack=f'resumen-diario-automatico-{self.company.slug}')
        self.assertEqual(rc, 0, output)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.environment, FiscalEnvironment.PRODUCTION)
        self.assertEqual(summary.status, FiscalSummaryStatus.ACCEPTED)
        self.assertIn('companies=1', _done(output))

    def test_beta_companies_are_skipped_without_the_flag(self):
        self.boleta(day=self.ago(1))
        rc, output = _run_auto(provider=_Sunat())
        self.assertEqual(rc, 0, output)
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertIn('companies=0', _done(output))


class MaskingTest(_Auto):
    def test_no_document_number_and_no_xml(self):
        self.boleta(day=self.ago(1))
        self.boleta(day=self.ago(9))  # overdue: listed, still masked
        rc, output = self.auto(provider=_Sunat())
        self.assertEqual(rc, 5, output)
        for leaked in (manual.CUSTOMER_DNI, '<?xml', '<Invoice', 'moddatos'):
            self.assertNotIn(leaked, output)


@override_settings(**p02.ON)
class SignGeneratedTest(p02._Base):
    def setUp(self):
        super().setUp()
        os.environ.pop('FISCAL_SUMMARY_AUTO_ACK', None)

    def generated(self):
        order = self.order(Order.ReceiptType.BOLETA)
        document, _ = get_or_create_fiscal_document(order, expected_environment='beta')
        self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)
        return document

    def test_with_the_flag_a_paid_generated_boleta_is_signed_audited_and_informed(self):
        document = self.generated()
        rc, output = _run_auto('--include-beta', '--company', self.company.slug, '--sign-generated',
                               provider=_Sunat())
        self.assertEqual(rc, 0, output)
        document.refresh_from_db()
        self.assertEqual(document.status, FiscalDocumentStatus.SIGNED)
        entry = AdminAuditLog.objects.get(action='fiscal_document_signed', target_id=str(document.pk))
        self.assertIsNone(entry.actor_id)
        self.assertEqual(entry.company_id, self.company.pk)
        self.assertEqual(entry.metadata['via'], 'fiscal_daily_summary_auto')
        self.assertTrue(FiscalDailySummary.objects.filter(lines__document=document).exists())
        self.assertIn('signed=1', _done(output))
        self.assertNotIn('45678912', output)

    def auto_printer(self):
        from store.models import Printer

        return Printer.objects.create(company=self.company, branch=self.branch, name='Caja', host='192.168.1.50',
                                      auto_print=True)

    def test_the_scheduled_signature_queues_no_ticket_print(self):
        """Signed at 23:30 by the machine: no automatic ticket comes out of a store's printer the next morning."""
        from store.models import PrintJob

        self.auto_printer()
        document = self.generated()
        rc, output = _run_auto('--include-beta', '--company', self.company.slug, '--sign-generated',
                               provider=_Sunat())
        self.assertEqual(rc, 0, output)
        document.refresh_from_db()
        self.assertEqual(document.status, FiscalDocumentStatus.SIGNED)
        self.assertFalse(PrintJob.objects.filter(fiscal_document=document).exists())

    def test_the_panel_signature_still_queues_it(self):
        """The default of `sign_fiscal_document` is unchanged: the control for the test above."""
        from store.fiscal_services import sign_fiscal_document
        from store.models import PrintJob

        self.auto_printer()
        document = sign_fiscal_document(self.generated(), key_pem=p02.KEY, cert_pem=p02.CERT)
        self.assertTrue(PrintJob.objects.filter(fiscal_document=document).exists())

    # -- review of #505 --------------------------------------------------------

    def run_signing(self):
        return _run_auto('--include-beta', '--company', self.company.slug, '--sign-generated', provider=_Sunat())

    def test_a_cancelled_sale_is_not_signed_nor_informed(self):
        for status in (Order.Status.CANCELLED, Order.Status.REFUNDED):
            with self.subTest(status=status):
                Order.objects.filter(pk__in=FiscalDocument.objects.values('order_id')).update(
                    status=Order.Status.CANCELLED)  # the previous subtest's sale: still cancelled, still skipped
                document = self.generated()
                Order.objects.filter(pk=document.order_id).update(status=status)  # `paid` stays True
                rc, output = self.run_signing()
                # Re-review of #505: a skipped boleta needs a person, so the run is not «all right» (rc 1).
                self.assertEqual(rc, 1, output)
                self.assertIn(f'skipped={FiscalDocument.objects.count()}', _done(output))
                document.refresh_from_db()
                self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)
                self.assertFalse(FiscalDailySummary.objects.filter(lines__document=document).exists())
                self.assertIn(f'{document.document_id}: anulada antes de firmar: requiere revisión', output)
                self.assertIn('signed=0', _done(output))
                self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_document_signed',
                                                              target_id=str(document.pk)).exists())

    def test_a_sale_without_payment_date_is_not_signed_by_the_machine(self):
        document = self.generated()
        Order.objects.filter(pk=document.order_id).update(paid_at=None)
        rc, output = self.run_signing()
        self.assertEqual(rc, 1, output)
        self.assertIn('skipped=1', _done(output))
        document.refresh_from_db()
        self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)
        self.assertIn('sin fecha de pago', output)
        self.assertIn('signed=0', _done(output))

    def test_a_panel_signature_in_between_is_not_signed_again(self):
        import store.management.commands.fiscal_daily_summary_auto as auto_module
        from store.fiscal_services import sign_fiscal_document

        document = self.generated()
        original = auto_module._CompanyPass._signing_credentials
        panel = {}

        def credentials_then_the_panel_signs(pass_):
            credentials = original(pass_)
            panel['doc'] = sign_fiscal_document(FiscalDocument.objects.get(pk=document.pk),
                                                key_pem=p02.KEY, cert_pem=p02.CERT)
            return credentials

        with mock.patch.object(auto_module._CompanyPass, '_signing_credentials', autospec=True,
                               side_effect=credentials_then_the_panel_signs):
            rc, output = self.run_signing()
        self.assertEqual(rc, 0, output)
        document.refresh_from_db()
        self.assertEqual(document.signed_xml_sha256, panel['doc'].signed_xml_sha256)
        self.assertIn('signed=0', _done(output))
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_document_signed',
                                                      target_id=str(document.pk)).exists())

    def test_a_skip_does_not_hide_an_uncertain_run(self):
        """Requiere revisión (1) ranks below uncertain (4)."""
        import store.management.commands.fiscal_daily_summary_auto as auto_module

        self.assertLess(auto_module._SEVERITY.index(auto_module.RC_UNCERTAIN),
                        auto_module._SEVERITY.index(auto_module.RC_REFUSED))

    def test_the_panel_does_not_log_a_signature_it_did_not_store(self):
        """The scheduled run signed it first: the panel's click returns that document and logs no signature."""
        from store.fiscal_services import sign_fiscal_document as real_sign

        document = self.generated()

        def the_machine_signs_first(stale, **kwargs):
            real_sign(FiscalDocument.objects.get(pk=stale.pk), key_pem=p02.KEY, cert_pem=p02.CERT,
                      queue_print=False)
            return real_sign(stale, **kwargs)

        with mock.patch('store.fiscal_views.sign_fiscal_document', side_effect=the_machine_signs_first):
            response = self.client_for().post(f'/api/admin/orders/{document.order_id}/fiscal-document/')
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        document.refresh_from_db()
        self.assertEqual(document.status, FiscalDocumentStatus.SIGNED)
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_document_signed',
                                                      target_id=str(document.pk)).exists())

    def test_the_panel_still_logs_its_own_signature(self):
        document = self.generated()
        response = self.client_for().post(f'/api/admin/orders/{document.order_id}/fiscal-document/')
        self.assertEqual(response.status_code, 200, getattr(response, 'data', None))
        entry = AdminAuditLog.objects.get(action='fiscal_document_signed', target_id=str(document.pk))
        self.assertEqual(entry.actor_id, self.issuer.pk)

    def test_two_signers_with_stale_copies_keep_the_first_signature(self):
        """The service itself never overwrites a signature another signer stored meanwhile."""
        from store.fiscal_services import sign_fiscal_document

        document = self.generated()
        first_copy = FiscalDocument.objects.get(pk=document.pk)
        second_copy = FiscalDocument.objects.get(pk=document.pk)
        first = sign_fiscal_document(first_copy, key_pem=p02.KEY, cert_pem=p02.CERT, queue_print=False)
        other_key, other_cert = self_signed_pem(RUC)  # another signer: a signature that would differ
        second = sign_fiscal_document(second_copy, key_pem=other_key, cert_pem=other_cert, queue_print=False)
        document.refresh_from_db()
        self.assertEqual(document.signed_xml_sha256, first.signed_xml_sha256)
        self.assertEqual(second.signed_xml_sha256, first.signed_xml_sha256)

    def test_without_the_flag_it_is_only_reported(self):
        document = self.generated()
        rc, output = _run_auto('--include-beta', '--company', self.company.slug, provider=_Sunat())
        document.refresh_from_db()
        self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)
        self.assertIn('SIN FIRMAR', output)
        self.assertIn('signed=0', _done(output))
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertEqual(rc, 0, output)


class OpsStatusWarnsTest(_Auto):
    def lines(self):
        _code, output = ops_tests.run()
        return [line for line in output.splitlines() if 'resumen diario' in line]

    def test_all_right(self):
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_a_production_boleta_older_than_a_day_not_accepted(self):
        self.boleta(day=self.ago(2), environment=FiscalEnvironment.PRODUCTION)
        lines = self.lines()
        self.assertTrue(any(line.startswith('ATENCIÓN resumen diario:') and 'más de un día' in line
                            for line in lines), lines)

    def test_a_beta_boleta_is_not_news(self):
        self.boleta(day=self.ago(2))
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_an_overdue_boleta(self):
        self.boleta(day=self.ago(9), environment=FiscalEnvironment.PRODUCTION)
        lines = self.lines()
        self.assertTrue(any(line.startswith('ATENCIÓN resumen diario:') and 'fuera de plazo' in line
                            for line in lines), lines)

    def test_an_uncertain_summary(self):
        FiscalDailySummary.objects.create(
            company=self.company, identifier='RC-20261201-1', correlativo=1, reference_date=self.ago(3),
            issue_date=self.ago(2), environment=FiscalEnvironment.PRODUCTION,
            status=FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        lines = self.lines()
        self.assertTrue(any(line.startswith('ATENCIÓN resumen diario:') and 'incierto' in line
                            for line in lines), lines)


class OpsStatusRejectedAndStuckTest(_Auto):
    """
    OPS-SUMMARY-REJECT. `ops_status` reads the Resumen Diario from the database, not from the last run's exit code:
    a production summary SUNAT rejected whose comprobantes were never informed again by an accepted one, and a
    production summary waiting at SUNAT (SUBMITTED, with its ticket) with no verdict after a whole nightly cycle.
    Every row here is written straight to the database: `fiscal_daily_summary_auto` never runs.
    """

    def setUp(self):
        super().setUp()
        self._rc = itertools.count(1)

    def summary(self, status, documents=(), *, environment=FiscalEnvironment.PRODUCTION, condition='1',
                ticket='', age=timedelta(0)):
        from store.models import FiscalDailySummaryDocument

        n = next(self._rc)
        summary = FiscalDailySummary.objects.create(
            company=self.company, identifier=f'RC-20261201-{n}', correlativo=n, reference_date=self.today,
            issue_date=self.today, environment=environment, status=status, ticket=ticket,
            sunat_response_code='2283' if status == FiscalSummaryStatus.REJECTED else '',
            sunat_response_message='MENSAJE-SUNAT-PRIVADO' if status == FiscalSummaryStatus.REJECTED else '')
        for line, document in enumerate(documents, start=1):
            # A rejection supersedes every line of the summary (`_apply_summary_cdr`): that is how it is stored.
            FiscalDailySummaryDocument.objects.create(
                summary=summary, document=document, line_id=line, condition_code=condition,
                superseded=status == FiscalSummaryStatus.REJECTED)
        if age:
            FiscalDailySummary.objects.filter(pk=summary.pk).update(created_at=timezone.now() - age)
        return summary

    def production_boleta(self):
        # Issued today: the «más de un día» finding stays quiet, so only the new findings can speak.
        return self.boleta(day=self.today, environment=FiscalEnvironment.PRODUCTION)

    lines = OpsStatusWarnsTest.lines

    def attention(self):
        # The ATENCIÓN prefix is what makes `ops_status` exit 1 and what the healthcheck greps for. (The exit code
        # itself is not asserted: this installation has other areas, like integrations, that already say ATENCIÓN.)
        return [line for line in self.lines() if line.startswith('ATENCIÓN resumen diario:')]

    def assert_private(self, lines, *summaries):
        text = '\n'.join(lines)
        for summary in summaries:
            self.assertNotIn(summary.identifier, text)
            if summary.ticket:
                self.assertNotIn(summary.ticket, text)
        self.assertNotIn('MENSAJE-SUNAT-PRIVADO', text)
        self.assertNotIn('2283', text)
        self.assertNotIn(manual.CUSTOMER_DNI, text)
        self.assertNotIn('B001-', text)

    # -- rejected -------------------------------------------------------------------------------------------------

    def test_a_rejected_production_summary_never_informed_again_needs_somebody(self):
        rejected = self.summary(FiscalSummaryStatus.REJECTED, [self.production_boleta(), self.production_boleta()])
        lines = self.attention()
        self.assertEqual(lines, [
            'ATENCIÓN resumen diario: 1 resumen diario de producción rechazado por SUNAT con 2 comprobantes aún sin '
            'un resumen aceptado. No se reenvía a ciegas: leer el código de rechazo, corregir la causa con el '
            'contador y, con GO, informarlos en un resumen nuevo (docs/runbook-resumen-diario.md §7, «Fecha con '
            'un resumen rechazado»).'], lines)
        self.assert_private(lines, rejected)

    def test_two_rejected_summaries_are_counted_in_one_line(self):
        self.summary(FiscalSummaryStatus.REJECTED, [self.production_boleta()])
        self.summary(FiscalSummaryStatus.REJECTED, [self.production_boleta()])
        lines = self.attention()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('2 resúmenes diarios de producción rechazados por SUNAT con 2 comprobantes', lines[0])

    def test_a_rejection_informed_again_by_an_accepted_summary_is_resolved(self):
        for verdict in (FiscalSummaryStatus.ACCEPTED, FiscalSummaryStatus.ACCEPTED_WITH_OBSERVATION):
            with self.subTest(verdict=verdict):
                boleta = self.production_boleta()
                self.summary(FiscalSummaryStatus.REJECTED, [boleta])
                self.summary(verdict, [boleta])
                self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_informed_again_but_still_waiting_at_sunat_is_not_resolved(self):
        boleta = self.production_boleta()
        self.summary(FiscalSummaryStatus.REJECTED, [boleta])
        self.summary(FiscalSummaryStatus.SUBMITTED, [boleta], ticket='TICKET-PRIVADO-1')
        lines = self.attention()
        self.assertTrue(any('rechazado por SUNAT con 1 comprobante aún' in line for line in lines), lines)

    def test_only_the_comprobantes_still_without_an_accepted_summary_are_counted(self):
        settled, pending = self.production_boleta(), self.production_boleta()
        self.summary(FiscalSummaryStatus.REJECTED, [settled, pending])
        self.summary(FiscalSummaryStatus.ACCEPTED, [settled])
        lines = self.attention()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('1 resumen diario de producción rechazado por SUNAT con 1 comprobante aún sin', lines[0])

    def test_a_rejected_note_summary_is_news_like_a_boleta(self):
        """PR-6: a boleta's notes travel in their own summary; a rejected one leaves the notes unknown to SUNAT."""
        boleta, note = self.production_boleta(), self.production_boleta()
        FiscalDocument.objects.filter(pk=note.pk).update(document_type='07', series='BC01', original_document=boleta)
        self.summary(FiscalSummaryStatus.ACCEPTED, [boleta])
        self.summary(FiscalSummaryStatus.REJECTED, [note])
        lines = self.attention()
        self.assertTrue(any('rechazado por SUNAT con 1 comprobante aún' in line for line in lines), lines)
        self.assertIn('informarlo en un resumen nuevo', lines[0])

    def test_a_withdrawn_baja_is_not_a_rejection(self):
        """A withdrawn baja supersedes its lines too (`fiscal_annulment_services.withdraw`), but SUNAT never saw it."""
        boleta = self.production_boleta()
        self.summary(FiscalSummaryStatus.ACCEPTED, [boleta])
        withdrawn = self.summary(FiscalSummaryStatus.SIGNED, [boleta], condition='3')
        withdrawn.lines.update(superseded=True)
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    # -- a rejected baja: said, not an alarm ----------------------------------------------------------------------

    def rejected_baja(self):
        from store.models import FiscalAnnulmentRequest

        boleta = self.production_boleta()
        self.summary(FiscalSummaryStatus.ACCEPTED, [boleta])
        rejected = self.summary(FiscalSummaryStatus.REJECTED, [boleta], condition='3')
        self.annulment(boleta, summary_line=rejected.lines.get(), status='rechazada')
        return boleta, rejected

    def annulment(self, boleta, *, mechanism='rc_void', **fields):
        from store.models import FiscalAnnulmentRequest

        n = next(self._rc)
        return FiscalAnnulmentRequest.objects.create(
            company=self.company, document=boleta, environment=FiscalEnvironment.PRODUCTION, intent='anular',
            reason_text='Venta anulada', request_key=f'clave-{n}', mechanism=mechanism, decision_rule='R1',
            requested_by_name='EMISOR', **fields)

    def test_a_rejected_baja_is_a_note_not_an_alarm(self):
        """
        The boleta stays informed and valid at SUNAT (ADR anulaciones §6.4); the annulment flow may rightly settle it
        with a credit note. An alarm here would ring every hour for ever, and `--apply` would have nothing to send.
        """
        _boleta, rejected = self.rejected_baja()
        lines = self.lines()
        self.assertEqual(lines, [
            'NOTA  resumen diario: 1 baja de boleta por resumen diario rechazada por SUNAT, sin otra baja aceptada ni '
            'una solicitud nueva: la boleta sigue informada y válida. Decidir en Facturación › Anulaciones y ajustes '
            'SUNAT (docs/adr-fiscal-anulaciones-ajustes.md §6.4); no se reenvía a ciegas.'], lines)
        self.assert_private(lines, rejected)

    def test_a_rejected_baja_is_settled_by_an_accepted_baja(self):
        boleta, _rejected = self.rejected_baja()
        self.summary(FiscalSummaryStatus.ACCEPTED, [boleta], condition='3')
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_a_rejected_baja_is_settled_by_a_newer_annulment_request(self):
        """A credit note instead, say: what happens next is the annulment flow's."""
        boleta, _rejected = self.rejected_baja()
        self.annulment(boleta, mechanism='credit_note')
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_a_rejected_beta_summary_is_not_news(self):
        beta = self.boleta(day=self.today)
        self.summary(FiscalSummaryStatus.REJECTED, [beta], environment=FiscalEnvironment.BETA)
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    # -- waiting at SUNAT -----------------------------------------------------------------------------------------

    def submitted(self, *, environment=FiscalEnvironment.PRODUCTION, age, sent_ago=None):
        boleta = self.boleta(day=self.today, environment=environment)
        summary = self.summary(FiscalSummaryStatus.SUBMITTED, [boleta], environment=environment,
                               ticket=f'TICKET-PRIVADO-{next(self._rc)}', age=age)
        if sent_ago is not None:
            self.audit(summary, sent_ago)
        return summary

    def audit(self, summary, ago, *, status=FiscalSummaryStatus.SUBMITTED, target_type='fiscal_daily_summary'):
        """What the panel, the manual and the scheduled sends write after `submit_daily_summary`."""
        sent = AdminAuditLog.log(actor=None, action='fiscal_summary_submitted', target_type=target_type,
                                 target_id=summary.pk, company=self.company,
                                 metadata={'status': status, 'ticket': summary.ticket})
        AdminAuditLog.objects.filter(pk=sent.pk).update(created_at=timezone.now() - ago)

    def test_a_production_summary_waiting_at_sunat_past_a_nightly_cycle_needs_somebody(self):
        stuck = self.submitted(age=timedelta(hours=26))
        lines = self.attention()
        self.assertEqual(lines, [
            'ATENCIÓN resumen diario: 1 resumen diario de producción enviado a SUNAT (con ticket) sigue sin '
            'veredicto después de 25 horas. ¿Corre `fiscal_daily_summary_auto` (su línea del crontab requiere GO)? '
            'Consultarlo con `fiscal_daily_summary --company <slug> --status <id> --actor <usuario>`; no se reenvía: '
            'ya tiene ticket (docs/runbook-resumen-diario.md §4 y §6).'], lines)
        self.assert_private(lines, stuck)

    def test_several_waiting_are_counted_in_one_line(self):
        self.submitted(age=timedelta(hours=26))
        self.submitted(age=timedelta(hours=40))
        lines = self.attention()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn('2 resúmenes diarios de producción enviados a SUNAT (con ticket) siguen sin veredicto', lines[0])
        self.assertIn('Consultarlos con', lines[0])

    def test_one_sent_a_moment_ago_is_only_waiting(self):
        self.submitted(age=timedelta(hours=2))
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_the_clock_starts_when_it_was_sent_not_when_it_was_generated(self):
        """A summary signed one night and sent the next (after a send that did not go out) has had no poll yet."""
        self.submitted(age=timedelta(hours=30), sent_ago=timedelta(hours=2))
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])
        self.submitted(age=timedelta(hours=60), sent_ago=timedelta(hours=26))
        self.assertTrue(any('sigue sin veredicto' in line for line in self.attention()), self.lines())

    def test_an_echo_of_a_summary_that_already_had_its_ticket_does_not_restart_the_clock(self):
        """`submit_daily_summary` returns a summary with a ticket untouched, and its callers audit it again."""
        stuck = self.submitted(age=timedelta(hours=60), sent_ago=timedelta(hours=26))
        self.audit(stuck, timedelta(hours=1))
        self.assertTrue(any('sigue sin veredicto' in line for line in self.attention()), self.lines())

    def test_a_send_that_did_not_go_out_does_not_start_the_clock(self):
        """A SUBMISSION_ERROR audit two nights ago, the ticket an hour ago: still only waiting."""
        summary = self.submitted(age=timedelta(hours=60), sent_ago=timedelta(hours=1))
        self.audit(summary, timedelta(hours=48), status=FiscalSummaryStatus.SUBMISSION_ERROR)
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])

    def test_only_the_summarys_own_audit_counts(self):
        summary = self.submitted(age=timedelta(hours=60))
        self.audit(summary, timedelta(hours=1), target_type='fiscal_annulment_request')  # same id, another row
        self.assertTrue(any('sigue sin veredicto' in line for line in self.attention()), self.lines())

    def test_a_baja_sent_by_the_annulment_flow_counts_from_its_request(self):
        """The annulment engine's send writes no `fiscal_summary_submitted`: its request's event says when."""
        self.baja_awaiting(sent_ago=timedelta(hours=1))
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])
        self.baja_awaiting(sent_ago=timedelta(hours=26))
        self.assertTrue(any('1 resumen diario de producción enviado a SUNAT (con ticket) sigue sin veredicto' in line
                            for line in self.attention()), self.lines())

    def baja_awaiting(self, *, sent_ago):
        from store.models import FiscalAnnulmentEvent

        boleta = self.production_boleta()
        self.summary(FiscalSummaryStatus.ACCEPTED, [boleta])
        baja = self.summary(FiscalSummaryStatus.SUBMITTED, [boleta], condition='3',
                            ticket=f'TICKET-PRIVADO-B{next(self._rc)}', age=timedelta(hours=60))
        request = self.annulment(boleta, summary_line=baja.lines.get(), status='pendiente_respuesta')
        with mock.patch('django.utils.timezone.now', return_value=timezone.now() - sent_ago):
            FiscalAnnulmentEvent.objects.create(request=request, sequence=1, from_status='enviada',
                                                to_status='pendiente_respuesta')  # an event is never updated

    def test_a_beta_summary_waiting_at_sunat_is_not_news(self):
        self.submitted(environment=FiscalEnvironment.BETA, age=timedelta(hours=72))
        self.assertEqual(self.lines(), ['OK    resumen diario: boletas informadas a tiempo'])
