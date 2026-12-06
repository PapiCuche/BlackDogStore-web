"""
FISCAL-ANNUL-01 · PR-2 — the annulment engine (docs/adr-fiscal-anulaciones-ajustes.md §3–§7).

Never against SUNAT: every provider here is a fake. The pure matrix is tested table by table; the API end to end
with the existing services underneath (RA and credit note), the frozen decision, idempotency, no double annulment,
permissions and scope, and that nothing commercial moves.
"""
import threading
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from importlib import import_module
from unittest import mock

from django.db import connection, connections
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from store import fiscal_annulment_rules as rules
from store.fiscal.provider import ProviderOutcome, ProviderResult, SummaryOutcome, SummarySubmissionResult
from store.models import (
    AdminAuditLog, FiscalAnnulmentEvent, FiscalAnnulmentRequest, FiscalDocument, FiscalDocumentStatus,
    FiscalDocumentType, FiscalSeries, FiscalVoidCommunication, Order, OrderRefund, StockMovement,
)
from store.tests import Fiscal5aNoteBase, _accepted, _FakeProvider, _p2d_member, _p3_company, _ticket_result

TODAY = date(2026, 12, 3)
BASE = rules.Facts(
    document_type='01', series='F001', environment='beta', state='accepted', intent=rules.INTENT_ANNUL,
    issue_date=TODAY, today=TODAY, void_deadline=TODAY + timedelta(days=7), granted=False,
    attested_not_granted=True, has_live_note=False)


class DecisionMatrixTest(SimpleTestCase):
    def check(self, expected_mechanism, expected, **changes):
        decision = rules.decide(replace(BASE, **changes))
        self.assertEqual(decision.mechanism, expected_mechanism, (changes, decision))
        if expected_mechanism == rules.MECHANISM_BLOCKED:
            self.assertEqual(decision.blocker_code, expected, (changes, decision))
            self.assertTrue(decision.detail)
        else:
            self.assertEqual(decision.rule, expected, (changes, decision))
        return decision

    def test_an_undelivered_invoice_in_time_is_voided(self):
        self.check('ra', 'M7')
        self.check('ra', 'M7', today=TODAY + timedelta(days=7))          # day 7 still in time

    def test_otherwise_a_full_credit_note_with_the_right_reason(self):
        for changes in ({'granted': True, 'attested_not_granted': False},           # owner: a ticket is delivered
                        {'attested_not_granted': False},                             # delivery unknown
                        {'today': TODAY + timedelta(days=8)},                        # past the deadline
                        {'void_deadline': None},                                     # no provable deadline
                        {'has_live_note': True}):
            with self.subTest(**{k: str(v) for k, v in changes.items()}):
                self.check('credit_note', 'M8', **changes)
        for intent, code in ((rules.INTENT_ANNUL, '01'), (rules.INTENT_WRONG_RUC, '02'),
                             (rules.INTENT_FULL_RETURN, '06')):
            decision = self.check('credit_note', 'M8', intent=intent, granted=True, attested_not_granted=False)
            self.assertEqual(decision.note_reason_code, code)

    def test_the_blocks(self):
        cases = [
            ({'intent': 'inventada'}, 'unknown_intent'),
            ({'state': 'voided'}, 'already_voided'),
            ({'state': 'void_in_progress'}, 'void_in_progress'),
            ({'state': 'submission_uncertain'}, 'state_uncertain'),
            ({'state': 'summary_uncertain'}, 'state_uncertain'),
            ({'state': 'rejected'}, 'rejected_needs_nothing'),
            # PR-5: a boleta not informed yet is informed first; a B-series note waits for PR-6.
            ({'document_type': '03', 'series': 'B001', 'state': 'pending_summary'}, 'inform_first'),
            ({'document_type': '07', 'series': 'BC01'}, 'boleta_note_pending'),
            ({'state': 'signed_not_sent'}, 'not_sent_yet'),
            ({'state': 'submission_error'}, 'not_sent_yet'),
            ({'intent': rules.INTENT_CREDIT_TERMS}, 'credit_terms_not_applicable'),
            ({'intent': rules.INTENT_PARTIAL_RETURN}, 'partial_credit_note_pending'),
            ({'intent': rules.INTENT_WRONG_DESCRIPTION}, 'partial_credit_note_pending'),
            ({'live_credit_note': 'FC01-1'}, 'already_credited'),
            ({'live_credit_note': 'FC01-1', 'live_credit_note_unsigned': True}, 'credit_note_pending_signature'),
            ({'granted': True, 'attested_not_granted': False, 'global_discount': True},
             'nc_global_discount_pending'),
            ({'document_type': '07', 'series': 'FC01', 'granted': True}, 'note_reversal_needs_accountant'),
            ({'document_type': '08', 'series': 'FD01', 'intent': rules.INTENT_FULL_RETURN},
             'note_reversal_needs_accountant'),
        ]
        for changes, code in cases:
            with self.subTest(code=code, **{k: str(v) for k, v in changes.items()}):
                self.check('blocked', code, **changes)

    def test_an_undelivered_f_note_in_time_is_voided(self):
        self.check('ra', 'M12', document_type='07', series='FC01')

    def test_a_debit_note_never_annuls_and_a_void_wins_over_a_credit_note(self):
        # A void, when possible, is preferred to a note: the numbering disappears and nothing is left to deliver.
        self.assertEqual(rules.decide(BASE).mechanism, 'ra')
        self.assertEqual(rules.decide(replace(BASE, intent=rules.INTENT_FULL_RETURN)).mechanism, 'ra')


