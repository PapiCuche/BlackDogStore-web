"""
FISCAL-ANNUL-01 · PR-6 — the credit note (and debit note) of a boleta, informed by the daily summary.

A note whose original is a boleta carries a B series (validation 2399: «el tipo de documento modificado por la Nota
de credito debe ser boleta electronica») and is never sent alone (`sendBill`): it goes in the Resumen Diario as its
own line, condition 1, with `cac:BillingReference` to the boleta it modifies (Guía del Resumen Diario, campos 15–17;
validations 2524/2583 and 2582). Pinned here:

- the matrix: an informed boleta that was delivered, has no attestation or is past the baja deadline gets the credit
  note (M16) instead of a block; the baja still wins when it is possible; a missing note series blocks with its own
  code (`boleta_note_series_missing`);
- the note service: only on a boleta informed by an ACCEPTED summary (2989) and not being voided (2990), with the
  guards of PR-1 (reasons 01/02/06, one live full note, key required) and nothing spent on a refusal;
- the summary: the day's summary carries the note with its reference, never a condition-3 line, and a note whose
  boleta is not settled waits; the structure check refuses a note line without a reference and a boleta line with one;
- the scheduled run informs it, a rejection is not resent by the machine, the request follows the summary
  («aceptada» only when it is accepted), and the internal copy goes on acceptance;
- companies stay apart, and the races (a note against a baja, two generations) leave one winner.

No test talks to SUNAT: every provider is a fake.
"""
import threading
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.db import connection, connections
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from lxml import etree
from rest_framework.test import APIClient

import store.test_fiscal_daily_summary_command as manual
import store.test_fiscal_mail_copy as mailcopy
from store import fiscal_annulment_rules as rules
from store.fiscal_services import FiscalError
from store.fiscal.provider import ProviderOutcome, TicketStatus
from store.fiscal_summary_services import (
    create_void_summary, generate_and_sign_daily_summaries, generate_daily_summaries, poll_daily_summary,
    select_eligible_boletas, select_eligible_notes, submit_daily_summary, summary_kind,
)
from store.models import (
    FiscalAnnulmentRequest, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalDocumentStatus,
    FiscalDocumentType, FiscalEnvironment, FiscalSeries, FiscalSummaryStatus, Order, OrderItem,
)
from store.test_fiscal_boleta_void import BASE, _Boletas
from store.test_fiscal_daily_summary_auto import _run_auto, _Sunat
from store.tests import _c1_product, _c1_stock, _p2d_member, _p3_company, _ticket_result

KEY, CERT = manual.KEY, manual.CERT
CREDENTIALS = {'key_pem': KEY, 'cert_pem': CERT}
NS = {'cac': 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2',
      'cbc': 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2',
      'sac': 'urn:sunat:names:specification:ubl:peru:schema:xsd:SunatAggregateComponents-1'}

#: A boleta handed over at the counter: informed, delivered, no attestation.
DELIVERED = replace(BASE, granted=True, attested_not_granted=False)


# --- the matrix ----------------------------------------------------------------------------------------------------

class BoletaNoteMatrixTest(SimpleTestCase):
    def decide(self, **changes):
        return rules.decide(replace(DELIVERED, **changes))

    def test_a_delivered_informed_boleta_gets_the_credit_note(self):
        for intent, reason in ((rules.INTENT_ANNUL, '01'), (rules.INTENT_WRONG_RUC, '02'),
                               (rules.INTENT_FULL_RETURN, '06')):
            decision = self.decide(intent=intent)
            self.assertEqual((decision.mechanism, decision.rule, decision.note_reason_code),
                             ('credit_note', 'M16', reason), decision)
            self.assertIn('resumen diario', decision.detail)

    def test_no_attestation_a_passed_deadline_or_a_live_note_also_route_to_it(self):
        for changes in ({'granted': False}, {'granted': False, 'attested_not_granted': True,
                                             'today': BASE.today + timedelta(days=8)},
                        {'granted': False, 'attested_not_granted': True, 'void_deadline': None},
                        {'granted': False, 'attested_not_granted': True, 'has_live_note': True}):
            with self.subTest(**{k: str(v) for k, v in changes.items()}):
                self.assertEqual(self.decide(**changes).mechanism, 'credit_note')

    def test_the_baja_still_wins_when_it_is_possible(self):
        decision = self.decide(granted=False, attested_not_granted=True)
        self.assertEqual((decision.mechanism, decision.rule), ('rc_void', 'M15'))

    def test_what_still_blocks(self):
        cases = (
            ({'live_credit_note': 'BC01-1'}, 'already_credited'),
            ({'live_credit_note': 'BC01-1', 'live_credit_note_unsigned': True}, 'credit_note_pending_signature'),
            ({'global_discount': True}, 'nc_global_discount_pending'),
            ({'note_series_ready': False}, 'boleta_note_series_missing'),
            ({'state': 'pending_summary'}, 'inform_first'),
            ({'state': 'summary_sent'}, 'state_uncertain'),
            ({'intent': rules.INTENT_PARTIAL_RETURN}, 'partial_credit_note_pending'),
            ({'document_type': '07', 'series': 'BC01'}, 'boleta_note_pending'),     # M17: a note's own reversal
        )
        for changes, code in cases:
            with self.subTest(code=code):
                decision = self.decide(**changes)
                self.assertEqual((decision.mechanism, decision.blocker_code), ('blocked', code), decision)
        self.assertIn('no configurada', self.decide(note_series_ready=False).detail)

    def test_the_attestation_is_offered_when_it_would_open_the_baja(self):
        self.assertTrue(rules.void_if_attested(replace(DELIVERED, granted=False)))
        self.assertFalse(rules.void_if_attested(DELIVERED))                      # evidence: never


