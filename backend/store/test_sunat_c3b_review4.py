"""
SUNAT C3b — last items before merging #476 (2026-12-03).

1. A credit or debit note is numbered under the same environment lock as an invoice or a receipt, and checks there
   again that the console is neither paused nor switched off: a note is never numbered after an emergency pause that
   committed between its first check and its number (`issuing_paused` / `issuing_unavailable`).
2. A console that DISAPPEARS mid-flight (revoked) with issuing off in the server's settings stops the emission: its
   absence is not read as «carry on».
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import override_settings
from rest_framework.test import APIClient

from store import fiscal_config
from store.fiscal_services import FiscalIssuingStopped, get_or_create_fiscal_document
from store.models import (
    AdminAuditLog, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalEnvironment, FiscalSeries,
    IntegrationConfig,
)
from store.test_sunat_c3b_order_issue import _IssueBase
from store.test_sunat_c3b_review2 import _OrderRaceBase, _in_thread
from store.test_sunat_c3b_review3 import POSTGRES
from store.test_sunat_production import NO_ENV, READY, URL as CONSOLE


def _accepted_original(test):
    """A BETA invoice of the sale, accepted (as SUNAT would answer), and a BETA credit-note series."""
    FiscalSeries.objects.create(company=test.company, document_type=FiscalDocumentType.CREDIT_NOTE, series='FN01',
                                environment=FiscalEnvironment.BETA)
    from store.fiscal_services import sign_fiscal_document

    original, _ = get_or_create_fiscal_document(test.order(), expected_environment=FiscalEnvironment.BETA)
    credentials = fiscal_config.resolve_credentials(test.company, signing=True)
    original = sign_fiscal_document(original, key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'])
    FiscalDocument.objects.filter(pk=original.pk).update(status=FiscalDocumentStatus.ACCEPTED)
    original.refresh_from_db()
    return original


@POSTGRES
@override_settings(**NO_ENV, **READY)
class ANoteAfterAPauseInTheWindowTest(_OrderRaceBase):
    def test_the_note_is_not_numbered(self):
        self.go_live('beta')
        original = _accepted_original(self)
        master = APIClient()
        master.force_authenticate(get_user_model().objects.get(username='master'))
        real = fiscal_config.resolve_note_series
        seen = {}

        def paused_meanwhile(*args, **kwargs):
            if not seen:
                thread, box = _in_thread(lambda: master.post(CONSOLE + 'pause/', {}, format='json').status_code)
                thread.join(15)
                seen['answer'] = box.get('result', box)
            return real(*args, **kwargs)

        with mock.patch('store.fiscal_config.resolve_note_series', side_effect=paused_meanwhile):
            response = self.cashier.post(f'/api/admin/fiscal-documents/{original.pk}/credit-notes/',
                                         {'reason_code': '01', 'reason_description': 'ANULACION DE LA OPERACION',
                                          'request_key': 'nc-0001'},
                                         format='json')
        self.assertEqual(seen.get('answer'), 200, response.content)
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_paused'))
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.CREDIT_NOTE).exists())
        self.assertEqual(FiscalSeries.objects.get(series='FN01').next_number, 1)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_issue_refused',
                                                     metadata__reason='issuing_paused').exists())


@override_settings(**NO_ENV, **READY)
class NotesSayWhyTheyCannotBeIssuedTest(_IssueBase):
    def test_a_paused_console_has_a_stable_code(self):
        self.go_live('beta')
        original = _accepted_original(self)
        with mock.patch('store.fiscal_config.new_documents_paused', return_value=True):
            response = self.cashier.post(f'/api/admin/fiscal-documents/{original.pk}/credit-notes/',
                                         {'reason_code': '01', 'reason_description': 'ANULACION DE LA OPERACION',
                                          'request_key': 'nc-0001'},
                                         format='json')
        self.assertEqual((response.status_code, response.json()['code']), (400, 'issuing_paused'))


@override_settings(**NO_ENV, **READY)
class AConsoleRevokedMidFlightStopsTheEmissionTest(_IssueBase):
    def test_issuing_off_in_the_settings_is_not_read_as_carry_on(self):
        self.go_live('beta')
        order = self.order()
        from store import fiscal_logo

        real = fiscal_logo.snapshot

        def revoked_meanwhile(*args, **kwargs):
            IntegrationConfig.objects.filter(provider='sunat').delete()
            return real(*args, **kwargs)

        with override_settings(FISCAL_ENABLED=False), \
                mock.patch('store.fiscal_logo.snapshot', side_effect=revoked_meanwhile), \
                self.assertRaises(FiscalIssuingStopped) as raised:
            get_or_create_fiscal_document(order, expected_environment=FiscalEnvironment.BETA)
        self.assertEqual(raised.exception.code, 'issuing_unavailable')
        self.assertFalse(FiscalDocument.objects.exists())
        self.assertEqual(FiscalSeries.objects.get(environment='beta').next_number, 500)
