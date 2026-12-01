"""
TRADE-IN VALUATION PRO · Phase 7 — the guided assessment and the trade-in quotes in the panel
(docs/adr-trade-in-valuation.md §8 items 4–5, §11 row 7).

What these tests hold, for the reads the new screens start from:
  * the assessment context says what the caller may do and which branches they reach — never a price, never an
    identifier — and it is a courtesy: every write is still decided by its own endpoint;
  * the tariff choices let a valuer pick the device by its words (a search, or the entries an ambiguous match named)
    without the tariff's prices or internal estimates, only active entries, only the caller's company;
  * an issued revision's detail carries the address of its public page (the same one its QR prints); a revision with
    no page carries none, and the list never carries it;
  * each new screen is declared in the H412b parity guard with the capability that opens it and no legacy bridge.
"""
from store import tests as store_tests
from store import trade_in_quote_public as public
from store import trade_in_tariff as tariff
from store.models import TradeInQuote
from store.test_trade_in_assessment import VALUE, VIEW
from store.test_trade_in_quote import QuoteBase

URL = '/api/admin/trade-in/'
MONEY_WORDS = ('base_reception_value', 'max_reception_value', 'refurbishment_cost', 'resale_value', 'target_margin',
               '1000.00', '1200.00', '1777.77', '111.11', '222.22')


class AssessmentScreensDeclaredTest(QuoteBase):
    def test_the_new_screens_are_declared_without_a_legacy_bridge(self):
        expected = store_tests.H412bFrontendLegacyRoleParityTest.EXPECTED
        self.assertEqual(expected['trade-in/assessments/new/page.tsx'], (VALUE, frozenset()))
        self.assertEqual(expected['trade-in/quotes/page.tsx'], (VIEW, frozenset()))
        self.assertEqual(expected['trade-in/quotes/[id]/page.tsx'], (VIEW, frozenset()))


class AssessmentContextTest(QuoteBase):
    def get(self, user, expect=200):
        res = self.api(user).get(f'{URL}assessments/context/')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def test_it_says_what_the_caller_may_do(self):
        body = self.get(self.valuer)
        self.assertEqual(body['can'], {
            'view': True, 'value': True, 'approve': False, 'search_customers': False, 'use_catalog': False,
            'manage_tariff': False, 'choose_target': False})
        self.assertTrue(body['require_identified_customer'])
        self.assertEqual(body['quote_validity_hours'], 96)
        self.assertEqual(self.get(self.approver)['can']['approve'], True)
        self.assertEqual(self.get(self.reader)['can']['value'], False)

    def test_the_other_doors_are_read_from_their_own_capabilities(self):
        from store import finance_test_support as fx

        wide = fx.member(self.company, 'tia_amplio', [VIEW, VALUE, 'service.customers.view', 'products.view',
                                                     'sales.tradein.tariff.manage', 'sales.quotes.manage'])
        self.assertEqual(self.get(wide)['can'], {
            'view': True, 'value': True, 'approve': False, 'search_customers': True, 'use_catalog': True,
            'manage_tariff': True, 'choose_target': True})

    def test_the_policy_decides_whether_a_customer_is_required(self):
        tariff.update_policy(actor=self.boss, company=self.company, data={'require_identified_customer': False})
        self.assertFalse(self.get(self.valuer)['require_identified_customer'])

    def test_only_the_branches_the_caller_reaches(self):
        names = [b['name'] for b in self.get(self.valuer)['branches']]
        self.assertIn('Centro', names)
        self.assertIn('Lejos', names)
        self.assertEqual(names, sorted(names))
        near = self.get(self.near_only)
        self.assertEqual([b['name'] for b in near['branches']], ['Centro'])
        self.assertEqual(near['default_branch'], self.branch.pk)     # the one branch they have

    def test_without_a_trade_in_capability_it_is_refused(self):
        from store import finance_test_support as fx

        nobody = fx.member(self.company, 'tia_nadie', ['sales.quotes.view'])
        self.get(nobody, expect=403)
        self.get(self.admin, expect=403)        # the tariff's own capabilities do not open assessments

    def test_another_company_is_never_selected(self):
        res = self.api(self.stranger).get(f'{URL}assessments/context/', {'company': self.company.pk})
        self.assertEqual(res.status_code, 404)


