"""
FISCAL-MAIL-COPY — every settled electronic document of a company goes, once, to the internal copy address the
company configured. Never to an address nobody wrote.

What is pinned here:

  · no address configured → nothing is queued and nothing is sent;
  · a factura (01) accepted by SUNAT → ONE e-mail with the signed XML, the A4 PDF and the CDR;
  · accepting again, reconciling, retrying → still one copy (UNIQUE on the document for the automatic kind);
  · a boleta (03) only once its daily summary is ACCEPTED, saying so, with the summary's CDR;
  · credit and debit notes (07/08) like a factura; BETA never;
  · a mail server that fails leaves a FAILED row and the fiscal state as SUNAT left it;
  · `send_fiscal_copies` retries, `--dry-run` sends nothing, five attempts is the end;
  · the manual resend asks `company.manage`, audits the address masked and never in clear;
  · each company's documents go to that company's address only;
  · the settings API validates the address and the public config never shows it.
"""
import smtplib
from pathlib import Path
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.conf import settings
from django.core import mail
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from store.fiscal.provider import ProviderOutcome, ProviderResult, TicketStatus, TicketStatusResult
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import get_or_create_fiscal_document, sign_fiscal_document, submit_fiscal_document
from store.models import (
    AdminAuditLog, CompanySettings, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument,
    FiscalDocumentMailDelivery, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment, FiscalSeries,
    FiscalSummaryStatus, Order, OrderItem,
)
from store.tests import _FakeProvider, _accepted, _build_cdr_xml, _c1_product, _p2d_member, _p3_company

RUC_A = '20100066603'
RUC_B = '20222222221'
COPY_A = 'archivo.comprobantes@empresa-a.test'
COPY_B = 'contabilidad@empresa-b.test'
CUSTOMER_RUC = '20000000001'

#: The secret store seals the recipient of each copy (owner, 2026-12-05). A key of the test run's own.
TEST_ROOT_KEY = Fernet.generate_key().decode()

_MAIL = override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    DEFAULT_FROM_EMAIL='noreply@tienda.test',
    APP_CONFIG_ENCRYPTION_KEY=TEST_ROOT_KEY,
)


def _set_copy(company, address):
    CompanySettings.objects.filter(company=company).update(fiscal_copy_email=address)


@_MAIL
class Base(TestCase):
    def setUp(self):
        cache.clear()
        mail.outbox = []
        self.company = _p3_company('copia-fiscal-a', 'Tienda Fiscal A', tax_id=RUC_A, legal_name='TIENDA FISCAL A SAC')
        self.other = _p3_company('copia-fiscal-b', 'Tienda Fiscal B', tax_id=RUC_B, legal_name='TIENDA FISCAL B SAC')
        _set_copy(self.company, COPY_A)

    # -- documents ---------------------------------------------------------

    def order(self, company=None, *, receipt='factura'):
        company = company or self.company
        invoice = receipt == 'factura'
        order = Order.objects.create(
            company=company,
            customer_name='CLIENTE DE PRUEBA SAC' if invoice else 'Rosa Quispe',
            document_type=Order.DocumentType.RUC if invoice else 'dni',
            document_number=CUSTOMER_RUC if invoice else '45678912',
            receipt_type=Order.ReceiptType.FACTURA if invoice else 'boleta',
            total=Decimal('118.00'), discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'),
            taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'),
            tax_treatment='taxed', currency='PEN',
            status=Order.Status.PAID, paid=True, paid_at=timezone.now(),
            fulfillment_branch=company.default_inventory_branch,
        )
        product = _c1_product(company, f'Articulo {order.pk}', '118.00')
        OrderItem.objects.create(order=order, product=product, quantity=1, price=Decimal('118.00'))
        return order

    def signed(self, company=None, *, receipt='factura', environment=FiscalEnvironment.PRODUCTION):
        """A signed document. Signed as BETA (the switch of this suite) and then moved to `environment`."""
        company = company or self.company
        doc_type, series = (('01', 'F001') if receipt == 'factura' else ('03', 'B001'))
        FiscalSeries.objects.get_or_create(company=company, document_type=doc_type, series=series)
        document, _ = get_or_create_fiscal_document(self.order(company, receipt=receipt), expected_environment='beta')
        key, cert = self_signed_pem(company.tax_id)
        document = sign_fiscal_document(document, key_pem=key, cert_pem=cert)
        FiscalDocument.objects.filter(pk=document.pk).update(environment=environment)
        document.refresh_from_db()
        return document

    def note(self, original, doc_type):
        series = 'FC01' if doc_type == '07' else 'FD01'
        series_ref, _ = FiscalSeries.objects.get_or_create(
            company=original.company, document_type=doc_type, series=series)
        fields = {f.name: getattr(original, f.name) for f in FiscalDocument._meta.concrete_fields
                  if f.name not in ('id', 'created_at', 'updated_at')}
        fields.update(document_type=doc_type, series=series, number=1, series_ref=series_ref,
                      original_document=original, note_reason_code='07' if doc_type == '07' else '02',
                      status=FiscalDocumentStatus.SIGNED, cdr_xml='', cdr_sha256='', cdr_raw=None,
                      sunat_response_code='', cdr_accepted_at=None)
        return FiscalDocument.objects.create(**fields)

    def accept(self, document):
        with self.captureOnCommitCallbacks(execute=True):
            return submit_fiscal_document(document, _FakeProvider(_accepted()))

    def summary(self, *boletas, company=None):
        company = company or self.company
        today = timezone.localdate()
        summary = FiscalDailySummary.objects.create(
            company=company, identifier=f'RC-{today:%Y%m%d}-1', correlativo=1,
            reference_date=today, issue_date=today, environment=FiscalEnvironment.PRODUCTION,
            status=FiscalSummaryStatus.SUBMITTED, signed_xml='<SummaryDocuments/>', ticket='1700000000001')
        for line_id, boleta in enumerate(boletas, 1):
            FiscalDailySummaryDocument.objects.create(summary=summary, document=boleta, line_id=line_id)
        return summary

    def accept_summary(self, summary, *, outcome=ProviderOutcome.ACCEPTED, code='0'):
        from store.fiscal_summary_services import poll_daily_summary

        cdr = _build_cdr_xml(reference_id=summary.identifier, receiver_ruc=summary.company.tax_id,
                             doc_type='', response_code=code, sign=False)

        class Provider:
            def get_ticket_status(self, *, ticket):
                return TicketStatusResult(status=TicketStatus.COMPLETED, status_code='0', cdr=ProviderResult(
                    outcome=outcome, response_code=code, safe_message='El Resumen ha sido aceptado', cdr_xml=cdr))

        with self.captureOnCommitCallbacks(execute=True):
            return poll_daily_summary(summary, Provider())

    def names(self, message):
        return [name for name, _, _ in message.attachments]