class StatusTableTest(SimpleTestCase):
    def test_every_artifact_status_has_a_request_status(self):
        from store import fiscal_annulment_services as engine
        from store.models import FiscalDocumentStatus, FiscalVoidStatus

        self.assertEqual(set(engine.STATUS_FROM_VOID), set(FiscalVoidStatus.values))
        self.assertEqual(set(engine.STATUS_FROM_NOTE), set(FiscalDocumentStatus.values))

    def test_only_an_accepted_request_reads_as_annulled(self):
        from store.models import FiscalAnnulmentStatus

        labels = dict(FiscalAnnulmentStatus.choices)
        for value, label in labels.items():
            if value != FiscalAnnulmentStatus.ACCEPTED:
                self.assertNotIn('anulad', label.lower())


class CapabilityTest(SimpleTestCase):
    def test_it_is_an_explicit_grant_no_preset_holds(self):
        from store.capabilities import DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES, MASTER_GRANT_ONLY_CODES
        from store.company_provisioning import PRESET_ROLES

        self.assertIn('sales.fiscal.annul', EXPLICIT_GRANT_CODES)
        self.assertNotIn('sales.fiscal.annul', DEFAULT_ADMIN_CAPABILITY_CODES)
        self.assertNotIn('sales.fiscal.annul', MASTER_GRANT_ONLY_CODES, 'quien la tiene puede delegarla')
        for _name, slug, _description, codes in PRESET_ROLES:
            self.assertNotIn('sales.fiscal.annul', codes, slug)


class MigrationTest(SimpleTestCase):
    NODE = '0205_fiscal_annulment_request'

    def module(self):
        return import_module(f'store.migrations.{self.NODE}')

    def test_one_leaf_and_the_chain_guards_in_order(self):
        from django.db.migrations.loader import MigrationLoader

        leaves = MigrationLoader(None, ignore_no_migrations=True).graph.leaf_nodes('store')
        self.assertEqual(len(leaves), 1, leaves)
        names = [getattr(op.reverse_code, '__name__', '') for op in self.module().Migration.operations[-7:]]
        self.assertEqual(names, ['refuse_reverse_with_annulments', 'refuse_reverse_with_copies',
                                 'refuse_reverse_with_reviews', 'refuse_reverse_with_discarded_cdrs',
                                 'refuse_reverse_with_fiscal_credentials', 'refuse_reverse_with_trade_in_tickets',
                                 'refuse_reverse_with_quote_tickets'])

    def test_the_reverse_refuses_while_a_request_exists(self):
        model = mock.Mock()
        model.objects.count.return_value = 1
        apps = mock.Mock()
        apps.get_model.return_value = model
        with self.assertRaises(RuntimeError) as caught:
            self.module().refuse_reverse_with_annulments(apps, None)
        self.assertIn('0205', str(caught.exception))
        model.objects.count.return_value = 0
        self.assertIsNone(self.module().refuse_reverse_with_annulments(apps, None))

    def test_a_fresh_install_administrador_loses_the_code_and_a_used_database_keeps_it(self):
        role = mock.Mock(capabilities=['sales.fiscal.annul', 'sales.fiscal.view'])
        roles, memberships = mock.Mock(), mock.Mock()
        roles.objects.filter.return_value.iterator.return_value = [role]
        apps = mock.Mock()
        apps.get_model.side_effect = lambda app, name: {'CompanyRole': roles, 'Membership': memberships}[name]
        memberships.objects.exists.return_value = True
        self.module().strip(apps, None)
        role.save.assert_not_called()
        memberships.objects.exists.return_value = False
        self.module().strip(apps, None)
        self.assertEqual(role.capabilities, ['sales.fiscal.view'])


