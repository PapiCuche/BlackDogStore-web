"""
SUNAT C3b — second independent review of #476 (2026-12-03).

1. «Emitir» never returns, nor signs, a document of another environment than the one the person confirmed: the
   service compares an existing document (found first, or met through the one-live-per-order race) with the
   environment it was asked for, and the view checks again before signing.
2. A console switch is SERIALIZED against the emissions in flight: an emission holds a shared lock from the moment
   it reads the environment under the series lock until its transaction ends; a console change (the real
   `integrations.service.activate`) takes it exclusively. Two connections, both orders.
3. The fiscal options of the till say which series each branch would use (D1: company, RUC, environment, type and
   series before a real emission).
4. «Emitir» reads the environment on both sides of the credential check, like the till.
6. An environment that cannot be decided under the lock is `environment_unavailable` (400 till, 503 «Emitir»).
7. A 409 for an existing document of another environment says the environment the server operates NOW.
8. A sale answered again (same key) says the environment of ITS document, and still needs the permission its
   receipt needs.

No network and no SUNAT call: nothing here sends.
"""
import threading
import time
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from store import fiscal_config
from store.fiscal_services import FiscalEnvironmentChanged, get_or_create_fiscal_document
from store.models import AdminAuditLog, FiscalDocument, FiscalDocumentStatus, FiscalEnvironment, FiscalSeries, Order
from store.test_sunat_c3b_env_guard import (
    POS, _activate_production, _company_is_the_issuer, _console_says, _series,
)
from store.test_sunat_c3b_explicit_env import _ExplicitBase
from store.test_sunat_c3b_order_issue import _IssueBase
from store.test_sunat_production import NO_ENV, READY, URL as CONSOLE
from store.test_sunat_production import _Base as _ProductionBase
from store.tests import _BETA_ISSUING, Ip1PosBase

POSTGRES = skipUnless(connection.vendor == 'postgresql', 'two connections and advisory locks need PostgreSQL')
HELD = 1.5      # seconds the first connection keeps its lock while the second one tries


def _in_thread(target):
    """Run `target` on its own thread and database connection; `box` gets its result or its error."""
    box = {}

    def run():
        try:
            box['result'] = target()
        except Exception as exc:  # noqa: BLE001 — reported by the test
            box['error'] = exc
        finally:
            connection.close()

    thread = threading.Thread(target=run)
    thread.start()
    return thread, box


class _OrderRaceBase(TransactionTestCase):
    """`test_sunat_production._Base` on real transactions: two connections can see each other's commits."""

    def setUp(self):
        _ProductionBase.setUp(self)

    for _name in ('detail', 'save', 'run_test', 'activate', 'go_live', 'production_series', 'order'):
        locals()[_name] = getattr(_ProductionBase, _name)
    del _name

    def issue(self, order, client=None, **body):
        return (client or self.cashier).post(f'/api/admin/orders/{order.pk}/fiscal-document/', body, format='json')


# ---------------------------------------------------------------------------
# 1. A document of another environment is never handed (nor signed) under this click
# ---------------------------------------------------------------------------

@POSTGRES
@override_settings(**NO_ENV, **READY)
class AProductionDocumentMadeMeanwhileIsNotSignedForABetaClickTest(_OrderRaceBase):
    def test_two_connections(self):
        self.production_series()
        self.go_live('production')
        _console_says(FiscalEnvironment.BETA)
        order = self.order()
        from store import fiscal_views

        real = fiscal_views.get_or_create_fiscal_document

        def somebody_else_issues_in_production_first(*args, **kwargs):
            def other():
                _console_says(FiscalEnvironment.PRODUCTION)
                return get_or_create_fiscal_document(Order.objects.get(pk=order.pk),
                                                     expected_environment=FiscalEnvironment.PRODUCTION)[0].pk
            thread, box = _in_thread(other)
            thread.join(10)
            self.assertIn('result', box, box)
            return real(*args, **kwargs)

        with mock.patch('store.fiscal_views.get_or_create_fiscal_document',
                        side_effect=somebody_else_issues_in_production_first):
            response = self.issue(order, expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_changed', 'production'))
        document = FiscalDocument.objects.get()
        self.assertEqual(document.environment, FiscalEnvironment.PRODUCTION)
        self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)     # not signed under the BETA click


