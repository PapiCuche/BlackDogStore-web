"""
FISCAL-ANNUL-01 · PR-5 — a boleta is voided by the daily summary with condition 3 («anulado»).

RS 097-2012 art. 14.2 (text of RS 114-2019): the baja of a boleta goes in «un resumen diario correspondiente al día de
emisión», with the state «anulado» (Catálogo 19, code 3), within seven calendar days; only for a boleta NOT delivered
(the summary guide: otherwise the annulment is a credit note). Pinned here:

- one live «informar» line and one live «baja» line per boleta at most; the baja only once the boleta is informed by
  an ACCEPTED summary; its own summary, of the boleta's issue date;
- the engine's matrix for boletas, its execution through the existing summary services, and that a request reaches
  «aceptada» only when THAT summary is accepted;
- a rejected baja frees the boleta, an uncertain one blocks, a withdrawn one is never sent, the scheduled run never
  sends a baja summary, and the company's summary-run lock is shared with the scheduled run;
- a boleta counts as voided (fiscal states, receipt coverage) only after the acceptance; companies stay apart.

No test talks to SUNAT: every provider is a fake.
"""
import threading
from dataclasses import replace
from datetime import date, timedelta
from unittest import mock

from django.db import IntegrityError, connection, connections, transaction
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

import store.test_fiscal_daily_summary_command as manual
from store import fiscal_annulment_rules as rules
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import FiscalError
from store.fiscal_summary_services import (
    create_void_summary, generate_and_sign_daily_summaries, poll_daily_summary, submit_daily_summary,
)
from store.models import (
    FiscalAnnulmentRequest, FiscalDailySummary, FiscalDailySummaryDocument, FiscalDocument, FiscalEnvironment,
    FiscalSummaryStatus,
)
from store.test_fiscal_daily_summary_auto import _run_auto, _Sunat
from store.tests import _p2d_member, _p3_company

RUC = manual.RUC
KEY, CERT = manual.KEY, manual.CERT

TODAY = date(2026, 12, 3)
BASE = rules.Facts(
    document_type='03', series='B001', environment='beta', state='reported_by_summary', intent=rules.INTENT_ANNUL,
    issue_date=TODAY, today=TODAY, void_deadline=TODAY + timedelta(days=7), granted=False,
    attested_not_granted=True, has_live_note=False)


class BoletaMatrixTest(SimpleTestCase):
    def check(self, mechanism, expected, **changes):
        decision = rules.decide(replace(BASE, **changes))
        self.assertEqual(decision.mechanism, mechanism, (changes, decision))
        self.assertEqual(decision.blocker_code if mechanism == 'blocked' else decision.rule, expected, decision)

    def test_an_informed_undelivered_boleta_in_time_is_voided_by_the_summary(self):
        self.check('rc_void', 'M15')
        self.check('rc_void', 'M15', today=TODAY + timedelta(days=7))
        self.check('rc_void', 'M15', intent=rules.INTENT_FULL_RETURN)

    def test_otherwise_the_credit_note_of_the_boleta(self):
        # PR-6: the boleta's own credit note, informed by the daily summary (test_fiscal_boleta_notes).
        for changes in ({'granted': True, 'attested_not_granted': False}, {'attested_not_granted': False},
                        {'today': TODAY + timedelta(days=8)}, {'void_deadline': None}, {'has_live_note': True}):
            with self.subTest(**{k: str(v) for k, v in changes.items()}):
                self.check('credit_note', 'M16', **changes)

    def test_not_informed_uncertain_voided_or_partial(self):
        for state in ('pending_summary', 'pending_summary_after_rejection', 'in_summary_not_sent'):
            self.check('blocked', 'inform_first', state=state)
        for state in ('summary_sent', 'summary_uncertain'):
            self.check('blocked', 'state_uncertain', state=state)
        self.check('blocked', 'void_in_progress', state='void_in_progress')
        self.check('blocked', 'already_voided', state='voided')
        self.check('blocked', 'partial_credit_note_pending', intent=rules.INTENT_PARTIAL_RETURN)
        self.check('blocked', 'credit_terms_not_applicable', intent=rules.INTENT_CREDIT_TERMS)
        self.check('blocked', 'boleta_note_pending', document_type='07', series='BC01')


