"""
SUNAT C3b — owner's DEFINITIVE decisions (2026-11-30): the environment of every NEW fiscal emission is explicit.

1. A POS sale with a boleta/factura, a quote conversion that issues one and «Emitir» on a paid order say BETA or
   PRODUCCIÓN explicitly (`expected_environment`). A missing one is refused — in BETA too — with 409
   `environment_missing`: its absence is NEVER read as an authorization for BETA.
2. In PRODUCCIÓN a new emission also carries `confirm_real_emission: true`; without it, 409
   `production_confirmation_required`.
3. A console switched between the confirmation and the emission stays 409 `environment_changed`.
4. A NEW sale that is refused leaves nothing behind (order, payment, stock movement, unit, number, document); a
   previously PAID order keeps the sale and only the emission is refused. Retries never duplicate anything: a
   refused request is refused again identically, a sale already made is answered again, and a retry after a 409
   with the environment now shown (the same key) sells exactly once.
5. The mobile POS (API v1) does not send the environment: its internal sales note keeps working under its current
   permission, and a CPE it asks for without an environment is refused.

No network and no SUNAT call: nothing here signs or sends.
"""
import json

from django.test import override_settings
from rest_framework.test import APIClient

from store.models import (
    AdminAuditLog, FiscalDocument, FiscalEnvironment, FiscalSeries, Order, SalesQuote,
)
from store.test_sales_quotes import QuoteBase
from store.test_sunat_c3b_env_guard import (
    POS, QUOTE_CAPS, _activate_production, _company_is_the_issuer, _no_secret_in, _series,
)
from store.test_sunat_c3b_order_issue import _IssueBase
from store.test_sunat_production import NO_ENV, READY
from store.tests import _BETA_ISSUING

WEB_POS = '/api/admin/pos/sales/'
TILL_CAPS = ('company.view', 'sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')


class _ExplicitBase(QuoteBase):
    """The till's fixture, a company that is the SUNAT issuer and BETA series."""

    def setUp(self):
        super().setUp()
        _company_is_the_issuer(self.company)
        _series(self.company)
        self.client = self.only_caps(*QUOTE_CAPS)
        self.mobile = APIClient()                       # the v1 surface, as the mobile app calls it
        self.mobile.force_authenticate(self.staff)

    def web(self, key='c3b-explicit-0001', **over):
        return self.client.post(WEB_POS, self.sale_body(idempotency_key=key, **over), format='json')

    def v1(self, key='c3b-explicit-0001', **over):
        return self.mobile.post(POS, self.sale_body(idempotency_key=key, **over), format='json')

    def everything(self):
        """Order, payment, stock movement, unit, commission, number and document: nothing may move on a refusal."""
        return (self.counts(), FiscalDocument.objects.count(),
                sorted(FiscalSeries.objects.values_list('series', 'environment', 'next_number')))

    def refusals(self):
        return list(AdminAuditLog.objects.filter(action='fiscal_issue_refused', company=self.company).order_by('pk'))

    def assert_refused(self, response, code, environment, before):
        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual((body['code'], body['environment']), (code, environment))
        self.assertTrue(body['detail'])
        self.assertEqual(self.everything(), before)
        _no_secret_in(self, response.content.decode())


# ---------------------------------------------------------------------------
# BETA: the environment is explicit too
# ---------------------------------------------------------------------------