# --- the summary line's structure ------------------------------------------------------------------------------

class SummaryStructureTest(SimpleTestCase):
    def line(self, **changes):
        from store.fiscal.summary import SummaryLine
        fields = dict(line_id=1, document_type='07', document_id='BC01-1', customer_doc_type='1',
                      customer_doc_number='45678912', condition_code='1', total=Decimal('118.00'),
                      taxable_amount=Decimal('100.00'), exempt_amount=Decimal('0.00'),
                      unaffected_amount=Decimal('0.00'), tax_amount=Decimal('18.00'), tax_percent=Decimal('18.00'),
                      reference_id='B001-7', reference_type='03')
        fields.update(changes)
        return SummaryLine(**fields)

    def data(self, *lines):
        from store.fiscal.summary import SummaryData
        return SummaryData(identifier='RC-20261206-1', issue_date=date(2026, 12, 6), reference_date=date(2026, 12, 6),
                           supplier_ruc=manual.RUC, supplier_name='EMPRESA FDS SAC', lines=lines)

    def test_a_note_line_carries_the_boleta_it_modifies_before_its_status(self):
        from store.fiscal.summary import build_summary_xml, validate_summary_structure
        xml = build_summary_xml(self.data(self.line()))
        validate_summary_structure(xml)
        line = etree.fromstring(xml).find('sac:SummaryDocumentsLine', NS)
        tags = [etree.QName(child).localname for child in line]
        self.assertLess(tags.index('AccountingCustomerParty'), tags.index('BillingReference'))
        self.assertLess(tags.index('BillingReference'), tags.index('Status'))
        self.assertEqual(line.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID', namespaces=NS),
                         'B001-7')
        self.assertEqual(line.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:DocumentTypeCode',
                                       namespaces=NS), '03')

    def test_a_note_without_its_reference_and_a_boleta_with_one_are_refused(self):
        from store.fiscal.summary import SummaryStructureError, build_summary_xml, validate_summary_structure
        with self.assertRaises(ValueError):                                     # 2524/2583
            build_summary_xml(self.data(self.line(reference_id='', reference_type='')))
        with self.assertRaises(ValueError):                                     # 2582
            build_summary_xml(self.data(self.line(document_type='03', document_id='B001-8')))
        with self.assertRaises(ValueError):                                     # a note modifies a boleta (03)
            build_summary_xml(self.data(self.line(reference_type='01')))
        xml = build_summary_xml(self.data(self.line()))
        root = etree.fromstring(xml)
        reference = root.find('sac:SummaryDocumentsLine/cac:BillingReference', NS)
        reference.getparent().remove(reference)
        with self.assertRaises(SummaryStructureError):
            validate_summary_structure(etree.tostring(root))


# --- with the database -----------------------------------------------------------------------------------------

def _notes_setup(case):
    case.product = _c1_product(case.company, 'Articulo Boleta', '118.00')
    _c1_stock(case.company.default_inventory_branch, case.product, 50)
    case.nc_series = FiscalSeries.objects.create(
        company=case.company, document_type=FiscalDocumentType.CREDIT_NOTE, series='BC01')
    case.nd_series = FiscalSeries.objects.create(
        company=case.company, document_type=FiscalDocumentType.DEBIT_NOTE, series='BD01')
    case.annuller, _ = _p2d_member(
        case.company, 'fds_anulador', ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue',
                                       'sales.fiscal.annul'])


