"""
FISCAL-SUMMARY-OPS — `fiscal_daily_summary`, the operator's command for the Resumen Diario.

Boletas reach SUNAT only through a daily summary. Until this command the only way to send one was the API; there
was no operator path, no plan and no guard for production. These tests pin:

- `--plan` (the default) writes nothing and says what `--apply` would do, including the boletas it would LEAVE
  OUT because they are not signed, and never prints a customer's document number or any XML.
- `--apply` mirrors the API views: same service functions, same audit entries, an actor with
  `sales.fiscal.issue`; in production it needs `FISCAL_SUMMARY_ACK=resumen-diario-<slug>-<date>`.
- An uncertain summary (SUBMISSION_UNKNOWN) blocks `--apply` and is never resent.
- Exit codes: 0 done/accepted (or plan), 2 rejected, 3 still pending, 4 uncertain, 1 refused/usage.
- AUDIT GAP: a SOAP fault answering `getStatus` (0127 «El ticket no existe») used to read as a transport error and
  be polled forever. It is now `unknown_response`: surfaced and stored, the summary stays open and its boletas stay
  in it — nothing is marked rejected by inference.

No test talks to SUNAT: every provider is a fake.
"""
import os
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from store.fiscal.provider import (
    ProviderOutcome, SummaryOutcome, SummarySubmissionResult, SunatSoapProvider, TicketStatus, TicketStatusResult,
)
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import FiscalError
from store.fiscal_summary_services import poll_daily_summary
from store.models import (
    AdminAuditLog, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus,
    FiscalDocumentType, FiscalEnvironment, FiscalSeries, FiscalSummaryStatus, Order,
)
from store.test_fiscal_prod02 import _fault
from store.tests import _FakeSummaryProvider, _p2d_member, _p3_company, _ticket_result

RUC = '20100066603'
KEY, CERT = self_signed_pem(RUC)
ON = dict(
    FISCAL_ENABLED=True, FISCAL_SOL_RUC=RUC, FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos',
    FISCAL_CERT_PEM=CERT.decode(), FISCAL_KEY_PEM=KEY.decode(),
)
CUSTOMER_DNI = '45678912'


def _ticket(**kwargs):
    return SummarySubmissionResult(outcome=SummaryOutcome.TICKET, ticket='TCK-1', **kwargs)


def _processing():
    return TicketStatusResult(status=TicketStatus.PROCESSING, status_code='98')


class _SequenceProvider(_FakeSummaryProvider):
    """A fake whose `getStatus` answers come from a list (the last one repeats)."""

    def __init__(self, *, submit=None, answers=()):
        super().__init__(submit=submit)
        self.answers = list(answers)

    def get_ticket_status(self, *, ticket):
        self.poll_calls += 1
        if len(self.answers) > 1:
            return self.answers.pop(0)
        return self.answers[0]


@override_settings(**ON)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _p3_company('fds', 'Empresa FDS', tax_id=RUC, legal_name='EMPRESA FDS SAC')
        self.series = FiscalSeries.objects.create(
            company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        self.issuer, _ = _p2d_member(self.company, 'fds_emisor',
                                     ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])
        self.viewer, _ = _p2d_member(self.company, 'fds_observador', ['company.view', 'sales.fiscal.view'])
        self.day = timezone.localdate() - timedelta(days=1)
        self._n = 0
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop('FISCAL_SUMMARY_ACK', None)
        self.addCleanup(self._env.stop)

    def boleta(self, *, day=None, status=FiscalDocumentStatus.SIGNED, environment=FiscalEnvironment.BETA,
               doc_type='1', doc_number=CUSTOMER_DNI):
        self._n += 1
        day = day or self.day
        order = Order.objects.create(
            company=self.company, customer_name='CLIENTE', document_type='', document_number='',
            receipt_type=Order.ReceiptType.BOLETA, total=Decimal('118.00'), discount_amount=Decimal('0.00'),
            subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
            tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN', status=Order.Status.PAID,
            paid=True, paid_at=timezone.now(), fulfillment_branch=self.company.default_inventory_branch)
        issued = timezone.make_aware(timezone.datetime(day.year, day.month, day.day, 12, 0))
        return FiscalDocument.objects.create(
            order=order, company=self.company, series_ref=self.series,
            document_type=FiscalDocumentType.RECEIPT, series='B001', number=self._n, issued_at=issued,
            environment=environment, issuer_tax_id=RUC, issuer_legal_name='EMPRESA FDS SAC',
            customer_doc_type=doc_type, customer_doc_number=doc_number, customer_legal_name='CLIENTE',
            currency='PEN', taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
            total=Decimal('118.00'), tax_rate=Decimal('0.18'), status=status,
            signed_xml='<Invoice/>' if status == FiscalDocumentStatus.SIGNED else '')

    def run_command(self, *args, provider=None, ack=None):
        out, err = StringIO(), StringIO()
        rc = 0
        if ack is not None:
            os.environ['FISCAL_SUMMARY_ACK'] = ack
        patcher = mock.patch('store.fiscal_config.resolve_provider', return_value=provider) \
            if provider is not None else mock.patch('store.fiscal_config.resolve_provider',
                                                    side_effect=AssertionError('no debía hablar con SUNAT'))
        with patcher:
            try:
                call_command('fiscal_daily_summary', *args, stdout=out, stderr=err)
            except CommandError as exc:
                rc = exc.returncode
                err.write(str(exc))
        return rc, out.getvalue() + err.getvalue()

    def apply(self, provider, *extra, ack=None):
        return self.run_command('--company', self.company.slug, '--date', self.day.isoformat(), '--apply',
                                '--actor', self.issuer.username, '--interval', '0', *extra,
                                provider=provider, ack=ack)

    def done_line(self, output):
        lines = [line for line in output.splitlines() if line.startswith('SUMMARY_DONE ')]
        self.assertEqual(len(lines), 1, output)
        return lines[0]