class NoAddressTest(Base):
    def test_without_an_address_nothing_is_queued_and_nothing_is_sent(self):
        _set_copy(self.company, '')
        document = self.accept(self.signed())

        self.assertEqual(document.status, FiscalDocumentStatus.ACCEPTED)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())

    def test_the_customer_e_mail_is_never_the_destination(self):
        _set_copy(self.company, '')
        document = self.signed()
        Order.objects.filter(pk=document.order_id).update(customer_email='cliente@correo.test')
        CompanySettings.objects.filter(company=self.company).update(order_notification_email='ventas@empresa-a.test')
        self.accept(document)
        self.assertEqual(mail.outbox, [])


class InvoiceTest(Base):
    def test_an_accepted_invoice_goes_once_with_its_three_files(self):
        document = self.accept(self.signed())

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.recipients(), [COPY_A])
        self.assertEqual(message.subject, f'[Tienda Fiscal A] Factura {document.document_id} aceptada por SUNAT')
        base = f'{RUC_A}-01-{document.series}-{document.number}'
        self.assertEqual(self.names(message), [f'{base}.XML', f'{base}.pdf', f'R-{base}.XML'])
        xml, pdf, cdr = (content for _, content, _ in message.attachments)
        self.assertEqual(xml, document.signed_xml.encode('utf-8'))
        self.assertTrue(pdf.startswith(b'%PDF'))
        self.assertEqual(cdr, bytes(FiscalDocument.objects.get(pk=document.pk).cdr_raw))

        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual((delivery.kind, delivery.status, delivery.attempts), ('copy', 'sent', 1))
        self.assertEqual(delivery.company, self.company)
        self.assertIsNotNone(delivery.sent_at)

    def test_the_body_says_what_it_is_and_never_the_customer_document_number(self):
        document = self.accept(self.signed())
        message = mail.outbox[0]
        html = message.alternatives[0][0]
        for text in (message.body, html):
            self.assertIn('Factura electrónica', text)
            self.assertIn(document.document_id, text)
            self.assertIn('S/ 118.00', text)
            self.assertIn('CLIENTE DE PRUEBA SAC', text)
            self.assertIn('aceptada por SUNAT', text)
            self.assertIn(timezone.localtime(document.issued_at).strftime('%d/%m/%Y'), text)
            self.assertNotIn(CUSTOMER_RUC, text)

    def test_the_recipient_is_not_stored_in_clear(self):
        self.accept(self.signed())
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual(delivery.recipient_masked, 'ar***@empresa-a.test')
        self.assertTrue(delivery.recipient_digest)
        row = FiscalDocumentMailDelivery.objects.filter(pk=delivery.pk).values().get()
        self.assertNotIn(COPY_A, str(row))

    def test_accepting_again_or_reconciling_sends_nothing_more(self):
        document = self.accept(self.signed())
        self.accept(FiscalDocument.objects.get(pk=document.pk))
        from store import fiscal_mail_copy

        with self.captureOnCommitCallbacks(execute=True):
            fiscal_mail_copy.enqueue([document.pk], send=True)
        call_command('send_fiscal_copies', stdout=StringIO())

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(FiscalDocumentMailDelivery.objects.count(), 1)

    def test_accepted_with_observations_says_so(self):
        document = self.signed()
        observed = ProviderResult(
            outcome=ProviderOutcome.ACCEPTED_WITH_OBSERVATION, response_code='4252',
            safe_message='aceptada con observaciones', cdr_xml=b'<ApplicationResponse/>',
            request_sha256='a' * 64, response_sha256='b' * 64)
        with self.captureOnCommitCallbacks(execute=True):
            submit_fiscal_document(document, _FakeProvider(observed))
        self.assertIn('aceptada por SUNAT con observaciones', mail.outbox[0].subject)

    def test_a_pdf_that_cannot_be_drawn_goes_without_it_and_says_so(self):
        with patch('store.fiscal_pdf_services.generate_fiscal_pdf', side_effect=RuntimeError('boom')):
            document = self.accept(self.signed())
        message = mail.outbox[0]
        base = f'{RUC_A}-01-{document.series}-{document.number}'
        self.assertEqual(self.names(message), [f'{base}.XML', f'R-{base}.XML'])
        self.assertIn('No se pudo generar la representación impresa', message.body)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get().status, 'sent')

    def test_nothing_secret_is_attached(self):
        self.accept(self.signed())
        for name, content, _ in mail.outbox[0].attachments:
            self.assertNotIn(b'PRIVATE KEY', content)
            self.assertFalse(name.lower().endswith(('.pem', '.pfx', '.p12', '.key')))

    def test_a_rejected_invoice_sends_nothing(self):
        document = self.signed()
        rejected = ProviderResult(outcome=ProviderOutcome.REJECTED, response_code='2017',
                                  safe_message='rechazado', cdr_xml=b'<ApplicationResponse/>')
        with self.captureOnCommitCallbacks(execute=True):
            submit_fiscal_document(document, _FakeProvider(rejected))
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())