class _Notes(_Boletas):
    """Real boletas (issued and signed by the services), so their credit note mirrors real lines."""

    def setUp(self):
        super().setUp()
        _notes_setup(self)

    def real_boleta(self, *, anonymous=False):
        from store.fiscal_services import get_or_create_fiscal_document, sign_fiscal_document
        order = Order.objects.create(
            company=self.company, customer_name='' if anonymous else 'ROSA QUISPE',
            document_type='' if anonymous else Order.DocumentType.DNI,
            document_number='' if anonymous else manual.CUSTOMER_DNI,
            receipt_type=Order.ReceiptType.BOLETA, total=Decimal('118.00'), discount_amount=Decimal('0.00'),
            subtotal_amount=Decimal('118.00'), taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
            tax_rate=Decimal('0.18'), tax_treatment='taxed', currency='PEN', status=Order.Status.PAID,
            paid=True, paid_at=timezone.now(), fulfillment_branch=self.company.default_inventory_branch)
        OrderItem.objects.create(order=order, product=self.product, quantity=1, price=Decimal('118.00'))
        document, _ = get_or_create_fiscal_document(order, expected_environment='beta')
        return sign_fiscal_document(document, key_pem=KEY, cert_pem=CERT, queue_print=False)

    def settled(self, *, anonymous=False):
        """A real boleta of today, informed by an ACCEPTED summary."""
        boleta = self.real_boleta(anonymous=anonymous)
        sunat = _Sunat()
        for summary in generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA,
                                                         key_pem=KEY, cert_pem=CERT):
            submit_daily_summary(summary, sunat)
            poll_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), sunat)
        self.assertEqual(FiscalDailySummaryDocument.objects.get(document=boleta, superseded=False).summary.status,
                         FiscalSummaryStatus.ACCEPTED)
        return FiscalDocument.objects.get(pk=boleta.pk)

    def credit_note(self, boleta, *, key='nc-1', reason='01', sign=True):
        from store.fiscal_note_services import create_fiscal_note, sign_fiscal_note
        note, _ = create_fiscal_note(boleta, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code=reason,
                                     reason_description='ANULACION DE LA OPERACION', request_key=key)
        return sign_fiscal_note(note, key_pem=KEY, cert_pem=CERT) if sign else note

    def delivered(self, boleta):
        from store import fiscal_delivery as delivery
        delivery.record_customer_event(boleta, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        return FiscalDocument.objects.get(pk=boleta.pk)

    def request(self, boleta, *, key='req-1', intent=rules.INTENT_ANNUL):
        from store import fiscal_annulment_services as engine
        req, _ = engine.create_request(boleta, intent=intent, reason='DEVOLUCION EN TIENDA', request_key=key,
                                       confirm=boleta.document_id, actor=self.annuller,
                                       expected=engine.expectation(boleta, intent))
        return req

    def prepared(self, boleta=None, **kwargs):
        from store import fiscal_annulment_services as engine
        boleta = boleta or self.delivered(self.settled())
        req = engine.prepare(self.request(boleta, **kwargs), credentials=CREDENTIALS, actor=self.annuller)
        self.assertEqual(req.status, 'lista_para_envio', req.blocker_detail)
        return FiscalAnnulmentRequest.objects.select_related('credit_note', 'document').get(pk=req.pk)

    def auto(self, provider):
        return _run_auto('--include-beta', '--company', self.company.slug, provider=provider)

    def request_now(self, req):
        return FiscalAnnulmentRequest.objects.get(pk=req.pk)


class BoletaNoteServiceTest(_Notes):
    def test_a_credit_note_of_an_informed_boleta_is_b_series_and_references_it(self):
        from store.fiscal import schema
        boleta = self.settled()
        note = self.credit_note(boleta)
        self.assertEqual((note.series, note.status, note.original_document_id),
                         ('BC01', FiscalDocumentStatus.SIGNED, boleta.pk))
        schema.validate_credit_note(note.signed_xml.encode('utf-8'))
        root = etree.fromstring(note.signed_xml.encode('utf-8'))
        self.assertEqual(root.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID', namespaces=NS),
                         boleta.document_id)
        self.assertEqual(root.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:DocumentTypeCode',
                                       namespaces=NS), '03')
        self.assertEqual(note.total, boleta.total)

    def test_a_boleta_not_informed_by_an_accepted_summary_gets_none_and_spends_nothing(self):
        boleta = self.real_boleta()
        with self.assertRaisesMessage(FiscalError, 'resumen diario aceptado'):
            self.credit_note(boleta)
        generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA, key_pem=KEY,
                                          cert_pem=CERT)                       # informed, not accepted yet
        with self.assertRaisesMessage(FiscalError, 'resumen diario aceptado'):
            self.credit_note(FiscalDocument.objects.get(pk=boleta.pk))
        self.assertFalse(FiscalDocument.objects.filter(original_document=boleta).exists())
        self.nc_series.refresh_from_db()
        self.assertEqual(self.nc_series.next_number, 1)

    def test_a_boleta_being_voided_gets_none(self):
        boleta = self.settled()
        create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        with self.assertRaisesMessage(FiscalError, 'baja'):
            self.credit_note(FiscalDocument.objects.get(pk=boleta.pk))
        self.assertFalse(FiscalDocument.objects.filter(original_document=boleta).exists())

    def test_the_guards_of_pr1_hold(self):
        from store.fiscal_note_services import FullCreditNoteExists, create_fiscal_note
        boleta = self.settled()
        with self.assertRaisesMessage(FiscalError, 'Motivo 03'):
            self.credit_note(boleta, reason='03')
        with self.assertRaisesMessage(FiscalError, 'request_key'):
            create_fiscal_note(boleta, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                               reason_description='x', request_key='')
        self.credit_note(boleta)
        with self.assertRaises(FullCreditNoteExists):
            self.credit_note(boleta, key='nc-2')
        self.assertEqual(FiscalDocument.objects.filter(original_document=boleta).count(), 1)

    def test_a_debit_note_on_a_boleta(self):
        from store.fiscal import schema
        from store.fiscal_note_services import create_fiscal_note, sign_fiscal_note
        boleta = self.settled()
        note, _ = create_fiscal_note(boleta, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
                                     reason_description='AUMENTO EN EL VALOR', request_key='nd-1',
                                     taxable_amount=Decimal('10.00'), tax_amount=Decimal('1.80'))
        note = sign_fiscal_note(note, key_pem=KEY, cert_pem=CERT)
        self.assertEqual((note.series, note.total), ('BD01', Decimal('11.80')))
        schema.validate_debit_note(note.signed_xml.encode('utf-8'))

    def test_an_anonymous_customer(self):
        from store.fiscal import schema
        note = self.credit_note(self.settled(anonymous=True))
        schema.validate_credit_note(note.signed_xml.encode('utf-8'))

    def test_a_missing_series_is_named_and_spends_nothing(self):
        from store.fiscal_config import FiscalNoteSeriesMissing
        boleta = self.settled()
        FiscalSeries.objects.filter(pk=self.nc_series.pk).update(is_active=False)
        with self.assertRaises(FiscalNoteSeriesMissing) as caught:
            self.credit_note(boleta)
        self.assertEqual(caught.exception.code, 'boleta_note_series_missing')
        self.assertIn('serie de nota de crédito de boleta no configurada', str(caught.exception).lower())
        self.assertFalse(FiscalDocument.objects.filter(original_document=boleta).exists())

    def test_the_individual_channel_refuses_it(self):
        from store.fiscal_services import submit_fiscal_document
        note = self.credit_note(self.settled())
        provider = mock.Mock()
        with self.assertRaisesMessage(FiscalError, 'Resumen Diario'):
            submit_fiscal_document(note, provider)
        provider.assert_not_called()
        self.assertEqual(provider.method_calls, [])