class _Boletas(manual._Base):
    def setUp(self):
        super().setUp()
        self.today = timezone.localdate()

    def informed(self, *, day=None, sunat=None):
        """A boleta informed by an ACCEPTED summary of its day (the ordinary services)."""
        day = day or self.today
        boleta = self.boleta(day=day)
        [summary] = generate_and_sign_daily_summaries(self.company, day, FiscalEnvironment.BETA,
                                                      key_pem=KEY, cert_pem=CERT)
        sunat = sunat or _Sunat()
        submit_daily_summary(summary, sunat)
        poll_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), sunat)
        self.assertTrue(FiscalDailySummary.objects.get(pk=summary.pk).is_accepted)
        return FiscalDocument.objects.get(pk=boleta.pk)

    def attest(self, boleta):
        from store.fiscal_void_services import attest_not_granted
        attest_not_granted(boleta, actor=self.issuer, reason='NUNCA SE ENTREGÓ AL ADQUIRENTE')
        return FiscalDocument.objects.get(pk=boleta.pk)

    def owned_void(self, boleta=None, *, key='own'):
        """A baja summary as the engine makes it: an open request owns its line (review of #514)."""
        from store import fiscal_annulment_services as engine
        boleta = boleta or self.attest(self.informed())
        req, _ = engine.create_request(boleta, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key=key, confirm=boleta.document_id, actor=self.issuer,
                                       expected=engine.expectation(boleta, rules.INTENT_ANNUL))
        req = engine.prepare(req, credentials={'key_pem': KEY, 'cert_pem': CERT}, actor=self.issuer)
        self.assertEqual(req.status, 'lista_para_envio', req.blocker_detail)
        return req, FiscalDailySummary.objects.get(pk=req.summary_line.summary_id)


class ConstraintTest(_Boletas):
    def line(self, summary, document, line_id, code):
        return FiscalDailySummaryDocument.objects.create(summary=summary, document=document, line_id=line_id,
                                                         condition_code=code)

    def other_summary(self, n):
        return FiscalDailySummary.objects.create(
            company=self.company, identifier=f'RC-20261201-{n}', correlativo=n, reference_date=self.today,
            issue_date=self.today, environment=FiscalEnvironment.BETA, status=FiscalSummaryStatus.GENERATED)

    def test_one_live_report_and_one_live_void_per_boleta(self):
        boleta = self.informed()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.line(self.other_summary(90), boleta, 1, '1')          # informed twice
        self.line(self.other_summary(91), boleta, 1, '3')              # informed + one void: allowed
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.line(self.other_summary(92), boleta, 1, '3')          # voided twice
        with self.assertRaises(IntegrityError), transaction.atomic():
            self.line(self.other_summary(93), self.boleta(), 1, '9')   # not a Catálogo 19 code

    def test_a_superseded_void_line_frees_the_boleta(self):
        boleta = self.informed()
        first = self.line(self.other_summary(91), boleta, 1, '3')
        FiscalDailySummaryDocument.objects.filter(pk=first.pk).update(superseded=True)
        self.line(self.other_summary(92), boleta, 1, '3')


