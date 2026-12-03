"""
SUNAT C3b, first slice — a sale is issued in the SUNAT environment the cashier saw, or not at all.

C3a (#468) made the till send `expected_environment` and answer 409 `environment_changed`. What is
pinned here closes what it left open (`docs/sunat-estado-2026-11.md`, §6, C3b):

- the till PINS the environment it checked at the start of the charge and the document is
  issued in that one; a series of another environment met later (the console switched in
  between) is the same 409, never a document in an environment nobody was shown;
- an environment the server cannot decide (production chosen and not usable) is a clear
  refusal before anything is written, never a 500;
- converting a quote into a sale carries `expected_environment` with the same semantics as
  the till: one that does not say it is refused, in BETA too (owner decision 2026-11-30,
  `test_sunat_c3b_explicit_env.py`), and in production the real emission is confirmed;
- a retry with the same key answers the sale already made, whatever the environment says
  now: never a second sale nor a second document;
- the console switched in EITHER direction (BETA→PRODUCCIÓN, PRODUCCIÓN→BETA) between the
  confirmation and the document is a 409 that writes nothing, also when the switch is committed
  by another database connection while the sale's transaction is open, and also when it lands
  between the series check and the number reservation (re-read under the series lock);
- every refused mismatch is audited in the company that refused it, with no secret in the
  answer nor in the entry; another company's console never hands this one a document or a number.

No network and no SUNAT call: nothing here signs or sends.
"""
import json
import threading
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TransactionTestCase, override_settings
from rest_framework.test import APIClient

from store import fiscal_config
from store.models import (
    AdminAuditLog, FiscalDocument, FiscalEnvironment, FiscalSeries, IntegrationConfig, Membership, Order, SalesQuote,
)
from store.test_sales_quotes import URL as QUOTES, QuoteBase
from store.test_sunat_production import NO_ENV, P12_PASSWORD, READY, RUC, SOL_PASSWORD, URL as CONSOLE, _secrets
from store.tests import _BETA_ISSUING, Ip1PosBase, _assign, _m7_login, _m7_stock, _m7_user, _role

POSTGRES = skipUnless(connection.vendor == 'postgresql', 'two connections and advisory locks need PostgreSQL')
POS = '/api/v1/internal/ip1-tienda/sales/pos/sales/'
QUOTE_CAPS = ('company.view', 'sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage',
              'sales.quotes.view', 'sales.quotes.manage')


def _company_is_the_issuer(company):
    company.tax_id = RUC
    company.legal_name = 'EMPRESA PRUEBA SAC'
    company.save()


def _series(company, environment=FiscalEnvironment.BETA, **extra):
    return [FiscalSeries.objects.create(company=company, document_type=kind, series=series,
                                        environment=environment, **extra)
            for kind, series in [('01', 'F001'), ('03', 'B001')]]


def _console_says(environment):
    """What a MASTER switching the console commits: the active row's environment, nothing else."""
    row = IntegrationConfig.objects.get(provider=fiscal_config.CONSOLE_PROVIDER, company__isnull=True,
                                        slot='active')
    row.public = {**row.public, 'environment': environment}
    row.save(update_fields=['public'])


def _no_secret_in(test, *texts):
    for text in texts:
        for secret in (SOL_PASSWORD, P12_PASSWORD, 'BEGIN', 'PRIVATE KEY'):
            test.assertNotIn(secret, text)


def _activate_production():
    """The MASTER switches the console to PRODUCTION, as in the runbook (§6.1, step 6)."""
    master = get_user_model().objects.create_superuser('master-c3b', 'm@example.com', 'x')
    console = APIClient()
    console.force_authenticate(master)
    body = {'public': {'environment': 'production', 'ruc': RUC, 'sol_user': 'FACTURADOR'}, 'secrets': _secrets()}
    assert console.put(CONSOLE + 'draft/', body, format='json').status_code == 200
    assert console.post(CONSOLE + 'test/', {}, format='json').json()['status'] == 'ok'
    version = console.get(CONSOLE).json()['draft']['version']
    response = console.post(CONSOLE + 'activate/', {'version': version, 'confirm': f'PRODUCCION {RUC}'},
                            format='json')
    assert response.status_code == 200, response.content


