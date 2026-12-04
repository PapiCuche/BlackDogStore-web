"""
SUNAT G5 (docs/sunat-estado-2026-11.md; migration 0200) — an uncertain invoice send has its own status, and a
CDR that did not answer for its document is kept on the attempt.

Until 0200 an uncertain send (read timeout, cut after sending, 5xx, unreadable answer, adapter failure mid-send,
abandoned attempt, foreign CDR) left the document in `SUBMISSION_ERROR`, the same status as a send that provably
never left, and the difference was read from the last attempt. Now:

- never left (`TRANSPORT_ERROR`)                → SUBMISSION_ERROR   → the same document is sent again;
- transmitted without a usable verdict          → SUBMISSION_UNKNOWN → only reconciled by its CDR, never resent;
- an abandoned attempt / a legacy uncertain row → becomes SUBMISSION_UNKNOWN the moment somebody asks to send, or
  when `fiscal_submission_unknown --mark --apply` runs (0200 itself rewrites no row: the previous release cannot
  read the status);
- 1032/1033 from SUNAT (it already has the document) → SUBMISSION_UNKNOWN, never sent again;
- a foreign CDR                                 → SUBMISSION_UNKNOWN, its bytes (bounded) and hash on the attempt,
  never in an API.

No test here talks to SUNAT: every provider is a fake.
"""
from datetime import timedelta
from decimal import Decimal

from django.apps import apps as global_apps
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from store.fiscal.provider import ProviderOutcome, ProviderResult
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import (
    STALE_ATTEMPT_MINUTES, FiscalSubmissionUncertain, get_or_create_fiscal_document, reconcile_fiscal_document,
    sign_fiscal_document, submission_uncertainty, submit_fiscal_document,
)
from store.models import (
    FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalSeries, FiscalSubmissionAttempt, Order,
    OrderItem,
)
from store.tests import (
    _FakeConsultProvider, _FakeProvider, _accepted, _build_cdr_xml, _c1_product, _c1_stock, _p2d_member,
    _p3_company, _resolved_cdr,
)

RUC = '20100066603'
KEY, CERT = self_signed_pem(RUC)
ON = dict(FISCAL_ENABLED=True, FISCAL_SOL_RUC=RUC, FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos',
          FISCAL_CERT_PEM=CERT.decode(), FISCAL_KEY_PEM=KEY.decode())


class _Raising:
    calls = 0

    def submit_invoice(self, *, filename, zip_bytes):
        _Raising.calls += 1
        raise RuntimeError('fallo al leer la respuesta')


@override_settings(**ON)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        self.company = _p3_company('g5', 'Empresa G5', tax_id=RUC, legal_name='EMPRESA G5 SAC')
        self.branch = self.company.default_inventory_branch
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        self.product = _c1_product(self.company, 'Articulo G5', '118.00')
        _c1_stock(self.branch, self.product, 20)
        self.issuer, _ = _p2d_member(self.company, 'g5_emisor',
                                     ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])

    def signed(self):
        order = Order.objects.create(
            company=self.company, customer_name='CLIENTE SAC', document_type=Order.DocumentType.RUC,
            document_number='20000000001', receipt_type=Order.ReceiptType.FACTURA, total=Decimal('118.00'),
            discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'),
            tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN',
            status=Order.Status.PAID, paid=True, paid_at=timezone.now(), fulfillment_branch=self.branch)
        OrderItem.objects.create(order=order, product=self.product, quantity=1, price=Decimal('118.00'))
        document, _ = get_or_create_fiscal_document(order, expected_environment='beta')
        return sign_fiscal_document(document, key_pem=KEY, cert_pem=CERT)

    def sent(self, result_or_provider):
        provider = result_or_provider if hasattr(result_or_provider, 'submit_invoice') \
            else _FakeProvider(result_or_provider)
        document = submit_fiscal_document(self.signed(), provider)
        return FiscalDocument.objects.get(pk=document.pk)

    def client_for(self):
        client = APIClient()
        client.force_authenticate(user=self.issuer)
        return client


class EachOutcomeLandsInItsStatusTest(_Base):
    def test_a_send_that_never_left_is_a_submission_error_and_is_sent_again(self):
        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_ERROR, safe_message='x'))
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_ERROR)
        self.assertEqual(submission_uncertainty(document), '')
        again = _FakeProvider(_accepted())
        self.assertTrue(submit_fiscal_document(document, again).is_accepted)
        self.assertEqual(again.calls, 1)

    def test_a_transmission_without_verdict_is_unknown(self):
        for outcome in (ProviderOutcome.TRANSPORT_UNKNOWN, ProviderOutcome.UNKNOWN_RESPONSE):
            with self.subTest(outcome=outcome):
                document = self.sent(ProviderResult(outcome=outcome, safe_message='x'))
                self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
                self.assertTrue(submission_uncertainty(document))

    def test_an_adapter_failure_mid_send_is_unknown(self):
        document = self.sent(_Raising())
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertEqual(document.attempts.get().result, 'provider_exception')

    def test_a_foreign_cdr_is_unknown_and_kept_on_the_attempt(self):
        import hashlib

        cdr = _build_cdr_xml(reference_id='F001-99', sign=False)
        document = self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0',
                                            safe_message='ok', cdr_xml=cdr))
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertIsNone(document.cdr_raw)                       # not this document's evidence
        attempt = document.attempts.get()
        self.assertEqual(attempt.result, 'cdr_mismatch')
        self.assertEqual(bytes(attempt.discarded_cdr), cdr)
        self.assertEqual(attempt.discarded_cdr_sha256, hashlib.sha256(cdr).hexdigest())