class PlanIsReadOnlyTest(_Base):
    def test_the_plan_lists_eligible_and_left_out_boletas_and_writes_nothing(self):
        self.boleta(); self.boleta()
        self.boleta(status=FiscalDocumentStatus.GENERATED)
        self.boleta(day=self.day - timedelta(days=1))  # otra fecha: no cuenta
        audits = AdminAuditLog.objects.count()

        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())

        self.assertEqual(rc, 0, output)
        self.assertIn('B001-1', output)
        self.assertIn('B001-2', output)
        self.assertIn('SIN FIRMAR', output)
        self.assertIn('B001-3', output)  # la sin firmar, nombrada
        self.assertNotIn('B001-4', output)
        self.assertIn('beta', output)
        self.assertIn((self.day + timedelta(days=7)).isoformat(), output)  # plazo
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertEqual(AdminAuditLog.objects.count(), audits)
        self.assertEqual(
            self.done_line(output),
            f'SUMMARY_DONE rc=0 company=fds date={self.day.isoformat()} summary=- status=plan boletas=2')

    def test_the_plan_masks_customer_documents_and_prints_no_xml(self):
        self.boleta()
        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())
        self.assertEqual(rc, 0, output)
        self.assertNotIn(CUSTOMER_DNI, output)
        self.assertIn('***12', output)
        for leaked in ('<Invoice', '<?xml', 'moddatos', 'MODDATOS', 'BEGIN'):
            self.assertNotIn(leaked, output)

    def test_the_plan_shows_existing_summaries_and_uncertain_ones(self):
        self.boleta()
        rc, _ = self.apply(_SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[_processing()]))
        self.assertEqual(rc, 4)
        summary = FiscalDailySummary.objects.get()

        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())

        self.assertEqual(rc, 0, output)
        self.assertIn(summary.identifier, output)
        self.assertIn('INCIERTO', output.upper())
        self.assertIn('conciliar antes', output)

    def test_the_default_date_is_yesterday_in_lima(self):
        rc, output = self.run_command('--company', self.company.slug)
        self.assertEqual(rc, 0, output)
        self.assertIn(f'date={self.day.isoformat()}', self.done_line(output))

    def test_usage_errors_exit_1(self):
        for args in ((), ('--company', 'no-existe'), ('--company', self.company.slug, '--date', '2026-13-40'),
                     ('--company', self.company.slug, '--apply', '--status', '1'),
                     ('--company', self.company.slug, '--apply')):  # sin --actor
            with self.subTest(args=args):
                rc, _ = self.run_command(*args)
                self.assertEqual(rc, 1)
        self.assertFalse(FiscalDailySummary.objects.exists())


class ApplyActorTest(_Base):
    def test_an_actor_without_the_capability_is_refused(self):
        self.boleta()
        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat(), '--apply',
                                      '--actor', self.viewer.username)
        self.assertEqual(rc, 1, output)
        self.assertFalse(FiscalDailySummary.objects.exists())

    def test_an_inactive_actor_is_refused(self):
        self.boleta()
        User.objects.filter(pk=self.issuer.pk).update(is_active=False)
        rc, output = self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]))
        self.assertEqual(rc, 1, output)
        self.assertFalse(FiscalDailySummary.objects.exists())

    def test_a_platform_admin_may_apply(self):
        self.boleta()
        User.objects.create_superuser('fds_master', 'm@example.invalid', 'Pass123!')
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat(), '--apply',
                                      '--actor', 'fds_master', '--interval', '0', '--poll', '1', provider=provider)
        self.assertEqual(rc, 3, output)