class SummaryInclusionTest(_Notes):
    def test_the_notes_go_in_their_own_summary_with_their_reference(self):
        boleta = self.settled()
        note = self.credit_note(boleta)
        other = self.real_boleta()
        self.assertEqual([d.pk for d in select_eligible_boletas(self.company, self.today, FiscalEnvironment.BETA)],
                         [other.pk])
        self.assertEqual([d.pk for d in select_eligible_notes(self.company, self.today, FiscalEnvironment.BETA)],
                         [note.pk])
        boletas, notes = generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA,
                                                           key_pem=KEY, cert_pem=CERT)
        self.assertEqual(list(boletas.lines.values_list('document_id', flat=True)), [other.pk])
        self.assertEqual(list(notes.lines.values_list('document_id', flat=True)), [note.pk])
        self.assertEqual((summary_kind(boletas), summary_kind(notes)), ('boletas', 'notas'))
        self.assertNotEqual(boletas.identifier, notes.identifier)           # one RC number each
        self.assertEqual(notes.lines.get().condition_code, '1')
        xml = etree.fromstring(notes.signed_xml.encode('utf-8'))
        [node] = xml.findall('sac:SummaryDocumentsLine', NS)
        self.assertEqual(node.findtext('cbc:DocumentTypeCode', namespaces=NS), '07')
        self.assertEqual(node.findtext('cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID', namespaces=NS),
                         boleta.document_id)
        self.assertEqual(node.findtext('cac:Status/cbc:ConditionCode', namespaces=NS), '1')
        plain = etree.fromstring(boletas.signed_xml.encode('utf-8')).find('sac:SummaryDocumentsLine', NS)
        self.assertIsNone(plain.find('cac:BillingReference', NS))

    def test_a_note_whose_boleta_is_not_settled_waits(self):
        boleta = self.settled()
        note = self.credit_note(boleta)
        line = FiscalDailySummaryDocument.objects.get(document=boleta, superseded=False)
        FiscalDailySummary.objects.filter(pk=line.summary_id).update(status=FiscalSummaryStatus.SUBMITTED)
        self.assertEqual(select_eligible_notes(self.company, self.today, FiscalEnvironment.BETA), [])
        self.assertNotIn(note.pk, [d.pk for d in select_eligible_boletas(self.company, self.today,
                                                                          FiscalEnvironment.BETA)])

    def test_a_note_whose_boleta_is_being_voided_waits(self):
        boleta = self.settled()
        note = self.credit_note(boleta)
        # Built by hand: the services refuse a baja over a live note. The selection refuses it too (2990).
        void = FiscalDailySummary.objects.create(
            company=self.company, identifier='RC-20261206-90', correlativo=90, reference_date=self.today,
            issue_date=self.today, environment=FiscalEnvironment.BETA, status=FiscalSummaryStatus.SIGNED)
        FiscalDailySummaryDocument.objects.create(summary=void, document=boleta, line_id=1, condition_code='3')
        self.assertEqual(select_eligible_notes(self.company, self.today, FiscalEnvironment.BETA), [])
        self.assertNotIn(note.pk, [d.pk for d in select_eligible_boletas(self.company, self.today,
                                                                          FiscalEnvironment.BETA)])

    def test_a_days_summary_never_carries_a_condition_3_line(self):
        voided = self.attest(self.settled())
        _req, void_summary = self.owned_void(voided)
        self.credit_note(self.settled())
        self.real_boleta()
        summaries = generate_daily_summaries(self.company, self.today, FiscalEnvironment.BETA)
        codes = set(FiscalDailySummaryDocument.objects.filter(summary__in=summaries)
                    .values_list('condition_code', flat=True))
        self.assertEqual(codes, {'1'})
        self.assertEqual(list(void_summary.lines.values_list('condition_code', flat=True)), ['3'])

    def test_a_note_is_reported_once(self):
        note = self.credit_note(self.settled())
        generate_daily_summaries(self.company, self.today, FiscalEnvironment.BETA)
        with self.assertRaises(FiscalError):
            generate_daily_summaries(self.company, self.today, FiscalEnvironment.BETA)
        self.assertEqual(FiscalDailySummaryDocument.objects.filter(document=note, superseded=False).count(), 1)


