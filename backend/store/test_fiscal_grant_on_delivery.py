"""
FISCAL-ANNUL-01 · PR-4 — the grant («otorgamiento») is recorded where a fiscal paper reaches the customer.

Owner, 2026-12-05: a ticket or a PDF handed over at the counter is DELIVERED, and so is any printed or
downloaded fiscal paper. Where the system hands one out, it now records the grant itself:

  ESC/POS ticket printed by the agent   POS_PRINT
  PDF 80 mm downloaded (till / panel)   POS_PRINT
  PDF A4 downloaded (order / panel)     MANUAL (an operator took the paper; evidence says which)
  copy e-mailed from the order          EMAIL

First grant wins, every grant is audited with its company, and recording it never blocks the action. The
internal copy of #499 (to the company's own `fiscal_copy_email`) is NOT a delivery. A recorded grant closes
the void (RA) gate, also for a communication already signed before the paper went out.
"""
from unittest.mock import patch

from django.core import mail
from rest_framework.test import APIClient

from store.models import (
    AdminAuditLog, FiscalDocument, FiscalDocumentType, FiscalGrantMethod, Printer, PrintJob,
)
from store.printing import services as printing
from store.test_fiscal_mail_copy import Base as InternalCopyBase
from store.test_fiscal_print import FiscalPrintBase
from store.test_order_document_copy import ALTERNATE, CopyBase
from store.tests import Fiscal5aNoteBase, _p2d_member


def granted(document):
    return FiscalDocument.objects.filter(pk=document.pk).values(
        'granted_at', 'granted_method', 'granted_by', 'granted_evidence',
        'not_granted_at', 'not_granted_reason').get()


class EscposTicketTest(FiscalPrintBase):
    def setUp(self):
        super().setUp()
        self.branch = self.company.default_inventory_branch
        Printer.objects.create(company=self.company, branch=self.branch, name='Caja', host='192.168.1.50')
        self.agent, _token = printing.create_agent(
            company=self.company, branch=self.branch, name='Mostrador', actor=None)

    def print_it(self, ok=True, **kw):
        job = printing.claim_next(self.agent)
        with self.captureOnCommitCallbacks(execute=True):
            return printing.complete(self.agent, job.pk, job.claim_token, ok=ok, **kw)

    def test_a_printed_fiscal_ticket_records_the_grant_once(self):
        document = self.issue()
        job = self.print_it()

        row = granted(document)
        self.assertIsNotNone(row['granted_at'])
        self.assertEqual(row['granted_method'], FiscalGrantMethod.POS_PRINT)
        self.assertEqual(row['granted_evidence']['source'], 'print_job')
        self.assertEqual(row['granted_evidence']['print_job'], job.pk)
        audit = AdminAuditLog.objects.get(action='fiscal_document_granted', target_id=str(document.pk))
        self.assertEqual(audit.company, self.company)
        self.assertTrue(audit.metadata['automatic'])

        with self.captureOnCommitCallbacks(execute=True):
            printing.complete(self.agent, job.pk, job.claim_token, ok=True)   # repeated confirmation
        self.assertEqual(granted(document)['granted_at'], row['granted_at'])
        self.assertEqual(AdminAuditLog.objects.filter(action='fiscal_document_granted').count(), 1)

    def test_a_failed_or_uncertain_print_records_nothing(self):
        document = self.issue()
        self.print_it(ok=False, error='sin papel')
        self.assertIsNone(granted(document)['granted_at'])
        PrintJob.objects.update(status=PrintJob.Status.PENDING, available_at=None)
        self.print_it(ok=False, error='en cola', outcome='queued_not_printed')
        self.assertIsNone(granted(document)['granted_at'])

    def test_a_failure_to_record_never_breaks_the_print_confirmation(self):
        self.issue()
        with patch('store.fiscal_void_services._write_delivery', side_effect=RuntimeError('boom')):
            done = self.print_it()
        self.assertEqual(done.status, PrintJob.Status.PRINTED)


class PdfDownloadTest(FiscalPrintBase):
    def setUp(self):
        super().setUp()
        self.viewer, _ = _p2d_member(self.company, 'grant_viewer', ['company.view', 'sales.fiscal.view'])

    def download(self, document, formato=None):
        client = APIClient()
        client.force_authenticate(user=self.viewer)
        query = f'?formato={formato}' if formato else ''
        return client.get(f'/api/admin/fiscal-documents/{document.pk}/pdf/{query}')

    def test_an_a4_download_records_a_manual_grant_by_the_person(self):
        document = self.issue()
        res = self.download(document)
        self.assertEqual(res.status_code, 200)
        row = granted(document)
        self.assertEqual(row['granted_method'], FiscalGrantMethod.MANUAL)
        self.assertEqual(row['granted_by'], self.viewer.pk)
        self.assertEqual(row['granted_evidence']['source'], 'pdf_a4')

    def test_a_ticket_download_records_a_pos_print_grant(self):
        document = self.issue()
        self.assertEqual(self.download(document, 'ticket80').status_code, 200)
        row = granted(document)
        self.assertEqual(row['granted_method'], FiscalGrantMethod.POS_PRINT)
        self.assertEqual(row['granted_evidence']['source'], 'pdf_ticket80')

    def test_the_first_grant_wins(self):
        document = self.issue()
        self.download(document, 'ticket80')
        first = granted(document)
        self.download(document)
        self.assertEqual(granted(document), first)

    def test_a_refused_download_records_nothing(self):
        document = self.issue()
        FiscalDocument.objects.filter(pk=document.pk).update(status='generated')
        self.assertEqual(self.download(document).status_code, 409)
        self.assertIsNone(granted(document)['granted_at'])

    def test_a_failure_to_record_never_blocks_the_download(self):
        document = self.issue()
        with patch('store.fiscal_void_services._write_delivery', side_effect=RuntimeError('boom')):
            res = self.download(document)
        self.assertEqual(res.status_code, 200)
        self.assertTrue(res.content.startswith(b'%PDF'))