@override_settings(**_BETA_ISSUING)
class InBetaAMissingEnvironmentIsRefusedTest(_ExplicitBase):
    def test_the_web_till_without_the_environment_is_refused_and_writes_nothing(self):
        before = self.everything()
        self.assert_refused(self.web(receipt_type='boleta'), 'environment_missing', 'beta', before)
        entry = self.refusals()[-1]
        self.assertEqual((entry.metadata['reason'], entry.metadata['endpoint'], entry.metadata['current']),
                         ('environment_missing', 'pos_sale', 'beta'))
        _no_secret_in(self, json.dumps(entry.metadata))

    def test_an_empty_environment_is_missing_too(self):
        before = self.everything()
        self.assert_refused(self.web(receipt_type='boleta', expected_environment=''), 'environment_missing',
                            'beta', before)

    def test_the_mobile_till_without_the_environment_is_refused(self):
        before = self.everything()
        self.assert_refused(self.v1(receipt_type='boleta'), 'environment_missing', 'beta', before)
        self.assertEqual(self.refusals()[-1].metadata['endpoint'], 'v1_pos_sale')

    def test_a_refused_request_is_refused_again_identically(self):
        before = self.everything()
        first = self.web(receipt_type='boleta')
        again = self.web(receipt_type='boleta')
        self.assertEqual((first.status_code, again.status_code), (409, 409))
        self.assertEqual(first.json(), again.json())
        self.assertEqual(self.everything(), before)

    def test_after_the_refusal_the_same_key_with_the_environment_shown_sells_once(self):
        self.assertEqual(self.web(receipt_type='boleta').status_code, 409)
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        after_sale = self.everything()
        again = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['order_id'], sold.json()['order_id'])
        self.assertEqual(self.everything(), after_sale)
        self.assertEqual(Order.objects.filter(company=self.company).count(), 1)
        self.assertEqual(list(FiscalDocument.objects.values_list('environment', 'series', 'number')),
                         [('beta', 'B001', 1)])

    def test_after_environment_changed_the_same_key_with_the_fresh_environment_sells_once(self):
        before = self.everything()
        self.assert_refused(self.web(receipt_type='boleta', expected_environment='production'),
                            'environment_changed', 'beta', before)
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_a_retry_of_a_sale_already_made_is_answered_even_without_the_environment(self):
        """The mobile app lost the answer and sends the same request again: the same sale, nothing new issued."""
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        after_sale = self.everything()
        again = self.v1(receipt_type='boleta')
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['order_id'], sold.json()['order_id'])
        self.assertEqual(self.everything(), after_sale)

    def test_beta_asks_no_real_emission_confirmation(self):
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.BETA)


@override_settings(**_BETA_ISSUING)
class TheMobileInternalNoteKeepsWorkingTest(_ExplicitBase):
    """API v1 sends no environment. A non-fiscal sale does not need one; a CPE is never issued without it."""

    def test_an_internal_note_without_the_environment_is_recorded(self):
        response = self.v1(receipt_type='sales_note')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertFalse(self.refusals())

    def test_an_internal_note_needs_only_its_own_permission(self):
        self.only_caps('company.view', 'sales.pos.use', 'sales.notes.manage', slug='c3b-solo-notas')
        response = self.v1(receipt_type='sales_note')
        self.assertEqual(response.status_code, 201, response.content)

    def test_a_sale_without_any_receipt_needs_no_environment(self):
        response = self.v1()
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(FiscalDocument.objects.exists())

    def test_without_the_fiscal_permission_a_cpe_is_forbidden_whatever_the_environment(self):
        self.only_caps('company.view', 'sales.pos.use', 'sales.notes.manage', slug='c3b-solo-notas')
        before = self.everything()
        for over in ({}, {'expected_environment': 'beta'}, {'expected_environment': 'production',
                                                             'confirm_real_emission': True}):
            response = self.v1(receipt_type='boleta', **over)
            self.assertEqual(response.status_code, 403, response.content)
            self.assertNotIn('environment', response.json())
            web = self.web(receipt_type='boleta', **over)
            self.assertEqual(web.status_code, 403, web.content)
        self.assertEqual(self.everything(), before)
        self.assertFalse(self.refusals())


# ---------------------------------------------------------------------------
# PRODUCCIÓN: the environment and the explicit confirmation of a real emission
# ---------------------------------------------------------------------------