class AnUnknownSendIsOnlyReconciledTest(_Base):
    def unknown(self):
        return self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))

    def test_it_is_never_transmitted_again(self):
        document = self.unknown()
        again = _FakeProvider(_accepted())
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(document, again)
        self.assertEqual(again.calls, 0)
        self.assertEqual(document.attempts.count(), 1)

    def test_the_status_alone_is_enough_to_refuse(self):
        """A row marked by `fiscal_submission_unknown --mark` whose last attempt says nothing more is still uncertain."""
        document = self.unknown()
        FiscalSubmissionAttempt.objects.filter(document=document).update(result='transport_error')
        again = _FakeProvider(_accepted())
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(document, again)
        self.assertEqual(again.calls, 0)
        self.assertEqual(submission_uncertainty(document), FiscalDocumentStatus.SUBMISSION_UNKNOWN.value)

    def test_a_cdr_lookup_settles_it_either_way(self):
        document = self.unknown()
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(_resolved_cdr()))
        self.assertEqual(outcome.action, 'reconciled')
        self.assertTrue(FiscalDocument.objects.get(pk=document.pk).is_accepted)

        rejected = self.unknown()
        outcome = reconcile_fiscal_document(rejected, _FakeConsultProvider(_resolved_cdr(
            reference_id=rejected.document_id, outcome=ProviderOutcome.REJECTED, response_code='2335')))
        self.assertEqual(outcome.new_status, FiscalDocumentStatus.REJECTED)

    def test_the_payload_and_the_paper_say_so(self):
        from store.fiscal_pdf_services import _STATUS_TEXT
        from store.fiscal_views import document_payload

        payload = document_payload(self.unknown())
        self.assertEqual(payload['status'], FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertTrue(payload['submission_uncertain'])
        self.assertTrue(payload['can_reconcile'])
        self.assertFalse(payload['can_retry'])
        self.assertFalse(payload['can_submit'])
        self.assertTrue(payload['can_download_pdf'])
        self.assertEqual(_STATUS_TEXT[FiscalDocumentStatus.SUBMISSION_UNKNOWN], 'Pendiente de confirmación de SUNAT')

    def test_the_submit_endpoint_answers_409_without_calling(self):
        from unittest import mock

        document = self.unknown()
        again = _FakeProvider(_accepted())
        with mock.patch('store.fiscal_views.resolve_provider', return_value=again):
            response = self.client_for().post(f'/api/admin/fiscal-documents/{document.pk}/submit/')
        self.assertEqual(response.status_code, status.HTTP_409_CONFLICT, response.data)
        self.assertEqual(again.calls, 0)

    def test_accounting_names_it_uncertain(self):
        from store.accounting.fiscal_states import DOCUMENT_STATUS, LABELS
        from store.accounting.pending import UNCERTAIN

        code = DOCUMENT_STATUS[FiscalDocumentStatus.SUBMISSION_UNKNOWN]
        self.assertIn(code, UNCERTAIN)
        self.assertIn('no se reenvía', LABELS[code])


class DoubtBecomesAStatusTest(_Base):
    def test_an_abandoned_attempt_turns_the_document_unknown_when_a_send_is_asked(self):
        document = self.signed()
        FiscalSubmissionAttempt.objects.create(
            document=document, attempt_number=1, environment=document.environment, result='in_progress',
            started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
        again = _FakeProvider(_accepted())
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(document, again)
        self.assertEqual(again.calls, 0)
        self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)

    def test_a_legacy_uncertain_row_turns_unknown_too(self):
        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        FiscalDocument.objects.filter(pk=document.pk).update(status=FiscalDocumentStatus.SUBMISSION_ERROR)
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(FiscalDocument.objects.get(pk=document.pk), _FakeProvider(_accepted()))
        self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)