class ReconciliationTest(Base):
    def test_an_acceptance_found_by_reconciliation_goes_once_too(self):
        from store.fiscal.provider import DocumentCdrResult, ReconcileOutcome
        from store.fiscal_services import reconcile_fiscal_document

        document = self.signed()
        FiscalDocument.objects.filter(pk=document.pk).update(status=FiscalDocumentStatus.SUBMISSION_UNKNOWN)
        document.refresh_from_db()
        cdr = _build_cdr_xml(reference_id=document.document_id, receiver_ruc=RUC_A, doc_type='01', sign=False)

        class Consult:
            def get_document_cdr(self, **kwargs):
                return DocumentCdrResult(outcome=ReconcileOutcome.RESOLVED, status_code='0004', cdr=ProviderResult(
                    outcome=ProviderOutcome.ACCEPTED, response_code='0', safe_message='aceptada', cdr_xml=cdr))

        with self.captureOnCommitCallbacks(execute=True):
            outcome = reconcile_fiscal_document(document, Consult())
        self.assertEqual(outcome.action, 'reconciled')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].recipients(), [COPY_A])
        self.accept(FiscalDocument.objects.get(pk=document.pk))
        self.assertEqual(len(mail.outbox), 1)


class BetaTest(Base):
    def test_a_beta_document_never_goes(self):
        document = self.accept(self.signed(environment=FiscalEnvironment.BETA))
        self.assertEqual(document.status, FiscalDocumentStatus.ACCEPTED)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())


class NotesTest(Base):
    def test_credit_and_debit_notes_go_like_an_invoice(self):
        original = self.accept(self.signed())
        mail.outbox = []
        credit = self.accept(self.note(original, '07'))
        debit = self.accept(self.note(original, '08'))

        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(mail.outbox[0].subject, f'[Tienda Fiscal A] Nota de crédito {credit.document_id} aceptada por SUNAT')
        self.assertEqual(mail.outbox[1].subject, f'[Tienda Fiscal A] Nota de débito {debit.document_id} aceptada por SUNAT')
        self.assertIn(original.document_id, mail.outbox[0].body)
        self.assertEqual(self.names(mail.outbox[0])[0], f'{RUC_A}-07-FC01-1.XML')
        self.assertEqual(len(mail.outbox[0].attachments), 3)


class BoletaTest(Base):
    def test_a_boleta_goes_only_once_its_summary_is_accepted(self):
        boleta = self.signed(receipt='boleta')
        summary = self.summary(boleta)
        self.assertEqual(mail.outbox, [])

        self.accept_summary(summary)
        # The poll request only QUEUES the copy: nothing is drawn or sent inside it.
        self.assertEqual(mail.outbox, [])
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=boleta).status, 'pending')
        call_command('send_fiscal_copies', stdout=StringIO())

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.recipients(), [COPY_A])
        self.assertIn(f'Boleta {boleta.document_id}', message.subject)
        self.assertIn(f'informada en el resumen diario {summary.identifier} aceptado por SUNAT', message.body)
        self.assertNotIn('aceptada por SUNAT', message.body)
        base = f'{RUC_A}-03-{boleta.series}-{boleta.number}'
        self.assertEqual(self.names(message), [f'{base}.XML', f'{base}.pdf', f'R-{RUC_A}-{summary.identifier}.XML'])
        self.assertNotIn('45678912', message.body)
        # The boleta itself keeps its status: the summary is what SUNAT accepted.
        self.assertEqual(FiscalDocument.objects.get(pk=boleta.pk).status, FiscalDocumentStatus.SIGNED)

    def test_a_rejected_summary_sends_nothing(self):
        boleta = self.signed(receipt='boleta')
        self.accept_summary(self.summary(boleta), outcome=ProviderOutcome.REJECTED, code='2072')
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())

    def test_one_copy_per_boleta_of_the_summary(self):
        first, second = self.signed(receipt='boleta'), self.signed(receipt='boleta')
        with patch('store.fiscal_mail_copy.attempt') as attempt, \
                patch('store.fiscal_pdf_services.generate_fiscal_pdf') as pdf:
            self.accept_summary(self.summary(first, second))
        attempt.assert_not_called()
        pdf.assert_not_called()
        self.assertEqual(mail.outbox, [])
        self.assertEqual(FiscalDocumentMailDelivery.objects.filter(status='pending').count(), 2)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 2)


class FailureTest(Base):
    def test_a_mail_server_that_fails_leaves_a_failed_row_and_the_fiscal_state_alone(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPRecipientsRefused({COPY_A: (550, b'no such user ' + COPY_A.encode())})):
            document = self.accept(self.signed())

        self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status, FiscalDocumentStatus.ACCEPTED)
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual((delivery.status, delivery.attempts), ('failed', 1))
        self.assertTrue(delivery.last_error)
        self.assertLessEqual(len(delivery.last_error), 300)
        self.assertNotIn(COPY_A, delivery.last_error)
        self.assertNotIn('archivo', delivery.last_error)

    def test_any_failure_of_the_copy_never_reaches_the_fiscal_flow(self):
        with patch('store.fiscal_mail_copy.attempt', side_effect=RuntimeError('bug')):
            document = self.accept(self.signed())
        self.assertEqual(document.status, FiscalDocumentStatus.ACCEPTED)