class ApplyOutcomesTest(_Base):
    def test_accepted_is_rc_0_and_audited_like_the_api(self):
        self.boleta(); self.boleta()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])

        def accepted(*, ticket):
            provider.poll_calls += 1
            summary = FiscalDailySummary.objects.get()
            return _ticket_result(ref_id=summary.identifier, receiver=RUC)
        provider.get_ticket_status = accepted

        rc, output = self.apply(provider)

        self.assertEqual(rc, 0, output)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.status, FiscalSummaryStatus.ACCEPTED)
        self.assertEqual(provider.submit_calls, 1)
        self.assertEqual(
            self.done_line(output),
            f'SUMMARY_DONE rc=0 company=fds date={self.day.isoformat()} summary={summary.identifier} '
            f'status=accepted boletas=2')
        actions = list(AdminAuditLog.objects.filter(target_type='fiscal_daily_summary', target_id=str(summary.pk))
                       .order_by('pk').values_list('action', flat=True))
        self.assertEqual(actions, ['fiscal_summary_generated', 'fiscal_summary_submitted', 'fiscal_summary_polled'])
        for entry in AdminAuditLog.objects.filter(target_type='fiscal_daily_summary'):
            self.assertEqual(entry.actor_id, self.issuer.pk)
            self.assertEqual(entry.company_id, self.company.pk)
        for leaked in (CUSTOMER_DNI, '<?xml', 'moddatos'):
            self.assertNotIn(leaked, output)

    def test_still_processing_after_the_polls_is_rc_3(self):
        self.boleta()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider, '--poll', '3')
        self.assertEqual(rc, 3, output)
        self.assertEqual(provider.poll_calls, 3)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMITTED)
        self.assertIn('status=submitted', self.done_line(output))

    def test_rejected_is_rc_2_and_frees_the_boletas(self):
        self.boleta()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])

        def rejected(*, ticket):
            provider.poll_calls += 1
            summary = FiscalDailySummary.objects.get()
            return _ticket_result(ref_id=summary.identifier, receiver=RUC, outcome=ProviderOutcome.REJECTED,
                                  response_code='2283', ticket_status=TicketStatus.ERROR)
        provider.get_ticket_status = rejected

        rc, output = self.apply(provider)

        self.assertEqual(rc, 2, output)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.status, FiscalSummaryStatus.REJECTED)
        self.assertTrue(all(summary.lines.values_list('superseded', flat=True)))

    def test_an_uncertain_send_is_rc_4_and_never_polled(self):
        self.boleta()
        provider = _SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 4, output)
        self.assertEqual(provider.poll_calls, 0)
        self.assertEqual(FiscalDailySummary.objects.get().status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)

    def test_nothing_eligible_writes_nothing(self):
        rc, output = self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]))
        self.assertEqual(rc, 0, output)
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertIn('boletas=0', self.done_line(output))


class UncertainBlocksApplyTest(_Base):
    def test_an_uncertain_summary_blocks_apply_and_is_never_resent(self):
        self.boleta()
        rc, _ = self.apply(_SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[_processing()]))
        self.assertEqual(rc, 4)
        uncertain = FiscalDailySummary.objects.get()
        self.boleta()  # una boleta nueva, elegible

        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)

        self.assertEqual(rc, 4, output)  # second review of #497: blocked by an uncertain send is rc 4
        self.assertIn(str(uncertain.pk), output)
        self.assertIn('conciliar antes, no se reenvía a ciegas', output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertEqual(FiscalDailySummary.objects.count(), 1)
        # Review of #517: a stop of the boletas' kind is still reported as a refusal, not «nada».
        done = [line for line in output.splitlines() if line.startswith('SUMMARY_DONE')]
        self.assertTrue(done, output)
        self.assertIn('status=refused', done[-1])

    def test_status_of_an_uncertain_summary_is_rc_4_without_calling_sunat(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[_processing()]))
        uncertain = FiscalDailySummary.objects.get()
        rc, output = self.run_command('--company', self.company.slug, '--status', str(uncertain.pk),
                                      '--actor', self.issuer.username, '--interval', '0')
        self.assertEqual(rc, 4, output)


