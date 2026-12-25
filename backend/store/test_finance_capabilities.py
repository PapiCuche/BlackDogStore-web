"""
FIN-B1 — the finance capabilities, who receives them, and the migration chain
the preset tests walk (docs/adr-finance-obligations.md §8.2, owner's P3).
"""
import importlib

from django.test import TestCase

from store import finance_test_support as fx
from store.capabilities import (
    ASSIGNABLE_CAPABILITY_CODES, CAPABILITIES, DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES,
    STATUS_ACTIVE,
)

DEFAULTS = {'finance.view', 'finance.manage', 'finance.payments.record'}
EXPLICIT = {
    'finance.payments.reverse', 'finance.adjust', 'finance.void', 'finance.dispute',
    'finance.receivables.manual', 'finance.export', 'finance.messages.prepare',
    'finance.templates.manage', 'finance.automation.manage',
}


def finance_migration():
    return importlib.import_module('store.migrations.0157_finance_capabilities')


class CatalogueTest(TestCase):
    def test_finance_codes_are_active_and_assignable(self):
        for code in DEFAULTS | EXPLICIT:
            self.assertEqual(CAPABILITIES[code].status, STATUS_ACTIVE, code)
            self.assertEqual(CAPABILITIES[code].module, 'finance', code)
            self.assertIn(code, ASSIGNABLE_CAPABILITY_CODES)

    def test_the_explicit_ones_are_exactly_the_sensitive_ones(self):
        # DEC-INV-06 adds approving a count one performed; TRADE-IN VALUATION PRO the four tariff authorities (D7).
        from store.capabilities import (
            FISCAL_ANNUL_CODES, FISCAL_CREDENTIAL_CODES, POS_CUSTOM_LINE_CODES, TRADE_IN_ASSESSMENT_CODES,
            TRADE_IN_EVIDENCE_CODES, TRADE_IN_TARIFF_CODES, UNIT_EVIDENCE_CODES,
        )

        # G6 the company's own SUNAT credentials; FISCAL-ANNUL-01 annulling an issued document.
        self.assertEqual(set(EXPLICIT_GRANT_CODES),
                         EXPLICIT | {'inventory.counts.approve_own'} | TRADE_IN_TARIFF_CODES | TRADE_IN_ASSESSMENT_CODES
                         | FISCAL_CREDENTIAL_CODES | FISCAL_ANNUL_CODES | TRADE_IN_EVIDENCE_CODES
                         | UNIT_EVIDENCE_CODES | POS_CUSTOM_LINE_CODES)
        self.assertEqual(DEFAULT_ADMIN_CAPABILITY_CODES, ASSIGNABLE_CAPABILITY_CODES - EXPLICIT_GRANT_CODES)

    def test_a_new_company_administrator_gets_only_the_defaults(self):
        company = fx.company('fin-caps', 'Capacidades')
        admin = set(company.roles.get(slug='administrador').capabilities)
        self.assertTrue(DEFAULTS <= admin)
        self.assertFalse(EXPLICIT & admin)


class MigrationTest(TestCase):
    def setUp(self):
        self.module = finance_migration()
        self.company = fx.company('fin-mig', 'Migración')

    def caps(self, slug):
        return set(self.company.roles.get(slug=slug).capabilities)

    def run_grant(self):
        from django.apps import apps

        self.module.grant(apps, None)

    def test_grants_the_defaults_to_holders_of_company_manage_only(self):
        roles = self.company.roles
        roles.filter(slug='administrador').update(capabilities=sorted(self.module.ADMIN_PREVIOUS))
        ventas_before = self.caps('ventas')
        self.run_grant()
        self.assertEqual(self.caps('administrador'), set(self.module.ADMIN_PREVIOUS) | DEFAULTS)
        self.assertEqual(self.caps('ventas'), ventas_before)
        self.assertFalse(EXPLICIT & self.caps('administrador'))

    def test_the_frozen_set_continues_the_chain_and_ends_at_the_preset(self):
        import inspect

        from store.test_unit_codes import _label_capabilities_migration

        labels = _label_capabilities_migration()
        self.assertEqual(labels.ADMIN_PREVIOUS | set(labels.NEW_CAPABILITIES), self.module.ADMIN_PREVIOUS)
        # SALES-EMAIL-03 (0161) is the next node; the tripwire against today's
        # preset lives with the last one (`tests.py`, preset chain).
        later = importlib.import_module('store.migrations.0161_document_copy_capability')
        self.assertEqual(self.module.ADMIN_PREVIOUS | set(self.module.NEW_CAPABILITIES), later.ADMIN_PREVIOUS)
        # USED-READY-01 (0187) is the node after it; VARIANT-SAFE-01 (0188) follows; SALES-QUOTE-01 is the last one.
        used = importlib.import_module('store.migrations.0187_used_unit_readiness')
        self.assertEqual(later.ADMIN_PREVIOUS | set(later.NEW_CAPABILITIES), used.ADMIN_PREVIOUS)
        variant_safe = importlib.import_module('store.migrations.0188_variant_safe')
        self.assertEqual(used.ADMIN_PREVIOUS | set(used.NEW_CAPABILITIES), variant_safe.ADMIN_PREVIOUS)
        from store.test_sales_quotes import sales_quote_migration

        last = sales_quote_migration()
        self.assertEqual(variant_safe.ADMIN_PREVIOUS | set(variant_safe.NEW_CAPABILITIES), last.ADMIN_PREVIOUS)
        self.assertEqual(last.ADMIN_PREVIOUS | set(last.NEW_CAPABILITIES), DEFAULT_ADMIN_CAPABILITY_CODES)
        self.assertNotIn('from store.capabilities import', inspect.getsource(self.module))