# ---------------------------------------------------------------------------
# The till
# ---------------------------------------------------------------------------

@override_settings(**_BETA_ISSUING)
class TheTillIssuesInTheEnvironmentItPinnedTest(Ip1PosBase):
    def setUp(self):
        super().setUp()
        self.client = self.only_caps('sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')
        _company_is_the_issuer(self.company)
        _series(self.company)
        # What the console would hand out if it had switched between the check and the series.
        self.production_boleta = FiscalSeries.objects.create(
            company=self.company, document_type='03', series='B900', environment=FiscalEnvironment.PRODUCTION)

    def sell(self, **over):
        return self.client.post(POS, self.sale_body(receipt_type='boleta', **over), format='json')

    def assert_nothing_written(self, before):
        self.assertFalse(Order.objects.filter(company=self.company).exists())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(self.stock(), before)
        # Neither environment's numbering moved: BETA's F001/B001 nor production's B900.
        self.assertEqual(set(FiscalSeries.objects.values_list('next_number', flat=True)), {1})

    def test_a_screen_that_says_nothing_issues_nothing_even_in_beta(self):
        """Owner decision 2026-11-30: no environment is never read as BETA (409 `environment_missing`)."""
        before = self.stock()
        with mock.patch('store.fiscal_config.resolve_series', return_value=self.production_boleta):
            response = self.sell()
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_missing', 'beta'))
        self.assert_nothing_written(before)

    def test_a_series_of_another_environment_than_the_one_shown_is_the_same_409(self):
        before = self.stock()
        with mock.patch('store.fiscal_config.resolve_series', return_value=self.production_boleta):
            response = self.sell(expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['code'], 'environment_changed')
        self.assert_nothing_written(before)

    def test_an_environment_the_server_cannot_decide_is_a_clear_refusal_not_a_500(self):
        before = self.stock()
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_credentials', return_value={}), \
                mock.patch('store.fiscal_config.resolve_environment', side_effect=refused):
            response = self.sell(expected_environment='beta')
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('SUNAT PRODUCCIÓN no está disponible', response.data['detail'])
        self.assert_nothing_written(before)

    def test_a_switch_while_the_credentials_are_checked_is_a_409(self):
        """The issuer checks ran for one environment; the sale would be pinned to another: refused."""
        before = self.stock()
        answers = iter([FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION])
        beta_boleta = FiscalSeries.objects.get(company=self.company, series='B001')
        # The series stays BETA, so only the check around the credentials can tell the switch.
        with mock.patch('store.fiscal_config.resolve_credentials', return_value={}), \
                mock.patch('store.fiscal_config.resolve_series', return_value=beta_boleta), \
                mock.patch('store.fiscal_config.resolve_environment',
                           side_effect=lambda *a, **k: next(answers, FiscalEnvironment.PRODUCTION)):
            response = self.sell(expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_changed', 'production'))
        self.assert_nothing_written(before)

    def test_a_retry_after_the_environment_changed_answers_the_same_sale_and_issues_nothing_new(self):
        first = self.sell(expected_environment='beta')
        self.assertEqual(first.status_code, 201, first.data)
        # The answer was lost; meanwhile the screen reloaded and shows another environment.
        again = self.sell(expected_environment='production')
        self.assertEqual(again.status_code, 200, again.data)
        self.assertEqual(again.data['order_id'], first.data['order_id'])
        self.assertEqual(Order.objects.filter(company=self.company).count(), 1)
        self.assertEqual(FiscalDocument.objects.count(), 1)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.BETA)


# ---------------------------------------------------------------------------
# Converting a quote
# ---------------------------------------------------------------------------