class _TicketProvider:
    """sendSummary gives a ticket; getStatus answers for whatever RA the database holds."""

    def __init__(self, *, outcome=ProviderOutcome.ACCEPTED, code='0'):
        self.outcome, self.code = outcome, code
        self.sent = 0

    def send_summary(self, *, filename, zip_bytes):
        self.sent += 1
        return SummarySubmissionResult(outcome=SummaryOutcome.TICKET, ticket='1700000000099')

    def get_ticket_status(self, *, ticket):
        void = FiscalVoidCommunication.objects.get(ticket=ticket)
        return _ticket_result(ref_id=void.identifier, outcome=self.outcome, response_code=self.code)


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class _AnnulmentApiBase(Fiscal5aNoteBase):
    def setUp(self):
        super().setUp()
        self.annuller, _ = _p2d_member(self.company, 'annul_ok',
                                       ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue',
                                        'sales.fiscal.annul'])
        self.issuer, _ = _p2d_member(self.company, 'annul_issuer_only',
                                     ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue'])
        self.viewer, _ = _p2d_member(self.company, 'annul_viewer', ['company.view', 'sales.fiscal.view'])

    def api(self, user):
        api = APIClient()
        api.force_authenticate(user=user)
        return api

    def call(self, method, path, body=None, *, user=None, provider=None):
        target = 'store.fiscal_annulment_views.resolve_provider'
        with override_settings(FISCAL_CERT_PEM=self._cert.decode(), FISCAL_KEY_PEM=self._key.decode()), \
                mock.patch(target, return_value=provider or _FakeProvider(_accepted())):
            client = self.api(user or self.annuller)
            url = f'/api/admin/fiscal-annulments/{path}'
            return client.get(url) if method == 'get' else client.post(url, body or {}, format='json')

    def delivered_invoice(self):
        from store.fiscal_void_services import record_grant
        invoice = self._accepted_invoice()
        record_grant(invoice, actor=None, method='pos_print')
        invoice.refresh_from_db()
        return invoice

    def undelivered_invoice(self):
        from store.fiscal_void_services import attest_not_granted
        invoice = self._accepted_invoice()
        attest_not_granted(invoice, actor=self.annuller, reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        invoice.refresh_from_db()
        return invoice

    def body(self, document, **extra):
        """The confirmation as the screen sends it: with what a preview just before showed (review of #512)."""
        from store import fiscal_annulment_services as engine
        body = {'document_id': document.pk, 'intent': rules.INTENT_ANNUL, 'reason': 'VENTA NO REALIZADA',
                'request_key': 'req-1', 'confirm': document.document_id, **extra}
        body.setdefault('expected', engine.expectation(FiscalDocument.objects.get(pk=document.pk), body['intent']))
        return body



@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class AnnulmentApiTest(_AnnulmentApiBase):
    # -- preview ---------------------------------------------------------------------------------

    def test_the_preview_decides_and_writes_nothing(self):
        invoice = self.delivered_invoice()
        res = self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL},
                        user=self.viewer)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.data['mechanism'], res.data['rule'], res.data['note_reason_code']),
                         ('credit_note', 'M8', '01'))
        self.assertIn('entregado', res.data['detail'])
        self.assertEqual(res.data['confirm_with'], invoice.document_id)
        self.assertIn('refund', [c['code'] for c in res.data['consequences']])
        self.assertIn('No devuelve dinero.', res.data['never'])
        self.assertFalse(FiscalAnnulmentRequest.objects.exists())
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())

    def test_an_undelivered_invoice_previews_a_void(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL})
        self.assertEqual((res.data['mechanism'], res.data['rule']), ('ra', 'M7'))

    # -- permissions and scope -------------------------------------------------------------------

    def test_issuing_is_not_annulling(self):
        invoice = self.delivered_invoice()
        self.assertEqual(self.call('post', '', self.body(invoice), user=self.issuer).status_code, 403)
        self.assertFalse(FiscalAnnulmentRequest.objects.exists())

    def test_another_company_sees_nothing(self):
        invoice = self.delivered_invoice()
        other = _p3_company('annul-otra', 'Otra', tax_id='20999999999', legal_name='OTRA SAC')
        outsider, _ = _p2d_member(other, 'annul_outsider',
                                  ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue', 'sales.fiscal.annul'])
        self.assertEqual(self.call('post', '', self.body(invoice), user=outsider).status_code, 404)
        self.assertEqual(self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL},
                                   user=outsider).status_code, 404)
        created = self.call('post', '', self.body(invoice))
        self.assertEqual(self.call('get', f'{created.data["id"]}/', user=outsider).status_code, 404)
        self.assertEqual(self.call('get', '', user=outsider).data['results'], [])

    # -- confirmation ----------------------------------------------------------------------------

    def test_confirmation_and_reason_are_required(self):
        invoice = self.delivered_invoice()
        self.assertEqual(self.call('post', '', self.body(invoice, confirm='F001-999')).status_code, 400)
        self.assertEqual(self.call('post', '', self.body(invoice, reason='')).status_code, 400)
        self.assertEqual(self.call('post', '', self.body(invoice, request_key='')).status_code, 400)
        self.assertFalse(FiscalAnnulmentRequest.objects.exists())

    # -- credit note -----------------------------------------------------------------------------

    def test_a_delivered_invoice_is_annulled_by_a_credit_note_and_nothing_commercial_moves(self):
        invoice = self.delivered_invoice()
        order = Order.objects.get(pk=invoice.order_id)
        movements = StockMovement.objects.count()

        res = self.call('post', '', self.body(invoice))
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['status'], res.data['note_reason_code']),
                         ('credit_note', 'aceptada', '01'))
        self.assertTrue(res.data['is_annulled'])
        note = FiscalDocument.objects.get(pk=res.data['artifact']['id'])
        self.assertEqual((note.original_document_id, note.note_reason_code, note.status),
                         (invoice.pk, '01', FiscalDocumentStatus.ACCEPTED))
        self.assertEqual(note.note_request_key, f'annul-{res.data["id"]}')

        req = FiscalAnnulmentRequest.objects.get(pk=res.data['id'])
        self.assertEqual(req.decision_inputs['granted'], True)
        self.assertEqual(req.decision_inputs['matrix_version'], rules.MATRIX_VERSION)
        self.assertEqual([e.to_status for e in req.events.all()], ['solicitada', 'lista_para_envio', 'aceptada'])
        audit = AdminAuditLog.objects.get(action='fiscal_annulment_requested')
        self.assertEqual(audit.company, self.company)

        self.assertEqual(Order.objects.get(pk=order.pk).status, order.status)
        self.assertFalse(OrderRefund.objects.exists())
        self.assertEqual(StockMovement.objects.count(), movements)

    def test_the_same_key_is_idempotent_and_another_intent_conflicts(self):
        invoice = self.delivered_invoice()
        first = self.call('post', '', self.body(invoice))
        again = self.call('post', '', self.body(invoice))
        self.assertEqual((first.status_code, again.status_code), (201, 200))
        self.assertEqual(first.data['id'], again.data['id'])
        self.assertEqual(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).count(), 1)
        other = self.call('post', '', self.body(invoice, intent=rules.INTENT_FULL_RETURN))
        self.assertEqual(other.status_code, 409)

    def test_no_double_annulment(self):
        invoice = self.delivered_invoice()
        self.call('post', '', self.body(invoice))
        second = self.call('post', '', self.body(invoice, request_key='req-2'))
        self.assertEqual(second.status_code, 201)
        self.assertEqual((second.data['mechanism'], second.data['blocker_code'], second.data['status']),
                         ('blocked', 'already_credited', 'requiere_intervencion'))
        self.assertEqual(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).count(), 1)

    def test_a_transport_error_is_resent_the_same_note_and_never_a_second(self):
        invoice = self.delivered_invoice()
        down = _FakeProvider(ProviderResult(outcome=ProviderOutcome.TRANSPORT_ERROR, safe_message='timeout'))
        res = self.call('post', '', self.body(invoice), provider=down)
        self.assertEqual(res.data['status'], 'lista_para_envio')
        checked = self.call('post', f'{res.data["id"]}/check/')
        self.assertEqual(checked.status_code, 200, checked.content)
        self.assertEqual(checked.data['status'], 'aceptada')
        self.assertEqual(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).count(), 1)

    def test_an_open_request_refuses_a_second_one(self):
        invoice = self.undelivered_invoice()
        first = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(first.data['status'], 'pendiente_respuesta')
        second = self.call('post', '', self.body(invoice, request_key='req-2'), provider=_TicketProvider())
        self.assertEqual(second.status_code, 409)
        self.assertEqual(second.data['existing_id'], first.data['id'])

    # -- void (RA) -------------------------------------------------------------------------------

    def test_an_undelivered_invoice_is_voided_by_ra_and_confirmed_by_its_ticket(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['status']), ('ra', 'pendiente_respuesta'))
        self.assertFalse(res.data['is_annulled'], 'un ticket no es una aceptación')
        checked = self.call('post', f'{res.data["id"]}/check/', provider=_TicketProvider())
        self.assertEqual(checked.data['status'], 'aceptada')
        self.assertTrue(checked.data['is_annulled'])
        from store.fiscal_void_services import is_voided
        self.assertTrue(is_voided(invoice))

    def test_a_rejected_void_closes_the_request_and_frees_the_document(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        rejected = self.call('post', f'{res.data["id"]}/check/',
                             provider=_TicketProvider(outcome=ProviderOutcome.REJECTED, code='2957'))
        self.assertEqual((rejected.data['status'], rejected.data['sunat_code']), ('rechazada', '2957'))
        preview = self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL})
        self.assertNotEqual(preview.data['blocker_code'], 'void_in_progress')

    def test_a_delivery_after_the_preview_never_switches_the_mechanism_silently(self):
        from store.fiscal_void_services import record_grant
        invoice = self.undelivered_invoice()
        with mock.patch('store.fiscal_annulment_services.rules.decide',
                        return_value=rules.Decision('ra', 'M7')):
            FiscalDocument.objects.filter(pk=invoice.pk).update(not_granted_at=None, not_granted_reason='')
            record_grant(FiscalDocument.objects.get(pk=invoice.pk), actor=None, method='pos_print')
            res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['status']), ('ra', 'requiere_intervencion'))
        self.assertIn('OTORGADO', res.data['blocker_detail'])
        self.assertFalse(FiscalVoidCommunication.objects.exists())
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())

    # -- blocked ---------------------------------------------------------------------------------

    def test_a_boleta_is_blocked_with_its_reason_and_nothing_is_emitted(self):
        from store.models import OrderItem
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        order = Order.objects.create(
            company=self.company, customer_name='Rosa Quispe', document_type='dni', document_number='45678912',
            receipt_type='boleta', total=Decimal('118.00'), discount_amount=Decimal('0.00'),
            subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
            tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN', status=Order.Status.PAID, paid=True,
            paid_at=timezone.now(), fulfillment_branch=self.company.default_inventory_branch)
        OrderItem.objects.create(order=order, product=self.product, quantity=1, price=Decimal('118.00'))
        from store.fiscal.testing import self_signed_pem
        from store.fiscal_services import get_or_create_fiscal_document, sign_fiscal_document
        boleta, _ = get_or_create_fiscal_document(order, expected_environment='beta')
        key, cert = self_signed_pem('20100066603')
        boleta = sign_fiscal_document(boleta, key_pem=key, cert_pem=cert)
        self._key, self._cert = key, cert
        res = self.call('post', '', self.body(boleta))
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['status'], res.data['blocker_code']),
                         ('blocked', 'requiere_intervencion', 'inform_first'))
        self.assertEqual(FiscalAnnulmentEvent.objects.filter(request_id=res.data['id']).count(), 1)

    # -- list ------------------------------------------------------------------------------------

    def test_the_list_filters_and_searches(self):
        invoice = self.delivered_invoice()
        created = self.call('post', '', self.body(invoice))
        rows = self.call('get', '?status=aceptada', user=self.viewer).data['results']
        self.assertEqual([r['id'] for r in rows], [created.data['id']])
        self.assertEqual(self.call('get', f'?q={invoice.document_id}', user=self.viewer).data['results'][0]['id'],
                         created.data['id'])
        self.assertEqual(self.call('get', '?mechanism=ra', user=self.viewer).data['results'], [])
        detail = self.call('get', f'{created.data["id"]}/', user=self.viewer)
        self.assertEqual(len(detail.data['events']), 3)

    def test_events_are_append_only(self):
        invoice = self.delivered_invoice()
        created = self.call('post', '', self.body(invoice))
        event = FiscalAnnulmentEvent.objects.filter(request_id=created.data['id']).first()
        with self.assertRaises(ValueError):
            event.save()
        with self.assertRaises(ValueError):
            event.delete()
        with self.assertRaises(ValueError):
            FiscalAnnulmentEvent.objects.filter(pk=event.pk).update(to_status='x')