class LegacyAdminKeepsEverythingItHadTest(TestCase):
    """
    The legacy admin/superadmin matrix now equals the preset (catalogue minus the
    explicit finance grants). It must take away NOTHING a legacy admin held
    before FIN-B1: every code of the catalogue before this PR is still there.
    """

    def test_no_pre_existing_capability_is_removed(self):
        from store.models import UserProfile
        from store.tenancy import LEGACY_ROLE_CAPABILITIES

        before = finance_migration().ADMIN_PREVIOUS  # master's whole assignable catalogue before 0157
        for role in (UserProfile.ROLE_ADMIN, UserProfile.ROLE_SUPERADMIN):
            held = LEGACY_ROLE_CAPABILITIES[role]
            self.assertEqual(sorted(before - held), [], role)
            # …plus what later nodes added for every administrator (0161, SALES-EMAIL-03; 0187, USED-READY-01;
            # 0188, VARIANT-SAFE-01; SALES-QUOTE-01).
            later = importlib.import_module('store.migrations.0161_document_copy_capability')
            used = importlib.import_module('store.migrations.0187_used_unit_readiness')
            variant_safe = importlib.import_module('store.migrations.0188_variant_safe')
            from store.test_sales_quotes import sales_quote_migration

            quotes = sales_quote_migration()
            self.assertEqual(held - before, DEFAULTS | set(later.NEW_CAPABILITIES) | set(used.NEW_CAPABILITIES)
                             | set(variant_safe.NEW_CAPABILITIES) | set(quotes.NEW_CAPABILITIES), role)

    def test_only_new_finance_codes_are_withheld(self):
        from store.capabilities import (
            FISCAL_ANNUL_CODES, FISCAL_CREDENTIAL_CODES, POS_CUSTOM_LINE_CODES, TRADE_IN_ASSESSMENT_CODES,
            TRADE_IN_EVIDENCE_CODES, TRADE_IN_TARIFF_CODES, UNIT_EVIDENCE_CODES,
        )

        # DEC-INV-06, TRADE-IN VALUATION PRO, G6, FISCAL-ANNUL-01, MEDIA-OPT-01 and POS-CUSTOM-01 are not finance.
        withheld = (EXPLICIT_GRANT_CODES - {'inventory.counts.approve_own'} - TRADE_IN_TARIFF_CODES
                    - TRADE_IN_ASSESSMENT_CODES - FISCAL_CREDENTIAL_CODES - FISCAL_ANNUL_CODES
                    - TRADE_IN_EVIDENCE_CODES - UNIT_EVIDENCE_CODES - POS_CUSTOM_LINE_CODES)
        self.assertTrue(all(code.startswith('finance.') for code in withheld))
        self.assertFalse(EXPLICIT_GRANT_CODES & finance_migration().ADMIN_PREVIOUS)

    def test_a_legacy_admin_resolves_to_what_it_had_plus_the_defaults(self):
        from store.models import Membership, UserProfile
        from store.tenancy import resolve_capabilities
        from store.tests import _saas_user

        company = fx.company('fin-legacy', 'Heredada')
        user = _saas_user('fin_legacy_admin')
        Membership.objects.create(user=user, company=company, role=UserProfile.ROLE_ADMIN)
        held = resolve_capabilities(user, company)
        self.assertTrue(finance_migration().ADMIN_PREVIOUS <= held)
        self.assertFalse(EXPLICIT & held)