@override_settings(**NO_ENV, **READY)
class TheOneLivePerOrderRaceIsComparedTooTest(_IssueBase):
    def test_the_winner_of_another_environment_is_refused(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        production, _ = get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.PRODUCTION)
        _console_says(FiscalEnvironment.BETA)
        from store import fiscal_services

        real = fiscal_services.original_fiscal_documents
        calls = {'n': 0}

        def blind_first(o):
            calls['n'] += 1
            return FiscalDocument.objects.none() if calls['n'] == 1 else real(o)

        before = self.numbers()
        with mock.patch('store.fiscal_services.original_fiscal_documents', side_effect=blind_first), \
                self.assertRaises(FiscalEnvironmentChanged) as raised:
            get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)
        self.assertEqual((raised.exception.expected, raised.exception.current), ('beta', 'production'))
        self.assertEqual(self.numbers(), before)                 # the BETA number went back
        self.assertEqual(list(FiscalDocument.objects.values_list('pk', flat=True)), [production.pk])

    def test_an_existing_document_of_another_environment_is_refused_when_one_is_asked(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.PRODUCTION)
        with self.assertRaises(FiscalEnvironmentChanged):
            get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)

    def test_without_an_environment_only_an_existing_document_is_returned(self):
        from store.fiscal_services import FiscalError

        self.go_live('beta')
        order = self.order()
        with self.assertRaises(FiscalError):
            get_or_create_fiscal_document(order, expected_environment=None)
        self.assertFalse(FiscalDocument.objects.exists())
        created, _ = get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)
        again, was_created = get_or_create_fiscal_document(order, expected_environment=None)
        self.assertEqual((again.pk, was_created), (created.pk, False))

    def test_the_environment_is_a_required_keyword(self):
        self.go_live('beta')
        with self.assertRaises(TypeError):
            get_or_create_fiscal_document(self.order())


# ---------------------------------------------------------------------------
# 2. A console switch waits for the emissions in flight, and they wait for it
# ---------------------------------------------------------------------------

@POSTGRES
@override_settings(**NO_ENV, **READY)
class TheConsoleSwitchIsSerializedWithEmissionsTest(_OrderRaceBase):
    def prepare_switch_to_production(self):
        """BETA runs; a PRODUCTION draft is saved and tested, ready for the real `activate`."""
        self.production_series()
        self.go_live('beta')
        self.save('production')
        self.assertEqual(self.run_test()['status'], 'ok')
        draft = self.detail()['draft']
        return {'version': draft['version'], 'confirm': draft['activation_confirmation']['word']}

    def activate_from_another_connection(self, body):
        master = get_user_model().objects.get(username='master')

        def other():
            console = APIClient()
            console.force_authenticate(master)
            return console.post(CONSOLE + 'activate/', body, format='json').status_code
        return _in_thread(other)

    def test_a_switch_waits_for_an_emission_that_read_the_environment(self):
        body = self.prepare_switch_to_production()
        order = self.order()
        from store import fiscal_services

        real = fiscal_services._order_to_invoice_data
        seen = {}

        def after_the_read(*args, **kwargs):
            if seen:                    # the data is built again to sign it: the switch is tried once, here
                return real(*args, **kwargs)
            thread, box = self.activate_from_another_connection(body)
            time.sleep(HELD)
            seen['switch_waited'] = thread.is_alive()
            seen['thread'], seen['box'] = thread, box
            return real(*args, **kwargs)

        with mock.patch('store.fiscal_services._order_to_invoice_data', side_effect=after_the_read):
            response = self.issue(order, expected_environment='beta')
        seen['thread'].join(15)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(seen['switch_waited'], 'the console switched while an emission held its environment')
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.BETA)
        # The switch went through once the emission committed (or was refused by the console's own guard).
        self.assertIn(seen['box'].get('result'), (200, 400), seen['box'])

    def test_an_emission_waits_for_a_switch_and_then_refuses(self):
        body = self.prepare_switch_to_production()
        order = self.order()
        from store.integrations.providers.sunat import SunatProvider

        real = SunatProvider.activation_guard
        seen = {}

        def while_switching(provider, *args, **kwargs):
            thread, box = _in_thread(lambda: self.issue(Order.objects.get(pk=order.pk), expected_environment='beta'))
            time.sleep(HELD)
            seen['emission_waited'] = thread.is_alive()
            seen['thread'], seen['box'] = thread, box
            return real(provider, *args, **kwargs)

        console = APIClient()
        console.force_authenticate(get_user_model().objects.get(username='master'))
        with mock.patch.object(SunatProvider, 'activation_guard', autospec=True, side_effect=while_switching):
            switched = console.post(CONSOLE + 'activate/', body, format='json')
        self.assertEqual(switched.status_code, 200, switched.content)
        seen['thread'].join(15)
        self.assertTrue(seen['emission_waited'], 'an emission reserved a number while the console was switching')
        response = seen['box']['result']
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_changed', 'production'))
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(sorted(FiscalSeries.objects.values_list('environment', 'next_number')),
                         [('beta', 500), ('production', 1)])