class VoidSummaryServiceTest(_Boletas):
    def test_only_an_informed_boleta_in_an_accepted_summary(self):
        pending = self.boleta()
        with self.assertRaises(FiscalError):
            create_void_summary(pending, key_pem=KEY, cert_pem=CERT)
        [summary] = generate_and_sign_daily_summaries(self.company, self.day, FiscalEnvironment.BETA,
                                                      key_pem=KEY, cert_pem=CERT)
        with self.assertRaises(FiscalError):                          # informed, but not accepted yet
            create_void_summary(FiscalDocument.objects.get(pk=pending.pk), key_pem=KEY, cert_pem=CERT)
        self.assertEqual(FiscalDailySummary.objects.count(), 1)

    def test_its_own_signed_summary_of_the_issue_date_with_condition_3(self):
        boleta = self.informed(day=self.today - timedelta(days=2))
        line = create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        summary = line.summary
        self.assertEqual((line.condition_code, summary.lines.count()), ('3', 1))
        self.assertEqual(summary.reference_date, self.today - timedelta(days=2))
        self.assertEqual(summary.status, FiscalSummaryStatus.SIGNED)
        self.assertIn('<cbc:ConditionCode>3</cbc:ConditionCode>', summary.signed_xml)
        with self.assertRaises(FiscalError):                          # a live baja is never built twice
            create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)

    def test_a_summary_run_never_sends_a_void_summary(self):
        from store.management.commands.fiscal_daily_summary import is_resumable
        line = create_void_summary(self.informed(), key_pem=KEY, cert_pem=CERT)
        self.assertFalse(is_resumable(line.summary))
        provider = _Sunat()
        _run_auto('--include-beta', '--company', self.company.slug, provider=provider)
        self.assertEqual(FiscalDailySummary.objects.get(pk=line.summary_id).status, FiscalSummaryStatus.SIGNED)

    def test_voided_only_after_acceptance(self):
        from store.accounting.fiscal_states import state
        from store.fiscal_void_services import is_voided
        boleta = self.attest(self.informed())
        _req, summary = self.owned_void(boleta)
        self.assertEqual(state(boleta)['code'], 'void_in_progress')
        self.assertFalse(is_voided(boleta))
        sunat = _Sunat()
        submit_daily_summary(summary, sunat)
        self.assertFalse(is_voided(boleta), 'un ticket no es una aceptación')
        poll_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), sunat)
        self.assertTrue(is_voided(boleta))
        self.assertEqual(state(FiscalDocument.objects.get(pk=boleta.pk))['code'], 'voided')

    def test_a_rejected_void_frees_the_boleta(self):
        from store.accounting.fiscal_states import state
        boleta = self.attest(self.informed())
        _req, summary = self.owned_void(boleta)
        sunat = _Sunat(mode='reject')
        submit_daily_summary(summary, sunat)
        poll_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), sunat)
        self.assertEqual(state(FiscalDocument.objects.get(pk=boleta.pk))['code'], 'reported_by_summary')
        again = create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        self.assertNotEqual(again.summary_id, summary.pk)

    def test_receipt_coverage_counts_it_voided_only_after_acceptance(self):
        from store.receipt_coverage import settled_system_receipts
        boleta = self.informed()
        line = create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        FiscalDocument.objects.filter(pk=boleta.pk).update(environment=FiscalEnvironment.PRODUCTION)
        FiscalDailySummary.objects.update(environment=FiscalEnvironment.PRODUCTION)
        FiscalDailySummary.objects.filter(pk=line.summary_id).update(status=FiscalSummaryStatus.SUBMITTED)
        self.assertTrue(settled_system_receipts().filter(pk=boleta.pk).exists(), 'en vuelo: sigue vigente')
        FiscalDailySummary.objects.filter(pk=line.summary_id).update(status=FiscalSummaryStatus.ACCEPTED)
        self.assertFalse(settled_system_receipts().filter(pk=boleta.pk).exists())


