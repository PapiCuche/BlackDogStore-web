"""
FISCAL-ANNUL-01 · PR-3 — what the screen «Anulaciones y ajustes SUNAT» reads from the engine's payload.

The screen computes nothing fiscal: the original document as it stands (customer, amount, date, SUNAT state), the
artifact's own state and files, and which actions the server would accept (`actions`), all come from here. The
date filter of the list is the server's too. Never against SUNAT: every provider is a fake.
"""
from dataclasses import replace
from datetime import timedelta

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from store import fiscal_annulment_rules as rules
from store.models import FiscalAnnulmentRequest, FiscalDocument, FiscalDocumentType, FiscalVoidCommunication
from store.test_fiscal_annulment_engine import BASE, TODAY, _AnnulmentApiBase, _Down, _TicketProvider


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class AnnulmentScreenPayloadTest(_AnnulmentApiBase):
    @staticmethod
    def flags(res):
        return {k: res.data['actions'][k] for k in ('can_check', 'can_withdraw')}

    def test_the_payload_carries_the_original_document_and_the_artifact(self):
        invoice = self.delivered_invoice()
        res = self.call('post', '', self.body(invoice))
        self.assertEqual(res.status_code, 201, res.content)
        original = res.data['document']
        self.assertEqual(original['id'], invoice.pk)
        self.assertEqual(original['order_id'], invoice.order_id)
        self.assertEqual(original['identifier'], invoice.document_id)
        self.assertEqual(original['customer_legal_name'], invoice.customer_legal_name)
        self.assertEqual((original['currency'], original['total']), (invoice.currency, str(invoice.total)))
        self.assertEqual(original['issued_at'], invoice.issued_at)
        self.assertEqual(original['sunat_state']['code'], 'accepted')
        self.assertTrue(original['sunat_state']['label'])
        self.assertEqual((original['has_xml'], original['has_cdr']), (True, True))
        self.assertEqual(res.data['intent_label'], rules.INTENTS[rules.INTENT_ANNUL])

        artifact = res.data['artifact']
        self.assertEqual(artifact['type'], 'credit_note')
        self.assertEqual(artifact['status'], 'accepted')
        self.assertTrue(artifact['status_label'])
        self.assertEqual((artifact['has_xml'], artifact['has_cdr']), (True, True))

    def test_an_accepted_request_offers_no_action(self):
        invoice = self.delivered_invoice()
        res = self.call('post', '', self.body(invoice))
        self.assertEqual(res.data['status'], 'aceptada')
        self.assertEqual(self.flags(res), {'can_check': False, 'can_withdraw': False})

    def test_a_void_never_sent_can_be_checked_and_withdrawn(self):
        invoice = self.undelivered_invoice()
        _Down.calls = 0
        res = self.call('post', '', self.body(invoice), provider=_Down())
        self.assertEqual(res.data['status'], 'lista_para_envio', res.data)
        self.assertEqual(self.flags(res), {'can_check': True, 'can_withdraw': True})
        self.assertEqual(res.data['artifact']['type'], 'ra')
        self.assertTrue(res.data['artifact']['status_label'])

    def test_what_may_have_reached_sunat_is_checked_never_withdrawn(self):
        invoice = self.undelivered_invoice()
        res = self.call('post', '', self.body(invoice), provider=_TicketProvider())
        self.assertEqual(res.data['status'], 'pendiente_respuesta')
        self.assertEqual(self.flags(res), {'can_check': True, 'can_withdraw': False})
        # The flag says what the endpoint does.
        self.assertEqual(self.call('post', f'{res.data["id"]}/withdraw/', {'reason': 'YA NO'}).status_code, 409)

    def test_a_blocked_request_is_closed_nothing_to_check_or_withdraw(self):
        invoice = self.delivered_invoice()
        self.call('post', '', self.body(invoice))
        blocked = self.call('post', '', self.body(invoice, request_key='req-2'))
        self.assertEqual((blocked.data['mechanism'], blocked.data['status']), ('blocked', 'requiere_intervencion'))
        self.assertEqual(self.flags(blocked), {'can_check': False, 'can_withdraw': False})
        refused = self.call('post', f'{blocked.data["id"]}/withdraw/', {'reason': 'REVISADO CON EL CONTADOR'})
        self.assertEqual(refused.status_code, 409)
        self.assertEqual(FiscalAnnulmentRequest.objects.get(pk=blocked.data['id']).status, 'requiere_intervencion')

    def test_a_stop_without_an_artifact_is_closed_too(self):
        invoice = self.undelivered_invoice()
        _Down.calls = 0
        res = self.call('post', '', self.body(invoice), provider=_Down())
        req = FiscalAnnulmentRequest.objects.get(pk=res.data['id'])
        FiscalAnnulmentRequest.objects.filter(pk=req.pk).update(void_communication=None, status='requiere_intervencion',
                                                               intervention_code='credentials_refused')
        detail = self.call('get', f'{req.pk}/')
        self.assertFalse(detail.data['actions']['can_withdraw'])
        self.assertEqual(self.call('post', f'{req.pk}/withdraw/', {'reason': 'YA NO'}).status_code, 409)

    def test_a_withdrawn_request_offers_nothing(self):
        invoice = self.undelivered_invoice()
        _Down.calls = 0
        res = self.call('post', '', self.body(invoice), provider=_Down())
        withdrawn = self.call('post', f'{res.data["id"]}/withdraw/', {'reason': 'REVISADO CON EL CONTADOR'})
        self.assertEqual(withdrawn.status_code, 200, withdrawn.content)
        self.assertEqual(self.flags(withdrawn), {'can_check': False, 'can_withdraw': False})

    def test_the_list_and_the_detail_carry_the_same_payload(self):
        invoice = self.delivered_invoice()
        created = self.call('post', '', self.body(invoice))
        row = self.call('get', '', user=self.viewer).data['results'][0]
        detail = self.call('get', f'{created.data["id"]}/', user=self.viewer).data
        for key in ('document', 'actions', 'intent_label', 'artifact'):
            self.assertEqual(row[key], detail[key], key)

    def test_the_list_filters_by_request_date(self):
        invoice = self.delivered_invoice()
        created = self.call('post', '', self.body(invoice))
        today = timezone.localdate()
        ids = lambda query: [r['id'] for r in self.call('get', query, user=self.viewer).data['results']]  # noqa: E731
        self.assertEqual(ids(f'?date_from={today.isoformat()}&date_to={today.isoformat()}'), [created.data['id']])
        self.assertEqual(ids(f'?date_from={(today + timedelta(days=1)).isoformat()}'), [])
        self.assertEqual(ids(f'?date_to={(today - timedelta(days=1)).isoformat()}'), [])
        # A malformed date is ignored, never a 500.
        self.assertEqual(ids('?date_from=ayer'), [created.data['id']])
        self.assertEqual(FiscalAnnulmentRequest.objects.count(), 1)