class ScheduledRunTest(_Notes):
    def test_the_engine_prepares_the_note_and_sends_nothing_alone(self):
        from store import fiscal_annulment_services as engine
        req = self.prepared()
        self.assertEqual((req.mechanism, req.decision_rule, req.credit_note.series),
                         ('credit_note', 'M16', 'BC01'))
        provider = mock.Mock(spec=[])                                           # no attribute may be touched
        req = engine.send(req, provider, actor=self.annuller)
        self.assertEqual(req.status, 'lista_para_envio')
        self.assertEqual(provider.mock_calls, [])

    def test_the_scheduled_run_informs_it_and_the_request_is_accepted(self):
        from store.accounting.fiscal_states import state
        req = self.prepared()
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 0, output)
        line = FiscalDailySummaryDocument.objects.get(document=req.credit_note, superseded=False)
        self.assertEqual(line.summary.status, FiscalSummaryStatus.ACCEPTED)
        self.assertEqual(state(FiscalDocument.objects.get(pk=req.credit_note_id))['code'], 'reported_by_summary')
        req = self.request_now(req)
        self.assertEqual((req.status, req.closed_at is not None), ('aceptada', True))

    def test_while_the_summary_travels_the_request_waits_and_a_poll_settles_it(self):
        from store import fiscal_annulment_services as engine
        req = self.prepared()
        self.auto(_Sunat(mode='processing'))
        req = engine.sync(self.request_now(req))
        self.assertEqual(req.status, 'pendiente_respuesta')
        req = engine.poll(req, _Sunat(), actor=self.annuller)
        self.assertEqual(req.status, 'aceptada')

    def test_a_rejection_rejects_the_request_and_the_machine_does_not_resend(self):
        from store.accounting.fiscal_states import state
        req = self.prepared()
        rc, output = self.auto(_Sunat(mode='reject'))
        self.assertEqual(rc, 2, output)
        req = self.request_now(req)
        self.assertEqual((req.status, req.sunat_code), ('rechazada', '2283'))
        self.assertEqual(state(FiscalDocument.objects.get(pk=req.credit_note_id))['code'],
                         'pending_summary_after_rejection')
        before = FiscalDailySummary.objects.count()
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 2, output)
        self.assertEqual(FiscalDailySummary.objects.count(), before)
        self.assertIn('RECHAZADO', output)

    def test_the_payload_names_the_summary_that_carries_it(self):
        from store import fiscal_annulment_services as engine
        req = self.prepared()
        self.assertIsNone(engine.payload(self.request_now(req))['artifact']['summary'])
        self.auto(_Sunat())
        artifact = engine.payload(FiscalAnnulmentRequest.objects.select_related(
            'credit_note', 'document').get(pk=req.pk))['artifact']
        summary = FiscalDailySummaryDocument.objects.get(document=req.credit_note_id).summary
        self.assertEqual((artifact['type'], artifact['identifier']), ('credit_note', 'BC01-1'))
        self.assertEqual(artifact['summary']['identifier'], summary.identifier)
        self.assertEqual(artifact['summary']['status'], 'accepted')

    def test_check_from_the_screen_resolves_no_sender_for_a_ready_note(self):
        req = self.prepared()
        client = APIClient()
        client.force_authenticate(user=self.annuller)
        with mock.patch('store.fiscal_annulment_views.resolve_provider', side_effect=AssertionError('no')):
            res = client.post(f'/api/admin/fiscal-annulments/{req.pk}/check/')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['status'], 'lista_para_envio')


class EngineTest(_Notes):
    def test_the_preview_names_the_mechanism_and_the_summary(self):
        from store import fiscal_annulment_services as engine
        boleta = self.delivered(self.settled())
        seen = engine.preview(boleta, intent=rules.INTENT_FULL_RETURN)
        self.assertEqual((seen['mechanism'], seen['rule'], seen['note_reason_code']), ('credit_note', 'M16', '06'))
        self.assertEqual(seen['mechanism_label'], 'Nota de crédito de boleta (resumen diario)')
        self.assertTrue(seen['via_summary'])
        self.assertIn('resumen diario', seen['emits'])
        self.assertIn('BC01', seen['emits'])
        factura_like = engine.preview(boleta, intent=rules.INTENT_PARTIAL_RETURN)
        self.assertFalse(factura_like['via_summary'])

    def test_a_missing_series_blocks_with_its_code(self):
        from store import fiscal_annulment_services as engine
        boleta = self.delivered(self.settled())
        self.nc_series.delete()
        seen = engine.preview(boleta, intent=rules.INTENT_ANNUL)
        self.assertEqual((seen['mechanism'], seen['blocker_code']), ('blocked', 'boleta_note_series_missing'))
        req = self.request(boleta)
        self.assertEqual((req.status, req.blocker_code), ('requiere_intervencion', 'boleta_note_series_missing'))
        self.assertFalse(FiscalDocument.objects.filter(original_document=boleta).exists())

    def test_a_series_removed_after_the_request_stops_it_for_review(self):
        from store import fiscal_annulment_services as engine
        boleta = self.delivered(self.settled())
        req = self.request(boleta)
        FiscalSeries.objects.filter(pk=self.nc_series.pk).update(is_active=False)
        req = engine.prepare(req, credentials=CREDENTIALS, actor=self.annuller)
        self.assertEqual((req.status, req.intervention_code), ('requiere_intervencion', 'boleta_note_series_missing'))
        self.assertFalse(FiscalDocument.objects.filter(original_document=boleta).exists())

    def test_an_unsigned_note_is_withdrawn_like_a_facturas(self):
        from store import fiscal_annulment_services as engine
        boleta = self.delivered(self.settled())
        req = self.request(boleta)
        with mock.patch('store.fiscal_note_services.sign_fiscal_note', side_effect=FiscalError('firma caída')):
            req = engine.prepare(req, credentials=CREDENTIALS, actor=self.annuller)
        req = self.request_now(req)
        self.assertIsNotNone(req.credit_note_id)
        req = engine.withdraw(req, reason='YA NO', actor=self.annuller)
        self.assertEqual(req.status, 'descartada')
        self.assertNotIn(req.credit_note_id, [d.pk for d in select_eligible_notes(
            self.company, self.today, FiscalEnvironment.BETA)])


