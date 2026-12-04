"""
SUNAT C3b — re-review of #476 (2026-12-03).

A. A PAUSE or a SWITCH-OFF of the console is checked again under the environment lock, in the transaction that would
   reserve the number: a document is never created after an emergency pause or switch-off that committed in
   between. Stable codes: `issuing_paused` (400) and `issuing_unavailable` (400 till / 503 «Emitir»).
B. The console's exclusive side never queues behind a slow sale (that would stall every new sale behind it): it
   tries for a bounded time and answers 409 «hay emisiones en curso, reintenta», audited; sales keep going.
D. A 409 because the sale already has a document of another environment says which (`document_environment`, the
   document's identifier).
E. An environment that cannot be decided while resolving the series, or while signing, is `environment_unavailable`.
F. The series panel locks the company FOR NO KEY UPDATE: it does not conflict with an emission inserting a document
   of that company (no deadlock with «Emitir»).
"""
import threading
import time
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.test import TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APIClient

from store import fiscal_config
from store.fiscal_services import FiscalEnvironmentUnavailable, get_or_create_fiscal_document
from store.models import AdminAuditLog, FiscalDocument, FiscalEnvironment, FiscalSeries, IntegrationConfig, Order
from store.test_sunat_c3b_env_guard import POS, _activate_production, _company_is_the_issuer, _console_says, _series
from store.test_sunat_c3b_explicit_env import _ExplicitBase
from store.test_sunat_c3b_order_issue import _IssueBase
from store.test_sunat_c3b_review2 import _OrderRaceBase, _in_thread
from store.test_sunat_production import NO_ENV, READY, URL as CONSOLE
from store.tests import _BETA_ISSUING, Ip1PosBase

POSTGRES = skipUnless(connection.vendor == 'postgresql', 'two connections and advisory locks need PostgreSQL')


def _console_in_the_window(test, action, client):
    """
    `fiscal_logo.snapshot` runs after every check made before the transaction and before the environment lock is
    taken: the console's `action` (pause, disable) goes through the REAL service there, from another connection.
    """
    from store import fiscal_logo

    real = fiscal_logo.snapshot
    seen = {}

    def held(*args, **kwargs):
        if not seen:
            thread, box = _in_thread(lambda: client.post(CONSOLE + f'{action}/', {}, format='json').status_code)
            thread.join(15)
            seen['answer'] = box.get('result', box)
        return real(*args, **kwargs)

    return mock.patch('store.fiscal_logo.snapshot', side_effect=held), seen


# ---------------------------------------------------------------------------
# A. Pause and switch-off, again under the lock
# ---------------------------------------------------------------------------

@POSTGRES
@override_settings(**NO_ENV, **READY)
class APauseOrASwitchOffInTheWindowIssuesNothingTest(_OrderRaceBase):
    def console_client(self):
        client = APIClient()
        client.force_authenticate(get_user_model().objects.get(username='master'))
        return client

    def test_emitir_after_a_pause(self):
        self.go_live('beta')
        order = self.order()
        patch, seen = _console_in_the_window(self, 'pause', self.console_client())
        with patch:
            response = self.issue(order, expected_environment='beta')
        self.assertEqual(seen['answer'], 200)
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_paused'))
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(FiscalSeries.objects.get(environment='beta').next_number, 500)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused',
                                                     metadata__reason='issuing_paused').exists())

    def test_emitir_after_a_switch_off(self):
        self.go_live('beta')
        order = self.order()
        patch, seen = _console_in_the_window(self, 'disable', self.console_client())
        with patch:
            response = self.issue(order, expected_environment='beta')
        self.assertEqual(seen['answer'], 200)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'issuing_unavailable'))
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(FiscalSeries.objects.get(environment='beta').next_number, 500)