@POSTGRES
@override_settings(**NO_ENV, **READY)
class TheTillWaitsForASwitchTooTest(TransactionTestCase):
    """The same serialization for a sale at the till (v1): its whole sale transaction holds the shared lock."""

    setUp = Ip1PosBase.setUp
    only_caps = Ip1PosBase.only_caps
    sale_body = Ip1PosBase.sale_body
    stock = Ip1PosBase.stock

    def test_a_switch_waits_for_the_sale(self):
        _company_is_the_issuer(self.company)
        _series(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        _console_says(FiscalEnvironment.BETA)
        self.only_caps('sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')
        till = APIClient()
        till.force_authenticate(self.staff)
        from store import fiscal_services

        real = fiscal_services._order_to_invoice_data
        seen = {}

        def after_the_read(*args, **kwargs):
            if seen:
                return real(*args, **kwargs)

            def other():
                # What the console's activation does first: take the environment exclusively, then write.
                from django.db import transaction
                from store.integrations import registry

                with transaction.atomic():
                    registry.get('sunat').lock_changes()
                    _console_says(FiscalEnvironment.PRODUCTION)
                return True
            thread, box = _in_thread(other)
            time.sleep(HELD)
            seen['switch_waited'] = thread.is_alive()
            seen['thread'] = thread
            return real(*args, **kwargs)

        with mock.patch('store.fiscal_services._order_to_invoice_data', side_effect=after_the_read):
            response = till.post(POS, self.sale_body(receipt_type='boleta', expected_environment='beta'),
                                 format='json')
        seen['thread'].join(15)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertTrue(seen['switch_waited'], 'the console switched while a sale held its environment')
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.BETA)


# ---------------------------------------------------------------------------
# 3. The series, per branch, in the fiscal options
# ---------------------------------------------------------------------------

@override_settings(**_BETA_ISSUING)
class TheFiscalOptionsSayTheSeriesTest(_ExplicitBase):
    def test_each_usable_branch_has_its_series(self):
        context = self.client.get('/api/admin/pos/context/').json()
        boleta = next(o for o in context['receipt_options'] if o['value'] == 'boleta')
        self.assertEqual(boleta['series'], {str(b): 'B001' for b in boleta['branches']})
        self.assertIn(self.branch_a.pk, boleta['branches'])


# ---------------------------------------------------------------------------
# 4, 6 and 7. «Emitir»: both sides of the credentials, an undecidable environment, the current one in a 409
# ---------------------------------------------------------------------------

@override_settings(**NO_ENV, **READY)
class IssuingReviewTest(_IssueBase):
    def test_a_switch_while_the_credentials_are_checked_is_a_409(self):
        self.production_series()
        self.go_live('beta')
        order = self.order()
        answers = iter([FiscalEnvironment.BETA])
        with mock.patch('store.fiscal_views.resolve_credentials', return_value={}), \
                mock.patch('store.fiscal_config.resolve_environment',
                           side_effect=lambda *a, **k: next(answers, FiscalEnvironment.PRODUCTION)):
            response = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['code'], 'environment_changed')
        self.assertFalse(FiscalDocument.objects.exists())
        # The credentials were vetted for BETA and the pin would be production: that difference is the refusal.
        self.assertEqual(self.refusals()[-1].metadata['detail'], 'beta -> production')

    def test_an_environment_undecidable_under_the_lock_is_environment_unavailable(self):
        self.go_live('beta')
        order = self.order()
        before = self.numbers()
        with _undecidable_once_reserving():
            response = self.issue(order, expected_environment='beta')
        self.assertEqual((response.status_code, response.data['code']), (503, 'environment_unavailable'))
        self.assertEqual(self.numbers(), before)
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertIn('environment_unavailable', [r.metadata['reason'] for r in self.refusals()])

    def test_a_409_for_an_existing_document_says_the_current_environment(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.PRODUCTION)
        _console_says(FiscalEnvironment.BETA)
        response = self.issue(order, expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['environment'], 'beta')       # what the server operates now


def _undecidable_once_reserving():
    """`resolve_environment` answers BETA until the number is being reserved, then cannot decide."""
    from store import fiscal_services

    real_reserve = fiscal_services._reserve
    state = {'reserving': False}

    def reserve(series):
        state['reserving'] = True
        return real_reserve(series)

    def environment(company=None):
        if state['reserving']:
            raise fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        return FiscalEnvironment.BETA

    class Both:
        def __enter__(self):
            self.patches = [mock.patch('store.fiscal_services._reserve', side_effect=reserve),
                            mock.patch('store.fiscal_config.resolve_environment', side_effect=environment)]
            for patch in self.patches:
                patch.start()

        def __exit__(self, *exc):
            for patch in reversed(self.patches):
                patch.stop()
    return Both()


@override_settings(**_BETA_ISSUING)
class TheTillReviewTest(_ExplicitBase):
    def test_an_environment_undecidable_under_the_lock_is_environment_unavailable(self):
        before = self.everything()
        with mock.patch('store.fiscal_config.resolve_credentials', return_value={}), _undecidable_once_reserving():
            response = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'environment_unavailable'))
        self.assertEqual(self.everything(), before)

    def test_a_sale_answered_again_says_the_environment_of_its_document(self):
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        self.assertEqual(sold.json()['document_environment'], 'beta')
        again = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual((again.status_code, again.json()['document_environment']), (200, 'beta'))

    def test_a_sale_answered_again_still_needs_the_permission_of_its_receipt(self):
        sold = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(sold.status_code, 201, sold.content)
        self.client = self.only_caps('company.view', 'sales.pos.use', 'sales.notes.manage', slug='c3b-sin-fiscal')
        again = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual(again.status_code, 403, again.content)
        self.assertEqual(Order.objects.filter(company=self.company).count(), 1)
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_issue_refused').exists())