class TheDiscardedCdrIsBoundedAndPrivateTest(_Base):
    def test_a_cdr_over_the_bound_keeps_only_its_hash(self):
        big = _build_cdr_xml(reference_id='F001-99', sign=False).replace(
            b'</ar:ApplicationResponse>',
            b'<!--' + b'x' * FiscalSubmissionAttempt.MAX_DISCARDED_CDR_BYTES + b'--></ar:ApplicationResponse>')
        document = self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0',
                                            safe_message='ok', cdr_xml=big))
        attempt = document.attempts.get()
        self.assertEqual(attempt.result, 'cdr_mismatch')
        self.assertIsNone(attempt.discarded_cdr)
        self.assertEqual(len(attempt.discarded_cdr_sha256), 64)

    def test_the_database_refuses_an_oversized_row(self):
        document = self.signed()
        with self.assertRaises(IntegrityError), transaction.atomic():
            FiscalSubmissionAttempt.objects.create(
                document=document, attempt_number=1, environment=document.environment, result='cdr_mismatch',
                started_at=timezone.now(), discarded_cdr=b'x' * (FiscalSubmissionAttempt.MAX_DISCARDED_CDR_BYTES + 1))

    def test_no_api_answer_carries_it(self):
        from unittest import mock

        marker = b'MARCADOR-CDR-DESCARTADO'
        cdr = _build_cdr_xml(reference_id='F001-99', sign=False).replace(
            b'</ar:ApplicationResponse>', b'<!--' + marker + b'--></ar:ApplicationResponse>')
        client = self.client_for()
        document = self.signed()
        with mock.patch('store.fiscal_views.resolve_provider', return_value=_FakeProvider(ProviderResult(
                outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='ok', cdr_xml=cdr))):
            submitted = client.post(f'/api/admin/fiscal-documents/{document.pk}/submit/')
        self.assertIsNotNone(FiscalSubmissionAttempt.objects.get(document=document).discarded_cdr)
        answers = [submitted,
                   client.get(f'/api/admin/orders/{document.order_id}/fiscal-document/'),
                   client.get(f'/api/admin/fiscal-documents/{document.pk}/cdr/'),
                   client.get(f'/api/admin/fiscal-documents/{document.pk}/xml/')]
        for answer in answers:
            with self.subTest(url=answer.wsgi_request.path):
                self.assertNotIn(marker, answer.content)
                self.assertNotIn(b'discarded_cdr', answer.content)


#: What the release before G5 knows (its `FiscalDocumentStatus` and the keys of its accounting
#: `DOCUMENT_STATUS`, which it reads with no fallback: any other value is a KeyError, an HTTP 500).
#: Frozen here on purpose: the point is what the OLD code can read, not what this code says.
PREVIOUS_RELEASE_STATUSES = frozenset({
    'pending', 'generated', 'signed', 'submitted', 'accepted', 'accepted_observed', 'rejected', 'submission_error',
})


def _migration():
    from importlib import import_module

    return import_module('store.migrations.0200_fiscal_submission_unknown')


class TheMigrationIsSafeForThePreviousReleaseTest(_Base):
    """
    Review of #467, finding 1. During a deploy the previous release keeps serving between `migrate` and the
    switch of the containers, and a code-only rollback puts it back on this schema. So 0200 rewrites no row
    forward (no `submission_unknown` the old code cannot read), and its reverse hands every such row back.
    """

    def test_it_rewrites_no_row_forward(self):
        from django.db import migrations

        for operation in _migration().Migration.operations:
            if isinstance(operation, migrations.RunPython):
                self.assertIs(operation.code, migrations.RunPython.noop)

    def test_after_migrate_the_previous_release_reads_every_row_and_this_one_still_sees_the_doubt(self):
        from django.db import migrations

        legacy = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        FiscalDocument.objects.filter(pk=legacy.pk).update(status=FiscalDocumentStatus.SUBMISSION_ERROR)
        self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_ERROR, safe_message='x'))
        for operation in _migration().Migration.operations:
            if isinstance(operation, migrations.RunPython):
                operation.code(global_apps, None)
        self.assertLessEqual(set(FiscalDocument.objects.values_list('status', flat=True)), PREVIOUS_RELEASE_STATUSES)
        self.assertTrue(submission_uncertainty(FiscalDocument.objects.get(pk=legacy.pk)))

    def test_reverse_hands_every_unknown_row_back_as_the_previous_release_reads_it(self):
        from store.fiscal_services import _uncertainty

        unknown = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        abandoned = self.signed()
        FiscalSubmissionAttempt.objects.create(
            document=abandoned, attempt_number=1, environment=abandoned.environment, result='in_progress',
            started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(abandoned, _FakeProvider(_accepted()))
        self.assertEqual(FiscalDocument.objects.filter(status=FiscalDocumentStatus.SUBMISSION_UNKNOWN).count(), 2)

        _migration().unmark_uncertain(global_apps, None)

        self.assertLessEqual(set(FiscalDocument.objects.values_list('status', flat=True)), PREVIOUS_RELEASE_STATUSES)
        limit = timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES)
        for document in (unknown, abandoned):
            with self.subTest(document=document.document_id):
                row = FiscalDocument.objects.get(pk=document.pk)
                self.assertEqual(row.status, FiscalDocumentStatus.SUBMISSION_ERROR)
                # The previous release reads the doubt from the last attempt, as `_uncertainty` does.
                self.assertTrue(_uncertainty(row, limit))

    def test_reverse_refuses_while_a_discarded_cdr_is_kept(self):
        self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='ok',
                                 cdr_xml=_build_cdr_xml(reference_id='F001-99', sign=False)))
        with self.assertRaises(RuntimeError) as caught:
            _migration().refuse_reverse_with_discarded_cdrs(global_apps, None)
        self.assertIn('0200', str(caught.exception))
        FiscalSubmissionAttempt.objects.update(discarded_cdr=None, discarded_cdr_sha256='')
        self.assertIsNone(_migration().refuse_reverse_with_discarded_cdrs(global_apps, None))

    def test_reverse_refuses_while_only_the_hash_of_a_discarded_cdr_is_kept(self):
        """Nit 8: an oversized foreign CDR keeps only its hash; dropping the column would lose it silently."""
        self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='ok',
                                 cdr_xml=_build_cdr_xml(reference_id='F001-99', sign=False)))
        FiscalSubmissionAttempt.objects.update(discarded_cdr=None)
        with self.assertRaises(RuntimeError):
            _migration().refuse_reverse_with_discarded_cdrs(global_apps, None)