class EmailToTheBuyerTest(CopyBase):
    def test_the_fiscal_copy_sent_from_the_order_records_an_email_grant(self):
        document = self.fiscal()
        response = self.post(document='fiscal')
        self.assertEqual(response.status_code, 200, response.content)
        row = granted(document)
        self.assertEqual(row['granted_method'], FiscalGrantMethod.EMAIL)
        self.assertEqual(row['granted_by'], self.admin.pk)
        self.assertEqual(row['granted_evidence']['source'], 'order_document_copy')
        self.assertNotIn(ALTERNATE, str(row['granted_evidence']), 'la dirección no se guarda en claro')

    def test_a_copy_that_was_not_sent_records_nothing(self):
        document = self.fiscal()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=0):
            self.assertEqual(self.post(document='fiscal').status_code, 502)
        self.assertIsNone(granted(document)['granted_at'])

    def test_a_non_fiscal_copy_records_nothing(self):
        document = self.fiscal()
        self.assertEqual(self.post(document='confirmation').status_code, 200)
        self.assertIsNone(granted(document)['granted_at'])


class InternalCopyIsNotADeliveryTest(InternalCopyBase):
    def test_the_internal_copy_records_no_grant(self):
        document = self.accept(self.signed())
        self.assertEqual(len(mail.outbox), 1, 'la copia interna salió')
        self.assertIsNone(granted(document)['granted_at'])


class VoidGateAfterDeliveryTest(Fiscal5aNoteBase):
    def _actor(self):
        if not hasattr(self, '_attestor'):
            self._attestor, _ = _p2d_member(self.company, 'grant_attestor', ['company.view'])
        return self._attestor

    def attested(self):
        from store.fiscal_void_services import attest_not_granted
        original = self._accepted_invoice()
        attest_not_granted(original, actor=self._actor(), reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        original.refresh_from_db()
        return original

    def test_a_delivered_document_is_refused_for_ra(self):
        from store.fiscal_services import FiscalError
        from store.fiscal_void_services import check_void_eligible, record_delivery
        original = self._accepted_invoice()
        self.assertTrue(record_delivery(original, method=FiscalGrantMethod.POS_PRINT, source='pdf_ticket80'))
        original.refresh_from_db()
        with self.assertRaises(FiscalError) as ctx:
            check_void_eligible(original)
        self.assertIn('OTORGADO', str(ctx.exception).upper())

    def test_a_delivery_after_an_attestation_supersedes_it_and_keeps_it_in_the_evidence(self):
        from store.fiscal_void_services import record_delivery
        original = self.attested()
        self.assertTrue(record_delivery(original, method=FiscalGrantMethod.MANUAL, source='pdf_a4'))
        row = granted(original)
        self.assertIsNotNone(row['granted_at'])
        self.assertIsNone(row['not_granted_at'])
        self.assertEqual(row['granted_evidence']['supersedes_attestation']['reason'],
                         'NUNCA SE ENTREGÓ AL ADQUIRENTE')
        audit = AdminAuditLog.objects.get(action='fiscal_document_granted')
        self.assertTrue(audit.metadata['superseded_attestation'])

    def test_a_void_signed_before_the_delivery_is_not_sent(self):
        from store.fiscal_void_services import create_void_communication, record_delivery, void_send_blocked_reason
        original = self.attested()
        void = create_void_communication(self.company, targets=[(original, 'NO OTORGADA')], request_key='ra')
        self.assertIsNone(void_send_blocked_reason(void))
        record_delivery(original, method=FiscalGrantMethod.POS_PRINT, source='print_job')
        reason = void_send_blocked_reason(void)
        self.assertIsNotNone(reason)
        self.assertIn('OTORGADO', reason.upper())
        self.assertIn(original.document_id, reason)

    def test_the_manual_attestation_is_refused_once_granted(self):
        from store.fiscal_services import FiscalError
        from store.fiscal_void_services import attest_not_granted, record_delivery
        original = self._accepted_invoice()
        record_delivery(original, method=FiscalGrantMethod.EMAIL, source='order_document_copy')
        original.refresh_from_db()
        with self.assertRaises(FiscalError):
            attest_not_granted(original, actor=self._actor(), reason='NO SE ENTREGÓ')

    def test_a_credit_note_paper_is_a_delivery_too(self):
        from store.fiscal_note_services import create_fiscal_note, sign_fiscal_note
        from store.fiscal_void_services import record_delivery
        original = self._accepted_invoice()
        note, _ = create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION', request_key='nc')
        note = sign_fiscal_note(note, key_pem=self._key, cert_pem=self._cert)
        self.assertTrue(record_delivery(note, method=FiscalGrantMethod.MANUAL, source='pdf_a4'))
        self.assertIsNotNone(granted(note)['granted_at'])
        self.assertIsNone(granted(original)['granted_at'])