class TariffChoicesTest(QuoteBase):
    def choices(self, user=None, expect=200, **params):
        res = self.api(user or self.valuer).get(f'{URL}tariff/choices/', params)
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def test_a_search_answers_the_devices_words_without_any_price(self):
        body = self.choices(q='modelo x')
        self.assertEqual(body['results'], [{
            'id': self.entry.pk, 'brand': 'Marca Uno', 'model_name': 'Modelo X 12', 'capacity': '128 GB',
            'sim': 'eSIM', 'region': ''}])
        text = str(body)
        for word in MONEY_WORDS:
            with self.subTest(word=word):
                self.assertNotIn(word, text)

    def test_every_word_must_match_and_a_short_search_answers_nothing(self):
        self.assertEqual(self.choices(q='marca 128')['results'][0]['id'], self.entry.pk)
        self.assertEqual(self.choices(q='marca 256')['results'], [])
        self.assertEqual(self.choices(q='m')['results'], [])
        self.assertEqual(self.choices()['results'], [])

    def test_the_entries_an_ambiguous_match_named(self):
        twin = self.priced(brand='Marca Dos')
        body = self.choices(ids=f'{self.entry.pk},{twin.pk}')
        self.assertEqual(sorted(r['id'] for r in body['results']), sorted([self.entry.pk, twin.pk]))
        self.choices(ids='uno,dos', expect=400)

    def test_only_active_entries_of_the_callers_company(self):
        foreign, _version = tariff.create_entry(actor=self.stranger_admin(), company=self.other, data={
            'brand': 'Marca Uno', 'model_name': 'Modelo X 12', 'capacity': '128 GB',
            'base_reception_value': '900.00', 'max_reception_value': '950.00'})
        tariff.deactivate_entry(actor=self.admin, company=self.company, entry=self.entry, reason='Ya no se recibe')
        self.assertEqual(self.choices(q='modelo')['results'], [])
        self.assertEqual(self.choices(ids=f'{self.entry.pk},{foreign.pk}')['results'], [])

    def test_it_asks_to_value_a_device(self):
        self.choices(user=self.reader, expect=403)
        self.choices(user=self.admin, expect=403)

    def stranger_admin(self):
        from store import finance_test_support as fx

        return fx.member(self.other, 'tia_otro_tarifa', ['sales.tradein.tariff.view', 'sales.tradein.tariff.manage',
                                                          'sales.tradein.tariff.approve'])


class QuotePublicLinkTest(QuoteBase):
    def detail(self, quote_id, user=None):
        res = self.api(user or self.reader).get(f'{URL}quotes/{quote_id}/')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_an_issued_revision_carries_the_address_its_qr_prints(self):
        created = self.quote()
        self.assertIsNone(self.detail(created['id'])['public_url'])
        self.act(created['id'], 'issue')
        row = TradeInQuote.objects.get(pk=created['id'])
        url = self.detail(created['id'])['public_url']
        self.assertEqual(url, public.url_for(row))
        token = url.rsplit('/', 1)[1]
        self.assertEqual(self.client.get(f'/api/trade-in/status/{token}/').status_code, 200)

    def test_the_list_never_carries_it(self):
        created = self.quote()
        self.act(created['id'], 'issue')
        res = self.api(self.reader).get(f'{URL}quotes/', {'status': 'all'})
        self.assertNotIn('public_url', res.json()['results'][0])

    def test_a_revision_never_issued_has_no_page(self):
        pending = self.quote({'pantalla': 'not_working', 'bateria': '90'})
        self.assertEqual(pending['status'], 'pending_approval')
        self.assertIsNone(self.detail(pending['id'])['public_url'])
        self.act(pending['id'], 'reject', user=self.approver, note='No conviene')
        self.assertIsNone(self.detail(pending['id'])['public_url'])

    def test_a_superseded_issued_revision_keeps_its_own_page(self):
        created = self.quote()
        self.act(created['id'], 'issue')
        first_url = self.detail(created['id'])['public_url']
        second = self.act(created['id'], 'revise')
        self.assertEqual(self.detail(created['id'])['public_url'], first_url)
        self.assertIsNone(self.detail(second['id'])['public_url'])