@override_settings(**NO_ENV, **READY)
class InProductionTheTillConfirmsARealEmissionTest(_ExplicitBase):
    def setUp(self):
        super().setUp()
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()

    def test_without_the_environment_it_is_environment_missing(self):
        before = self.everything()
        self.assert_refused(self.web(receipt_type='boleta', confirm_real_emission=True), 'environment_missing',
                            'production', before)
        self.assert_refused(self.v1(receipt_type='boleta'), 'environment_missing', 'production', before)

    def test_without_the_confirmation_it_is_refused_and_writes_nothing(self):
        before = self.everything()
        for confirm in (None, False, 'true', 1):
            over = {} if confirm is None else {'confirm_real_emission': confirm}
            self.assert_refused(self.web(receipt_type='boleta', expected_environment='production', **over),
                                'production_confirmation_required', 'production', before)
        self.assertEqual({r.metadata['reason'] for r in self.refusals()}, {'production_not_confirmed'})

    def test_confirmed_it_issues_a_production_receipt_once(self):
        sold = self.web(receipt_type='boleta', expected_environment='production', confirm_real_emission=True)
        self.assertEqual(sold.status_code, 201, sold.content)
        again = self.web(receipt_type='boleta', expected_environment='production', confirm_real_emission=True)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(list(FiscalDocument.objects.values_list('environment', 'series', 'number')),
                         [('production', 'B001', 1)])

    def test_after_the_confirmation_refusal_the_same_key_confirmed_sells_once(self):
        self.assertEqual(self.web(receipt_type='boleta', expected_environment='production').status_code, 409)
        sold = self.web(receipt_type='boleta', expected_environment='production', confirm_real_emission=True)
        self.assertEqual(sold.status_code, 201, sold.content)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_the_mobile_internal_note_still_works(self):
        response = self.v1(receipt_type='sales_note')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(FiscalDocument.objects.exists())

    def test_the_context_names_the_issuer_of_a_fiscal_option(self):
        context = self.client.get('/api/admin/pos/context/').json()
        boleta = next(o for o in context['receipt_options'] if o['value'] == 'boleta')
        self.assertEqual(boleta['environment'], 'production')
        self.assertEqual(boleta['issuer'], {'legal_name': 'EMPRESA PRUEBA SAC', 'tax_id': self.company.tax_id})


# ---------------------------------------------------------------------------
# Converting a quote
# ---------------------------------------------------------------------------

@override_settings(**_BETA_ISSUING)
class InBetaAConversionSaysItsEnvironmentTest(_ExplicitBase):
    def setUp(self):
        super().setUp()
        self.quote = self.approved()

    def test_without_the_environment_it_is_refused_and_the_quote_stays_approved(self):
        before = self.everything()
        self.assert_refused(self.convert(self.quote['id'], receipt_type='boleta'), 'environment_missing', 'beta',
                            before)
        self.assertEqual(SalesQuote.objects.get(pk=self.quote['id']).status, SalesQuote.STATUS_APPROVED)
        entry = self.refusals()[-1]
        self.assertEqual((entry.metadata['reason'], entry.metadata['endpoint']),
                         ('environment_missing', 'sales_quote_convert'))

    def test_after_the_refusal_the_same_key_with_the_environment_converts_once(self):
        self.assertEqual(self.convert(self.quote['id'], receipt_type='boleta').status_code, 409)
        converted = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(converted.status_code, 201, converted.content)
        again = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['sale']['order_id'], converted.json()['sale']['order_id'])
        self.assertEqual(Order.objects.filter(source_quote_id=self.quote['id']).count(), 1)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_an_internal_note_conversion_needs_no_environment(self):
        converted = self.convert(self.quote['id'], receipt_type='sales_note')
        self.assertEqual(converted.status_code, 201, converted.content)
        self.assertFalse(FiscalDocument.objects.exists())


@override_settings(**NO_ENV, **READY)
class InProductionAConversionConfirmsARealEmissionTest(_ExplicitBase):
    def setUp(self):
        super().setUp()
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        self.quote = self.approved()

    def test_without_the_confirmation_it_is_refused(self):
        before = self.everything()
        self.assert_refused(self.convert(self.quote['id'], receipt_type='boleta', expected_environment='production'),
                            'production_confirmation_required', 'production', before)
        self.assertEqual(SalesQuote.objects.get(pk=self.quote['id']).status, SalesQuote.STATUS_APPROVED)

    def test_confirmed_it_converts_into_a_production_receipt(self):
        converted = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='production',
                                 confirm_real_emission=True)
        self.assertEqual(converted.status_code, 201, converted.content)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.PRODUCTION)


# ---------------------------------------------------------------------------
# «Emitir» on a previously paid order: the sale stays, only the emission is refused
# ---------------------------------------------------------------------------