class VoidIfAttestedRuleTest(SimpleTestCase):
    """
    «La baja procedería si se declara no otorgado»: decide() again with the attestation, nothing else changed. It is
    never true when delivery evidence exists (an attestation never hides it) or when the void is already possible.
    """

    def test_only_the_missing_attestation_stands_between_the_document_and_a_void(self):
        unattested = replace(BASE, attested_not_granted=False)
        self.assertEqual(rules.decide(unattested).mechanism, 'credit_note')
        self.assertTrue(rules.void_if_attested(unattested))
        # A global discount blocks the note, not the void: the attestation still opens the void.
        self.assertTrue(rules.void_if_attested(replace(unattested, global_discount=True)))
        # An F-series credit note, too.
        self.assertTrue(rules.void_if_attested(replace(unattested, document_type='07', series='FC01')))
        # PR-6: and an informed boleta, whose baja (rc_void) the attestation opens instead of its credit note.
        self.assertTrue(rules.void_if_attested(replace(unattested, document_type='03', series='B001',
                                                       state='reported_by_summary')))

    def test_never_over_evidence_or_when_something_else_forbids_the_void(self):
        unattested = replace(BASE, attested_not_granted=False)
        for changes in ({'granted': True},                                  # delivery evidence
                        {'today': TODAY + timedelta(days=8)},               # past the deadline
                        {'void_deadline': None},
                        {'has_live_note': True},
                        {'state': 'submission_uncertain'},
                        {'intent': rules.INTENT_PARTIAL_RETURN},
                        {'document_type': '03', 'series': 'B001', 'state': 'pending_summary'}):
            with self.subTest(**{k: str(v) for k, v in changes.items()}):
                self.assertFalse(rules.void_if_attested(replace(unattested, **changes)))
        self.assertFalse(rules.void_if_attested(BASE), 'already attested: the void is simply possible')


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class PreviewVoidIfAttestedTest(_AnnulmentApiBase):
    def test_the_preview_says_the_void_would_apply_once_attested(self):
        invoice = self._accepted_invoice()
        body = {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL}
        before = self.call('post', 'preview/', body, user=self.viewer)
        self.assertEqual((before.data['mechanism'], before.data['void_if_attested']), ('credit_note', True))

        attested = self.api(self.annuller).post(f'/api/admin/fiscal-documents/{invoice.pk}/not-granted/',
                                                {'reason': 'SE EMITIÓ POR ERROR, NO SE ENTREGÓ'}, format='json')
        self.assertEqual(attested.status_code, 200, attested.content)
        after = self.call('post', 'preview/', body, user=self.viewer)
        self.assertEqual((after.data['mechanism'], after.data['void_if_attested']), ('ra', False))

    def test_delivery_evidence_offers_no_attestation_and_the_endpoint_refuses_it(self):
        invoice = self.delivered_invoice()
        preview = self.call('post', 'preview/', {'document_id': invoice.pk, 'intent': rules.INTENT_ANNUL})
        self.assertEqual((preview.data['mechanism'], preview.data['void_if_attested']), ('credit_note', False))
        refused = self.api(self.annuller).post(f'/api/admin/fiscal-documents/{invoice.pk}/not-granted/',
                                               {'reason': 'NO SE ENTREGÓ'}, format='json')
        self.assertEqual(refused.status_code, 400)
        self.assertIn('OTORGADO', refused.data['detail'])


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class DecisionChangedTest(_AnnulmentApiBase):
    """
    Review of #512 (HIGH): the confirmation carries what the person SAW (mechanism, rule, matrix version). The server
    decides again under the document's lock; if the fresh decision differs, 409 `decision_changed` with the new
    preview, and nothing is created, numbered or sent.
    """

    def raw_body(self, document, preview, **extra):
        body = {'document_id': document.pk, 'intent': rules.INTENT_ANNUL, 'reason': 'VENTA NO REALIZADA',
                'request_key': 'req-1', 'confirm': document.document_id,
                'expected': {'mechanism': preview['mechanism'], 'rule': preview['rule'],
                             'matrix_version': preview['matrix_version']}}
        body.update(extra)
        return body

    def preview(self, document):
        res = self.call('post', 'preview/', {'document_id': document.pk, 'intent': rules.INTENT_ANNUL})
        self.assertEqual(res.status_code, 200, res.content)
        return res.data

    def assert_nothing_emitted(self):
        self.assertFalse(FiscalAnnulmentRequest.objects.exists())
        self.assertFalse(FiscalVoidCommunication.objects.exists())
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())

    def test_the_deadline_passed_between_preview_and_confirmation(self):
        invoice = self.undelivered_invoice()
        seen = self.preview(invoice)
        self.assertEqual((seen['mechanism'], seen['rule']), ('ra', 'M7'))
        old = timezone.now() - timedelta(days=10)
        FiscalDocument.objects.filter(pk=invoice.pk).update(issued_at=old, cdr_accepted_at=old)
        res = self.call('post', '', self.raw_body(invoice, seen), provider=_TicketProvider())
        self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual(res.data['code'], 'decision_changed')
        self.assertEqual((res.data['preview']['mechanism'], res.data['preview']['rule']), ('credit_note', 'M8'))
        self.assert_nothing_emitted()

    def test_an_attestation_recorded_between_preview_and_confirmation(self):
        invoice = self._accepted_invoice()
        seen = self.preview(invoice)
        self.assertEqual(seen['mechanism'], 'credit_note')
        attested = self.api(self.annuller).post(f'/api/admin/fiscal-documents/{invoice.pk}/not-granted/',
                                                {'reason': 'NO SE ENTREGÓ'}, format='json')
        self.assertEqual(attested.status_code, 200, attested.content)
        res = self.call('post', '', self.raw_body(invoice, seen))
        self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual((res.data['code'], res.data['preview']['mechanism']), ('decision_changed', 'ra'))
        self.assert_nothing_emitted()

    def test_another_matrix_version_is_a_changed_decision(self):
        invoice = self.delivered_invoice()
        seen = {**self.preview(invoice), 'matrix_version': '2000-01-01.0'}
        self.assertEqual(self.call('post', '', self.raw_body(invoice, seen)).status_code, 409)
        self.assert_nothing_emitted()

    def test_a_matching_expectation_is_created(self):
        invoice = self.delivered_invoice()
        res = self.call('post', '', self.raw_body(invoice, self.preview(invoice)))
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['status']), ('credit_note', 'aceptada'))

    def test_without_an_expectation_nothing_is_created(self):
        invoice = self.delivered_invoice()
        body = self.raw_body(invoice, self.preview(invoice))
        del body['expected']
        res = self.call('post', '', body)
        self.assertEqual(res.status_code, 400, res.content)
        self.assert_nothing_emitted()