class TheStatusCommandTest(_Base):
    """`fiscal_submission_unknown`: marks the doubt as a status after the switch, and hands it back before a
    code-only rollback. A dry run unless `--apply`."""

    def call(self, *args):
        import io

        from django.core.management import call_command

        out = io.StringIO()
        call_command('fiscal_submission_unknown', *args, stdout=out)
        return out.getvalue()

    def status(self, document):
        return FiscalDocument.objects.get(pk=document.pk).status

    def test_mark_turns_every_uncertain_row_unknown_only_when_applied_and_twice_is_harmless(self):
        legacy = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        FiscalDocument.objects.filter(pk=legacy.pk).update(status=FiscalDocumentStatus.SUBMISSION_ERROR)
        never_left = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_ERROR, safe_message='x'))
        abandoned = self.signed()
        FiscalSubmissionAttempt.objects.create(
            document=abandoned, attempt_number=1, environment=abandoned.environment, result='in_progress',
            started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
        accepted = self.sent(_accepted())

        dry = self.call('--mark')
        self.assertIn('2', dry)
        self.assertIn('--apply', dry)
        self.assertEqual(self.status(legacy), FiscalDocumentStatus.SUBMISSION_ERROR)
        self.assertEqual(self.status(abandoned), FiscalDocumentStatus.SIGNED)

        self.call('--mark', '--apply')
        self.assertEqual(self.status(legacy), FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertEqual(self.status(abandoned), FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertEqual(self.status(never_left), FiscalDocumentStatus.SUBMISSION_ERROR)
        self.assertTrue(FiscalDocument.objects.get(pk=accepted.pk).is_accepted)

        self.assertIn('0', self.call('--mark', '--apply'))
        self.assertEqual(FiscalDocument.objects.filter(status=FiscalDocumentStatus.SUBMISSION_UNKNOWN).count(), 2)

    def test_unmark_hands_every_unknown_row_back_for_a_code_only_rollback(self):
        unknown = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        self.call('--unmark')
        self.assertEqual(self.status(unknown), FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.call('--unmark', '--apply')
        self.assertEqual(self.status(unknown), FiscalDocumentStatus.SUBMISSION_ERROR)
        self.assertLessEqual(set(FiscalDocument.objects.values_list('status', flat=True)), PREVIOUS_RELEASE_STATUSES)
        # Still uncertain for this code too: it is read from the last attempt.
        self.assertTrue(submission_uncertainty(FiscalDocument.objects.get(pk=unknown.pk)))

    def test_it_needs_exactly_one_direction(self):
        from django.core.management.base import CommandError

        for args in ((), ('--mark', '--unmark')):
            with self.subTest(args=args), self.assertRaises(CommandError):
                self.call(*args)


class TheProductionMarkerCountsUncertainFacturasTest(_Base):
    """Review of #467, finding 2: an uncertain factura is still owed to SUNAT until a CDR says otherwise."""

    def test_an_uncertain_factura_is_owed_counted_and_keeps_its_deadline(self):
        from store.management.commands.fiscal_production_state import production_state
        from store.models import FiscalEnvironment

        unknown = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        legacy = self.sent(ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, safe_message='x'))
        FiscalDocument.objects.filter(pk=legacy.pk).update(status=FiscalDocumentStatus.SUBMISSION_ERROR)
        FiscalDocument.objects.filter(pk__in=(unknown.pk, legacy.pk)).update(
            environment=FiscalEnvironment.PRODUCTION)
        FiscalDocument.objects.filter(pk=unknown.pk).update(issued_at=timezone.now() - timedelta(days=2))

        state = production_state()
        self.assertEqual(state['production_documents_owed'], 2)
        self.assertEqual(state['production_documents_uncertain'], 2)
        self.assertEqual(state['earliest_deadline_kind'], 'factura_o_nota')
        self.assertEqual(state['earliest_deadline'],
                         (timezone.localdate(FiscalDocument.objects.get(pk=unknown.pk).issued_at)
                          + timedelta(days=3)).isoformat())


def _http(status_code, body):
    from unittest import mock

    response = mock.MagicMock()
    response.status_code = status_code
    response.raw.read.return_value = body
    response.__enter__.return_value = response
    return response


class ThroughTheRealSoapAdapterTest(_Base):
    """From `requests.post` to the document's status, with the real `SunatSoapProvider` (no SUNAT)."""

    def provider(self):
        from store.fiscal.provider import SunatSoapProvider

        return SunatSoapProvider(endpoint='https://x/billService', ruc=RUC, sol_user='MODDATOS',
                                 sol_password='moddatos')

    def send(self, **post):
        from unittest import mock

        with mock.patch('requests.post', **post):
            return self.sent(self.provider())

    def test_every_transmission_without_a_verdict_is_unknown(self):
        import requests

        from store.test_fiscal_prod02 import _fault

        cases = {
            'read timeout': dict(side_effect=requests.exceptions.ReadTimeout('r')),
            '5xx without fault': dict(return_value=_http(502, b'<html>Bad Gateway</html>')),
            'garbage body': dict(return_value=_http(200, b'esto no es XML')),
            '1033 registered with other data': dict(return_value=_http(500, _fault('1033'))),
            '1032 already informed': dict(return_value=_http(500, _fault('1032'))),
        }
        for name, post in cases.items():
            with self.subTest(name):
                document = self.send(**post)
                self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
                again = _FakeProvider(_accepted())
                with self.assertRaises(FiscalSubmissionUncertain):
                    submit_fiscal_document(document, again)
                self.assertEqual(again.calls, 0)

    def test_what_provably_never_reached_sunat_is_sent_again(self):
        import requests

        from store.test_fiscal_prod02 import _fault

        for name, post in {
            'connect timeout': dict(side_effect=requests.exceptions.ConnectTimeout('c')),
            'SUNAT exception 0109': dict(return_value=_http(500, _fault('0109'))),
        }.items():
            with self.subTest(name):
                document = self.send(**post)
                self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_ERROR)
                self.assertEqual(submission_uncertainty(document), '')


class AlreadyRegisteredFaultsAreNeverResentTest(TestCase):
    """
    Review of #467, finding 4 (FP-4 follow-up, docs/adr-fiscal-c22a1.md). The official return-code sheet
    («CódigosRetorno», AjustesValidacionesCPEv20250421.xlsx):
      1032 «El comprobante ya esta informado y se encuentra con estado anulado o rechazado»;
      1033 «El comprobante fue registrado previamente con otros datos».
    SUNAT has the document: it is reconciled by its CDR, never transmitted again.
    """

    def provider(self):
        from store.fiscal.provider import SunatSoapProvider

        return SunatSoapProvider(endpoint='https://x/billService', ruc=RUC, sol_user='MODDATOS',
                                 sol_password='moddatos')

    def test_1032_and_1033_are_uncertain_and_the_other_exceptions_still_retry(self):
        from store.test_fiscal_prod02 import _fault

        for status_code in (500, 200):
            for code in ('1032', '1033'):
                with self.subTest(status=status_code, code=code):
                    result = self.provider()._interpret(_fault(code), status_code, 'h')
                    self.assertEqual(result.outcome, ProviderOutcome.UNKNOWN_RESPONSE)
                    self.assertEqual(result.response_code, code)
            for code in ('0100', '0109', '0130', '1001', '1034'):
                with self.subTest(status=status_code, code=code):
                    self.assertEqual(self.provider()._interpret(_fault(code), status_code, 'h').outcome,
                                     ProviderOutcome.TRANSPORT_ERROR)


class AReconciliationWithoutAVerdictLeavesItUnknownTest(_Base):
    def unknown(self):
        return self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))

    def test_no_answer_a_fault_a_foreign_or_an_inconclusive_cdr_change_nothing(self):
        from store.fiscal.provider import DocumentCdrResult, ReconcileOutcome

        cases = {
            'not_available': lambda d: DocumentCdrResult(outcome=ReconcileOutcome.NOT_AVAILABLE, status_code='0127'),
            'transport_error': lambda d: DocumentCdrResult(outcome=ReconcileOutcome.TRANSPORT_ERROR),
            'unknown_response': lambda d: DocumentCdrResult(outcome=ReconcileOutcome.UNKNOWN_RESPONSE,
                                                            status_code='0109'),
            'cdr_mismatch': lambda d: _resolved_cdr(reference_id='F001-999'),
            'cdr_inconclusive': lambda d: _resolved_cdr(reference_id=d.document_id,
                                                        outcome=ProviderOutcome.TRANSPORT_ERROR,
                                                        response_code='0109'),
        }
        for action, answer in cases.items():
            with self.subTest(action):
                document = self.unknown()
                outcome = reconcile_fiscal_document(document, _FakeConsultProvider(answer(document)))
                self.assertEqual(outcome.action, action)
                self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status,
                                 FiscalDocumentStatus.SUBMISSION_UNKNOWN)
                again = _FakeProvider(_accepted())
                with self.assertRaises(FiscalSubmissionUncertain):
                    submit_fiscal_document(FiscalDocument.objects.get(pk=document.pk), again)
                self.assertEqual(again.calls, 0)

    def test_a_foreign_cdr_from_the_lookup_is_named_by_its_hash(self):
        """Nit 7. A lookup has no attempt row to keep the bytes on: its hash goes to the result and the audit."""
        import hashlib

        document = self.unknown()
        answer = _resolved_cdr(reference_id='F001-999')
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(answer))
        self.assertEqual(outcome.discarded_cdr_sha256, hashlib.sha256(answer.cdr.cdr_xml).hexdigest())

    def test_the_reconcile_endpoint_says_what_sunat_answered(self):
        from unittest import mock

        from store.fiscal.provider import DocumentCdrResult, ReconcileOutcome
        from store.models import AdminAuditLog

        document = self.unknown()
        answer = DocumentCdrResult(outcome=ReconcileOutcome.NOT_AVAILABLE, status_code='0127')
        with mock.patch('store.fiscal_views.resolve_consult_provider', return_value=_FakeConsultProvider(answer)):
            response = self.client_for().post(f'/api/admin/fiscal-documents/{document.pk}/reconcile/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['reconcile_action'], 'not_available')
        self.assertEqual(response.data['status'], FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertTrue(response.data['can_reconcile'])
        self.assertFalse(response.data['can_retry'])

        foreign = _resolved_cdr(reference_id='F001-999')
        with mock.patch('store.fiscal_views.resolve_consult_provider', return_value=_FakeConsultProvider(foreign)):
            self.client_for().post(f'/api/admin/fiscal-documents/{document.pk}/reconcile/')
        log = AdminAuditLog.objects.filter(action='fiscal_document_reconciled').order_by('-pk').first()
        self.assertEqual(log.metadata['reconcile_action'], 'cdr_mismatch')
        self.assertEqual(len(log.metadata['discarded_cdr_sha256']), 64)


class ALateAnswerAfterTheDoubtTest(_Base):
    """The stale-attempt race: a send outlives `STALE_ATTEMPT_MINUTES`, somebody asks to send meanwhile (the
    doubt becomes a status, nothing is transmitted), and then the first send's answer arrives."""

    def run_race(self, late_result):
        document = self.signed()
        test = self

        class Slow:
            calls = 0

            def submit_invoice(self, *, filename, zip_bytes):
                Slow.calls += 1
                FiscalSubmissionAttempt.objects.filter(document=document).update(
                    started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
                second = _FakeProvider(_accepted())
                with test.assertRaises(FiscalSubmissionUncertain):
                    submit_fiscal_document(FiscalDocument.objects.get(pk=document.pk), second)
                test.assertEqual(second.calls, 0)
                test.assertEqual(FiscalDocument.objects.get(pk=document.pk).status,
                                 FiscalDocumentStatus.SUBMISSION_UNKNOWN)
                return _FakeProvider(late_result).submit_invoice(filename=filename, zip_bytes=zip_bytes)

        submit_fiscal_document(document, Slow())
        self.assertEqual(Slow.calls, 1)
        self.assertEqual(FiscalSubmissionAttempt.objects.filter(document=document).count(), 1)
        return FiscalDocument.objects.get(pk=document.pk)

    def test_an_acceptance_that_arrives_late_still_settles_it(self):
        self.assertTrue(self.run_race(_accepted()).is_accepted)

    def test_a_late_answer_without_verdict_keeps_it_unknown(self):
        document = self.run_race(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)


class TheRefusalSpeaksToTheOperatorTest(_Base):
    """Nit 9: the refusal is read by a cashier; no internal code (`submission_unknown`, `abandoned`…) in it."""

    INTERNAL = ('submission_unknown', 'transport_unknown', 'unknown_response', 'provider_exception',
                'cdr_mismatch', 'abandoned', '_')

    def refusal(self, document):
        with self.assertRaises(FiscalSubmissionUncertain) as caught:
            submit_fiscal_document(FiscalDocument.objects.get(pk=document.pk), _FakeProvider(_accepted()))
        return str(caught.exception)

    def test_every_reason_is_said_in_spanish(self):
        unknown = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        status_only = self.sent(ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, safe_message='x'))
        FiscalSubmissionAttempt.objects.filter(document=status_only).update(result='transport_error')
        abandoned = self.signed()
        FiscalSubmissionAttempt.objects.create(
            document=abandoned, attempt_number=1, environment=abandoned.environment, result='in_progress',
            started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
        foreign = self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='ok',
                                           cdr_xml=_build_cdr_xml(reference_id='F001-99', sign=False)))
        crashed = self.sent(_Raising())
        for document in (unknown, status_only, abandoned, foreign, crashed):
            with self.subTest(document=document.document_id):
                message = self.refusal(document)
                for code in self.INTERNAL:
                    self.assertNotIn(code, message)
                self.assertIn('No se vuelve a transmitir', message)


class ThePreflightCountsADocumentOnceTest(_Base):
    def test_an_abandoned_send_already_marked_unknown_is_not_reported_twice(self):
        from store import fiscal_preflight
        from store.models import FiscalEnvironment

        document = self.signed()
        FiscalSubmissionAttempt.objects.create(
            document=document, attempt_number=1, environment=document.environment, result='in_progress',
            started_at=timezone.now() - timedelta(minutes=STALE_ATTEMPT_MINUTES + 1))
        with self.assertRaises(FiscalSubmissionUncertain):
            submit_fiscal_document(document, _FakeProvider(_accepted()))
        queue = ' | '.join(check.detail for check in fiscal_preflight.run(self.company, target=FiscalEnvironment.BETA)
                           if check.area == 'cola')
        self.assertIn('1 comprobante(s)', queue)
        self.assertIn('1 incierto', queue)
        self.assertNotIn('abandonado', queue)


class TheDiscardedBytesAreNeverLoadedToDecideTest(_Base):
    """Nit 6: up to 256 KiB per attempt; reading the doubt and the admin inline never load them."""

    def test_reading_the_doubt_selects_no_discarded_bytes(self):
        import re

        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        document = self.sent(ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='ok',
                                            cdr_xml=_build_cdr_xml(reference_id='F001-99', sign=False)))
        with CaptureQueriesContext(connection) as queries:
            self.assertTrue(submission_uncertainty(document))
            with self.assertRaises(FiscalSubmissionUncertain):
                submit_fiscal_document(document, _FakeProvider(_accepted()))
        loaded = [q['sql'] for q in queries.captured_queries if re.search(r'"discarded_cdr"(?!_)', q['sql'])]
        self.assertEqual(loaded, [])

    def test_the_admin_inline_does_not_load_them(self):
        from django.contrib import admin
        from django.contrib.auth import get_user_model
        from django.test import RequestFactory

        from store.admin import FiscalSubmissionAttemptInline

        request = RequestFactory().get('/')
        request.user = get_user_model().objects.create_superuser('g5_admin', 'g5@example.com', 'x')
        inline = FiscalSubmissionAttemptInline(FiscalDocument, admin.site)
        self.assertNotRegex(str(inline.get_queryset(request).query), r'"discarded_cdr"(?!_)')