class StatusModeTest(_Base):
    def test_status_polls_a_submitted_summary_to_acceptance(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), '--poll', '1')
        summary = FiscalDailySummary.objects.get()
        provider = _SequenceProvider(answers=[_processing(), _ticket_result(ref_id=summary.identifier,
                                                                            receiver=RUC)])
        rc, output = self.run_command('--company', self.company.slug, '--status', str(summary.pk),
                                      '--actor', self.issuer.username, '--interval', '0', provider=provider)
        self.assertEqual(rc, 0, output)
        self.assertEqual(provider.poll_calls, 2)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.ACCEPTED)

    def test_a_summary_of_another_company_is_not_found(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), '--poll', '1')
        summary = FiscalDailySummary.objects.get()
        _p3_company('fds-otra', 'Otra FDS', tax_id='20555555555', legal_name='OTRA SAC')
        rc, _ = self.run_command('--company', 'fds-otra', '--status', str(summary.pk),
                                 '--actor', self.issuer.username)
        self.assertEqual(rc, 1)


class ProductionNeedsTheAckTest(_Base):
    """In production `--apply` needs FISCAL_SUMMARY_ACK=resumen-diario-<slug>-<date>; without it, nothing."""

    def production(self):
        return mock.patch('store.fiscal_config.resolve_environment', return_value=FiscalEnvironment.PRODUCTION)

    def credentials(self):
        return mock.patch('store.fiscal_config.resolve_credentials', return_value={
            'ruc': RUC, 'sol_user': 'X', 'sol_password': 'Y', 'key_pem': KEY, 'cert_pem': CERT,
            'environment': FiscalEnvironment.PRODUCTION})

    def test_without_the_ack_production_writes_nothing(self):
        self.boleta(environment=FiscalEnvironment.PRODUCTION)
        audits = AdminAuditLog.objects.count()
        for ack in (None, '', f'resumen-diario-{self.company.slug}-2020-01-01', 'resumen-diario-otra-x'):
            with self.subTest(ack=ack), self.production(), self.credentials():
                os.environ.pop('FISCAL_SUMMARY_ACK', None)
                rc, output = self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), ack=ack)
                self.assertEqual(rc, 1, output)
                self.assertIn('FISCAL_SUMMARY_ACK', output)
        self.assertFalse(FiscalDailySummary.objects.exists())
        self.assertEqual(AdminAuditLog.objects.count(), audits)

    def test_with_the_exact_ack_production_goes_ahead(self):
        self.boleta(environment=FiscalEnvironment.PRODUCTION)
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        with self.production(), self.credentials():
            rc, output = self.apply(provider, '--poll', '1',
                                    ack=f'resumen-diario-{self.company.slug}-{self.day.isoformat()}')
        self.assertEqual(rc, 3, output)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.environment, FiscalEnvironment.PRODUCTION)
        self.assertEqual(provider.submit_calls, 1)

    def test_the_plan_names_the_environment_and_the_ack(self):
        self.boleta(environment=FiscalEnvironment.PRODUCTION)
        with self.production():
            rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())
        self.assertEqual(rc, 0, output)
        self.assertIn('production', output)
        self.assertIn(f'resumen-diario-{self.company.slug}-{self.day.isoformat()}', output)


class GetStatusFaultIsSurfacedTest(_Base):
    """The audit gap: a fault on getStatus is `unknown_response`, stored, and stops the polling."""

    def submitted(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), '--poll', '1')
        return FiscalDailySummary.objects.get()

    def fault(self):
        return TicketStatusResult(status=TicketStatus.UNKNOWN_RESPONSE, status_code='0127',
                                  safe_message='El ticket no existe')

    def test_the_service_stores_the_answer_and_keeps_the_summary_open(self):
        summary = self.submitted()
        outcome = poll_daily_summary(summary, _FakeSummaryProvider(ticket=self.fault()))
        self.assertEqual(outcome.action, 'unknown_response')
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMITTED)
        self.assertEqual(summary.ticket, 'TCK-1')
        self.assertEqual(summary.sunat_response_code, '0127')
        self.assertIn('ticket no existe', summary.sunat_response_message)
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(summary=summary, superseded=True).exists())

    def test_a_transport_error_is_not_stored(self):
        summary = self.submitted()
        poll_daily_summary(summary, _FakeSummaryProvider(ticket=TicketStatusResult(
            status=TicketStatus.TRANSPORT_ERROR, safe_message='timeout')))
        summary.refresh_from_db()
        self.assertEqual(summary.sunat_response_message, '')

    def test_the_command_stops_at_the_fault_with_rc_4(self):
        summary = self.submitted()
        provider = _SequenceProvider(answers=[self.fault()])
        rc, output = self.run_command('--company', self.company.slug, '--status', str(summary.pk),
                                      '--actor', self.issuer.username, '--interval', '0', '--poll', '6',
                                      provider=provider)
        self.assertEqual(rc, 4, output)
        self.assertEqual(provider.poll_calls, 1, 'una respuesta de error no se consulta en bucle')
        self.assertIn('0127', output)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMITTED)