class MailCopyTest(mailcopy.Base):
    """FISCAL-MAIL-COPY: the note of a boleta is copied once the summary carrying it is accepted, in production."""

    def boleta_note(self):
        boleta = self.signed(receipt='boleta')
        self.accept_summary(self.summary(boleta))
        series, _ = FiscalSeries.objects.get_or_create(company=self.company, document_type='07', series='BC01')
        fields = {f.name: getattr(boleta, f.name) for f in FiscalDocument._meta.concrete_fields
                  if f.name not in ('id', 'created_at', 'updated_at')}
        fields.update(document_type='07', series='BC01', number=1, series_ref=series, original_document=boleta,
                      note_reason_code='01', status=FiscalDocumentStatus.SIGNED)
        return FiscalDocument.objects.create(**fields)

    def test_the_copy_goes_on_acceptance_with_the_summarys_cdr(self):
        from store.models import FiscalDocumentMailDelivery
        note = self.boleta_note()
        summary = FiscalDailySummary.objects.create(
            company=self.company, identifier=f'RC-{timezone.localdate():%Y%m%d}-2', correlativo=2,
            reference_date=timezone.localdate(), issue_date=timezone.localdate(),
            environment=FiscalEnvironment.PRODUCTION, status=FiscalSummaryStatus.SUBMITTED,
            signed_xml='<SummaryDocuments/>', ticket='1700000000002')
        FiscalDailySummaryDocument.objects.create(summary=summary, document=note, line_id=1)
        mail.outbox = []
        self.assertFalse(FiscalDocumentMailDelivery.objects.filter(document=note).exists())
        self.accept_summary(summary)
        call_command('send_fiscal_copies', stdout=StringIO())
        [message] = [m for m in mail.outbox if note.document_id in m.subject]
        self.assertIn(f'informada en el resumen diario {summary.identifier}', message.body)
        self.assertIn(f'R-{mailcopy.RUC_A}-{summary.identifier}.XML', self.names(message))

    def test_a_rejected_summary_sends_no_copy_of_it(self):
        from store.models import FiscalDocumentMailDelivery
        note = self.boleta_note()
        summary = FiscalDailySummary.objects.create(
            company=self.company, identifier=f'RC-{timezone.localdate():%Y%m%d}-2', correlativo=2,
            reference_date=timezone.localdate(), issue_date=timezone.localdate(),
            environment=FiscalEnvironment.PRODUCTION, status=FiscalSummaryStatus.SUBMITTED,
            signed_xml='<SummaryDocuments/>', ticket='1700000000002')
        FiscalDailySummaryDocument.objects.create(summary=summary, document=note, line_id=1)
        self.accept_summary(summary, outcome=mailcopy.ProviderOutcome.REJECTED, code='2989')
        self.assertFalse(FiscalDocumentMailDelivery.objects.filter(document=note).exists())


class CompanyIsolationTest(_Notes):
    def fake_settled(self, company, number):
        series, _ = FiscalSeries.objects.get_or_create(company=company, document_type='03', series='B001')
        order = Order.objects.create(
            company=company, customer_name='CLIENTE', receipt_type=Order.ReceiptType.BOLETA,
            total=Decimal('118.00'), discount_amount=Decimal('0.00'), subtotal_amount=Decimal('118.00'),
            taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), tax_rate=Decimal('0.18'),
            tax_treatment='taxed', currency='PEN', status=Order.Status.PAID, paid=True, paid_at=timezone.now(),
            fulfillment_branch=company.default_inventory_branch)
        boleta = FiscalDocument.objects.create(
            order=order, company=company, series_ref=series, document_type='03', series='B001', number=number,
            issued_at=timezone.now(), environment=FiscalEnvironment.BETA, issuer_tax_id='20100066604',
            issuer_legal_name='OTRA SAC', customer_doc_type='1', customer_doc_number=manual.CUSTOMER_DNI,
            customer_legal_name='CLIENTE', currency='PEN', taxable_amount=Decimal('100.00'),
            tax_amount=Decimal('18.00'), total=Decimal('118.00'), tax_rate=Decimal('0.18'),
            status=FiscalDocumentStatus.SIGNED, signed_xml='<Invoice/>')
        summary = FiscalDailySummary.objects.create(
            company=company, identifier=f'RC-20261206-{number}', correlativo=number, reference_date=self.today,
            issue_date=self.today, environment=FiscalEnvironment.BETA, status=FiscalSummaryStatus.ACCEPTED)
        FiscalDailySummaryDocument.objects.create(summary=summary, document=boleta, line_id=1)
        return boleta

    def test_another_companys_note_never_joins_this_summary_and_its_series_are_its_own(self):
        from store import fiscal_annulment_services as engine
        other = _p3_company('otra-bol', 'Otra Tienda', tax_id='20100066604', legal_name='OTRA SAC')
        theirs = self.fake_settled(other, 1)
        fields = {f.name: getattr(theirs, f.name) for f in FiscalDocument._meta.concrete_fields
                  if f.name not in ('id', 'created_at', 'updated_at')}
        their_series = FiscalSeries.objects.create(company=other, document_type='07', series='BC01')
        fields.update(document_type='07', series='BC01', number=1, series_ref=their_series,
                      original_document=theirs, note_reason_code='01')
        their_note = FiscalDocument.objects.create(**fields)
        mine = self.credit_note(self.settled())
        ours = [d.pk for d in select_eligible_notes(self.company, self.today, FiscalEnvironment.BETA)]
        self.assertEqual(ours, [mine.pk])
        self.assertEqual([d.pk for d in select_eligible_notes(other, self.today, FiscalEnvironment.BETA)],
                         [their_note.pk])
        # A third company without its own note series is blocked, though this one has BC01.
        third = _p3_company('tercera-bol', 'Tercera', tax_id='20100066605', legal_name='TERCERA SAC')
        boleta = self.fake_settled(third, 2)
        facts = engine.collect_facts(boleta, rules.INTENT_ANNUL)
        self.assertFalse(facts.note_series_ready)
        self.assertTrue(engine.collect_facts(self.settled(), rules.INTENT_ANNUL).note_series_ready)