@override_settings(FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
                   FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos')
class CanAttestTest(_AnnulmentApiBase):
    """Review of #512 (MEDIUM): the screen offers «no entregado» only to whoever `not-granted/` would accept."""

    def attest_status(self, user, document):
        return self.api(user).post(f'/api/admin/fiscal-documents/{document.pk}/not-granted/',
                                   {'reason': 'NO SE ENTREGÓ'}, format='json').status_code

    def can_attest(self, user, document):
        res = self.call('post', 'preview/', {'document_id': document.pk, 'intent': rules.INTENT_ANNUL}, user=user)
        self.assertEqual(res.status_code, 200, res.content)
        return res.data['can_attest']

    def test_beta_needs_the_issue_capability(self):
        invoice = self._accepted_invoice()
        self.assertFalse(self.can_attest(self.viewer, invoice))
        self.assertEqual(self.attest_status(self.viewer, invoice), 403)
        self.assertTrue(self.can_attest(self.issuer, invoice))
        self.assertTrue(self.can_attest(self.annuller, invoice))

    def test_production_needs_the_annul_capability_too(self):
        invoice = self._accepted_invoice()
        FiscalDocument.objects.filter(pk=invoice.pk).update(environment='production')
        self.assertFalse(self.can_attest(self.issuer, invoice))
        self.assertEqual(self.attest_status(self.issuer, invoice), 403)
        self.assertTrue(self.can_attest(self.annuller, invoice))

    def test_the_request_actions_carry_it_for_the_caller(self):
        invoice = self.delivered_invoice()
        created = self.call('post', '', self.body(invoice))
        pk = created.data['id']
        self.assertTrue(self.call('get', f'{pk}/', user=self.annuller).data['actions']['can_attest'])
        self.assertFalse(self.call('get', f'{pk}/', user=self.viewer).data['actions']['can_attest'])
        self.assertFalse(self.call('get', '', user=self.viewer).data['results'][0]['actions']['can_attest'])