class TicketFaultIsUnknownResponseTest(SimpleTestCase):
    def test_a_fault_on_get_status_is_an_unknown_response_with_its_code(self):
        provider = SunatSoapProvider(endpoint='https://x/billService', ruc=RUC, sol_user='MODDATOS',
                                     sol_password='moddatos')
        for http in (200, 500):
            with self.subTest(http=http):
                result = provider._interpret_ticket(_fault('0127'), http, 'h')
                self.assertEqual(result.status, TicketStatus.UNKNOWN_RESPONSE)
                self.assertEqual(result.status_code, '0127')
                self.assertTrue(result.safe_message)


# ---------------------------------------------------------------------------
# Review of #497.
# ---------------------------------------------------------------------------

class _DiesWhileSending(_FakeSummaryProvider):
    """The process dies after `sendSummary` may have left: the claim stays, nothing is finalized."""

    def __init__(self, exc=KeyboardInterrupt):
        super().__init__()
        self.exc = exc

    def send_summary(self, *, filename, zip_bytes):
        self.submit_calls += 1
        raise self.exc()


class AnInterruptedSendIsNeverResumedTest(_Base):
    """1. A SIGNED summary with `submitting_since` set may be at SUNAT: it is uncertain, never resent."""

    def interrupted(self):
        self.boleta()
        rc, output = self.apply(_DiesWhileSending())
        self.assertEqual(rc, 4, output)
        summary = FiscalDailySummary.objects.get()
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)
        self.assertIsNotNone(summary.submitting_since)
        # Well past the stale window: the service alone would send it again.
        FiscalDailySummary.objects.filter(pk=summary.pk).update(
            submitting_since=timezone.now() - timedelta(hours=3))
        return summary

    def test_apply_refuses_with_rc_4_even_after_the_stale_window(self):
        summary = self.interrupted()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 4, output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertIn(str(summary.pk), output)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)
        self.assertEqual(summary.ticket, '')

    def test_the_plan_calls_it_interrupted_and_does_not_offer_to_resume_it(self):
        summary = self.interrupted()
        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())
        self.assertEqual(rc, 0, output)
        self.assertIn('envío interrumpido: incierto, conciliar', output)
        self.assertNotIn(f'--apply enviaría el resumen ya firmado {summary.identifier}', output)

    def test_status_of_an_interrupted_summary_is_rc_4(self):
        summary = self.interrupted()
        rc, output = self.run_command('--company', self.company.slug, '--status', str(summary.pk),
                                      '--actor', self.issuer.username, '--interval', '0')
        self.assertEqual(rc, 4, output)

    def test_a_signed_summary_never_claimed_is_resumed(self):
        from store.fiscal_summary_services import generate_and_sign_daily_summaries

        self.boleta()
        summary = generate_and_sign_daily_summaries(self.company, self.day, FiscalEnvironment.BETA,
                                                    key_pem=KEY, cert_pem=CERT)[0]
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider, '--poll', '1')
        self.assertEqual(rc, 3, output)
        self.assertEqual(provider.submit_calls, 1)
        summary.refresh_from_db()
        self.assertEqual(summary.ticket, 'TCK-1')

    def test_a_summary_proven_not_sent_is_resumed(self):
        self.boleta()
        rc, _ = self.apply(_SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_ERROR, safe_message='connect'), answers=[_processing()]))
        self.assertEqual(rc, 1)
        self.assertEqual(FiscalDailySummary.objects.get().status, FiscalSummaryStatus.SUBMISSION_ERROR)
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider, '--poll', '1')
        self.assertEqual(rc, 3, output)
        self.assertEqual(provider.submit_calls, 1)