class RetryCommandTest(Base):
    def failed_once(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            document = self.accept(self.signed())
        mail.outbox = []
        return document

    def test_it_retries_a_failed_copy(self):
        self.failed_once()
        out = StringIO()
        call_command('send_fiscal_copies', stdout=out)
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual((delivery.status, delivery.attempts), ('sent', 2))
        self.assertEqual(len(mail.outbox), 1)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_dry_run_sends_nothing(self):
        self.failed_once()
        out = StringIO()
        call_command('send_fiscal_copies', '--dry-run', stdout=out)
        self.assertEqual(mail.outbox, [])
        self.assertEqual(FiscalDocumentMailDelivery.objects.get().attempts, 1)
        self.assertIn('1', out.getvalue())

    def test_five_attempts_is_the_end(self):
        self.failed_once()
        FiscalDocumentMailDelivery.objects.update(attempts=5)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])

    def test_company_filter(self):
        self.failed_once()
        call_command('send_fiscal_copies', '--company', self.other.slug, stdout=StringIO())
        self.assertEqual(mail.outbox, [])
        call_command('send_fiscal_copies', '--company', self.company.slug, stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_an_address_removed_since_is_skipped_not_guessed(self):
        self.failed_once()
        _set_copy(self.company, '')
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual(delivery.status, 'skipped')
        self.assertIn('correo de copia retirado', delivery.last_error)


class QueuedInsideTheSettlingTransactionTest(Base):
    def test_the_row_exists_even_if_the_after_commit_send_never_runs(self):
        # No `captureOnCommitCallbacks`: the callback never runs, like a process that died right after the commit.
        document = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        delivery = FiscalDocumentMailDelivery.objects.get(document=document)
        self.assertEqual((delivery.kind, delivery.status, delivery.attempts), ('copy', 'pending', 0))
        self.assertEqual(mail.outbox, [])
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_a_database_error_while_queueing_never_breaks_the_fiscal_transaction(self):
        from django.db import DatabaseError

        with patch.object(FiscalDocumentMailDelivery.objects, 'bulk_create', side_effect=DatabaseError('boom')):
            document = self.accept(self.signed())
        self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status, FiscalDocumentStatus.ACCEPTED)
        self.assertIsNotNone(FiscalDocument.objects.get(pk=document.pk).cdr_accepted_at)
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())

    def test_a_row_another_process_holds_is_not_sent_twice(self):
        document = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        FiscalDocumentMailDelivery.objects.filter(document=document).update(claimed_at=timezone.now())
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])
        # A claim that outlived its lease (the process died mid-send) is taken again.
        FiscalDocumentMailDelivery.objects.filter(document=document).update(
            claimed_at=timezone.now() - timedelta(hours=1))
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)


class BackfillTest(Base):
    """`send_fiscal_copies` also finds settled documents that never got their row."""

    def settled_without_row(self, *, days_ago=0):
        document = self.accept(self.signed())
        FiscalDocumentMailDelivery.objects.all().delete()
        FiscalDocument.objects.filter(pk=document.pk).update(
            cdr_accepted_at=timezone.now() - timedelta(days=days_ago))
        mail.outbox = []
        return document

    def test_a_recent_document_without_a_row_is_copied(self):
        document = self.settled_without_row(days_ago=1)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=document).status, 'sent')
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_older_than_three_days_is_left_alone_by_default(self):
        self.settled_without_row(days_ago=10)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())

    def test_since_widens_the_window(self):
        self.settled_without_row(days_ago=10)
        since = (timezone.localdate() - timedelta(days=15)).isoformat()
        call_command('send_fiscal_copies', '--since', since, stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_nothing_settled_before_the_address_was_configured(self):
        self.settled_without_row(days_ago=1)
        CompanySettings.objects.filter(company=self.company).update(fiscal_copy_email_set_at=timezone.now())
        since = (timezone.localdate() - timedelta(days=15)).isoformat()
        call_command('send_fiscal_copies', '--since', since, stdout=StringIO())
        self.assertEqual(mail.outbox, [])

    def test_a_boleta_of_an_accepted_summary_without_a_row_is_copied(self):
        boleta = self.signed(receipt='boleta')
        self.accept_summary(self.summary(boleta))
        FiscalDocumentMailDelivery.objects.all().delete()
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('informada en el resumen diario', mail.outbox[0].body)

    def test_dry_run_creates_nothing(self):
        self.settled_without_row(days_ago=1)
        out = StringIO()
        call_command('send_fiscal_copies', '--dry-run', stdout=out)
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())
        self.assertEqual(mail.outbox, [])
        self.assertIn('1 sin copia', out.getvalue())

    def test_a_company_without_an_address_is_never_backfilled(self):
        _set_copy(self.other, '')
        self.accept(self.signed(self.other))
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])


class IsolationTest(Base):
    def test_each_company_s_documents_go_to_its_own_address(self):
        _set_copy(self.other, COPY_B)
        mine = self.accept(self.signed())
        theirs = self.accept(self.signed(self.other))

        self.assertEqual([m.recipients() for m in mail.outbox], [[COPY_A], [COPY_B]])
        self.assertIn('Tienda Fiscal B', mail.outbox[1].subject)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=mine).company, self.company)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=theirs).company, self.other)

    def test_a_company_without_an_address_never_borrows_another_s(self):
        self.accept(self.signed(self.other))
        self.assertEqual(mail.outbox, [])


class ManualResendTest(Base):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'fiscal_manager', ('company.view', 'company.manage'))
        self.viewer, _ = _p2d_member(self.company, 'fiscal_viewer', ('company.view', 'sales.fiscal.view'))

    def post(self, user, document):
        api = APIClient()
        api.force_authenticate(user)
        return api.post(f'/api/admin/fiscal-documents/{document.pk}/send-copy/', {}, format='json')

    def test_a_manager_resends_and_it_is_audited_masked(self):
        document = self.accept(self.signed())
        mail.outbox = []

        response = self.post(self.manager, document)

        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].recipients(), [COPY_A])
        self.assertEqual(FiscalDocumentMailDelivery.objects.filter(kind='copy_manual').count(), 1)
        self.assertEqual(FiscalDocumentMailDelivery.objects.filter(kind='copy').count(), 1)
        self.assertNotIn(COPY_A, response.content.decode())
        log = AdminAuditLog.objects.get(action='fiscal_document_copy_sent')
        self.assertEqual(log.company, self.company)
        self.assertEqual(log.metadata['recipient_masked'], 'ar***@empresa-a.test')
        self.assertTrue(log.metadata['recipient_digest'])
        self.assertNotIn(COPY_A, str(log.metadata))

    def test_a_manual_resend_can_repeat(self):
        document = self.accept(self.signed())
        self.post(self.manager, document)
        self.post(self.manager, document)
        self.assertEqual(FiscalDocumentMailDelivery.objects.filter(kind='copy_manual').count(), 2)

    def test_without_company_manage_it_is_403(self):
        document = self.accept(self.signed())
        mail.outbox = []
        self.assertEqual(self.post(self.viewer, document).status_code, 403)
        self.assertEqual(mail.outbox, [])

    def test_another_company_s_document_is_404(self):
        _set_copy(self.other, COPY_B)
        theirs = self.accept(self.signed(self.other))
        mail.outbox = []
        self.assertEqual(self.post(self.manager, theirs).status_code, 404)
        self.assertEqual(mail.outbox, [])

    def test_without_an_address_it_says_so(self):
        _set_copy(self.company, '')
        document = self.accept(self.signed())
        response = self.post(self.manager, document)
        self.assertEqual(response.status_code, 400)
        self.assertIn('correo de copia', response.json()['detail'])
        self.assertEqual(mail.outbox, [])

    def test_an_unsettled_document_is_refused(self):
        document = self.signed()
        response = self.post(self.manager, document)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())

    def test_a_failed_manual_resend_is_not_retried_by_the_command(self):
        document = self.accept(self.signed())
        mail.outbox = []
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.post(self.manager, document)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(kind='copy_manual').status, 'failed')

    def test_a_failed_resend_answers_502_and_is_audited(self):
        document = self.accept(self.signed())
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            response = self.post(self.manager, document)
        self.assertEqual(response.status_code, 502)
        log = AdminAuditLog.objects.get(action='fiscal_document_copy_failed')
        self.assertNotIn(COPY_A, str(log.metadata))