class _Down:
    """A sender that proves nothing left: the RA stays sendable (SUBMISSION_ERROR)."""

    calls = 0

    def send_summary(self, *, filename, zip_bytes):
        type(self).calls += 1
        return SummarySubmissionResult(outcome=SummaryOutcome.TRANSPORT_ERROR, safe_message='sin conexión')


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class RevalidationAndWithdrawTest(_AnnulmentApiBase):
    """Owner, 2026-12-05, and the review of #507: re-check before signing and sending; nothing stays open forever."""

    def ready_void(self):
        invoice = self.undelivered_invoice()
        _Down.calls = 0
        res = self.call('post', '', self.body(invoice), provider=_Down())
        self.assertEqual((res.data['mechanism'], res.data['status']), ('ra', 'lista_para_envio'), res.data)
        return invoice, res.data['id']

    def grant(self, document):
        from store.fiscal_void_services import record_grant
        FiscalDocument.objects.filter(pk=document.pk).update(not_granted_at=None, not_granted_reason='')
        record_grant(FiscalDocument.objects.get(pk=document.pk), actor=None, method='pos_print')

    def test_a_delivery_after_the_request_stops_the_send_and_asks_for_review(self):
        invoice, pk = self.ready_void()
        self.grant(invoice)
        provider = _TicketProvider()
        res = self.call('post', f'{pk}/check/', provider=provider)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual((res.data['status'], res.data['intervention_code']),
                         ('requiere_intervencion', 'delivery_evidence'))
        self.assertEqual(provider.sent, 0, 'no se transmitió')

    def test_a_delivery_before_signing_stops_the_signature(self):
        from store import fiscal_annulment_services as engine
        from store.fiscal_void_services import create_void_communication
        invoice = self.undelivered_invoice()
        req, _ = engine.create_request(invoice, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='k1', confirm=invoice.document_id, actor=self.annuller,
                                       expected=engine.expectation(invoice, rules.INTENT_ANNUL))
        void = create_void_communication(self.company, targets=[(invoice, 'X')], request_key=engine.artifact_key(req))
        FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(void_communication=void)
        self.grant(invoice)
        req = engine.prepare(req, credentials={'key_pem': self._key, 'cert_pem': self._cert}, actor=self.annuller)
        self.assertEqual((req.status, req.intervention_code), ('requiere_intervencion', 'delivery_evidence'))
        void.refresh_from_db()
        self.assertEqual(void.signed_xml, '', 'no se firmó')

    def test_a_deadline_passed_before_sending_lands_in_review(self):
        invoice, pk = self.ready_void()
        old = timezone.now() - timedelta(days=12)
        FiscalDocument.objects.filter(pk=invoice.pk).update(issued_at=old, cdr_accepted_at=old)
        res = self.call('post', f'{pk}/check/', provider=_TicketProvider())
        self.assertEqual((res.data['status'], res.data['intervention_code']),
                         ('requiere_intervencion', 'deadline_passed'))

    def test_refused_credentials_land_in_a_visible_state(self):
        from rest_framework.response import Response
        invoice = self.delivered_invoice()
        refusal = (None, Response({'detail': 'sin credenciales'}, status=503))
        with mock.patch('store.fiscal_annulment_views.issuing_credentials', return_value=refusal):
            res = self.call('post', '', self.body(invoice))
        self.assertEqual(res.status_code, 503)
        req = FiscalAnnulmentRequest.objects.get()
        self.assertEqual((req.status, req.intervention_code), ('requiere_intervencion', 'credentials_refused'))

    def test_a_stale_send_becomes_uncertain_and_is_never_resent(self):
        invoice, pk = self.ready_void()
        void = FiscalAnnulmentRequest.objects.get(pk=pk).void_communication
        FiscalVoidCommunication.objects.filter(pk=void.pk).update(
            submitting_since=timezone.now() - timedelta(minutes=45))
        provider = _TicketProvider()
        res = self.call('post', f'{pk}/check/', provider=provider)
        self.assertEqual(res.data['status'], 'incierta')
        self.assertEqual(provider.sent, 0)

    def test_withdrawing_a_signed_never_sent_void_frees_the_document(self):
        invoice, pk = self.ready_void()
        void = FiscalAnnulmentRequest.objects.get(pk=pk).void_communication
        res = self.call('post', f'{pk}/withdraw/', {'reason': 'SE ENTREGÓ, CORRESPONDE NOTA'})
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.data['status'], 'descartada')
        self.assertTrue(all(void.lines.values_list('superseded', flat=True)), 'la baja ya no ata el comprobante')
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_annulment_withdrawn', company=self.company)
                        .exists())
        from store.fiscal_void_services import submit_void_communication
        with self.assertRaises(Exception):
            submit_void_communication(FiscalVoidCommunication.objects.get(pk=void.pk), _TicketProvider())
        again = self.call('post', '', self.body(invoice, request_key='req-2'), provider=_TicketProvider())
        self.assertEqual(again.status_code, 201, again.content)
        self.assertNotEqual(again.data['artifact']['identifier'], void.identifier, 'el número de la RA queda gastado')

    def test_withdrawing_a_generated_credit_note_makes_it_dead(self):
        from store import fiscal_annulment_services as engine
        from store.fiscal_note_services import create_fiscal_note, live_full_credit_note, sign_fiscal_note
        invoice = self.delivered_invoice()
        req, _ = engine.create_request(invoice, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='k1', confirm=invoice.document_id, actor=self.annuller,
                                       expected=engine.expectation(invoice, rules.INTENT_ANNUL))
        note, _ = create_fiscal_note(invoice, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='X', request_key=engine.artifact_key(req))
        FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(credit_note=note, status='validacion_pendiente')
        res = self.call('post', f'{req.pk}/withdraw/', {'reason': 'NO CORRESPONDE'})
        self.assertEqual(res.data['status'], 'descartada')
        self.assertIsNone(live_full_credit_note(invoice))
        with self.assertRaises(Exception):
            sign_fiscal_note(FiscalDocument.objects.get(pk=note.pk), key_pem=self._key, cert_pem=self._cert)
        self.assertEqual(self.call('post', '', self.body(invoice, request_key='req-2')).status_code, 201)

    def test_what_may_have_reached_sunat_is_never_withdrawn(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(res.data['status'], 'pendiente_respuesta')
        refused = self.call('post', f'{res.data["id"]}/withdraw/', {'reason': 'YA NO'})
        self.assertEqual(refused.status_code, 409)

    def test_withdrawing_needs_the_capability_and_a_reason(self):
        invoice, pk = self.ready_void()
        self.assertEqual(self.call('post', f'{pk}/withdraw/', {'reason': 'X Y Z'}, user=self.issuer).status_code,
                         403)
        self.assertEqual(self.call('post', f'{pk}/withdraw/', {'reason': ''}).status_code, 400)

    def test_a_debit_note_in_flight_blocks_the_void(self):
        from store.fiscal_note_services import create_fiscal_note
        from store.fiscal_services import FiscalError
        from store.fiscal_void_services import check_void_eligible
        invoice = self.undelivered_invoice()
        create_fiscal_note(invoice, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
                           reason_description='AUMENTO', request_key='nd', taxable_amount=Decimal('10.00'),
                           tax_amount=Decimal('1.80'))
        with self.assertRaises(FiscalError):
            check_void_eligible(invoice)
        preview = self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL})
        self.assertEqual(preview.data['mechanism'], 'credit_note')


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class OldEndpointsInProductionTest(_AnnulmentApiBase):
    """ADR Q8, decided: in production the old `void/` and `credit-notes/` ask `sales.fiscal.annul`; BETA is unchanged."""

    def post_old(self, document, path, body, user):
        with override_settings(FISCAL_CERT_PEM=self._cert.decode(), FISCAL_KEY_PEM=self._key.decode()):
            return self.api(user).post(f'/api/admin/fiscal-documents/{document.pk}/{path}/', body, format='json')

    def test_production_needs_the_annul_capability(self):
        invoice = self.delivered_invoice()
        FiscalDocument.objects.filter(pk=invoice.pk).update(environment='production')
        for path, body in (('credit-notes', {'reason_code': '01', 'reason_description': 'X', 'request_key': 'a'}),
                           ('void', {'reason': 'NO OTORGADA', 'request_key': 'b'}),
                           ('not-granted', {'reason': 'NO SE ENTREGÓ'})):
            with self.subTest(path=path):
                res = self.post_old(invoice, path, body, self.issuer)
                self.assertEqual(res.status_code, 403, res.content)
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())

    def test_beta_is_unchanged(self):
        invoice = self.delivered_invoice()
        res = self.post_old(invoice, 'credit-notes',
                            {'reason_code': '01', 'reason_description': 'X', 'request_key': 'a'}, self.issuer)
        self.assertEqual(res.status_code, 201, res.content)