class ASubmittedSummaryIsStillPendingTest(_Base):
    """2. Nothing new to send while an RC of the date waits for its CDR is «pending», not «done»."""

    def test_a_second_apply_points_to_status(self):
        self.boleta()
        rc, _ = self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), '--poll', '1')
        self.assertEqual(rc, 3)
        summary = FiscalDailySummary.objects.get()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 3, output)
        self.assertIn(f'--status {summary.pk}', output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertIn('status=submitted', self.done_line(output))


class TheFaultCodeIsStoredWholeTest(_Base):
    """3a. The stored code is the last segment of the faultcode, not `soap-env`."""

    def test_the_last_segment_is_kept(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]), '--poll', '1')
        summary = FiscalDailySummary.objects.get()
        for raw, stored in (('soap-env:Server', 'Server'), ('soap-env:Client.0127', '0127'), ('0127', '0127'),
                            ('ns:VeryLongFaultCodeName', 'VeryLong')):
            with self.subTest(raw=raw):
                poll_daily_summary(summary, _FakeSummaryProvider(ticket=TicketStatusResult(
                    status=TicketStatus.UNKNOWN_RESPONSE, status_code=raw, safe_message='x')))
                summary.refresh_from_db()
                self.assertEqual(summary.sunat_response_code, stored)


class SummaryDoneIsAlwaysPrintedTest(_Base):
    """4. An unexpected exception still ends with the SUMMARY_DONE line and a non-zero code."""

    def test_an_error_during_the_send_is_rc_4(self):
        self.boleta()
        rc, output = self.apply(_DiesWhileSending(RuntimeError))
        self.assertEqual(rc, 4, output)
        self.assertIn('rc=4', self.done_line(output))
        self.assertIn('status=error', self.done_line(output))

    def test_an_error_before_any_send_is_rc_1(self):
        self.boleta()
        with mock.patch('store.fiscal_config.resolve_credentials', side_effect=RuntimeError('boom')):
            rc, output = self.apply(_SequenceProvider(submit=_ticket(), answers=[_processing()]))
        self.assertEqual(rc, 1, output)
        self.assertIn('rc=1', self.done_line(output))
        self.assertIn('status=error', self.done_line(output))
        self.assertNotIn('boom', output)


# ---------------------------------------------------------------------------
# Second review of #497: the SERVICE never resends an interrupted claim either.
# ---------------------------------------------------------------------------

class TheServiceNeverResendsAnInterruptedClaimTest(_Base):
    """A claim that never finalized may have reached SUNAT: past the window it becomes uncertain, never resent."""

    def claimed(self, minutes_ago):
        from store.fiscal_summary_services import generate_and_sign_daily_summaries

        self.boleta()
        summary = generate_and_sign_daily_summaries(self.company, self.day, FiscalEnvironment.BETA,
                                                    key_pem=KEY, cert_pem=CERT)[0]
        FiscalDailySummary.objects.filter(pk=summary.pk).update(
            submitting_since=timezone.now() - timedelta(minutes=minutes_ago))
        summary.refresh_from_db()
        return summary

    def test_past_the_window_it_becomes_uncertain_audited_and_is_not_sent(self):
        from store.fiscal_summary_services import FiscalSummaryInterrupted, submit_daily_summary

        summary = self.claimed(minutes_ago=180)
        provider = _FakeSummaryProvider(submit=_ticket())
        with self.assertRaises(FiscalSummaryInterrupted):
            submit_daily_summary(summary, provider, actor=self.issuer)
        self.assertEqual(provider.submit_calls, 0)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        self.assertEqual(summary.ticket, '')
        entry = AdminAuditLog.objects.get(action='fiscal_summary_submission_interrupted')
        self.assertEqual(entry.company_id, self.company.pk)
        self.assertEqual(entry.actor_id, self.issuer.pk)
        self.assertEqual(entry.target_id, str(summary.pk))
        self.assertEqual(entry.metadata['reason'], 'interrupted_claim')
        # And from now on it is the ordinary uncertain refusal: never sent.
        with self.assertRaises(FiscalError):
            submit_daily_summary(summary, provider)
        self.assertEqual(provider.submit_calls, 0)

    def test_within_the_window_it_is_still_in_progress(self):
        from store.fiscal_summary_services import FiscalSummaryInProgress, submit_daily_summary

        summary = self.claimed(minutes_ago=5)
        provider = _FakeSummaryProvider(submit=_ticket())
        with self.assertRaises(FiscalSummaryInProgress):
            submit_daily_summary(summary, provider)
        self.assertEqual(provider.submit_calls, 0)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)

    def test_the_payload_does_not_offer_to_send_a_claimed_summary(self):
        # Third review of #497: a claim inside the window is «in progress», not «interrupted».
        from store.fiscal_summary_views import summary_payload

        payload = summary_payload(self.claimed(minutes_ago=5))
        self.assertFalse(payload['can_submit'])
        self.assertTrue(payload['submission_in_progress'])
        self.assertFalse(payload['submission_interrupted'])
        self.assertFalse(payload['can_recover'])

    def test_the_api_refuses_with_409_and_never_transmits(self):
        from rest_framework.test import APIClient

        summary = self.claimed(minutes_ago=180)
        provider = _FakeSummaryProvider(submit=_ticket())
        client = APIClient()
        client.force_authenticate(user=self.issuer)
        with mock.patch('store.fiscal_summary_views.resolve_provider', return_value=provider):
            response = client.post(f'/api/admin/fiscal-summaries/{summary.pk}/submit/')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(provider.submit_calls, 0)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)