class SettingsApiTest(Base):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'settings_manager', ('company.view', 'company.manage'))
        self.reader, _ = _p2d_member(self.company, 'settings_reader', ('company.view',))

    def api(self, user):
        api = APIClient()
        api.force_authenticate(user)
        return api

    def test_a_manager_reads_and_writes_it(self):
        self.assertEqual(self.api(self.manager).get('/api/admin/company-settings/').json()['settings'][
            'fiscal_copy_email'], COPY_A)
        response = self.api(self.manager).patch(
            '/api/admin/company-settings/', {'fiscal_copy_email': 'nuevo@empresa-a.test'}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CompanySettings.objects.get(company=self.company).fiscal_copy_email, 'nuevo@empresa-a.test')
        log = AdminAuditLog.objects.filter(action='company_settings_updated').latest('pk')
        self.assertIn('fiscal_copy_email', log.metadata['changed_fields'])
        self.assertNotIn('nuevo@empresa-a.test', str(log.metadata))

    def test_changing_it_stamps_when_it_was_configured(self):
        before = timezone.now()
        self.api(self.manager).patch(
            '/api/admin/company-settings/', {'fiscal_copy_email': 'nuevo@empresa-a.test'}, format='json')
        stamped = CompanySettings.objects.get(company=self.company).fiscal_copy_email_set_at
        self.assertIsNotNone(stamped)
        self.assertGreaterEqual(stamped, before)
        self.api(self.manager).patch('/api/admin/company-settings/', {'phone': '+51 999'}, format='json')
        self.assertEqual(CompanySettings.objects.get(company=self.company).fiscal_copy_email_set_at, stamped)

    def test_it_can_be_emptied(self):
        response = self.api(self.manager).patch('/api/admin/company-settings/', {'fiscal_copy_email': ''},
                                                format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(CompanySettings.objects.get(company=self.company).fiscal_copy_email, '')

    def test_anything_but_one_plain_address_is_refused(self):
        for bad in ('no-es-correo', 'a@b.test, c@d.test', 'Ana <ana@b.test>', 'ana@b.test\r\nBcc: x@y.test'):
            with self.subTest(bad=bad):
                response = self.api(self.manager).patch(
                    '/api/admin/company-settings/', {'fiscal_copy_email': bad}, format='json')
                self.assertEqual(response.status_code, 400)
                self.assertIn('fiscal_copy_email', response.json())
        self.assertEqual(CompanySettings.objects.get(company=self.company).fiscal_copy_email, COPY_A)

    def test_without_company_manage_it_is_403(self):
        response = self.api(self.reader).patch(
            '/api/admin/company-settings/', {'fiscal_copy_email': 'otro@empresa-a.test'}, format='json')
        self.assertEqual(response.status_code, 403)
        self.assertEqual(CompanySettings.objects.get(company=self.company).fiscal_copy_email, COPY_A)

    def test_the_public_configuration_never_shows_it(self):
        from store.settings_views import build_storefront_config_payload

        blob = str(build_storefront_config_payload(self.company))
        self.assertNotIn(COPY_A, blob)
        self.assertNotIn('fiscal_copy_email', blob)


class MigrationTest(SimpleTestCase):
    NODE = '0203_fiscal_mail_copy'

    def test_one_leaf_and_the_reverse_refuses_while_copies_exist(self):
        from importlib import import_module
        from unittest import mock

        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        # One leaf; later nodes may follow this one (0204, trade-in), never a second branch.
        leaves = loader.graph.leaf_nodes('store')
        self.assertEqual(len(leaves), 1)
        self.assertIn(('store', self.NODE), loader.graph.forwards_plan(leaves[0]))
        module = import_module(f'store.migrations.{self.NODE}')
        names = [getattr(op.reverse_code, '__name__', '') for op in module.Migration.operations[-6:]]
        self.assertEqual(names, ['refuse_reverse_with_copies', 'refuse_reverse_with_reviews',
                                 'refuse_reverse_with_discarded_cdrs', 'refuse_reverse_with_fiscal_credentials',
                                 'refuse_reverse_with_trade_in_tickets', 'refuse_reverse_with_quote_tickets'])
        model = mock.Mock()
        model.objects.count.return_value = 2
        apps = mock.Mock()
        apps.get_model.return_value = model
        with self.assertRaises(RuntimeError) as caught:
            module.refuse_reverse_with_copies(apps, None)
        self.assertIn('0203', str(caught.exception))
        model.objects.count.return_value = 0
        self.assertIsNone(module.refuse_reverse_with_copies(apps, None))


@_MAIL
class AfterTheCommitTest(TransactionTestCase):
    """For real commits: the fiscal status is committed before the mail, and nothing is locked while it is sent."""

    def setUp(self):
        cache.clear()
        mail.outbox = []
        self.base = Base()
        self.base.company = _p3_company('copia-fiscal-tx', 'Tienda Fiscal TX', tax_id=RUC_A,
                                        legal_name='TIENDA FISCAL TX SAC')
        _set_copy(self.base.company, COPY_A)

    def test_the_status_is_committed_even_if_the_mail_raises_and_no_transaction_is_open_while_sending(self):
        from django.db import connection

        seen = {}

        def refuse(messages):
            seen['in_atomic_block'] = connection.in_atomic_block
            seen['status'] = FiscalDocument.objects.get(pk=document.pk).status
            raise smtplib.SMTPServerDisconnected('down')

        document = self.base.signed()
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages', side_effect=refuse):
            result = submit_fiscal_document(document, _FakeProvider(_accepted()))

        self.assertEqual(result.status, FiscalDocumentStatus.ACCEPTED)
        self.assertEqual(seen, {'in_atomic_block': False, 'status': FiscalDocumentStatus.ACCEPTED})
        self.assertEqual(FiscalDocument.objects.get(pk=document.pk).status, FiscalDocumentStatus.ACCEPTED)
        delivery = FiscalDocumentMailDelivery.objects.get(document=document)
        self.assertEqual((delivery.status, delivery.attempts), ('failed', 1))
        self.assertIsNone(delivery.claimed_at)



# ---------------------------------------------------------------------------
# Owner, 2026-12-05: recipient sealed per document, voids, CDR-later, panel, worker prepared
# ---------------------------------------------------------------------------

class SealedRecipientTest(Base):
    def test_the_recipient_is_sealed_on_settle_and_never_in_clear(self):
        from store import fiscal_mail_copy

        submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertTrue(delivery.sealed_recipient)
        self.assertNotIn(COPY_A, delivery.sealed_recipient)
        self.assertEqual(fiscal_mail_copy.open_recipient(delivery), COPY_A)
        self.assertEqual(delivery.recipient_masked, 'ar***@empresa-a.test')

    def test_a_sealed_recipient_does_not_open_on_another_row(self):
        from store import fiscal_mail_copy
        from store.integrations.secret_store import SecretStoreError

        first = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        second = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        a = FiscalDocumentMailDelivery.objects.get(document=first)
        b = FiscalDocumentMailDelivery.objects.get(document=second)
        b.sealed_recipient = a.sealed_recipient
        with self.assertRaises(SecretStoreError):
            fiscal_mail_copy.open_recipient(b)

    def test_a_retry_goes_to_the_recipient_of_the_settle_not_to_the_current_setting(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.accept(self.signed())
        _set_copy(self.company, 'otra.direccion@empresa-a.test')
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual([m.recipients() for m in mail.outbox], [[COPY_A]])

    def test_without_a_root_key_the_row_says_so_and_the_fiscal_flow_goes_on(self):
        with override_settings(APP_CONFIG_ENCRYPTION_KEY='', DEBUG=False):
            document = self.accept(self.signed())
        self.assertEqual(document.status, FiscalDocumentStatus.ACCEPTED)
        delivery = FiscalDocumentMailDelivery.objects.get()
        self.assertEqual(delivery.status, 'failed')
        self.assertIn('clave raíz', delivery.last_error)
        self.assertEqual(mail.outbox, [])
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(mail.outbox, [])


class SettingChangeAuditTest(Base):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'audit_manager', ('company.view', 'company.manage'))

    def test_every_change_is_audited_with_both_addresses_masked(self):
        from store.order_document_copy import recipient_digest

        api = APIClient()
        api.force_authenticate(self.manager)
        api.patch('/api/admin/company-settings/', {'fiscal_copy_email': 'nuevo@empresa-a.test'}, format='json')
        api.patch('/api/admin/company-settings/', {'fiscal_copy_email': ''}, format='json')
        api.patch('/api/admin/company-settings/', {'phone': '+51 999'}, format='json')

        logs = list(AdminAuditLog.objects.filter(action='fiscal_copy_email_changed').order_by('pk'))
        self.assertEqual(len(logs), 2)
        first, second = logs
        self.assertEqual(first.actor, self.manager)
        self.assertEqual(first.company, self.company)
        self.assertEqual(first.metadata['old_masked'], 'ar***@empresa-a.test')
        self.assertEqual(first.metadata['old_digest'], recipient_digest(COPY_A))
        self.assertEqual(first.metadata['new_masked'], 'nu***@empresa-a.test')
        self.assertEqual(first.metadata['new_digest'], recipient_digest('nuevo@empresa-a.test'))
        self.assertEqual((second.metadata['new_masked'], second.metadata['new_digest']), ('', ''))
        for log in logs:
            self.assertNotIn(COPY_A, str(log.metadata))
            self.assertNotIn('nuevo@empresa-a.test', str(log.metadata))


class VoidCommunicationTest(Base):
    def void(self, *documents, environment=FiscalEnvironment.PRODUCTION):
        from store.models import FiscalVoidCommunication, FiscalVoidCommunicationDocument

        today = timezone.localdate()
        void = FiscalVoidCommunication.objects.create(
            company=self.company, identifier=f'RA-{today:%Y%m%d}-1', correlativo=1, reference_date=today,
            issue_date=today, environment=environment, status='submitted', signed_xml='<VoidedDocuments/>',
            ticket='1700000000009')
        for line_id, document in enumerate(documents, 1):
            FiscalVoidCommunicationDocument.objects.create(
                void_communication=void, document=document, line_id=line_id, void_reason='Error en el RUC')
        return void

    def accept_void(self, void, *, outcome=ProviderOutcome.ACCEPTED, code='0'):
        from store.fiscal_void_services import poll_void_communication

        cdr = _build_cdr_xml(reference_id=void.identifier, receiver_ruc=RUC_A, doc_type='', response_code=code,
                             sign=False)

        class Provider:
            def get_ticket_status(self, *, ticket):
                return TicketStatusResult(status=TicketStatus.COMPLETED, status_code='0', cdr=ProviderResult(
                    outcome=outcome, response_code=code, safe_message='La Comunicacion de baja ha sido aceptada',
                    cdr_xml=cdr))

        with self.captureOnCommitCallbacks(execute=True):
            return poll_void_communication(void, Provider())

    def test_an_accepted_void_goes_once_with_its_xml_and_cdr(self):
        invoice = self.accept(self.signed())
        mail.outbox = []
        void = self.void(invoice)
        self.accept_void(void)

        self.assertEqual(len(mail.outbox), 1)
        message = mail.outbox[0]
        self.assertEqual(message.recipients(), [COPY_A])
        self.assertEqual(message.subject,
                         f'[Tienda Fiscal A] Comunicación de baja {void.identifier} aceptada por SUNAT')
        self.assertIn(f'comunicación de baja {void.identifier} aceptada por SUNAT', message.body)
        self.assertIn(invoice.document_id, message.body)
        self.assertEqual(self.names(message), [f'{RUC_A}-{void.identifier}.XML', f'R-{RUC_A}-{void.identifier}.XML'])
        self.assertNotIn(CUSTOMER_RUC, message.body)
        delivery = FiscalDocumentMailDelivery.objects.get(void_communication=void)
        self.assertEqual((delivery.kind, delivery.status, delivery.document_id), ('copy', 'sent', None))

        self.accept_void(void)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)

    def test_a_rejected_or_beta_void_sends_nothing(self):
        invoice = self.accept(self.signed())
        mail.outbox = []
        self.accept_void(self.void(invoice), outcome=ProviderOutcome.REJECTED, code='2324')
        self.assertEqual(mail.outbox, [])
        self.assertFalse(FiscalDocumentMailDelivery.objects.filter(void_communication__isnull=False).exists())

    def test_a_failed_void_copy_is_listed_and_resent_by_hand(self):
        manager, _ = _p2d_member(self.company, 'void_manager', ('company.view', 'company.manage'))
        invoice = self.accept(self.signed())
        void = self.void(invoice)
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.accept_void(void)
        mail.outbox = []
        api = APIClient()
        api.force_authenticate(manager)
        rows = api.get('/api/admin/fiscal-copies/').json()['rows']
        self.assertEqual([(r['target_type'], r['target_label'], r['status']) for r in rows],
                         [('void', void.identifier, 'failed')])
        response = api.post(rows[0]['resend_url'].replace('/admin/', '/api/admin/', 1), {}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(kind='copy_manual').void_communication, void)
        log = AdminAuditLog.objects.get(action='fiscal_document_copy_sent')
        self.assertEqual(log.metadata['void_communication'], void.identifier)
        self.assertNotIn(COPY_A, str(log.metadata))

    def test_the_catch_up_finds_an_accepted_void_without_a_row(self):
        invoice = self.accept(self.signed())
        void = self.void(invoice)
        self.accept_void(void)
        FiscalDocumentMailDelivery.objects.filter(void_communication=void).delete()
        mail.outbox = []
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn(void.identifier, mail.outbox[0].subject)