@override_settings(**_BETA_ISSUING)
class AQuoteIsConvertedInTheEnvironmentShownTest(QuoteBase):
    def setUp(self):
        super().setUp()
        _company_is_the_issuer(self.company)
        _series(self.company)
        self.client = self.only_caps(*QUOTE_CAPS)
        self.quote = self.approved()

    def test_another_environment_than_the_one_shown_is_a_409_and_writes_nothing(self):
        before = self.counts()
        response = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='production')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']), ('environment_changed', 'beta'))
        self.assertEqual(self.counts(), before)
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(SalesQuote.objects.get(pk=self.quote['id']).status, SalesQuote.STATUS_APPROVED)
        self.assertEqual(FiscalSeries.objects.get(company=self.company, series='B001').next_number, 1)

    def test_the_environment_shown_converts_and_issues_there(self):
        response = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(response.status_code, 201, response.content)
        order_id = response.json()['sale']['order_id']
        self.assertEqual(FiscalDocument.objects.get(order_id=order_id).environment, FiscalEnvironment.BETA)

    def test_a_retry_after_the_environment_changed_answers_the_same_sale(self):
        first = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(first.status_code, 201, first.content)
        again = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='production')
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['sale']['order_id'], first.json()['sale']['order_id'])
        self.assertEqual(Order.objects.filter(source_quote_id=self.quote['id']).count(), 1)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_a_series_of_another_environment_after_the_check_is_a_409(self):
        production = FiscalSeries.objects.create(
            company=self.company, document_type='03', series='B900', environment=FiscalEnvironment.PRODUCTION)
        before = self.counts()
        with mock.patch('store.fiscal_config.resolve_series', return_value=production):
            response = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()['code'], 'environment_changed')
        self.assertEqual(self.counts(), before)
        self.assertFalse(FiscalDocument.objects.exists())

    def test_the_quote_context_tells_the_screen_which_environment_to_send(self):
        context = self.client.get(f'{QUOTES}context/').json()
        boleta = next(o for o in context['receipt_options'] if o['value'] == 'boleta')
        self.assertEqual(boleta['environment'], 'beta')


@override_settings(**NO_ENV, **READY)
class InProductionAConversionMustSayWhatItShowedTest(QuoteBase):
    def setUp(self):
        super().setUp()
        _company_is_the_issuer(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        self.client = self.only_caps(*QUOTE_CAPS)
        self.quote = self.approved()

    def test_without_the_environment_it_is_a_409_and_nothing_is_written(self):
        before = self.counts()
        response = self.convert(self.quote['id'], receipt_type='boleta')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_missing', 'production'))
        self.assertEqual(self.counts(), before)
        self.assertEqual(SalesQuote.objects.get(pk=self.quote['id']).status, SalesQuote.STATUS_APPROVED)

    def test_saying_beta_while_production_operates_is_a_409(self):
        response = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.json()['code'], 'environment_changed')
        self.assertFalse(FiscalDocument.objects.exists())

    def test_saying_production_converts_into_a_production_receipt(self):
        response = self.convert(self.quote['id'], receipt_type='boleta', expected_environment='production',
                                confirm_real_emission=True)
        self.assertEqual(response.status_code, 201, response.content)
        document = FiscalDocument.objects.get(order_id=response.json()['sale']['order_id'])
        self.assertEqual(document.environment, FiscalEnvironment.PRODUCTION)

    def test_a_conversion_without_a_receipt_needs_no_environment(self):
        response = self.convert(self.quote['id'])
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(FiscalDocument.objects.exists())


# ---------------------------------------------------------------------------
# The console switches between the confirmation and the document, in both directions
# ---------------------------------------------------------------------------

def _switching_series(environment):
    """`resolve_series` as it runs right after somebody switched the console to `environment` and committed."""
    real = fiscal_config.resolve_series

    def switched(*args, **kwargs):
        _console_says(environment)
        return real(*args, **kwargs)
    return mock.patch('store.fiscal_config.resolve_series', side_effect=switched)