class ConcurrentAnnulmentTest(TransactionTestCase):
    """Two clicks with the same key give one request; a delivery being recorded stops the void being sent."""

    setUp = Fiscal5aNoteBase.setUp
    _paid_invoice_order = Fiscal5aNoteBase._paid_invoice_order
    _accepted_invoice = Fiscal5aNoteBase._accepted_invoice

    def actor(self):
        return _p2d_member(self.company, 'annul_tx', ['company.view', 'sales.fiscal.view', 'sales.fiscal.annul'])[0]

    def undelivered(self, actor):
        from store.fiscal_void_services import attest_not_granted
        invoice = self._accepted_invoice()
        attest_not_granted(FiscalDocument.objects.get(pk=invoice.pk), actor=actor, reason='NUNCA SE ENTREGÓ')
        return FiscalDocument.objects.get(pk=invoice.pk)

    def test_a_double_click_returns_the_same_request(self):
        if connection.vendor == 'sqlite':
            self.skipTest('PostgreSQL only.')
        from store import fiscal_annulment_services as engine
        actor = self.actor()
        invoice = self.undelivered(actor)
        barrier, results, errors = threading.Barrier(2), [], []
        expected = engine.expectation(invoice, rules.INTENT_ANNUL)

        def click():
            try:
                barrier.wait()
                req, _created = engine.create_request(
                    FiscalDocument.objects.get(pk=invoice.pk), intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                    request_key='same', confirm=invoice.document_id, actor=actor, expected=expected)
                results.append(req.pk)
            except Exception as exc:  # noqa: BLE001 — surfaced below
                errors.append(exc)
            finally:
                connections.close_all()

        threads = [threading.Thread(target=click) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(20)
        self.assertEqual(errors, [])
        self.assertEqual(len(set(results)), 1, results)
        self.assertEqual(FiscalAnnulmentRequest.objects.count(), 1)

    def test_a_delivery_being_recorded_stops_the_send(self):
        if connection.vendor == 'sqlite':
            self.skipTest('PostgreSQL only.')
        from django.db import transaction

        from store import fiscal_annulment_services as engine
        actor = self.actor()
        invoice = self.undelivered(actor)
        req, _ = engine.create_request(invoice, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='k', confirm=invoice.document_id, actor=actor,
                                       expected=engine.expectation(invoice, rules.INTENT_ANNUL))
        req = engine.prepare(req, credentials={'key_pem': self._key, 'cert_pem': self._cert}, actor=actor)
        self.assertEqual(req.status, 'lista_para_envio')
        locked, release, outcome = threading.Event(), threading.Event(), []
        provider = _TicketProvider()

        def deliverer():
            try:
                with transaction.atomic():
                    doc = FiscalDocument.objects.select_for_update().get(pk=invoice.pk)
                    locked.set()
                    release.wait(10)
                    FiscalDocument.objects.filter(pk=doc.pk).update(
                        not_granted_at=None, not_granted_reason='', granted_at=timezone.now(), granted_method='pos_print')
            finally:
                connections.close_all()

        def sender():
            try:
                outcome.append(engine.send(req, provider, actor=actor))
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
        self.assertEqual(provider.sent, 0)
        req.refresh_from_db()
        self.assertEqual((req.status, req.intervention_code), ('requiere_intervencion', 'delivery_evidence'))


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class VerdictAfterInterventionTest(_AnnulmentApiBase):
    """Re-review of #507: a stop for review never hides what SUNAT later said about the artifact."""

    def sent_void(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(res.data['status'], 'pendiente_respuesta')
        return res.data['id']

    def test_an_accepted_verdict_shows_and_the_intervention_stays_in_history(self):
        from store import fiscal_annulment_services as engine
        pk = self.sent_void()
        engine.intervene(FiscalAnnulmentRequest.objects.get(pk=pk), 'delivery_evidence', 'entrega tras el envío')
        res = self.call('post', f'{pk}/check/', provider=_TicketProvider())
        self.assertEqual((res.data['status'], res.data['intervention_code']), ('aceptada', 'delivery_evidence'))
        self.assertIn('requiere_intervencion', [e['to'] for e in res.data['events']])

    def test_a_rejected_verdict_shows_too(self):
        from store import fiscal_annulment_services as engine
        pk = self.sent_void()
        engine.intervene(FiscalAnnulmentRequest.objects.get(pk=pk), 'state_uncertain', 'revisar')
        res = self.call('post', f'{pk}/check/', provider=_TicketProvider(outcome=ProviderOutcome.REJECTED,
                                                                          code='2957'))
        self.assertEqual(res.data['status'], 'rechazada')

    def test_a_non_terminal_artifact_stays_in_review(self):
        from store import fiscal_annulment_services as engine
        pk = self.sent_void()
        engine.intervene(FiscalAnnulmentRequest.objects.get(pk=pk), 'state_uncertain', 'revisar')
        req = engine.sync(FiscalAnnulmentRequest.objects.get(pk=pk))
        self.assertEqual(req.status, 'requiere_intervencion')


class DeliveryImportFallbackTest(SimpleTestCase):
    """The fallback to `granted_at` only covers the module being absent, nothing else (TODO in the code)."""

    def test_absent_module_falls_back_and_another_import_error_propagates(self):
        import sys
        import types

        from store import fiscal_annulment_services as engine
        document = mock.Mock(granted_at=None)
        with mock.patch.dict(sys.modules, {'store.fiscal_delivery': None}):
            self.assertFalse(engine._customer_evidence(document))
        broken = types.ModuleType('store.fiscal_delivery')           # present, but without the function
        with mock.patch.dict(sys.modules, {'store.fiscal_delivery': broken}):
            with self.assertRaises(ImportError):
                engine._customer_evidence(document)


class WithdrawAgainstSendTest(TransactionTestCase):
    """Re-review of #507: a withdraw and a send at once — exactly one wins, never a transmitted RA that was withdrawn."""

    setUp = Fiscal5aNoteBase.setUp
    _paid_invoice_order = Fiscal5aNoteBase._paid_invoice_order
    _accepted_invoice = Fiscal5aNoteBase._accepted_invoice

    def test_exactly_one_wins(self):
        if connection.vendor == 'sqlite':
            self.skipTest('PostgreSQL only.')
        from store import fiscal_annulment_services as engine
        from store.fiscal_void_services import attest_not_granted

        actor = _p2d_member(self.company, 'annul_race', ['company.view', 'sales.fiscal.annul'])[0]
        for round_ in range(3):
            invoice = self._accepted_invoice()
            attest_not_granted(FiscalDocument.objects.get(pk=invoice.pk), actor=actor, reason='NUNCA SE ENTREGÓ')
            invoice = FiscalDocument.objects.get(pk=invoice.pk)
            req, _ = engine.create_request(invoice, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                           request_key=f'k{round_}', confirm=invoice.document_id, actor=actor,
                                           expected=engine.expectation(invoice, rules.INTENT_ANNUL))
            req = engine.prepare(req, credentials={'key_pem': self._key, 'cert_pem': self._cert}, actor=actor)
            self.assertEqual(req.status, 'lista_para_envio')
            barrier, outcome = threading.Barrier(2), {}
            provider = _TicketProvider()

            def withdraw():
                try:
                    barrier.wait()
                    engine.withdraw(FiscalAnnulmentRequest.objects.get(pk=req.pk), reason='YA NO CORRESPONDE',
                                    actor=actor)
                    outcome['withdrawn'] = True
                except Exception as exc:  # noqa: BLE001 — the loser's refusal
                    outcome['withdraw_error'] = exc
                finally:
                    connections.close_all()

            def send():
                try:
                    barrier.wait()
                    engine.send(FiscalAnnulmentRequest.objects.get(pk=req.pk), provider, actor=actor)
                except Exception as exc:  # noqa: BLE001 — the loser's refusal
                    outcome['send_error'] = exc
                finally:
                    connections.close_all()

            threads = [threading.Thread(target=withdraw), threading.Thread(target=send)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(20)
            final = FiscalAnnulmentRequest.objects.get(pk=req.pk)
            with self.subTest(round=round_, outcome=str(outcome), status=final.status, sent=provider.sent):
                self.assertNotEqual(bool(outcome.get('withdrawn')), provider.sent == 1, 'exactamente uno gana')
                self.assertFalse(final.status == 'descartada' and provider.sent, 'nunca una RA enviada y retirada')