class AnUncertainSummaryBlocksApplyWithRc4Test(_Base):
    def test_rc_is_4(self):
        self.boleta()
        self.apply(_SequenceProvider(submit=SummarySubmissionResult(
            outcome=SummaryOutcome.TRANSPORT_UNKNOWN, safe_message='ReadTimeout'), answers=[_processing()]))
        self.boleta()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 4, output)
        self.assertEqual(provider.submit_calls, 0)


import store.tests as _store_tests  # noqa: E402  (a module reference: its TestCases are not collected again here)


class TheVoidServiceNeverResendsAnInterruptedClaimTest(_store_tests.Fiscal5aNoteBase):
    """The same rule for the Comunicación de Baja (RA): symmetric code, symmetric fix."""

    _actor = _store_tests.Fiscal5bVoidServiceTest._actor
    _eligible = _store_tests.Fiscal5bVoidServiceTest._eligible
    _create = _store_tests.Fiscal5bVoidServiceTest._create
    _signed = _store_tests.Fiscal5bVoidServiceTest._signed

    def claimed(self, minutes_ago):
        from store.models import FiscalVoidCommunication

        void = self._signed()
        FiscalVoidCommunication.objects.filter(pk=void.pk).update(
            submitting_since=timezone.now() - timedelta(minutes=minutes_ago))
        void.refresh_from_db()
        return void

    def test_past_the_window_it_becomes_uncertain_and_is_not_sent(self):
        from store.fiscal_void_services import FiscalVoidInterrupted, submit_void_communication
        from store.models import FiscalVoidStatus

        void = self.claimed(minutes_ago=180)
        provider = _FakeSummaryProvider(submit=_ticket())
        with self.assertRaises(FiscalVoidInterrupted):
            submit_void_communication(void, provider)
        self.assertEqual(provider.submit_calls, 0)
        void.refresh_from_db()
        self.assertEqual(void.status, FiscalVoidStatus.SUBMISSION_UNKNOWN)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_void_submission_interrupted',
                                                     target_id=str(void.pk), company=void.company).exists())

    def test_within_the_window_it_is_still_in_progress(self):
        from store.fiscal_void_services import FiscalVoidInProgress, submit_void_communication

        void = self.claimed(minutes_ago=5)
        provider = _FakeSummaryProvider(submit=_ticket())
        with self.assertRaises(FiscalVoidInProgress):
            submit_void_communication(void, provider)
        self.assertEqual(provider.submit_calls, 0)

    def test_the_payload_does_not_offer_to_send_a_claimed_void(self):
        # Third review of #497: a claim inside the window is «in progress», not «interrupted».
        from store.fiscal_void_views import void_payload

        payload = void_payload(self.claimed(minutes_ago=5))
        self.assertFalse(payload['can_submit'])
        self.assertTrue(payload['submission_in_progress'])
        self.assertFalse(payload['submission_interrupted'])

    def test_a_stale_claim_shows_as_interrupted_and_recoverable(self):
        from store.fiscal_void_views import void_payload

        payload = void_payload(self.claimed(minutes_ago=180))
        self.assertFalse(payload['can_submit'])
        self.assertTrue(payload['submission_interrupted'])
        self.assertFalse(payload['submission_in_progress'])
        self.assertTrue(payload['can_recover'])

    def test_polling_a_stale_claim_turns_it_uncertain_without_calling_sunat(self):
        from store.fiscal_void_services import FiscalVoidInterrupted, poll_void_communication
        from store.models import FiscalVoidStatus

        void = self.claimed(minutes_ago=180)
        provider = _FakeSummaryProvider(ticket=_processing())
        with self.assertRaises(FiscalVoidInterrupted):
            poll_void_communication(void, provider)
        self.assertEqual(provider.poll_calls, 0)
        void.refresh_from_db()
        self.assertEqual(void.status, FiscalVoidStatus.SUBMISSION_UNKNOWN)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_void_submission_interrupted',
                                                     target_id=str(void.pk)).exists())