@override_settings(**manual.ON)
class BoletaNoteConcurrencyTest(TransactionTestCase):
    """A note against a baja on the same boleta, and two generations of the same day, at once: one winner."""

    def setUp(self):
        manual._Base.setUp(self)
        self.today = timezone.localdate()
        _notes_setup(self)

    boleta = manual._Base.boleta
    real_boleta = _Notes.real_boleta
    settled = _Notes.settled
    credit_note = _Notes.credit_note
    attest = _Boletas.attest

    def _together(self, *targets):
        start, outcome = threading.Barrier(len(targets)), {}

        def run(name, target):
            try:
                start.wait(10)
                outcome[name] = target()
            except Exception as exc:  # noqa: BLE001 — the loser's refusal is the point
                outcome[name] = exc
            finally:
                connections.close_all()

        threads = [threading.Thread(target=run, args=(name, target)) for name, target in targets]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        return outcome

    def test_a_note_and_a_baja_on_the_same_boleta_leave_one_winner(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Row locks: PostgreSQL only.')
        from store import fiscal_annulment_services as engine
        boleta = self.attest(self.settled())
        req, _ = engine.create_request(boleta, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='race', confirm=boleta.document_id, actor=self.issuer,
                                       expected=engine.expectation(boleta, rules.INTENT_ANNUL))
        self.assertEqual(req.mechanism, 'rc_void')
        outcome = self._together(
            ('void', lambda: engine.prepare(FiscalAnnulmentRequest.objects.get(pk=req.pk), credentials=CREDENTIALS)),
            ('note', lambda: self.credit_note(FiscalDocument.objects.get(pk=boleta.pk), key='race-note')))
        live_void = FiscalDailySummaryDocument.objects.filter(document=boleta, condition_code='3',
                                                              superseded=False).exists()
        live_note = FiscalDocument.objects.filter(original_document=boleta).exists()
        self.assertTrue(live_void != live_note, (outcome, live_void, live_note))

    def test_two_generations_of_the_day_report_the_note_once(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Row locks: PostgreSQL only.')
        note = self.credit_note(self.settled())

        def generate():
            return generate_daily_summaries(self.company, self.today, FiscalEnvironment.BETA)

        self._together(('a', generate), ('b', generate))
        self.assertEqual(FiscalDailySummaryDocument.objects.filter(document=note, superseded=False).count(), 1)


class AlertsTest(_Notes):
    """A boleta's note has the boleta's 7 days: the scheduled run and the preflight name it when it is late."""

    def test_the_scheduled_run_alerts_for_a_late_note(self):
        note = self.credit_note(self.settled())
        FiscalDocument.objects.filter(pk=note.pk).update(issued_at=timezone.now() - timedelta(days=9))
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 5, output)
        self.assertIn(note.document_id, output)
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(document=note).exists())

    def test_the_preflight_lists_the_boleta_note_series_and_a_late_note(self):
        from store.fiscal_preflight import NO_GO, WARN, _queue, _series
        details = [c.detail for c in _series(self.company, FiscalEnvironment.BETA)]
        self.assertIn('nota de crédito de boleta: BC01 (beta)', details)
        self.assertIn('nota de débito de boleta: BD01 (beta)', details)
        FiscalSeries.objects.filter(pk=self.nc_series.pk).update(is_active=False)
        [missing] = [c for c in _series(self.company, FiscalEnvironment.BETA)
                     if 'nota de crédito de boleta' in c.detail]
        self.assertEqual(missing.level, WARN)
        FiscalSeries.objects.filter(pk=self.nc_series.pk).update(is_active=True)
        note = self.credit_note(self.settled())
        FiscalDocument.objects.filter(pk=note.pk).update(issued_at=timezone.now() - timedelta(days=9))
        late = [c for c in _queue(self.company, FiscalEnvironment.BETA, timezone.now()) if 'nota(s) de boleta' in c.detail]
        self.assertEqual([c.level for c in late], [NO_GO])



class _RejectNotes(_Sunat):
    """SUNAT rejects the summary that carries notes (e.g. 2989) and accepts the boletas’ one."""

    def get_ticket_status(self, *, ticket):
        summary = FiscalDailySummary.objects.get(ticket=ticket)
        if summary_kind(summary) == 'notas':
            self.poll_calls += 1
            return _ticket_result(ref_id=summary.identifier, receiver=manual.RUC, outcome=ProviderOutcome.REJECTED,
                                  response_code='2989', ticket_status=TicketStatus.ERROR)
        return super().get_ticket_status(ticket=ticket)