@override_settings(**manual.ON)
class BoletaAnnulmentApiTest(_Boletas):
    def setUp(self):
        super().setUp()
        self.annuller, _ = _p2d_member(self.company, 'pr5_annul',
                                       ['company.view', 'sales.fiscal.view', 'sales.fiscal.issue',
                                        'sales.fiscal.annul'])

    def call(self, method, path, body=None, *, user=None, provider=None):
        with override_settings(FISCAL_CERT_PEM=CERT.decode(), FISCAL_KEY_PEM=KEY.decode()), \
                mock.patch('store.fiscal_annulment_views.resolve_provider', return_value=provider or _Sunat()):
            client = APIClient()
            client.force_authenticate(user=user or self.annuller)
            url = f'/api/admin/fiscal-annulments/{path}'
            return client.get(url) if method == 'get' else client.post(url, body or {}, format='json')

    def body(self, boleta, **extra):
        from store import fiscal_annulment_services as engine
        body = {'document_id': boleta.pk, 'intent': rules.INTENT_ANNUL, 'reason': 'VENTA NO REALIZADA',
                'request_key': 'b1', 'confirm': boleta.document_id, **extra}
        # What the person saw in the preview (review of #512): the decision they confirm.
        body.setdefault('expected', engine.expectation(FiscalDocument.objects.get(pk=boleta.pk), body['intent']))
        return body

    def test_the_request_is_accepted_only_when_its_summary_is(self):
        from store.fiscal_void_services import is_voided
        boleta = self.attest(self.informed())
        res = self.call('post', '', self.body(boleta))
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual((res.data['mechanism'], res.data['rule'], res.data['status']),
                         ('rc_void', 'M15', 'pendiente_respuesta'))
        self.assertEqual(res.data['artifact']['type'], 'rc_void')
        self.assertFalse(res.data['is_annulled'])
        self.assertFalse(is_voided(boleta))
        checked = self.call('post', f'{res.data["id"]}/check/')
        self.assertEqual(checked.data['status'], 'aceptada')
        self.assertTrue(is_voided(boleta))

    def test_delivery_evidence_before_sending_stops_it(self):
        boleta = self.attest(self.informed())
        res = self.call('post', '', self.body(boleta), provider=_Sunat(send='error'))
        self.assertEqual(res.data['status'], 'lista_para_envio')
        from store.fiscal_void_services import record_grant
        FiscalDocument.objects.filter(pk=boleta.pk).update(not_granted_at=None, not_granted_reason='')
        record_grant(FiscalDocument.objects.get(pk=boleta.pk), actor=None, method='pos_print')
        provider = _Sunat()
        checked = self.call('post', f'{res.data["id"]}/check/', provider=provider)
        self.assertEqual((checked.data['status'], checked.data['intervention_code']),
                         ('requiere_intervencion', 'delivery_evidence'))
        self.assertEqual(provider.submit_calls, 0)

    def test_a_rejected_summary_rejects_the_request_and_frees_the_boleta(self):
        boleta = self.attest(self.informed())
        res = self.call('post', '', self.body(boleta))
        checked = self.call('post', f'{res.data["id"]}/check/', provider=_Sunat(mode='reject'))
        self.assertEqual(checked.data['status'], 'rechazada')
        again = self.call('post', '', self.body(boleta, request_key='b2'))
        self.assertEqual((again.status_code, again.data['mechanism']), (201, 'rc_void'))

    def test_an_uncertain_summary_blocks_a_second_request(self):
        boleta = self.attest(self.informed())
        res = self.call('post', '', self.body(boleta), provider=_Sunat(send='unknown'))
        self.assertEqual(res.data['status'], 'incierta')
        second = self.call('post', '', self.body(boleta, request_key='b2'))
        self.assertEqual(second.status_code, 409)

    def test_withdrawing_a_never_sent_void_summary(self):
        boleta = self.attest(self.informed())
        res = self.call('post', '', self.body(boleta), provider=_Sunat(send='error'))
        withdrawn = self.call('post', f'{res.data["id"]}/withdraw/', {'reason': 'SE ENTREGÓ'})
        self.assertEqual(withdrawn.data['status'], 'descartada')
        summary = FiscalAnnulmentRequest.objects.get(pk=res.data['id']).summary_line.summary
        with self.assertRaises(FiscalError):
            submit_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), _Sunat())

    def test_a_delivered_or_uninformed_boleta_is_blocked(self):
        delivered = self.informed()
        from store.fiscal_void_services import record_grant
        record_grant(delivered, actor=None, method='pos_print')
        res = self.call('post', '', self.body(delivered))
        # PR-6: the credit note of the boleta — and without a B note series here, blocked with that code.
        self.assertEqual((res.data['mechanism'], res.data['blocker_code']), ('blocked', 'boleta_note_series_missing'))
        pending = self.boleta(day=self.today)
        res = self.call('post', '', self.body(pending, request_key='b3'))
        self.assertEqual((res.data['mechanism'], res.data['blocker_code']), ('blocked', 'inform_first'))
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3').exists())

    def test_another_company_sees_nothing(self):
        boleta = self.attest(self.informed())
        other = _p3_company('pr5-otra', 'Otra', tax_id='20999999999', legal_name='OTRA SAC')
        outsider, _ = _p2d_member(other, 'pr5_outsider', ['company.view', 'sales.fiscal.view',
                                                          'sales.fiscal.issue', 'sales.fiscal.annul'])
        self.assertEqual(self.call('post', '', self.body(boleta), user=outsider).status_code, 404)
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3').exists())