@override_settings(**NO_ENV, **READY)
class TheConsoleSwitchesMidSaleTest(QuoteBase):
    """
    Both environments have their own series (same names, separate rows and numbering). The console
    starts in one and is switched to the other after the till pinned its environment.
    """

    def setUp(self):
        super().setUp()
        _company_is_the_issuer(self.company)
        _series(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        self.client = self.only_caps(*QUOTE_CAPS)
        self.till = APIClient()
        self.till.force_authenticate(self.staff)

    def start_in(self, environment):
        _console_says(environment)
        self.assertEqual(fiscal_config.resolve_environment(self.company), environment)

    def numbers(self):
        return sorted(FiscalSeries.objects.filter(company=self.company).values_list(
            'series', 'environment', 'next_number'))

    def sell(self, expected, key='c3b-sale-000001'):
        return self.till.post(POS, self.sale_body(receipt_type='boleta', expected_environment=expected,
                                                  confirm_real_emission=True, idempotency_key=key), format='json')

    def assert_refused_and_audited(self, response, *, current, endpoint, before):
        self.assertEqual(response.status_code, 409, response.content)
        body = response.json()
        self.assertEqual((body['code'], body['environment']), ('environment_changed', current))
        self.assertEqual((self.counts(), self.numbers()), before)
        self.assertFalse(FiscalDocument.objects.exists())
        entry = AdminAuditLog.objects.get(action='fiscal_issue_refused')
        self.assertEqual(entry.company_id, self.company.pk)
        self.assertEqual((entry.metadata['reason'], entry.metadata['endpoint'], entry.metadata['current']),
                         ('environment_changed', endpoint, current))
        _no_secret_in(self, response.content.decode(), json.dumps(entry.metadata))
        return entry

    def test_till_beta_to_production(self):
        self.start_in(FiscalEnvironment.BETA)
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.PRODUCTION):
            response = self.sell('beta')
        self.assert_refused_and_audited(response, current='production', endpoint='v1_pos_sale', before=before)

    def test_till_production_to_beta(self):
        self.start_in(FiscalEnvironment.PRODUCTION)
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.BETA):
            response = self.sell('production')
        self.assert_refused_and_audited(response, current='beta', endpoint='v1_pos_sale', before=before)

    def test_quote_beta_to_production(self):
        self.start_in(FiscalEnvironment.BETA)
        quote = self.approved()
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.PRODUCTION):
            response = self.convert(quote['id'], receipt_type='boleta', expected_environment='beta')
        self.assert_refused_and_audited(response, current='production', endpoint='sales_quote_convert',
                                        before=before)
        self.assertEqual(SalesQuote.objects.get(pk=quote['id']).status, SalesQuote.STATUS_APPROVED)

    def test_quote_production_to_beta(self):
        self.start_in(FiscalEnvironment.PRODUCTION)
        quote = self.approved()
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.BETA):
            response = self.convert(quote['id'], receipt_type='boleta', expected_environment='production',
                                    confirm_real_emission=True)
        entry = self.assert_refused_and_audited(response, current='beta', endpoint='sales_quote_convert',
                                                before=before)
        self.assertEqual((entry.target_type, entry.target_id), ('sales_quote', str(quote['id'])))
        self.assertEqual(SalesQuote.objects.get(pk=quote['id']).status, SalesQuote.STATUS_APPROVED)

    def web_sell(self, expected, key='c3b-web-000001'):
        """The web till (`/api/admin/pos/sales/`), the one the panel's cash desk calls."""
        return self.client.post('/api/admin/pos/sales/', self.sale_body(
            receipt_type='boleta', expected_environment=expected, confirm_real_emission=True, idempotency_key=key),
            format='json')

    def test_web_till_beta_to_production(self):
        self.start_in(FiscalEnvironment.BETA)
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.PRODUCTION):
            response = self.web_sell('beta')
        self.assert_refused_and_audited(response, current='production', endpoint='pos_sale', before=before)

    def test_web_till_production_to_beta(self):
        self.start_in(FiscalEnvironment.PRODUCTION)
        before = (self.counts(), self.numbers())
        with _switching_series(FiscalEnvironment.BETA):
            response = self.web_sell('production')
        self.assert_refused_and_audited(response, current='beta', endpoint='pos_sale', before=before)

    def test_web_till_mismatch_on_arrival_is_a_409_and_audited(self):
        self.start_in(FiscalEnvironment.BETA)
        before = (self.counts(), self.numbers())
        entry = self.assert_refused_and_audited(self.web_sell('production'), current='beta', endpoint='pos_sale',
                                                before=before)
        self.assertEqual(entry.metadata['expected'], 'production')

    def test_web_till_in_the_environment_shown_sells(self):
        self.start_in(FiscalEnvironment.PRODUCTION)
        response = self.web_sell('production')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.PRODUCTION)

    def test_a_mismatch_on_arrival_is_audited_too(self):
        self.start_in(FiscalEnvironment.PRODUCTION)
        response = self.sell('beta')
        self.assertEqual(response.status_code, 409, response.content)
        entry = AdminAuditLog.objects.get(action='fiscal_issue_refused', company=self.company)
        self.assertEqual((entry.metadata['expected'], entry.metadata['current']), ('beta', 'production'))

    def test_each_environment_numbers_its_own_series(self):
        self.start_in(FiscalEnvironment.BETA)
        self.assertEqual(self.sell('beta').status_code, 201)
        self.start_in(FiscalEnvironment.PRODUCTION)
        self.assertEqual(self.sell('production', key='c3b-sale-000002').status_code, 201)
        self.assertEqual(sorted(FiscalDocument.objects.values_list('environment', 'series', 'number')),
                         [('beta', 'B001', 1), ('production', 'B001', 1)])
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_issue_refused').exists())