class SeparateNotesSummaryTest(_Notes):
    """
    Notes of a boleta travel in their OWN daily summary, never with the day's boletas: a rejection (or an uncertain
    send) caused by a note can never reject or strand the real boletas, and the reverse. Coordinator, 2026-12-06.
    """

    def kinds(self, summaries):
        return sorted(summary_kind(s) for s in summaries)

    def today_summaries(self):
        return list(FiscalDailySummary.objects.filter(reference_date=self.today, issue_date=self.today)
                    .exclude(lines__condition_code='3').order_by('pk'))

    def setUp(self):
        super().setUp()
        self.boleta_note = self.credit_note(self.settled())       # today: boleta informed, its note signed
        self.first = list(FiscalDailySummary.objects.values_list('pk', flat=True))

    def new_summaries(self):
        return list(FiscalDailySummary.objects.exclude(pk__in=self.first).order_by('pk'))

    def test_both_summaries_in_one_scheduled_run(self):
        self.real_boleta()
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 0, output)
        made = self.new_summaries()
        self.assertEqual(self.kinds(made), ['boletas', 'notas'])
        self.assertTrue(all(s.status == FiscalSummaryStatus.ACCEPTED for s in made))
        self.assertEqual(len({s.identifier for s in FiscalDailySummary.objects.all()}),
                         FiscalDailySummary.objects.count())

    def test_a_rejected_notes_summary_leaves_the_boletas_accepted_and_unblocked(self):
        boleta = self.real_boleta()
        rc, output = self.auto(_RejectNotes())
        self.assertEqual(rc, 2, output)
        by_kind = {summary_kind(s): s for s in self.new_summaries()}
        self.assertEqual(by_kind['boletas'].status, FiscalSummaryStatus.ACCEPTED)
        self.assertEqual(by_kind['notas'].status, FiscalSummaryStatus.REJECTED)
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=boleta, superseded=False).summary.is_accepted)
        # The next boleta of the same day still goes; the rejected note is not resent by the machine.
        later = self.real_boleta()
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 2, output)
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=later, superseded=False).summary.is_accepted)
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(document=self.boleta_note,
                                                                   superseded=False).exists())

    def test_an_uncertain_notes_summary_does_not_block_the_boletas_and_the_reverse(self):
        self.auto(_Sunat(send='unknown'))                        # the notes summary: uncertain
        [notes] = [s for s in self.new_summaries() if summary_kind(s) == 'notas']
        self.assertEqual(notes.status, FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        boleta = self.real_boleta()
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 4, output)
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=boleta, superseded=False).summary.is_accepted)
        # The reverse: an uncertain boletas summary of the day never holds a new note back.
        FiscalDailySummary.objects.filter(pk=notes.pk).update(status=FiscalSummaryStatus.ACCEPTED)  # reconciled
        stuck = self.real_boleta()
        self.auto(_Sunat(send='unknown'))
        self.assertEqual(FiscalDailySummaryDocument.objects.get(document=stuck, superseded=False).summary.status,
                         FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        note = self.credit_note(self.settled_again(), key='nc-2')
        rc, output = self.auto(_Sunat())
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=note, superseded=False).summary.is_accepted,
                        output)

    def settled_again(self):
        """A boleta informed by its own accepted summary (direct services: today's boletas run is uncertain)."""
        boleta = self.real_boleta()
        summary = generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA,
                                                    key_pem=KEY, cert_pem=CERT, kinds=('boletas',))[0]
        sunat = _Sunat()
        submit_daily_summary(summary, sunat)
        poll_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), sunat)
        return FiscalDocument.objects.get(pk=boleta.pk)

    def test_a_notes_only_day(self):
        rc, output = self.auto(_Sunat())
        self.assertEqual(rc, 0, output)
        [made] = self.new_summaries()
        self.assertEqual(summary_kind(made), 'notas')
        self.assertEqual(list(made.lines.values_list('document_id', flat=True)), [self.boleta_note.pk])
        self.assertTrue(made.is_accepted)

    # -- the manual command (fiscal_daily_summary) ------------------------------------------------------------

    def manual(self, *extra, provider=None):
        return self.run_command('--company', self.company.slug, '--date', self.today.isoformat(), *extra,
                                provider=provider)

    def manual_apply(self, provider):
        return self.manual('--apply', '--actor', self.issuer.username, '--interval', '0', provider=provider)

    def test_the_plan_lists_the_notes_apart(self):
        other = self.real_boleta()
        rc, output = self.manual()
        self.assertEqual(rc, 0, output)
        self.assertIn('Boletas firmadas sin resumen: 1', output)
        self.assertIn(other.document_id, output)
        self.assertIn('Notas de boleta firmadas sin resumen: 1', output)
        self.assertIn(f'{self.boleta_note.document_id}  modifica {self.boleta_note.original_document.document_id}',
                      output)
        self.assertIn('un resumen aparte con 1 nota(s) de boleta', output)
        self.assertIn('boletas=1 notas=1', self.done_line(output))
        self.assertEqual(self.new_summaries(), [])

    def test_apply_sends_both_and_reports_both(self):
        self.real_boleta()
        rc, output = self.manual_apply(_Sunat())
        self.assertEqual(rc, 0, output)
        made = self.new_summaries()
        self.assertEqual(self.kinds(made), ['boletas', 'notas'])
        self.assertTrue(all(s.is_accepted for s in made))
        done = self.done_line(output)
        for summary in made:
            self.assertIn(summary.identifier, done)

    def test_apply_on_a_notes_only_day(self):
        rc, output = self.manual_apply(_Sunat())
        self.assertEqual(rc, 0, output)
        [made] = self.new_summaries()
        self.assertEqual(summary_kind(made), 'notas')
        self.assertIn('boletas=0 notas=1', self.done_line(output))

    def test_apply_an_uncertain_boletas_summary_blocks_only_the_boletas(self):
        self.real_boleta()
        [boletas] = generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA,
                                                      key_pem=KEY, cert_pem=CERT, kinds=('boletas',))
        FiscalDailySummary.objects.filter(pk=boletas.pk).update(status=FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        rc, output = self.manual_apply(_Sunat())
        self.assertEqual(rc, 4, output)
        self.assertIn('INCIERTO', output)
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=self.boleta_note,
                                                               superseded=False).summary.is_accepted)

    def test_apply_a_rejected_notes_summary_leaves_the_boletas_accepted(self):
        boleta = self.real_boleta()
        rc, output = self.manual_apply(_RejectNotes())
        self.assertEqual(rc, 2, output)
        self.assertTrue(FiscalDailySummaryDocument.objects.get(document=boleta, superseded=False).summary.is_accepted)


class SummaryPayloadKindTest(_Notes):
    def test_the_panel_reads_each_summarys_kind(self):
        self.credit_note(self.settled())
        generate_and_sign_daily_summaries(self.company, self.today, FiscalEnvironment.BETA, key_pem=KEY, cert_pem=CERT)
        client = APIClient()
        client.force_authenticate(user=self.issuer)
        rows = client.get('/api/admin/fiscal-summaries/').json()
        self.assertEqual(sorted(row['kind'] for row in rows), ['boletas', 'notas'])