@POSTGRES
@override_settings(**NO_ENV, **READY)
class TheTillAfterAPauseInTheWindowTest(TransactionTestCase):
    setUp = Ip1PosBase.setUp
    only_caps = Ip1PosBase.only_caps
    sale_body = Ip1PosBase.sale_body
    stock = Ip1PosBase.stock

    def test_the_sale_unwinds(self):
        _company_is_the_issuer(self.company)
        _series(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        _console_says(FiscalEnvironment.BETA)
        self.only_caps('sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')
        till = APIClient()
        till.force_authenticate(self.staff)
        master = APIClient()
        master.force_authenticate(get_user_model().objects.get(username='master-c3b'))
        before = self.stock()
        patch, seen = _console_in_the_window(self, 'pause', master)
        with patch:
            response = till.post(POS, self.sale_body(receipt_type='boleta', expected_environment='beta'),
                                 format='json')
        self.assertEqual(seen['answer'], 200)
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_paused'))
        self.assertFalse(Order.objects.filter(company=self.company).exists())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(self.stock(), before)
        self.assertEqual(set(FiscalSeries.objects.values_list('next_number', flat=True)), {1})


@override_settings(**_BETA_ISSUING)
class TheTillSaysWhyItCannotIssueTest(_ExplicitBase):
    def test_issuing_switched_off_has_a_stable_code(self):
        with override_settings(FISCAL_ENABLED=False):
            response = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_unavailable'))

    def test_a_paused_console_has_a_stable_code(self):
        with mock.patch('store.fiscal_config.new_documents_paused', return_value=True):
            response = self.web(receipt_type='boleta', expected_environment='beta')
            quote = self.approved()
            converted = self.convert(quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_paused'))
        self.assertEqual((converted.status_code, converted.json()['code']), (400, 'issuing_paused'))


# ---------------------------------------------------------------------------
# B. The console never queues behind a slow sale
# ---------------------------------------------------------------------------

def _hold_shared(release):
    """Another connection holds the shared environment lock (a slow sale) until `release` is set."""
    taken = threading.Event()

    def other():
        with transaction.atomic():
            fiscal_config.lock_environment(exclusive=False)
            taken.set()
            release.wait(20)
        return True
    thread, box = _in_thread(other)
    assert taken.wait(10), 'the shared lock was not taken'
    return thread, box


@POSTGRES
@override_settings(**NO_ENV, **READY, FISCAL_ENVIRONMENT_LOCK_WAIT_SECONDS=0.5)
class TheConsoleDoesNotQueueBehindASlowSaleTest(_OrderRaceBase):
    def test_a_change_gives_up_clearly_and_is_audited(self):
        self.go_live('beta')
        master = APIClient()
        master.force_authenticate(get_user_model().objects.get(username='master'))
        release = threading.Event()
        thread, _ = _hold_shared(release)
        try:
            started = time.monotonic()
            response = master.post(CONSOLE + 'pause/', {}, format='json')
            waited = time.monotonic() - started
        finally:
            release.set()
            thread.join(10)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn('emisiones', response.json()['detail'])
        self.assertLess(waited, 5)
        self.assertFalse(IntegrationConfig.objects.get(provider='sunat', slot='active').paused)
        entry = AdminAuditLog.objects.filter(action='integration_change_blocked').latest('pk')
        self.assertEqual(entry.metadata['change'], 'pause')

    def test_sales_are_not_stalled_while_a_change_waits(self):
        self.go_live('beta')
        master = APIClient()
        master.force_authenticate(get_user_model().objects.get(username='master'))
        release = threading.Event()
        holder, _ = _hold_shared(release)
        try:
            change, _ = _in_thread(lambda: master.post(CONSOLE + 'pause/', {}, format='json').status_code)
            time.sleep(0.1)                  # the change is trying now

            def another_sale():
                started = time.monotonic()
                with transaction.atomic():
                    fiscal_config.lock_environment(exclusive=False)
                return time.monotonic() - started
            sale, box = _in_thread(another_sale)
            sale.join(5)
            self.assertIn('result', box, 'a new sale waited behind the console change')
            self.assertLess(box['result'], 0.4)
        finally:
            release.set()
            holder.join(10)
            change.join(10)


# ---------------------------------------------------------------------------
# D, E. What the refusals say
# ---------------------------------------------------------------------------

@override_settings(**NO_ENV, **READY)
class TheRefusalsSayWhatTheyAreAboutTest(_IssueBase):
    def test_a_document_of_another_environment_is_named(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        document, _ = get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.PRODUCTION)
        _console_says(FiscalEnvironment.BETA)
        response = self.issue(order, expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment'], response.data['document_environment']),
                         ('environment_changed', 'beta', 'production'))
        self.assertEqual(response.data['document'], {'id': document.pk, 'identifier': document.document_id,
                                                     'environment': 'production'})

    def test_an_environment_undecidable_while_resolving_the_series(self):
        self.go_live('beta')
        order = self.order()
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_environment', side_effect=refused), \
                self.assertRaises(FiscalEnvironmentUnavailable):
            get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)

    def test_an_environment_undecidable_while_signing(self):
        self.go_live('beta')
        order = self.order()
        get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)
        def undecidable(document):
            raise FiscalEnvironmentUnavailable('SUNAT PRODUCCIÓN no está disponible para esta empresa.')

        with mock.patch('store.fiscal_services.refuse_signing_in_another_environment', side_effect=undecidable):
            response = self.issue(order)
        self.assertEqual((response.status_code, response.data['code']), (503, 'environment_unavailable'))

    def test_signing_refuses_with_the_environment_error_when_it_cannot_be_decided(self):
        from store.fiscal_services import refuse_signing_in_another_environment

        self.go_live('beta')
        order = self.order()
        document, _ = get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_environment', side_effect=refused), \
                self.assertRaises(FiscalEnvironmentUnavailable):
            refuse_signing_in_another_environment(document)


# ---------------------------------------------------------------------------
# F. The series panel does not take a lock an emission would conflict with
# ---------------------------------------------------------------------------

class TheSeriesPanelLocksTheCompanyWithoutTheKeyTest(_IssueBase):
    def test_no_key_update(self):
        series = self.production_series()
        master = APIClient()
        master.force_authenticate(get_user_model().objects.get(username='master'))
        with CaptureQueriesContext(connection) as queries:
            response = master.patch(f'/api/admin/fiscal-series/{series.pk}/', {'next_number': 5}, format='json')
        self.assertEqual(response.status_code, 200, response.content)
        company_locks = [q['sql'] for q in queries.captured_queries
                         if 'FROM "store_company" WHERE' in q['sql'] and ' FOR ' in q['sql']]
        self.assertTrue(company_locks)
        self.assertTrue(all('FOR NO KEY UPDATE' in sql for sql in company_locks), company_locks)
