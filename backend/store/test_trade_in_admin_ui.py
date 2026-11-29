"""
TRADE-IN VALUATION PRO · Phase 6 — the panel screens of the tariff, the rules and the settings
(docs/adr-trade-in-valuation.md §8 items 1–3, §11 row 6).

What these tests hold: each new screen is declared in the H412b parity guard with the capability that opens it and no
legacy bridge; and the reads those screens start from say what the caller may write (`can`), so the panel offers
what the server will accept instead of guessing it from the role. The server still decides every write.
"""
from django.test import TestCase

from store import finance_test_support as fx
from store import tests as store_tests

VIEW, MANAGE, APPROVE, APPROVE_OWN = (
    'sales.tradein.tariff.view', 'sales.tradein.tariff.manage', 'sales.tradein.tariff.approve',
    'sales.tradein.tariff.approve_own')
TRADE_IN_VIEW = 'sales.tradein.view'
URL = '/api/admin/trade-in/'


class TradeInScreensDeclaredTest(TestCase):
    """H412b: every new screen passes through the parity guard, with the capability of the endpoint behind it."""

    def test_the_three_screens_are_declared_without_a_legacy_bridge(self):
        expected = store_tests.H412bFrontendLegacyRoleParityTest.EXPECTED
        self.assertEqual(expected['trade-in/tariff/page.tsx'], (VIEW, frozenset()))
        self.assertEqual(expected['trade-in/rules/page.tsx'], (VIEW, frozenset()))
        self.assertEqual(expected['trade-in/settings/page.tsx'], (VIEW, frozenset()))


class TradeInReadsSayWhatTheCallerMayWriteTest(TestCase):
    def setUp(self):
        self.company = fx.company('tiu-a', 'Panel A')
        self.reader = fx.member(self.company, 'tiu_lector', [VIEW])
        self.editor = fx.member(self.company, 'tiu_editor', [VIEW, MANAGE])
        self.approver = fx.member(self.company, 'tiu_jefe', [APPROVE])
        self.checker = fx.member(self.company, 'tiu_revisor', [TRADE_IN_VIEW])

    def get(self, user, path):
        res = fx.client_for(user).get(f'{URL}{path}')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()

    def test_the_policy_says_who_may_change_it(self):
        self.assertEqual(self.get(self.reader, 'policy/')['can'], {'edit': False})
        self.assertEqual(self.get(self.editor, 'policy/')['can'], {'edit': False})
        self.assertEqual(self.get(self.approver, 'policy/')['can'], {'edit': True})

    def test_a_saved_policy_answers_with_the_same_flag(self):
        res = fx.client_for(self.approver).put(f'{URL}policy/', {'quote_validity_hours': 48}, format='json')

        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['can'], {'edit': True})
        self.assertEqual(res.json()['quote_validity_hours'], 48)

    def test_the_sources_say_who_may_configure_them(self):
        self.assertEqual(self.get(self.reader, 'verification-sources/')['can'], {'manage': False})
        self.assertEqual(self.get(self.checker, 'verification-sources/')['can'], {'manage': False})
        self.assertEqual(self.get(self.editor, 'verification-sources/')['can'], {'manage': True})

    def test_groups_and_factors_say_who_may_edit_them(self):
        for path in ('rules/groups/', 'rules/factors/'):
            with self.subTest(path=path):
                self.assertEqual(self.get(self.reader, path)['can'], {'manage': False})
                self.assertEqual(self.get(self.editor, path)['can'], {'manage': True})

    def test_the_flag_grants_nothing(self):
        """Saying `edit: false` is a courtesy: the write itself is still refused by the server."""
        res = fx.client_for(self.reader).put(f'{URL}policy/', {'quote_validity_hours': 48}, format='json')
        self.assertEqual(res.status_code, 403)