class IssuingAPaidOrderIsExplicitTest(_IssueBase):
    def snapshot(self, order):
        order.refresh_from_db()
        return (order.status, order.paid, order.total, order.items.count(),
                FiscalDocument.objects.filter(order=order).count(), self.numbers())

    def test_in_beta_a_new_document_without_the_environment_is_refused_and_the_sale_kept(self):
        self.go_live('beta')
        order = self.order()
        before = self.snapshot(order)
        response = self.issue(order)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_missing', 'beta'))
        self.assertEqual(self.snapshot(order), before)
        self.assertEqual([r.metadata['reason'] for r in self.refusals()], ['environment_missing'])

    def test_in_production_a_new_document_without_the_environment_is_refused(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        before = self.snapshot(order)
        response = self.issue(order, confirm_real_emission=True)
        self.assertEqual((response.status_code, response.data['code']), (409, 'environment_missing'))
        self.assertEqual(self.snapshot(order), before)

    def test_recovery_after_a_409_issues_once_with_the_fresh_context(self):
        self.go_live('beta')
        order = self.order()
        refused = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual((refused.status_code, refused.data['code']), (409, 'environment_changed'))
        context = self.context(order).json()
        first = self.issue(order, expected_environment=context['environment'])
        self.assertEqual(first.status_code, 201, first.data)
        again = self.issue(order, expected_environment=context['environment'])
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data['id'], first.data['id'])
        self.assertEqual(FiscalDocument.objects.filter(order=order).count(), 1)
        self.assertEqual(self.numbers(), [('beta', 501)])

    def test_issuing_that_cannot_run_has_a_stable_code(self):
        from unittest import mock

        from store import fiscal_config

        self.go_live('beta')
        order = self.order()
        with override_settings(FISCAL_ENABLED=False), \
                mock.patch('store.fiscal_views.resolve_credentials',
                           side_effect=fiscal_config.FiscalConfigError('La emisión electrónica no está habilitada.')), \
                mock.patch('store.fiscal_config.fiscal_enabled', return_value=False):
            response = self.issue(order, expected_environment='beta')
        self.assertEqual((response.status_code, response.data['code']), (503, 'issuing_unavailable'))
        self.assertFalse(FiscalDocument.objects.exists())

    def test_an_environment_that_cannot_be_decided_has_a_stable_code(self):
        from unittest import mock

        from store import fiscal_config

        self.go_live('beta')
        order = self.order()
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_views.resolve_credentials', return_value={}), \
                mock.patch('store.fiscal_config.resolve_environment', side_effect=refused):
            response = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual((response.status_code, response.data['code']), (503, 'environment_unavailable'))
        self.assertFalse(FiscalDocument.objects.exists())

    def test_without_the_issue_permission_nothing_is_said_about_the_environment(self):
        from store.tests import _p2d_member

        self.go_live('beta')
        order = self.order()
        viewer, _ = _p2d_member(self.company, 'solo_ver_c3b', ['company.view', 'sales.fiscal.view'])
        client = APIClient()
        client.force_authenticate(viewer)
        response = client.post(f'/api/admin/orders/{order.pk}/fiscal-document/', {}, format='json')
        self.assertIn(response.status_code, (403, 404))
        self.assertNotIn('environment', response.json())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertFalse(self.refusals())


@override_settings(**_BETA_ISSUING)
class AnUndecidableEnvironmentHasAStableCodeAtTheTillTest(_ExplicitBase):
    def test_the_till_answers_400_environment_unavailable(self):
        from unittest import mock

        from store import fiscal_config

        before = self.everything()
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_credentials', return_value={}), \
                mock.patch('store.fiscal_config.resolve_environment', side_effect=refused):
            web = self.web(receipt_type='boleta', expected_environment='production', confirm_real_emission=True)
            mobile = self.v1(receipt_type='boleta', expected_environment='production', confirm_real_emission=True)
            quote = self.approved()
            converted = self.convert(quote['id'], receipt_type='boleta', expected_environment='production',
                                     confirm_real_emission=True)
        for response in (web, mobile, converted):
            self.assertEqual(response.status_code, 400, response.content)
            self.assertEqual(response.json()['code'], 'environment_unavailable')
        self.assertEqual(self.everything()[1:], before[1:])
