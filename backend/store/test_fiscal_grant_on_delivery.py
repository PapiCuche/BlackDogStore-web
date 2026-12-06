"""
FISCAL-ANNUL-01 · PR-4 — DELIVERED means evidence that the paper reached the customer (owner, 2026-12-05).

Internal downloads, prints and viewings are recorded as what they are and never grant. The till confirms a hand-over;
an e-mail to the customer's own address grants through the electronic channel as «accepted by SMTP»; a customer
download would grant (none exists yet). A «no otorgado» attestation is never erased by a signal: the contradiction is
flagged for a person and the void gate refuses. The gate is re-checked under the document's lock before signing and
before transmitting a void.
"""
import threading
from unittest.mock import patch

from django.core import mail
from django.db import connection, connections
from django.test import TransactionTestCase
from rest_framework.test import APIClient

from store import fiscal_delivery as delivery
from store.fiscal.provider import SummaryOutcome, SummarySubmissionResult
from store.fiscal_services import FiscalError
from store.models import (
    AdminAuditLog, CompanySettings, FiscalDocument, FiscalGrantMethod, Printer, PrintJob,
)
from store.printing import services as printing
from store.test_fiscal_mail_copy import Base as InternalCopyBase
from store.test_fiscal_print import FiscalPrintBase
from store.test_order_document_copy import ALTERNATE, CopyBase
from store.tests import Fiscal5aNoteBase, _p2d_member, _p3_company


def row(document):
    return FiscalDocument.objects.filter(pk=document.pk).values(
        'granted_at', 'granted_method', 'granted_by', 'granted_evidence', 'not_granted_at').get()


def events(document, action=None):
    rows = AdminAuditLog.objects.filter(target_type='fiscal_document', target_id=str(document.pk))
    return rows.filter(action=action) if action else rows


class InternalDownloadTest(FiscalPrintBase):
    def setUp(self):
        super().setUp()
        self.accountant, _ = _p2d_member(self.company, 'grant_accountant', ['company.view', 'sales.fiscal.view'])
        self.seller, _ = _p2d_member(self.company, 'grant_seller', ['company.view', 'sales.fiscal.view',
                                                                    'sales.pos.use'])

    def get(self, user, document, path='pdf/', head=False):
        client = APIClient()
        client.force_authenticate(user=user)
        url = f'/api/admin/fiscal-documents/{document.pk}/{path}'
        return client.head(url) if head else client.get(url)

    def test_an_a4_download_by_the_accountant_is_internal(self):
        document = self.issue()
        self.assertEqual(self.get(self.accountant, document).status_code, 200)
        self.assertIsNone(row(document)['granted_at'])
        event = events(document, delivery.DOCUMENT_DOWNLOADED_INTERNAL).get()
        self.assertEqual((event.actor, event.company, event.metadata['format']), (self.accountant, self.company, 'a4'))

    def test_a_ticket_download_by_the_seller_is_internal(self):
        document = self.issue()
        self.assertEqual(self.get(self.seller, document, 'pdf/?formato=ticket80').status_code, 200)
        self.assertIsNone(row(document)['granted_at'])
        self.assertEqual(events(document, delivery.DOCUMENT_DOWNLOADED_INTERNAL).get().metadata['format'],
                         'ticket80')

    def test_xml_viewing_is_internal(self):
        document = self.issue()
        self.get(self.accountant, document, 'xml/')
        self.assertIsNone(row(document)['granted_at'])
        self.assertFalse(delivery.has_customer_evidence(document))

    def test_a_head_request_records_nothing(self):
        document = self.issue()
        self.get(self.accountant, document, head=True)
        self.assertFalse(events(document, delivery.DOCUMENT_DOWNLOADED_INTERNAL).exists())
        self.assertIsNone(row(document)['granted_at'])