@override_settings(**NO_ENV, **READY)
class AnotherCompanysConsoleNeverIssuesHereTest(Ip1PosBase):
    """
    Company A operates PRODUCTION. Company B (its own RUC, its own BETA series) never receives a
    document, a number or an environment from A's console.

    NOT a C3b isolation test in the strict sense: with one Clave SOL per installation (G6, still open)
    B is refused by the issuer check (`resolve_credentials`) before any C3b code runs, in whatever
    environment A operates. What it pins is that this refusal stays closed and clean (400, no secret,
    nothing of A or B written) and that B's internal sales note keeps working.
    """

    def setUp(self):
        super().setUp()
        _company_is_the_issuer(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _series(self.other)
        _activate_production()
        _m7_stock(self.foreign_branch, self.foreign_product, 5)
        user = _m7_user('c3b_ajena')
        membership = Membership.objects.create(user=user, company=self.other, role='sales', is_active=True)
        _assign(membership, _role(self.other, 'Caja ajena', slug='c3b-ajena', capabilities=[
            'sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage']))
        self.b = _m7_login('c3b_ajena')

    def sell_in_b(self, key='c3b-ajena-000001', **over):
        body = {'branch': self.foreign_branch.pk, 'items': [{'product': self.foreign_product.pk, 'quantity': 1}],
                'payment_method': 'cash', 'amount_received': '90.00', 'idempotency_key': key,
                'terms_confirmed': True, **over}
        return self.b.post('/api/v1/internal/ip1-ajena/sales/pos/sales/', body, format='json')

    def test_b_is_refused_clearly_and_nothing_of_a_moves(self):
        for expected in ('beta', 'production', None):
            over = {'receipt_type': 'boleta'}
            if expected:
                over['expected_environment'] = expected
            response = self.sell_in_b(**over)
            self.assertEqual(response.status_code, 400, response.content)
            _no_secret_in(self, response.content.decode())
        self.assertFalse(Order.objects.filter(company=self.other).exists())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(set(FiscalSeries.objects.values_list('next_number', flat=True)), {1})
        self.assertFalse(AdminAuditLog.objects.filter(action='fiscal_issue_refused', company=self.company).exists())

    def test_b_still_records_its_internal_note(self):
        response = self.sell_in_b(receipt_type='sales_note')
        self.assertEqual(response.status_code, 201, response.content)
        self.assertFalse(FiscalDocument.objects.exists())


# ---------------------------------------------------------------------------
# A real race: the switch is committed by another connection while the sale's transaction is open
# ---------------------------------------------------------------------------

@POSTGRES
@override_settings(**NO_ENV, **READY)
class ASwitchCommittedByAnotherTransactionTest(TransactionTestCase):
    """
    Real PostgreSQL, two connections. The sale is held right after it pinned its environment; a
    second thread (its own connection, its own transaction) switches the console and commits; then
    the sale goes on and reads the committed switch. It must not issue in the environment it did
    not confirm.
    """

    setUp = Ip1PosBase.setUp
    only_caps = Ip1PosBase.only_caps
    sale_body = Ip1PosBase.sale_body
    stock = Ip1PosBase.stock

    def race(self, start, switch_to):
        _company_is_the_issuer(self.company)
        _series(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        _console_says(start)
        self.only_caps('sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')
        till = APIClient()
        till.force_authenticate(self.staff)
        real = fiscal_config.resolve_series
        done = {}

        def other_transaction():
            try:
                _console_says(switch_to)        # autocommit: committed when it returns
                done['committed'] = True
            finally:
                connection.close()

        def held(*args, **kwargs):
            thread = threading.Thread(target=other_transaction)
            thread.start()
            thread.join(timeout=10)
            self.assertTrue(done.get('committed'), 'the other transaction did not commit (blocked?)')
            return real(*args, **kwargs)

        before = self.stock()
        with mock.patch('store.fiscal_config.resolve_series', side_effect=held):
            response = till.post(POS, self.sale_body(receipt_type='boleta', expected_environment=start,
                                                     confirm_real_emission=True), format='json')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_changed', switch_to))
        self.assertFalse(Order.objects.filter(company=self.company).exists())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(self.stock(), before)
        self.assertEqual(set(FiscalSeries.objects.values_list('next_number', flat=True)), {1})
        self.assertEqual(fiscal_config.resolve_environment(self.company), switch_to)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused', company=self.company).exists())

    def test_beta_to_production(self):
        self.race(FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION)

    def test_production_to_beta(self):
        self.race(FiscalEnvironment.PRODUCTION, FiscalEnvironment.BETA)

# ---------------------------------------------------------------------------
# «Emitir» on an existing paid order (web checkout): the same pin
# ---------------------------------------------------------------------------

from store.test_sunat_production import _Base as _ProductionBase  # noqa: E402


@override_settings(**READY)
class IssuingAnExistingOrderIsPinnedTooTest(_ProductionBase):
    """
    `POST /api/admin/orders/<pk>/fiscal-document/` pins the environment after vetting the credentials;
    a console switched before the series is reserved is a 409 that writes nothing, in both directions.
    """

    def setUp(self):
        super().setUp()
        self.production = self.production_series()

    def issue(self, order, **body):
        return self.cashier.post(f'/api/admin/orders/{order.pk}/fiscal-document/', body, format='json')

    def assert_refused(self, response, current):
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual((response.data['code'], response.data['environment']), ('environment_changed', current))
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(sorted(FiscalSeries.objects.values_list('environment', 'next_number')),
                         [('beta', 500), ('production', 1)])
        entry = AdminAuditLog.objects.get(action='fiscal_issue_refused', company=self.company)
        self.assertEqual((entry.metadata['reason'], entry.metadata['endpoint']),
                         ('environment_changed', 'order_fiscal_document'))
        _no_secret_in(self, json.dumps(entry.metadata), str(response.data))

    def test_beta_to_production(self):
        self.go_live('beta')
        order = self.order()
        with _switching_series(FiscalEnvironment.PRODUCTION):
            self.assert_refused(self.issue(order, expected_environment='beta'), 'production')

    def test_production_to_beta(self):
        self.go_live('production')
        order = self.order()
        with _switching_series(FiscalEnvironment.BETA):
            self.assert_refused(self.issue(order, expected_environment='production', confirm_real_emission=True),
                                'beta')

    def test_without_a_switch_it_issues_in_the_pinned_environment_once(self):
        self.go_live('production')
        order = self.order()
        first = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual(first.status_code, 201, first.data)
        again = self.issue(order)
        self.assertIn(again.status_code, (200, 201), again.data)
        self.assertEqual(again.data['id'], first.data['id'])
        self.assertEqual(FiscalDocument.objects.get().environment, FiscalEnvironment.PRODUCTION)


# ---------------------------------------------------------------------------
# The window between the environment check and the number reservation (coordinator review of #476)
# ---------------------------------------------------------------------------

def _in_the_window(test, switch_to):
    """
    `fiscal_logo.snapshot` runs AFTER the series' environment was compared with the pinned one and BEFORE the
    series row is locked to reserve the number: exactly the window. Another connection switches the console there
    and commits; the emission must notice it under the lock, in the transaction that would reserve the number.
    """
    from store import fiscal_logo

    real = fiscal_logo.snapshot
    done = {}

    def other_transaction():
        try:
            _console_says(switch_to)
            done['committed'] = True
        finally:
            connection.close()

    def held(*args, **kwargs):
        thread = threading.Thread(target=other_transaction)
        thread.start()
        thread.join(timeout=10)
        test.assertTrue(done.get('committed'), 'the other transaction did not commit (blocked?)')
        return real(*args, **kwargs)

    return mock.patch('store.fiscal_logo.snapshot', side_effect=held)


@POSTGRES
@override_settings(**NO_ENV, **READY)
class ASwitchBetweenTheCheckAndTheNumberTest(TransactionTestCase):
    """Real PostgreSQL, two connections: the till's sale (v1) with the console switched inside the window."""

    setUp = Ip1PosBase.setUp
    only_caps = Ip1PosBase.only_caps
    sale_body = Ip1PosBase.sale_body
    stock = Ip1PosBase.stock

    def window(self, start, switch_to):
        _company_is_the_issuer(self.company)
        _series(self.company)
        _series(self.company, environment=FiscalEnvironment.PRODUCTION)
        _activate_production()
        _console_says(start)
        self.only_caps('sales.pos.use', 'sales.fiscal.issue', 'sales.notes.manage')
        till = APIClient()
        till.force_authenticate(self.staff)
        before = self.stock()
        with _in_the_window(self, switch_to):
            response = till.post(POS, self.sale_body(receipt_type='boleta', expected_environment=start,
                                                     confirm_real_emission=True), format='json')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_changed', switch_to))
        self.assertFalse(Order.objects.filter(company=self.company).exists())
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(self.stock(), before)
        self.assertEqual(set(FiscalSeries.objects.values_list('next_number', flat=True)), {1})

    def test_beta_to_production(self):
        self.window(FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION)

    def test_production_to_beta(self):
        self.window(FiscalEnvironment.PRODUCTION, FiscalEnvironment.BETA)


@POSTGRES
@override_settings(**NO_ENV, **READY)
class ASwitchBetweenTheCheckAndTheNumberOfAPaidOrderTest(TransactionTestCase):
    """The same window for «Emitir» on a paid order (no outer transaction there): the paid sale stays as it was."""

    def setUp(self):
        _ProductionBase.setUp(self)

    for _name in ('detail', 'save', 'run_test', 'activate', 'go_live', 'production_series', 'order'):
        locals()[_name] = getattr(_ProductionBase, _name)
    del _name

    def window(self, start, switch_to):
        self.production = self.production_series()
        self.go_live(start)
        order = self.order()
        with _in_the_window(self, switch_to):
            response = self.cashier.post(f'/api/admin/orders/{order.pk}/fiscal-document/', {
                'expected_environment': start, 'confirm_real_emission': True}, format='json')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual((response.json()['code'], response.json()['environment']),
                         ('environment_changed', switch_to))
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(sorted(FiscalSeries.objects.values_list('environment', 'next_number')),
                         [('beta', 500), ('production', 1)])
        order.refresh_from_db()
        self.assertEqual((order.status, order.paid), (Order.Status.PAID, True))
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused', company=self.company).exists())

    def test_beta_to_production(self):
        self.window(FiscalEnvironment.BETA, FiscalEnvironment.PRODUCTION)

    def test_production_to_beta(self):
        self.window(FiscalEnvironment.PRODUCTION, FiscalEnvironment.BETA)