class OnlyAtASettledStateTest(Base):
    """No copy is ever sent before SUNAT settled the document: there is no «sent before the CDR» case."""

    def test_a_signed_submitted_or_uncertain_document_produces_no_copy(self):
        from store import fiscal_mail_copy

        for status in (FiscalDocumentStatus.SIGNED, FiscalDocumentStatus.SUBMITTED,
                       FiscalDocumentStatus.SUBMISSION_UNKNOWN, FiscalDocumentStatus.SUBMISSION_ERROR,
                       FiscalDocumentStatus.REJECTED):
            with self.subTest(status=status):
                document = self.signed()
                FiscalDocument.objects.filter(pk=document.pk).update(status=status)
                with self.captureOnCommitCallbacks(execute=True):
                    fiscal_mail_copy.enqueue([document.pk], send=True)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())
        self.assertEqual(mail.outbox, [])

    def test_a_boleta_in_a_summary_not_yet_accepted_produces_no_copy(self):
        self.summary(self.signed(receipt='boleta'))
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertFalse(FiscalDocumentMailDelivery.objects.exists())


class PanelApiTest(Base):
    URL = '/api/admin/fiscal-copies/'

    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'panel_manager', ('company.view', 'company.manage'))
        self.reader, _ = _p2d_member(self.company, 'panel_reader', ('company.view',))
        self.stranger, _ = _p2d_member(self.company, 'panel_stranger', ('sales.orders.view',))
        self.sent = self.accept(self.signed())
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.failed = self.accept(self.signed())
        self.pending = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        _set_copy(self.other, COPY_B)
        self.accept(self.signed(self.other))

    def get(self, user):
        api = APIClient()
        api.force_authenticate(user)
        return api.get(self.URL)

    def test_a_manager_sees_the_address_the_counts_and_what_to_resend(self):
        response = self.get(self.manager)
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertEqual(body['address'], COPY_A)
        self.assertTrue(body['can_resend'])
        self.assertEqual(body['counts'], {'sent_today': 1, 'pending': 1, 'failed': 1})
        self.assertEqual(body['last_sent']['target_label'], self.sent.document_id)
        self.assertTrue(body['last_sent']['sent_at'])
        rows = body['rows']
        self.assertEqual({row['target_label'] for row in rows}, {self.failed.document_id, self.pending.document_id})
        for row in rows:
            self.assertEqual(row['target_type'], 'document')
            self.assertIn(row['status'], ('failed', 'pending'))
            self.assertEqual(row['resend_url'], f'/admin/fiscal-documents/{row["target_id"]}/send-copy/')
            self.assertNotIn('sealed_recipient', row)
        self.assertNotIn(COPY_B, str(body))
        self.assertNotIn('sealed', str(body))

    def test_a_reader_sees_the_address_masked_and_no_resend(self):
        body = self.get(self.reader).json()
        self.assertEqual(body['address'], 'ar***@empresa-a.test')
        self.assertFalse(body['can_resend'])
        self.assertNotIn(COPY_A, str(body))

    def test_without_company_view_it_is_403(self):
        self.assertEqual(self.get(self.stranger).status_code, 403)

    def test_another_company_sees_only_its_own(self):
        manager_b, _ = _p2d_member(self.other, 'panel_manager_b', ('company.view', 'company.manage'))
        body = self.get(manager_b).json()
        self.assertEqual(body['address'], COPY_B)
        self.assertEqual(body['counts'], {'sent_today': 1, 'pending': 0, 'failed': 0})
        self.assertEqual(body['rows'], [])