def _cdr_with_hash(reference_id, document_hash, *, response_code='0'):
    """A CDR whose `DocumentReference` carries the hash of the document it answers for (as the official CDR
    sheet describes: `cac:DocumentReference/cac:Attachment/cac:ExternalReference/cbc:DocumentHash`)."""
    from store.fiscal.provider import DocumentCdrResult, ReconcileOutcome

    xml = _build_cdr_xml(reference_id=reference_id, response_code=response_code, sign=False).replace(
        b'</cac:DocumentReference>',
        b'<cac:Attachment><cac:ExternalReference><cbc:DocumentHash>' + document_hash.encode()
        + b'</cbc:DocumentHash></cac:ExternalReference></cac:Attachment></cac:DocumentReference>')
    return DocumentCdrResult(
        outcome=ReconcileOutcome.RESOLVED, status_code='0004',
        cdr=ProviderResult(outcome=ProviderOutcome.ACCEPTED, response_code=response_code, safe_message='ok',
                           cdr_xml=xml),
        request_sha256='a' * 64, response_sha256='b' * 64)


class RegisteredWithOtherDataNeedsReviewTest(_Base):
    """
    Re-review of #467, N1. 1033 says SUNAT holds THIS number with OTHER content (a correlative reused after a
    restore or a migration). `getStatusCdr` looks up by RUC/type/series/number and the binding checks only
    those, so SUNAT's CDR for the other content would pass and its verdict would land on our document. After a
    1033 no verdict is applied automatically, unless the CDR proves it answers for OUR content (its
    `DocumentHash` equals our signature's `DigestValue`).
    """

    def registered_elsewhere(self):
        return self.sent(ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, response_code='1033',
                                        safe_message='El comprobante fue registrado previamente con otros datos'))

    def test_no_verdict_is_applied_without_proof_of_content(self):
        for verdict, code in ((ProviderOutcome.ACCEPTED, '0'), (ProviderOutcome.REJECTED, '2335')):
            with self.subTest(verdict=verdict):
                document = self.registered_elsewhere()
                outcome = reconcile_fiscal_document(document, _FakeConsultProvider(_resolved_cdr(
                    reference_id=document.document_id, outcome=verdict, response_code=code)))
                self.assertEqual(outcome.action, 'content_unverified')
                row = FiscalDocument.objects.get(pk=document.pk)
                self.assertEqual(row.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
                self.assertFalse(row.cdr_raw)

    def test_a_cdr_with_a_different_hash_is_not_applied_either(self):
        document = self.registered_elsewhere()
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
            _cdr_with_hash(document.document_id, 'otro-hash')))
        self.assertEqual(outcome.action, 'content_unverified')
        self.assertFalse(FiscalDocument.objects.get(pk=document.pk).is_accepted)

    def test_a_cdr_that_carries_our_hash_settles_it(self):
        document = self.registered_elsewhere()
        self.assertTrue(document.digest_value)
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
            _cdr_with_hash(document.document_id, document.digest_value)))
        self.assertEqual(outcome.action, 'reconciled')
        self.assertTrue(FiscalDocument.objects.get(pk=document.pk).is_accepted)

    def test_without_1033_the_lookup_settles_it_as_before(self):
        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
            _resolved_cdr(reference_id=document.document_id)))
        self.assertEqual(outcome.action, 'reconciled')

    def test_the_payload_and_the_endpoint_say_it_needs_review(self):
        from unittest import mock

        from store.fiscal_views import document_payload

        document = self.registered_elsewhere()
        self.assertTrue(document_payload(document)['registered_with_other_data'])
        clean = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        self.assertFalse(document_payload(clean)['registered_with_other_data'])
        with mock.patch('store.fiscal_views.resolve_consult_provider', return_value=_FakeConsultProvider(
                _resolved_cdr(reference_id=document.document_id))):
            response = self.client_for().post(f'/api/admin/fiscal-documents/{document.pk}/reconcile/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['reconcile_action'], 'content_unverified')
        self.assertTrue(response.data['registered_with_other_data'])

    def test_the_cdr_hash_is_read(self):
        from store.fiscal.cdr import parse_cdr

        self.assertEqual(parse_cdr(_cdr_with_hash('F001-1', 'abc=').cdr.cdr_xml).document_hash, 'abc=')
        self.assertEqual(parse_cdr(_build_cdr_xml(sign=False)).document_hash, '')


class TheDeadlineRunsForUncertainFacturasTest(_Base):
    """Re-review of #467, N4: one rule for the preflight and the production marker. The 3 days run for every
    factura without a verdict, uncertain too (if SUNAT never got it, it is late); its line says the way out is
    the CDR, never a resend."""

    def test_an_uncertain_factura_past_three_days_is_reported_against_its_deadline(self):
        from store import fiscal_preflight
        from store.management.commands.fiscal_production_state import production_state
        from store.models import FiscalEnvironment

        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        FiscalDocument.objects.filter(pk=document.pk).update(issued_at=timezone.now() - timedelta(days=4))

        def deadline_lines(target):
            return [(check.level, check.detail) for check in fiscal_preflight.run(self.company, target=target)
                    if check.area == 'plazos']

        beta = deadline_lines(FiscalEnvironment.BETA)
        self.assertEqual([level for level, _ in beta], [fiscal_preflight.WARN])
        self.assertIn('envío incierto', beta[0][1])
        self.assertIn('no se reenvían', beta[0][1])

        FiscalDocument.objects.filter(pk=document.pk).update(environment=FiscalEnvironment.PRODUCTION)
        production = deadline_lines(FiscalEnvironment.PRODUCTION)
        self.assertEqual([level for level, _ in production], [fiscal_preflight.NO_GO])
        self.assertEqual(production_state()['earliest_deadline_kind'], 'factura_o_nota')


class RegisteredWithOtherDataRaceAndEvidenceTest(_Base):
    """Verification of 365469c8: the 1033 check under the document lock, its evidence, and its code read the same
    way `_classify` reads it."""

    def test_a_1033_that_lands_between_the_lookup_and_the_lock_still_blocks_the_verdict(self):
        from unittest import mock

        document = self.sent(ProviderResult(outcome=ProviderOutcome.TRANSPORT_UNKNOWN, safe_message='x'))
        manager = FiscalDocument.objects
        real = manager.select_for_update
        landed = []

        def a_send_finishes_first(*args, **kwargs):
            # The interleaving: a concurrent send of this document closes its attempt with 1033 right before the
            # reconciliation takes the lock.
            if not landed:
                landed.append(FiscalSubmissionAttempt.objects.create(
                    document=document, attempt_number=2, environment=document.environment, started_at=timezone.now(),
                    finished_at=timezone.now(), result='unknown_response', response_code='1033'))
            return real(*args, **kwargs)

        with mock.patch.object(manager, 'select_for_update', side_effect=a_send_finishes_first):
            outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
                _resolved_cdr(reference_id=document.document_id)))
        self.assertTrue(landed)
        self.assertEqual(outcome.action, 'content_unverified')
        self.assertFalse(FiscalDocument.objects.get(pk=document.pk).is_accepted)

    def test_content_unverified_keeps_its_evidence(self):
        import hashlib
        from unittest import mock

        from store.models import AdminAuditLog

        document = self.sent(ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, response_code='1033',
                                            safe_message='x'))
        answer = _cdr_with_hash(document.document_id, 'hash-ajeno=')
        with self.assertLogs('store.fiscal_services', level='WARNING') as logs:
            outcome = reconcile_fiscal_document(document, _FakeConsultProvider(answer))
        sha = hashlib.sha256(answer.cdr.cdr_xml).hexdigest()
        self.assertEqual((outcome.discarded_cdr_sha256, outcome.cdr_document_hash), (sha, 'hash-ajeno='))
        self.assertIn(sha, '\n'.join(logs.output))

        with mock.patch('store.fiscal_views.resolve_consult_provider', return_value=_FakeConsultProvider(answer)):
            self.client_for().post(f'/api/admin/fiscal-documents/{document.pk}/reconcile/')
        log = AdminAuditLog.objects.filter(action='fiscal_document_reconciled').order_by('-pk').first()
        self.assertEqual(log.metadata['reconcile_action'], 'content_unverified')
        self.assertEqual(log.metadata['discarded_cdr_sha256'], sha)
        self.assertEqual(log.metadata['cdr_document_hash'], 'hash-ajeno=')

    def test_the_code_is_read_like_the_classifier_reads_it(self):
        """`_classify` reads `Client.01033` as 1033; the review check must too."""
        from unittest import mock

        from store.fiscal.provider import SunatSoapProvider
        from store.fiscal_services import registered_with_other_data
        from store.test_fiscal_prod02 import _fault

        provider = SunatSoapProvider(endpoint='https://x/billService', ruc=RUC, sol_user='MODDATOS',
                                     sol_password='moddatos')
        with mock.patch('requests.post', return_value=_http(500, _fault('01033'))):
            document = self.sent(provider)
        self.assertEqual(document.status, FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        self.assertTrue(registered_with_other_data(document))
        outcome = reconcile_fiscal_document(document, _FakeConsultProvider(
            _resolved_cdr(reference_id=document.document_id)))
        self.assertEqual(outcome.action, 'content_unverified')

    def test_a_1033_answer_on_a_document_already_settled_is_logged_as_a_conflict(self):
        document = self.signed()
        test = self

        class SettledMeanwhile:
            def submit_invoice(self, *, filename, zip_bytes):
                FiscalDocument.objects.filter(pk=document.pk).update(status=FiscalDocumentStatus.ACCEPTED)
                return ProviderResult(outcome=ProviderOutcome.UNKNOWN_RESPONSE, response_code='1033',
                                      safe_message='El comprobante fue registrado previamente con otros datos')

        with self.assertLogs('store.fiscal_services', level='ERROR') as logs:
            submit_fiscal_document(document, SettledMeanwhile())
        test.assertIn('1033', '\n'.join(logs.output))
        self.assertTrue(FiscalDocument.objects.get(pk=document.pk).is_accepted)