@override_settings(**manual.ON)
class SharedRunLockTest(TransactionTestCase):
    """A baja request and the scheduled run never build summaries for the same company at once."""

    def setUp(self):
        manual._Base.setUp(self)
        self.today = timezone.localdate()

    boleta = manual._Base.boleta
    informed = _Boletas.informed
    attest = _Boletas.attest

    def test_a_busy_run_leaves_the_request_as_it_is_and_check_resumes(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Advisory locks: PostgreSQL only.')
        from store import fiscal_annulment_services as engine
        from store.fiscal_summary_services import summary_run_lock

        boleta = self.attest(self.informed())
        req, _ = engine.create_request(boleta, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='k', confirm=boleta.document_id, actor=self.issuer,
                                       expected=engine.expectation(boleta, rules.INTENT_ANNUL))
        held, release = threading.Event(), threading.Event()

        def scheduled_run():
            try:
                with summary_run_lock(self.company):
                    held.set()
                    release.wait(10)
            finally:
                connections.close_all()

        runner = threading.Thread(target=scheduled_run)
        runner.start()
        self.assertTrue(held.wait(10))
        try:
            busy = engine.prepare(req, credentials={'key_pem': KEY, 'cert_pem': CERT}, actor=self.issuer)
            self.assertEqual(busy.status, 'solicitada')
            self.assertIsNone(busy.summary_line_id)
            self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3').exists())
        finally:
            release.set()
            runner.join(10)
        ready = engine.prepare(req, credentials={'key_pem': KEY, 'cert_pem': CERT}, actor=self.issuer)
        self.assertEqual(ready.status, 'lista_para_envio')
        self.assertEqual(ready.summary_line.condition_code, '3')


class MigrationTest(SimpleTestCase):
    NODE = '0209_fiscal_summary_void_lines'

    def test_it_depends_on_0205_and_refuses_its_reverse_while_a_void_line_lives(self):
        from importlib import import_module

        module = import_module(f'store.migrations.{self.NODE}')
        self.assertIn(('store', '0205_fiscal_annulment_request'), module.Migration.dependencies)
        names = [getattr(op.reverse_code, '__name__', '') for op in module.Migration.operations[-8:]]
        self.assertEqual(names[0], 'refuse_reverse_with_void_lines')
        self.assertEqual(names[-2:], ['refuse_reverse_with_trade_in_tickets', 'refuse_reverse_with_quote_tickets'])
        model = mock.Mock()
        model.objects.filter.return_value.count.return_value = 1
        apps = mock.Mock()
        apps.get_model.return_value = model
        with self.assertRaises(RuntimeError) as caught:
            module.refuse_reverse_with_void_lines(apps, None)
        self.assertIn('0209', str(caught.exception))
        model.objects.filter.return_value.count.return_value = 0
        self.assertIsNone(module.refuse_reverse_with_void_lines(apps, None))



@override_settings(**manual.ON)
class GenericSendGateTest(_Boletas):
    """Review of #514 (HIGH): a baja summary goes out only through the void's own gate, whoever sends it."""

    def refused(self, summary):
        provider = _Sunat()
        with self.assertRaises(FiscalError) as caught:
            submit_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), provider)
        self.assertEqual(provider.submit_calls, 0, 'no se transmitió nada')
        self.assertEqual(FiscalDailySummary.objects.get(pk=summary.pk).status, FiscalSummaryStatus.SIGNED)
        return str(caught.exception)

    def test_delivery_evidence_after_signing_refuses_the_generic_send(self):
        from store import fiscal_delivery as delivery
        req, summary = self.owned_void()
        delivery.record_customer_event(req.document, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        self.assertIn('entrega', self.refused(summary).lower())

    def test_a_passed_deadline_refuses_it(self):
        req, summary = self.owned_void()
        FiscalDocument.objects.filter(pk=req.document_id).update(issued_at=timezone.now() - timedelta(days=9))
        self.assertIn('plazo', self.refused(summary).lower())

    def test_a_request_stopped_or_withdrawn_refuses_it(self):
        from store import fiscal_annulment_services as engine
        req, summary = self.owned_void()
        engine.intervene(req, 'state_uncertain', 'revisar')
        self.assertIn('solicitud', self.refused(summary).lower())

    def test_a_void_summary_nobody_owns_is_never_sent(self):
        line = create_void_summary(self.attest(self.informed()), key_pem=KEY, cert_pem=CERT)
        self.assertIn('solicitud', self.refused(line.summary).lower())

    def test_the_payload_marks_it_and_offers_no_send(self):
        from store.fiscal_summary_views import summary_payload
        _req, summary = self.owned_void()
        data = summary_payload(summary)
        self.assertEqual((data['is_void_summary'], data['can_submit']), (True, False))
        [daily] = FiscalDailySummary.objects.filter(lines__condition_code='1')
        self.assertFalse(summary_payload(daily)['is_void_summary'])

    def test_production_needs_the_annul_capability_on_the_generic_endpoint(self):
        _req, summary = self.owned_void()
        FiscalDailySummary.objects.filter(pk=summary.pk).update(environment=FiscalEnvironment.PRODUCTION)
        client = APIClient()
        client.force_authenticate(user=self.issuer)                    # fiscal.issue, not fiscal.annul
        with mock.patch('store.fiscal_summary_views.resolve_provider', side_effect=AssertionError('no')):
            res = client.post(f'/api/admin/fiscal-summaries/{summary.pk}/submit/')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertEqual(FiscalDailySummary.objects.get(pk=summary.pk).status, FiscalSummaryStatus.SIGNED)

    def test_the_engine_reads_the_gate_as_a_stop_for_review(self):
        from store import fiscal_annulment_services as engine
        from store import fiscal_delivery as delivery
        req, summary = self.owned_void()
        delivery.record_customer_event(req.document, delivery.DOCUMENT_DELIVERED_TO_CUSTOMER)
        provider = _Sunat()
        req = engine.send(req, provider, actor=self.issuer)
        self.assertEqual((req.status, req.intervention_code), ('requiere_intervencion', 'delivery_evidence'))
        self.assertEqual(provider.submit_calls, 0)


class WithdrawAndPrepareTest(_Boletas):
    """Review of #514 (MEDIUM): a withdrawn request never gets a baja line, and a line belongs to one request."""

    def test_a_live_void_line_refuses_a_second_one(self):
        req, summary = self.owned_void()
        with self.assertRaises(FiscalError):
            create_void_summary(req.document, key_pem=KEY, cert_pem=CERT)
        self.assertEqual(FiscalDailySummaryDocument.objects.filter(condition_code='3').count(), 1)

    def test_prepare_after_a_withdrawal_builds_nothing(self):
        from store import fiscal_annulment_services as engine
        boleta = self.attest(self.informed())
        req, _ = engine.create_request(boleta, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='w', confirm=boleta.document_id, actor=self.issuer,
                                       expected=engine.expectation(boleta, rules.INTENT_ANNUL))
        stale = FiscalAnnulmentRequest.objects.get(pk=req.pk)          # read before the withdrawal
        engine.withdraw(req, reason='YA NO CORRESPONDE', actor=self.issuer)
        engine._prepare_summary_void(stale, {'key_pem': KEY, 'cert_pem': CERT}, actor=self.issuer, request=None)
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3').exists())


class SummaryNumberTest(_Boletas):
    """Review of #514 (LOW): a summary number taken by a concurrent generation is retried once, then said."""

    def test_one_collision_is_retried(self):
        from store import fiscal_summary_services as services
        boleta = self.attest(self.informed())
        real = services._create_summary
        calls = []

        def flaky(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise IntegrityError('duplicate key value violates unique constraint "fiscal_summary_unique_correlativo"')
            return real(*args, **kwargs)

        with mock.patch.object(services, '_create_summary', side_effect=flaky):
            line = services.create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        self.assertEqual((len(calls), line.condition_code), (2, '3'))

    def test_two_collisions_say_retry(self):
        from store import fiscal_summary_services as services
        boleta = self.attest(self.informed())
        with mock.patch.object(services, '_create_summary', side_effect=IntegrityError('duplicate key')):
            with self.assertRaises(FiscalError) as caught:
                services.create_void_summary(boleta, key_pem=KEY, cert_pem=CERT)
        self.assertIn('reintente', str(caught.exception).lower())
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3').exists())

    def test_the_manual_command_is_not_blocked_by_an_uncertain_void_summary(self):
        _req, summary = self.owned_void()
        FiscalDailySummary.objects.filter(pk=summary.pk).update(status=FiscalSummaryStatus.SUBMISSION_UNKNOWN)
        self.boleta()                                                   # a boleta of the day to inform
        rc, output = self.apply(_Sunat())
        self.assertNotIn(summary.identifier, output)
        self.assertNotEqual(rc, 4, output)


@override_settings(**manual.ON)
class ReviewConcurrencyTest(TransactionTestCase):
    """A delivery racing the generic send, a withdrawal racing prepare, and the panel's «generar» against a run."""

    def setUp(self):
        manual._Base.setUp(self)
        self.today = timezone.localdate()

    boleta = manual._Base.boleta
    informed = _Boletas.informed
    attest = _Boletas.attest
    owned_void = _Boletas.owned_void

    def test_a_delivery_being_recorded_stops_the_generic_send(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Row locks: PostgreSQL only.')
        from store import fiscal_delivery as delivery
        req, summary = self.owned_void()
        locked, release, outcome = threading.Event(), threading.Event(), []
        provider = _Sunat()

        def deliverer():
            try:
                with transaction.atomic():
                    FiscalDocument.objects.select_for_update().filter(pk=req.document_id).only('pk').first()
                    locked.set()
                    release.wait(10)
                    delivery._write(FiscalDocument.objects.get(pk=req.document_id),
                                    delivery.DOCUMENT_DELIVERED_TO_CUSTOMER, actor=None, request=None, evidence={})
            finally:
                connections.close_all()

        def sender():
            try:
                submit_daily_summary(FiscalDailySummary.objects.get(pk=summary.pk), provider)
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
        self.assertTrue(second.is_alive(), 'el envío espera el bloqueo de la boleta')
        release.set()
        for thread in (first, second):
            thread.join(20)
        self.assertEqual(provider.submit_calls, 0)
        self.assertIsInstance(outcome[0], FiscalError)

    def test_a_withdrawal_racing_prepare_never_leaves_a_line(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Row locks: PostgreSQL only.')
        from store import fiscal_annulment_services as engine
        boleta = self.attest(self.informed())
        req, _ = engine.create_request(boleta, intent=rules.INTENT_ANNUL, reason='VENTA NO REALIZADA',
                                       request_key='race', confirm=boleta.document_id, actor=self.issuer,
                                       expected=engine.expectation(boleta, rules.INTENT_ANNUL))
        locked, release = threading.Event(), threading.Event()

        def withdrawer():
            try:
                with transaction.atomic():
                    FiscalDocument.objects.select_for_update().filter(pk=boleta.pk).only('pk').first()
                    locked.set()
                    release.wait(10)
                    engine.withdraw(FiscalAnnulmentRequest.objects.get(pk=req.pk), reason='YA NO', actor=None)
            finally:
                connections.close_all()

        first = threading.Thread(target=withdrawer)
        first.start()
        self.assertTrue(locked.wait(10))
        result = {}

        def preparer():
            try:
                result['req'] = engine.prepare(FiscalAnnulmentRequest.objects.get(pk=req.pk),
                                               credentials={'key_pem': KEY, 'cert_pem': CERT}, actor=None)
            finally:
                connections.close_all()

        second = threading.Thread(target=preparer)
        second.start()
        second.join(1)
        release.set()
        for thread in (first, second):
            thread.join(20)
        self.assertEqual(FiscalAnnulmentRequest.objects.get(pk=req.pk).status, 'descartada')
        self.assertFalse(FiscalDailySummaryDocument.objects.filter(condition_code='3', superseded=False).exists())

    def test_the_panel_generation_takes_the_run_lock(self):
        if connection.vendor == 'sqlite':
            self.skipTest('Advisory locks: PostgreSQL only.')
        from store.fiscal_summary_services import summary_run_lock
        self.boleta(day=self.day)
        held, release = threading.Event(), threading.Event()

        def scheduled_run():
            try:
                with summary_run_lock(self.company):
                    held.set()
                    release.wait(10)
            finally:
                connections.close_all()

        runner = threading.Thread(target=scheduled_run)
        runner.start()
        self.assertTrue(held.wait(10))
        try:
            client = APIClient()
            client.force_authenticate(user=self.issuer)
            res = client.post('/api/admin/fiscal-summaries/', {'reference_date': self.day.isoformat()}, format='json')
            self.assertEqual(res.status_code, 409, res.content)
            self.assertFalse(FiscalDailySummary.objects.exists())
        finally:
            release.set()
            runner.join(10)


class ReReviewFollowUpTest(_Boletas):
    """Re-review of #514: the summary list reads each summary's kind without one query per row; the deadline uses
    the void's constant; `create_void_summary` has no owner branch left."""

    def test_the_summary_list_asks_a_fixed_number_of_queries(self):
        from django.test.utils import CaptureQueriesContext
        self.owned_void()
        client = APIClient()
        client.force_authenticate(user=self.issuer)

        def count():
            with CaptureQueriesContext(connection) as ctx:
                res = client.get('/api/admin/fiscal-summaries/')
            self.assertEqual(res.status_code, 200, res.content)
            return len(ctx.captured_queries), res.json()

        few, rows = count()
        self.assertEqual(sorted(row['is_void_summary'] for row in rows), [False, True])
        for n in range(3):
            self.informed(day=self.today - timedelta(days=n + 1))
        many, rows = count()
        self.assertEqual(len(rows), 5)
        self.assertEqual(many, few)

    def test_the_deadline_uses_the_void_constant(self):
        from store import fiscal_summary_services as services
        boleta = self.informed()
        issued = timezone.localtime(boleta.issued_at, timezone.get_default_timezone()).date()
        with mock.patch('store.fiscal_void_services.VOID_PLAZO_DAYS', 3):
            self.assertEqual(services.boleta_void_deadline(boleta), issued + timedelta(days=3))

    def test_create_void_summary_takes_no_owner(self):
        import inspect
        from store import fiscal_summary_services as services
        self.assertNotIn('owner', inspect.signature(services.create_void_summary).parameters)