class PrintAndTillTest(FiscalPrintBase):
    def setUp(self):
        super().setUp()
        self.branch = self.company.default_inventory_branch
        Printer.objects.create(company=self.company, branch=self.branch, name='Caja', host='192.168.1.50')
        self.agent, _token = printing.create_agent(
            company=self.company, branch=self.branch, name='Mostrador', actor=None)
        self.cashier, _ = _p2d_member(self.company, 'grant_cashier', ['company.view', 'sales.pos.use'])

    def issue(self, **kw):
        # A till sale: the counter is the only place a hand-over is confirmed.
        from store.models import Order, SalesChannel
        document = super().issue(**kw)
        Order.objects.filter(pk=document.order_id).update(sales_channel=SalesChannel.POS)
        return document

    def print_it(self, ok=True, **kw):
        job = printing.claim_next(self.agent)
        with self.captureOnCommitCallbacks(execute=True):
            return printing.complete(self.agent, job.pk, job.claim_token, ok=ok, **kw)

    def confirm(self, document, delivered, user=None):
        client = APIClient()
        client.force_authenticate(user=user or self.cashier)
        return client.post(f'/api/admin/orders/{document.order_id}/fiscal-document/delivery/',
                           {'delivered': delivered}, format='json')

    def test_a_print_without_delivery_is_a_print_event_only(self):
        document = self.issue()
        job = self.print_it()
        self.assertIsNone(row(document)['granted_at'])
        event = events(document, delivery.DOCUMENT_PRINTED).get()
        self.assertEqual(event.metadata['print_job'], job.pk)
        self.assertFalse(delivery.has_customer_evidence(document))

    def test_a_failed_print_records_nothing_and_a_broken_record_never_breaks_the_job(self):
        document = self.issue()
        self.print_it(ok=False, error='sin papel')
        self.assertFalse(events(document, delivery.DOCUMENT_PRINTED).exists())
        PrintJob.objects.update(status=PrintJob.Status.PENDING, available_at=None)
        with patch('store.fiscal_delivery._audit', side_effect=RuntimeError('boom')):
            done = self.print_it()
        self.assertEqual(done.status, PrintJob.Status.PRINTED)

    def test_print_and_confirmed_delivery_grants_at_the_counter(self):
        document = self.issue()
        self.print_it()
        res = self.confirm(document, True)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.data['delivered'])
        granted = row(document)
        self.assertEqual((granted['granted_method'], granted['granted_by']),
                         (FiscalGrantMethod.POS_PRINT, self.cashier.pk))
        self.assertEqual(granted['granted_evidence']['event'], delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        self.assertEqual(events(document, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER).get().company, self.company)
        again = self.confirm(document, True)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(row(document)['granted_at'], granted['granted_at'], 'la primera entrega gana')

    def test_not_delivered_is_recorded_and_grants_nothing(self):
        document = self.issue()
        res = self.confirm(document, False)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertFalse(res.data['delivered'])
        self.assertIsNone(row(document)['granted_at'])
        self.assertIsNone(row(document)['not_granted_at'], 'no es la atestación firmada de la baja')
        self.assertTrue(events(document, delivery.DOCUMENT_NOT_DELIVERED_REPORTED).exists())

    def test_the_till_endpoint_needs_the_till_and_the_company(self):
        document = self.issue()
        viewer, _ = _p2d_member(self.company, 'grant_viewer', ['company.view', 'sales.fiscal.view'])
        self.assertEqual(self.confirm(document, True, user=viewer).status_code, 403)
        other = _p3_company('grant-otra', 'Otra', tax_id='20999999999', legal_name='OTRA SAC')
        outsider, _ = _p2d_member(other, 'grant_outsider', ['company.view', 'sales.pos.use'])
        self.assertEqual(self.confirm(document, True, user=outsider).status_code, 404)
        self.assertIsNone(row(document)['granted_at'])

    def test_a_sale_without_a_live_electronic_receipt_has_nothing_to_confirm(self):
        document = self.issue()
        FiscalDocument.objects.filter(pk=document.pk).update(status='rejected')
        self.assertEqual(self.confirm(document, True).status_code, 404)

    def test_a_web_order_is_not_confirmed_at_the_till(self):
        from store.models import Order, SalesChannel
        document = self.issue()
        Order.objects.filter(pk=document.order_id).update(sales_channel=SalesChannel.ONLINE)
        self.assertEqual(self.confirm(document, True).status_code, 400)
        self.assertIsNone(row(document)['granted_at'])

    def test_only_within_24_hours_of_the_sale(self):
        from datetime import timedelta

        from django.utils import timezone

        from store.models import Order
        document = self.issue()
        Order.objects.filter(pk=document.order_id).update(paid_at=timezone.now() - timedelta(hours=25))
        res = self.confirm(document, True)
        self.assertEqual(res.status_code, 400)
        self.assertIn('24 horas', res.data['detail'])
        self.assertIsNone(row(document)['granted_at'])
        Order.objects.filter(pk=document.order_id).update(paid_at=timezone.now() - timedelta(hours=23))
        self.assertEqual(self.confirm(document, True).status_code, 200)

    def test_delivered_must_be_said(self):
        document = self.issue()
        client = APIClient()
        client.force_authenticate(user=self.cashier)
        res = client.post(f'/api/admin/orders/{document.order_id}/fiscal-document/delivery/', {}, format='json')
        self.assertEqual(res.status_code, 400)


class EmailTest(CopyBase):
    def test_the_customers_own_address_grants_as_sent_not_as_received(self):
        document = self.fiscal()
        response = self.post(document='fiscal', to=self.order.customer_email,
                             to_confirmation=self.order.customer_email)
        self.assertEqual(response.status_code, 200, response.content)
        granted = row(document)
        self.assertEqual(granted['granted_method'], FiscalGrantMethod.EMAIL)
        self.assertEqual(granted['granted_evidence']['smtp_accepted'], True)
        self.assertEqual(granted['granted_evidence']['effective_delivery'], False)
        self.assertNotIn(self.order.customer_email, str(granted['granted_evidence']))

    def test_any_address_outside_the_company_is_evidence_and_grants(self):
        # Review of #506: a walk-in factura has no customer e-mail; staff send the PDF to whatever address the buyer
        # gives. Any address that is not the company's own is a delivery: the grant is recorded (simplest safe
        # option), and the audit still says it was not the order's own address.
        document = self.fiscal()
        self.assertEqual(self.post(document='fiscal').status_code, 200)        # ALTERNATE: the buyer's accountant
        granted = row(document)
        self.assertEqual(granted['granted_method'], FiscalGrantMethod.EMAIL)
        self.assertEqual(granted['granted_evidence']['order_address'], False)
        event = events(document, delivery.DOCUMENT_SENT_TO_OTHER_ADDRESS).get()
        self.assertNotIn(ALTERNATE, str(event.metadata))
        self.assertTrue(delivery.has_customer_evidence(FiscalDocument.objects.get(pk=document.pk)))

    def test_a_walk_in_sale_without_an_email_cannot_be_attested_after_sending_the_pdf(self):
        from store.fiscal_void_services import attest_not_granted
        from store.models import Order
        Order.objects.filter(pk=self.order.pk).update(customer_email='')
        self.order.refresh_from_db()
        document = self.fiscal()
        self.post(document='fiscal', to='comprador@correo.test', to_confirmation='comprador@correo.test')
        with self.assertRaises(FiscalError):
            attest_not_granted(FiscalDocument.objects.get(pk=document.pk), actor=self.admin, reason='NO SE ENTREGÓ')

    def test_evidence_without_the_grant_still_closes_the_gate(self):
        # An address outside the company e-mailed AFTER a «no otorgado» attestation: the attestation stays, the
        # e-mail is evidence (what the void gate reads), and the contradiction is flagged.
        from store.fiscal_void_services import attest_not_granted
        document = self.fiscal()
        attest_not_granted(document, actor=self.admin, reason='NO SE ENTREGÓ AL ADQUIRENTE')
        self.assertFalse(delivery.has_customer_evidence(FiscalDocument.objects.get(pk=document.pk)))
        self.post(document='fiscal')
        document.refresh_from_db()
        self.assertIsNotNone(document.not_granted_at)
        self.assertTrue(delivery.has_customer_evidence(document))
        self.assertTrue(events(document, delivery.DOCUMENT_DELIVERY_CONTRADICTION).exists())

    def test_a_company_mailbox_is_never_the_customer(self):
        from store.models import Order
        document = self.fiscal()
        CompanySettings.objects.filter(company=self.company).update(fiscal_copy_email=self.order.customer_email)
        self.post(document='fiscal', to=self.order.customer_email, to_confirmation=self.order.customer_email)
        self.assertIsNone(row(document)['granted_at'])
        self.assertTrue(events(document, delivery.DOCUMENT_SENT_TO_COMPANY_ADDRESS).exists())
        self.assertFalse(delivery.has_customer_evidence(FiscalDocument.objects.get(pk=document.pk)))

        staff_mail = 'copy_admin@tienda.test'
        type(self.admin).objects.filter(pk=self.admin.pk).update(email=staff_mail)
        Order.objects.filter(pk=self.order.pk).update(customer_email=staff_mail)
        CompanySettings.objects.filter(company=self.company).update(fiscal_copy_email='')
        self.post(document='fiscal', to=staff_mail, to_confirmation=staff_mail)
        self.assertIsNone(row(document)['granted_at'])

    def test_a_copy_not_accepted_by_the_mail_service_records_nothing(self):
        document = self.fiscal()
        with patch('django.core.mail.EmailMultiAlternatives.send', return_value=0):
            self.post(document='fiscal', to=self.order.customer_email, to_confirmation=self.order.customer_email)
        self.assertIsNone(row(document)['granted_at'])


class InternalCopyTest(InternalCopyBase):
    def test_the_internal_copy_is_not_a_delivery(self):
        document = self.accept(self.signed())
        self.assertEqual(len(mail.outbox), 1)
        self.assertFalse(delivery.has_customer_evidence(FiscalDocument.objects.get(pk=document.pk)))


class AttestationAndVoidGateTest(Fiscal5aNoteBase):
    def _actor(self):
        if not hasattr(self, '_attestor'):
            self._attestor, _ = _p2d_member(self.company, 'grant_attestor', ['company.view'])
        return self._attestor

    def attested(self):
        from store.fiscal_void_services import attest_not_granted
        invoice = self._accepted_invoice()
        attest_not_granted(invoice, actor=self._actor(), reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        invoice.refresh_from_db()
        return invoice

    def test_an_attestation_is_refused_once_there_is_customer_evidence(self):
        from store.fiscal_void_services import attest_not_granted
        invoice = self._accepted_invoice()
        delivery.record_customer_event(invoice, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        invoice.refresh_from_db()
        with self.assertRaises(FiscalError):
            attest_not_granted(invoice, actor=self._actor(), reason='NO SE ENTREGÓ')

    def test_a_later_event_never_erases_the_attestation_and_the_evidence_wins_at_the_gate(self):
        from store.fiscal_void_services import check_void_eligible
        invoice = self.attested()
        self.assertFalse(delivery.record_customer_event(invoice, delivery.DOCUMENT_SENT_TO_CUSTOMER,
                                                        evidence={'smtp_accepted': True}))
        current = row(invoice)
        self.assertIsNotNone(current['not_granted_at'], 'la atestación sigue')
        self.assertIsNone(current['granted_at'])
        flag = events(invoice, delivery.DOCUMENT_DELIVERY_CONTRADICTION).get()
        self.assertEqual(flag.metadata['review'], 'requiere revisión')
        invoice.refresh_from_db()
        with self.assertRaises(FiscalError) as ctx:
            check_void_eligible(invoice)
        self.assertIn('REVISIÓN', str(ctx.exception).upper())

    def test_a_print_or_internal_download_does_not_close_the_gate(self):
        from store.fiscal_void_services import check_void_eligible
        invoice = self.attested()
        delivery.log_event(invoice, delivery.DOCUMENT_PRINTED, print_job=1)
        delivery.log_event(invoice, delivery.DOCUMENT_DOWNLOADED_INTERNAL, format='a4')
        check_void_eligible(invoice)

    def test_a_delivery_after_the_void_request_stops_signing_and_sending(self):
        from store.fiscal_void_services import (
            create_void_communication, sign_void_communication, submit_void_communication, void_send_blocked_reason,
        )
        invoice = self.attested()
        void = create_void_communication(self.company, targets=[(invoice, 'NO OTORGADA')], request_key='ra')
        delivery.record_customer_event(invoice, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        with self.assertRaises(FiscalError):
            sign_void_communication(void, key_pem=self._key, cert_pem=self._cert)
        self.assertTrue(events(invoice, delivery.DOCUMENT_DELIVERY_CONTRADICTION).exists())

        # Signed before the delivery: it is not transmitted either.
        other = self.attested()
        void2 = create_void_communication(self.company, targets=[(other, 'NO OTORGADA')], request_key='ra2')
        void2 = sign_void_communication(void2, key_pem=self._key, cert_pem=self._cert)
        delivery.record_customer_event(other, delivery.DOCUMENT_SENT_TO_CUSTOMER)
        self.assertIn('REVISIÓN', (void_send_blocked_reason(void2) or '').upper())

        class Provider:
            sent = 0

            def send_summary(self, **kw):
                Provider.sent += 1

        with self.assertRaises(FiscalError):
            submit_void_communication(void2, Provider())
        self.assertEqual(Provider.sent, 0)


class DeliveryAgainstSendingTest(TransactionTestCase):
    """A delivery being recorded and a void being transmitted at once: the send waits and then refuses."""

    setUp = Fiscal5aNoteBase.setUp
    _paid_invoice_order = Fiscal5aNoteBase._paid_invoice_order
    _accepted_invoice = Fiscal5aNoteBase._accepted_invoice

    def test_the_send_reads_the_delivery_under_the_document_lock(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Row locks are what this is about: PostgreSQL only.')
        from django.db import transaction

        from store.fiscal_void_services import (
            attest_not_granted, create_void_communication, sign_void_communication, submit_void_communication,
        )

        invoice = self._accepted_invoice()
        attester, _ = _p2d_member(self.company, 'grant_tx_attestor', ['company.view'])
        attest_not_granted(FiscalDocument.objects.get(pk=invoice.pk), actor=attester, reason='NUNCA SE ENTREGÓ')
        void = create_void_communication(self.company, targets=[(FiscalDocument.objects.get(pk=invoice.pk),
                                                                 'NO OTORGADA')], request_key='ra')
        void = sign_void_communication(void, key_pem=self._key, cert_pem=self._cert)
        locked, release, outcome = threading.Event(), threading.Event(), []

        class Provider:
            sent = 0

            def send_summary(self, **kw):
                Provider.sent += 1
                return SummarySubmissionResult(outcome=SummaryOutcome.TICKET, ticket='1')

        def deliverer():
            try:
                with transaction.atomic():
                    FiscalDocument.objects.select_for_update().filter(pk=invoice.pk).only('pk').first()
                    locked.set()
                    release.wait(10)
                    delivery._write(FiscalDocument.objects.get(pk=invoice.pk),
                                    delivery.DOCUMENT_DELIVERED_TO_CUSTOMER, actor=None, request=None, evidence={})
            finally:
                connections.close_all()

        def sender():
            try:
                submit_void_communication(void, Provider())
                outcome.append('sent')
            except FiscalError as exc:
                outcome.append(exc)
            finally:
                connections.close_all()

        first = threading.Thread(target=deliverer)
        first.start()
        self.assertTrue(locked.wait(10))
        second = threading.Thread(target=sender)
        second.start()
        second.join(1)
        self.assertTrue(second.is_alive(), 'el envío espera el bloqueo del comprobante')
        release.set()
        for thread in (first, second):
            thread.join(20)
            self.assertFalse(thread.is_alive())
        self.assertEqual(Provider.sent, 0)
        self.assertIsInstance(outcome[0], FiscalError)