class WorkerPreparedTest(SimpleTestCase):
    CRONTAB = Path(settings.BASE_DIR).parent / 'deploy' / 'crontab.example'

    def test_the_crontab_line_is_written_commented_and_asks_for_a_go(self):
        if not self.CRONTAB.exists():
            self.skipTest('deploy/ is not part of this checkout')
        text = self.CRONTAB.read_text(encoding='utf-8')
        lines = [line for line in text.splitlines() if 'send_fiscal_copies' in line]
        self.assertTrue(lines)
        self.assertTrue(all(line.startswith('#') for line in lines), 'nothing is installed: the lines stay commented')
        worker = next(line for line in lines if 'flock' in line)
        self.assertRegex(worker, r'^# (\*|\d+-59)/5 ', 'every five minutes')
        self.assertIn('flock -n -E 75', worker)
        self.assertIn('timeout', worker.split('backend', 1)[1], 'the timeout runs inside the container')
        self.assertNotIn('%', worker.lstrip('#'), 'cron reads % as a newline')
        all_lines = text.splitlines()
        first = next(i for i, line in enumerate(all_lines) if 'send_fiscal_copies' in line)
        self.assertIn('requiere GO', '\n'.join(all_lines[max(0, first - 15):first + 1]))


class OpsStatusTest(Base):
    def run_status(self):
        out = StringIO()
        try:
            call_command('ops_status', stdout=out)
        except SystemExit:
            pass
        return out.getvalue()

    def test_quiet_when_nothing_is_late(self):
        submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        self.assertIn('OK    copias fiscales', self.run_status())

    def test_a_copy_waiting_more_than_thirty_minutes_is_a_warning(self):
        submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        FiscalDocumentMailDelivery.objects.update(created_at=timezone.now() - timedelta(minutes=31))
        text = self.run_status()
        self.assertIn('ATENCIÓN copias fiscales', text)
        self.assertNotIn(COPY_A, text)

    def test_a_failed_copy_older_than_thirty_minutes_is_a_warning(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.accept(self.signed())
        FiscalDocumentMailDelivery.objects.update(created_at=timezone.now() - timedelta(minutes=31))
        self.assertIn('ATENCIÓN copias fiscales', self.run_status())


# ---------------------------------------------------------------------------
# Re-review of #499
# ---------------------------------------------------------------------------

class ManualResendClosesTheAutomaticRowTest(Base):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.company, 'close_manager', ('company.view', 'company.manage'))
        self.api = APIClient()
        self.api.force_authenticate(self.manager)

    def resend(self, document):
        return self.api.post(f'/api/admin/fiscal-documents/{document.pk}/send-copy/', {}, format='json')

    def counts(self):
        return self.api.get('/api/admin/fiscal-copies/').json()['counts']

    def test_a_failed_automatic_copy_resent_by_hand_is_not_sent_again(self):
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            document = self.accept(self.signed())
        self.assertEqual(self.counts()['failed'], 1)

        self.assertEqual(self.resend(document).status_code, 200)
        automatic = FiscalDocumentMailDelivery.objects.get(document=document, kind='copy')
        self.assertEqual(automatic.status, 'skipped')
        self.assertIn('reenviada a mano', automatic.last_error)
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.counts()['failed'], 0)

    def test_a_pending_boleta_resent_by_hand_is_not_sent_again(self):
        boleta = self.signed(receipt='boleta')
        self.accept_summary(self.summary(boleta))
        self.assertEqual(self.counts()['pending'], 1)

        self.assertEqual(self.resend(boleta).status_code, 200)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=boleta, kind='copy').status, 'skipped')
        call_command('send_fiscal_copies', stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self.counts()['pending'], 0)

    def test_a_claimed_or_already_sent_automatic_row_is_left_alone(self):
        document = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        FiscalDocumentMailDelivery.objects.filter(document=document).update(claimed_at=timezone.now())
        self.resend(document)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=document, kind='copy').status, 'pending')

        sent = self.accept(self.signed())
        self.resend(sent)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=sent, kind='copy').status, 'sent')

    def test_a_failed_manual_resend_leaves_the_automatic_row_to_be_retried(self):
        document = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        with patch('django.core.mail.backends.locmem.EmailBackend.send_messages',
                   side_effect=smtplib.SMTPServerDisconnected('down')):
            self.resend(document)
        self.assertEqual(FiscalDocumentMailDelivery.objects.get(document=document, kind='copy').status, 'pending')