# ---------------------------------------------------------------------------
# Third review of #497: a claim inside the window is a send in progress, not an uncertain one.
# ---------------------------------------------------------------------------

class AClaimInsideTheWindowIsInProgressTest(_Base):
    def claimed(self, minutes_ago):
        from store.fiscal_summary_services import generate_and_sign_daily_summaries

        self.boleta()
        summary = generate_and_sign_daily_summaries(self.company, self.day, FiscalEnvironment.BETA,
                                                    key_pem=KEY, cert_pem=CERT)[0]
        FiscalDailySummary.objects.filter(pk=summary.pk).update(
            submitting_since=timezone.now() - timedelta(minutes=minutes_ago))
        summary.refresh_from_db()
        return summary

    def test_apply_answers_rc_1_wait_and_writes_nothing(self):
        summary = self.claimed(minutes_ago=5)
        audits = AdminAuditLog.objects.count()
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 1, output)
        self.assertIn('envío en curso desde el panel, espere y vuelva a consultar', output)
        self.assertEqual(provider.submit_calls, 0)
        self.assertEqual(AdminAuditLog.objects.count(), audits)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)
        self.assertIsNotNone(summary.submitting_since)

    def test_status_answers_rc_1_wait(self):
        summary = self.claimed(minutes_ago=5)
        rc, output = self.run_command('--company', self.company.slug, '--status', str(summary.pk),
                                      '--actor', self.issuer.username, '--interval', '0')
        self.assertEqual(rc, 1, output)
        self.assertIn('envío en curso desde el panel', output)

    def test_the_plan_says_in_progress_not_uncertain(self):
        self.claimed(minutes_ago=5)
        rc, output = self.run_command('--company', self.company.slug, '--date', self.day.isoformat())
        self.assertEqual(rc, 0, output)
        self.assertIn('envío en curso desde el panel', output)
        self.assertNotIn('incierto, conciliar', output)

    def test_past_the_window_apply_is_rc_4(self):
        self.claimed(minutes_ago=180)
        provider = _SequenceProvider(submit=_ticket(), answers=[_processing()])
        rc, output = self.apply(provider)
        self.assertEqual(rc, 4, output)
        self.assertEqual(provider.submit_calls, 0)


class AStaleClaimIsVisibleAsUncertainTest(_Base):
    """The panel hides «Enviar» for a claimed summary: a stale claim must surface as uncertain elsewhere."""

    claimed = AClaimInsideTheWindowIsInProgressTest.claimed

    def test_the_payload_marks_a_stale_claim_interrupted_and_recoverable(self):
        from store.fiscal_summary_views import summary_payload

        payload = summary_payload(self.claimed(minutes_ago=180))
        self.assertFalse(payload['can_submit'])
        self.assertTrue(payload['submission_interrupted'])
        self.assertFalse(payload['submission_in_progress'])
        self.assertTrue(payload['can_recover'])

    def test_polling_a_stale_claim_turns_it_uncertain_without_calling_sunat(self):
        from store.fiscal_summary_services import FiscalSummaryInterrupted

        summary = self.claimed(minutes_ago=180)
        provider = _FakeSummaryProvider(ticket=_processing())
        with self.assertRaises(FiscalSummaryInterrupted):
            poll_daily_summary(summary, provider, actor=self.issuer)
        self.assertEqual(provider.poll_calls, 0)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        entry = AdminAuditLog.objects.get(action='fiscal_summary_submission_interrupted')
        self.assertEqual(entry.actor_id, self.issuer.pk)
        self.assertEqual(entry.company_id, self.company.pk)

    def test_polling_a_claim_inside_the_window_changes_nothing(self):
        summary = self.claimed(minutes_ago=5)
        with self.assertRaises(FiscalError):
            poll_daily_summary(summary, _FakeSummaryProvider(ticket=_processing()))
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_summary_submission_interrupted').exists())

    def test_the_status_endpoint_answers_409_and_shows_it_uncertain(self):
        from rest_framework.test import APIClient

        summary = self.claimed(minutes_ago=180)
        client = APIClient()
        client.force_authenticate(user=self.issuer)
        with mock.patch('store.fiscal_summary_views.resolve_provider',
                        return_value=_FakeSummaryProvider(ticket=_processing())):
            response = client.post(f'/api/admin/fiscal-summaries/{summary.pk}/status/')
        self.assertEqual(response.status_code, 409, response.data)
        summary.refresh_from_db()
        self.assertEqual(summary.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)