class ApproverStillDecidesTest(QuoteBase):
    def test_the_context_grants_nothing(self):
        """`can.value: false` is a courtesy: opening an assessment is still refused by the server."""
        check = self.clear_check()
        res = self.api(self.reader).post(f'{URL}assessments/', {'device_check': check.pk,
                                                                'tariff_entry': self.entry.pk}, format='json')
        self.assertEqual(res.status_code, 403)


class AssessmentQuoteActionTest(QuoteBase):
    """The review step offers «Generar cotización» only where `POST quotes/` would accept it."""

    def actions(self, assessment_id, user=None):
        res = self.api(user or self.valuer).get(f'{URL}assessments/{assessment_id}/')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['actions']

    def test_an_eligible_calculation_may_be_quoted_by_a_valuer_only(self):
        done = self.calculated()
        self.assertTrue(self.actions(done['id'])['quote'])
        self.assertFalse(self.actions(done['id'], user=self.reader)['quote'])
        self.post('quotes/', {'assessment': done['id']})
        self.assertFalse(self.actions(done['id'])['quote'])          # quoted: frozen

    def test_one_that_needs_approval_may_be_sent_for_it(self):
        done = self.calculated({'pantalla': 'not_working', 'bateria': '90'})
        self.assertEqual(done['eligibility'], 'requires_approval')
        self.assertTrue(self.actions(done['id'])['quote'])

    def test_a_draft_a_blocked_or_a_pending_one_may_not(self):
        draft = self.answered()
        self.assertFalse(self.actions(draft['id'])['quote'])
        pending = self.calculated(check=self.clear_check(clean=False))
        self.assertEqual(pending['eligibility'], 'pending_verification')
        self.assertFalse(self.actions(pending['id'])['quote'])
        self.post('quotes/', {'assessment': pending['id']}, expect=409)


class ReviewFindingsTest(QuoteBase):
    """Review of the phase-7 PR: what the screens need to resume a quoted assessment and to say VENCIDA everywhere."""

    def test_a_quoted_assessment_names_its_live_quote(self):
        done = self.calculated()
        self.assertIsNone(self.api(self.valuer).get(f'{URL}assessments/{done["id"]}/').json()['quote'])
        created = self.post('quotes/', {'assessment': done['id']})
        self.assertEqual(self.api(self.valuer).get(f'{URL}assessments/{done["id"]}/').json()['quote'], created['id'])
        second = self.act(created['id'], 'revise')
        self.assertEqual(self.api(self.valuer).get(f'{URL}assessments/{done["id"]}/').json()['quote'], second['id'])

    def test_the_revisions_say_the_derived_expiry(self):
        from datetime import timedelta

        from django.utils import timezone

        created = self.quote()
        self.act(created['id'], 'issue')
        past = timezone.now() - timedelta(hours=100)
        TradeInQuote.objects.filter(pk=created['id']).update(issued_at=past, valid_until=past + timedelta(hours=96))
        body = self.api(self.reader).get(f'{URL}quotes/{created["id"]}/').json()
        self.assertEqual(body['status'], 'expired')
        self.assertEqual(body['revisions'], [{'id': created['id'], 'revision': 1, 'status': 'expired'}])