class LeaseTakenOverTest(Base):
    def test_a_worker_whose_lease_was_taken_over_does_not_overwrite_the_new_holder(self):
        from store import fiscal_mail_copy

        document = submit_fiscal_document(self.signed(), _FakeProvider(_accepted()))
        delivery = FiscalDocumentMailDelivery.objects.get(document=document)
        other = timezone.now() + timedelta(minutes=20)

        def taken_over(*args, **kwargs):
            # While this worker is sending, its lease expired and another worker claimed the row.
            FiscalDocumentMailDelivery.objects.filter(pk=delivery.pk).update(claimed_at=other)
            return ['x.XML']

        with patch('store.fiscal_mail_copy._send_document', side_effect=taken_over), \
                self.assertLogs('store.fiscal_mail_copy', level='WARNING') as logs:
            fiscal_mail_copy.attempt(delivery.pk)

        row = FiscalDocumentMailDelivery.objects.get(pk=delivery.pk)
        self.assertEqual((row.status, row.claimed_at, row.attempts), ('pending', other, 0))
        self.assertTrue(any('claim' in line for line in logs.output))


class DjangoAdminTest(TestCase):
    def test_the_copy_address_is_read_only_in_the_django_admin(self):
        from django.contrib import admin as django_admin

        model_admin = django_admin.site._registry[CompanySettings]
        self.assertIn('fiscal_copy_email', model_admin.get_readonly_fields(None, None))
        self.assertIn('fiscal_copy_email_set_at', model_admin.get_readonly_fields(None, None))
