"""
SUNAT C3b — final verification of #476 (2026-12-03).

1. The till and quote conversion pin the environment the credentials were resolved and vetted for (one read,
   `credentials['environment']`), like «Emitir»: a number is never spent in one environment with credentials vetted
   for another.
2. Whether a console existed is sampled at the till's FIRST check, not later inside the sale: a console revoked
   between that check and the number, with issuing off in the settings, stops the sale.
3. A note is pinned to its credentials' environment before it is numbered: another environment is a 409 that
   spends no number, and the retry creates one note.
4. Every environment refusal of the note and «Emitir» paths has its code and is audited; production chosen and not
   usable is `environment_unavailable` everywhere (503 «Emitir» and notes, 400 till), never `issuing_unavailable`.
"""
from unittest import mock

from django.test import override_settings

from store import fiscal_config
from store.models import (
    AdminAuditLog, FiscalDocument, FiscalDocumentType, FiscalEnvironment, FiscalSeries, IntegrationConfig, Order,
)
from store.test_sunat_c3b_explicit_env import _ExplicitBase
from store.test_sunat_c3b_order_issue import _IssueBase
from store.test_sunat_c3b_review4 import _accepted_original
from store.test_sunat_production import NO_ENV, READY
from store.tests import _BETA_ISSUING


def _vetted_for(environment):
    """`resolve_credentials` as if it had resolved and vetted the credentials for `environment`."""
    real = fiscal_config.resolve_credentials

    def resolved(*args, **kwargs):
        return {**real(*args, **kwargs), 'environment': environment}
    return resolved


@override_settings(**_BETA_ISSUING)
class TheTillPinsTheCredentialsEnvironmentTest(_ExplicitBase):
    def test_credentials_vetted_for_another_environment_spend_nothing(self):
        before = self.everything()
        with mock.patch('store.fiscal_config.resolve_credentials', side_effect=_vetted_for('production')):
            web = self.web(receipt_type='boleta', expected_environment='beta')
            quote = self.approved()
            converted = self.convert(quote['id'], receipt_type='boleta', expected_environment='beta')
        for response in (web, converted):
            self.assertEqual(response.status_code, 409, response.content)
            self.assertEqual((response.json()['code'], response.json()['environment']),
                             ('environment_changed', 'production'))
        self.assertEqual(self.everything(), before)

    def test_a_console_revoked_after_the_first_check_stops_the_sale(self):
        IntegrationConfig.objects.create(provider='sunat', company=None, slot='active', enabled=True,
                                         public={'environment': 'beta', 'ruc': self.company.tax_id})
        before = self.everything()
        from store import company_settings

        real = company_settings.build_identity_snapshot

        def revoked_meanwhile(*args, **kwargs):
            IntegrationConfig.objects.filter(provider='sunat').delete()
            return real(*args, **kwargs)

        # The console's credentials are checked (patched: they belong to this test's settings) and then revoked.
        with mock.patch('store.fiscal_config.resolve_credentials', side_effect=lambda *a, **k: {'environment': 'beta'}), \
                mock.patch('store.company_settings.build_identity_snapshot', side_effect=revoked_meanwhile), \
                override_settings(FISCAL_ENABLED=False):
            response = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_unavailable'))
        self.assertEqual(self.everything()[1:], before[1:])
        self.assertFalse(Order.objects.filter(company=self.company).exists())

    def test_production_chosen_and_unusable_while_resolving_the_credentials(self):
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_credentials', side_effect=refused), \
                mock.patch('store.fiscal_config.resolve_environment', side_effect=refused):
            response = self.web(receipt_type='boleta', expected_environment='beta')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'environment_unavailable'))


@override_settings(**NO_ENV, **READY)
class NotesArePinnedAndAuditedTest(_IssueBase):
    def note(self, original, **extra):
        return self.cashier.post(f'/api/admin/fiscal-documents/{original.pk}/credit-notes/',
                                 {'reason_code': '01', 'reason_description': 'ANULACION DE LA OPERACION',
                                  'request_key': 'nc-c3b-0001', **extra}, format='json')

    def test_credentials_of_another_environment_spend_no_number_and_the_retry_makes_one_note(self):
        self.go_live('beta')
        original = _accepted_original(self)
        with mock.patch('store.fiscal_views.resolve_credentials', side_effect=_vetted_for('production')):
            refused = self.note(original)
        self.assertEqual((refused.status_code, refused.json()['code']), (409, 'environment_changed'))
        self.assertEqual(FiscalSeries.objects.get(series='FN01').next_number, 1)
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused', metadata__endpoint__startswith='fiscal_note',
                                                     metadata__reason='environment_changed').exists())
        with mock.patch('store.fiscal_note_services.sign_fiscal_note', side_effect=lambda note, **k: note):
            first = self.note(original)
            again = self.note(original)
        self.assertIn(first.status_code, (200, 201), first.content)
        self.assertEqual(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).count(), 1)
        self.assertEqual(again.json()['id'], first.json()['id'])

    def test_an_environment_undecidable_for_a_note_is_coded_and_audited(self):
        self.go_live('beta')
        original = _accepted_original(self)
        refused = fiscal_config.FiscalConfigError('SUNAT PRODUCCIÓN no está disponible para esta empresa.')
        with mock.patch('store.fiscal_config.resolve_note_series', side_effect=refused), \
                mock.patch('store.fiscal_config.resolve_environment', side_effect=refused), \
                mock.patch('store.fiscal_config.resolve_credentials', return_value={'environment': 'beta'}):
            response = self.note(original)
        self.assertEqual((response.status_code, response.json()['code']), (503, 'environment_unavailable'))
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused', metadata__endpoint__startswith='fiscal_note',
                                                     metadata__reason='environment_unavailable').exists())


@override_settings(**NO_ENV, **READY)
class IssuingCodesAreConsistentTest(_IssueBase):
    def test_production_chosen_and_unusable_is_environment_unavailable_in_emitir(self):
        self.production_series()
        self.go_live('production')
        order = self.order()
        with override_settings(FISCAL_PRODUCTION_ENABLED=False):
            response = self.issue(order, expected_environment='production', confirm_real_emission=True)
        self.assertEqual((response.status_code, response.data['code']), (503, 'environment_unavailable'))
        self.assertEqual(self.refusals()[-1].metadata['reason'], 'environment_unavailable')

    def test_signing_time_environment_unavailable_is_audited(self):
        from store.fiscal_services import FiscalEnvironmentUnavailable, get_or_create_fiscal_document

        self.go_live('beta')
        order = self.order()
        get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)

        def undecidable(document):
            raise FiscalEnvironmentUnavailable('SUNAT PRODUCCIÓN no está disponible para esta empresa.')

        with mock.patch('store.fiscal_services.refuse_signing_in_another_environment', side_effect=undecidable):
            response = self.issue(order)
        self.assertEqual((response.status_code, response.data['code']), (503, 'environment_unavailable'))
        self.assertEqual(self.refusals()[-1].metadata['reason'], 'environment_unavailable')
