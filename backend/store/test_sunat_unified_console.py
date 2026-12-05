"""
SUNAT-UNIFY-01 — one SUNAT integration: the console's credentials (typed once in Configuración › Integraciones ›
SUNAT) fill each company's own G6 versions without being typed again, and one read-only overview shows the
real state.

What is pinned here (the owner's security list, 2026-12-05):

1. a company never reads another's secrets, nor whose the installation's credentials are;
2. only the MASTER copies the installation's credentials, and only into a DRAFT;
3. no response carries a secret (overview, import, refusals);
4. no secret reaches a log line or the audit trail;
5. retrying the copy never duplicates it (idempotent; a second copy is a no-op);
6. a copy never activates anything and never replaces a different draft or active version;
7. with G6 on, a company without its own version and without the installation's RUC issues with nothing;
8. a BETA confirmation never opens a PRODUCTION copy, and the overview never calls BETA production;
9. a PRODUCTION copy needs a certificate that carries the company's RUC and is not self-signed;
10. the typed confirmation is checked before anything is written;
11. history is kept: a different active version is never touched;
12. nothing here needs a schema change (rows are ordinary `FiscalCredential` versions).

NO NETWORK: `socket.connect` is refused in every test. Certificates are generated at test time.
"""
import base64
import io
import logging
import socket
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from store import fiscal_credentials
from store.fiscal.testing import ca_issued_pem, self_signed_pem
from store.integrations import service
from store.models import AdminAuditLog, FiscalCredential, IntegrationConfig
from store.tests import _p2d_member, _p3_company

RUC_A = '20100066603'
RUC_B = '20999999991'
CONSOLE_SOL = 'clave-sol-de-consola-NoEsReal'
CONSOLE_P12_PASSWORD = 'clave-p12-de-consola-NoEsReal'
CONSOLE_USER = 'USUARIOCONSOLA'
OVERVIEW = '/api/admin/fiscal-overview/'
CREDENTIALS = '/api/admin/fiscal-credentials/'

SETTINGS = dict(
    FISCAL_ENABLED=False, FISCAL_ENVIRONMENT='beta', FISCAL_SOL_RUC='', FISCAL_SOL_USER='', FISCAL_SOL_PASSWORD='',
    FISCAL_CERT_PEM='', FISCAL_KEY_PEM='', FISCAL_CERT_P12_PATH='', FISCAL_CERT_P12_PASSWORD='',
    FISCAL_CONSULT_ENDPOINT='', FISCAL_PRODUCTION_ENABLED=False, FISCAL_CONSULT_ENABLED=False,
    FISCAL_COMPANY_CREDENTIALS_ENABLED=False, APP_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(),
)


def _p12_from_pem(key_cert, password=CONSOLE_P12_PASSWORD) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.serialization import pkcs12

    key_pem, cert_pem = key_cert
    data = pkcs12.serialize_key_and_certificates(
        b'cdt', serialization.load_pem_private_key(key_pem, password=None),
        x509.load_pem_x509_certificate(cert_pem), None,
        serialization.BestAvailableEncryption(password.encode()))
    return base64.b64encode(data).decode()


CA_A = _p12_from_pem(ca_issued_pem(RUC_A))           # production-grade: CA-issued, RUC in the subject
SELF_A = _p12_from_pem(self_signed_pem(RUC_A))       # BETA-grade only
LEAKS = (CONSOLE_SOL, CONSOLE_P12_PASSWORD, CONSOLE_USER, CA_A[40:80], SELF_A[40:80])


def console(p12=CA_A, *, ruc=RUC_A, environment='beta', enabled=True, sol_password=CONSOLE_SOL):
    """The installation's credentials as the owner saved them in Configuración › Integraciones › SUNAT."""
    row = IntegrationConfig(provider='sunat', slot=IntegrationConfig.SLOT_ACTIVE, enabled=enabled,
                            public={'ruc': ruc, 'sol_user': CONSOLE_USER, 'environment': environment})
    service._seal(row, {'sol_password': sol_password, 'certificate_p12': p12,
                        'certificate_password': CONSOLE_P12_PASSWORD})
    row.save()
    return row


@override_settings(**SETTINGS)
class _Base(TestCase):
    def setUp(self):
        cache.clear()
        guard = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('red prohibida'))
        guard.start()
        self.addCleanup(guard.stop)
        self.a = _p3_company('emisor-a', 'Empresa A', tax_id=RUC_A, legal_name='EMPRESA A SAC')
        self.b = _p3_company('emisor-b', 'Empresa B', tax_id=RUC_B, legal_name='EMPRESA B SAC')
        self.master = get_user_model().objects.create_superuser('master_u', 'm@example.invalid', 'Pass123!')

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def do_import(self, company, environment, confirm=None, *, platform_admin=True):
        word = fiscal_credentials.import_word(company, environment) if confirm is None else confirm
        return fiscal_credentials.import_from_installation(company, environment, actor=self.master, confirm=word,
                                                           platform_admin=platform_admin)

    def assert_no_leak(self, text):
        for marker in LEAKS:
            self.assertNotIn(marker, text)


class ImportServiceTest(_Base):
    def setUp(self):
        super().setUp()
        console()

    def test_review_reads_only_and_says_pending(self):
        review = fiscal_credentials.installation_review(self.a, 'production')
        self.assertEqual(review['state'], fiscal_credentials.IMPORT_PENDING, review)
        self.assertTrue(review['certificate']['ruc_in_subject'])
        self.assertFalse(review['certificate']['self_signed'])
        self.assertFalse(FiscalCredential.objects.exists())
        self.assert_no_leak(repr(review))

    def test_the_copy_makes_a_checked_draft_in_each_environment_and_never_activates(self):
        for environment in ('beta', 'production'):
            result = self.do_import(self.a, environment)
            self.assertEqual(result['outcome'], 'created')
            self.assertTrue(result['verified']['ok'], result)
            self.assertEqual(result['review']['state'], fiscal_credentials.IMPORT_PREPARED)
        rows = FiscalCredential.objects.filter(company=self.a)
        self.assertEqual(sorted(rows.values_list('environment', 'status')), [('beta', 'draft'), ('production', 'draft')])
        self.assertTrue(all(row.validated for row in rows))
        self.assertEqual(AdminAuditLog.objects.filter(action='fiscal_credential_imported').count(), 2)
        self.assertEqual(IntegrationConfig.objects.filter(provider='sunat').count(), 1)    # the console untouched

    def test_retrying_never_duplicates(self):
        self.do_import(self.a, 'production')
        again = self.do_import(self.a, 'production')
        self.assertEqual(again['outcome'], 'already_prepared')
        self.assertEqual(FiscalCredential.objects.filter(company=self.a).count(), 1)
        self.assertEqual(AdminAuditLog.objects.filter(action='fiscal_credential_imported').count(), 1)

    def test_an_active_version_with_the_same_credentials_is_already_migrated(self):
        self.do_import(self.a, 'beta')
        draft = FiscalCredential.objects.get(company=self.a, environment='beta')
        fiscal_credentials.activate(self.a, 'beta', actor=None, version=draft.row_version, confirm='ACTIVAR',
                                    platform_admin=True, credential_id=draft.pk)
        self.assertEqual(self.do_import(self.a, 'beta')['outcome'], 'already_active')
        self.assertEqual(FiscalCredential.objects.filter(company=self.a).count(), 1)

    def test_a_different_active_version_is_never_replaced(self):
        other = _p12_from_pem(ca_issued_pem(RUC_A))
        fiscal_credentials.save_draft(self.a, 'beta', actor=None, sol_user='OTRO', version=None, secrets={
            'sol_password': 'otra-NoEsReal', 'certificate_p12': other, 'certificate_password': CONSOLE_P12_PASSWORD})
        draft = FiscalCredential.objects.get(company=self.a, environment='beta')
        checked = fiscal_credentials.verify(self.a, 'beta', actor=None, credential_id=draft.pk,
                                            version=draft.row_version)
        active = fiscal_credentials.activate(self.a, 'beta', actor=None, version=checked['row_version'],
                                             confirm='ACTIVAR', platform_admin=True, credential_id=draft.pk)
        with self.assertRaises(fiscal_credentials.Conflict):
            self.do_import(self.a, 'beta')
        active.refresh_from_db()
        self.assertEqual((active.status, active.sol_user), ('active', 'OTRO'))
        self.assertEqual(FiscalCredential.objects.filter(company=self.a).count(), 1)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_import_refused').exists())

    def test_a_different_open_draft_is_never_overwritten(self):
        fiscal_credentials.save_draft(self.a, 'production', actor=None, sol_user='OTRO', version=None,
                                      secrets={'sol_password': 'otra-NoEsReal'})
        with self.assertRaises(fiscal_credentials.Conflict):
            self.do_import(self.a, 'production')
        self.assertEqual(FiscalCredential.objects.get(company=self.a).sol_user, 'OTRO')

    def test_only_the_master_copies(self):
        with self.assertRaises(fiscal_credentials.Forbidden):
            self.do_import(self.a, 'beta', platform_admin=False)
        self.assertFalse(FiscalCredential.objects.exists())

    def test_the_typed_word_is_checked_first_and_beta_never_opens_production(self):
        with self.assertRaises(fiscal_credentials.CredentialError):
            self.do_import(self.a, 'production', confirm=fiscal_credentials.import_word(self.a, 'beta'))
        with self.assertRaises(fiscal_credentials.CredentialError):
            self.do_import(self.a, 'beta', confirm='MIGRAR 20000000000')
        self.assertFalse(FiscalCredential.objects.exists())
        self.assertEqual(fiscal_credentials.import_word(self.a, 'production'), f'MIGRAR PRODUCCION {RUC_A}')

    def test_another_company_never_takes_the_installation_credentials(self):
        review = fiscal_credentials.installation_review(self.b, 'beta')
        self.assertEqual(review['state'], fiscal_credentials.IMPORT_NOT_OWNER)
        self.assertEqual((review['sol_user'], review['certificate']), ('', None))
        self.assertNotIn(RUC_A, repr(review))
        with self.assertRaises(fiscal_credentials.Blocked):
            self.do_import(self.b, 'beta')
        self.assertFalse(FiscalCredential.objects.exists())

    def test_no_secret_in_logs_or_audit(self):
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger('store').debug('marca')
            self.do_import(self.a, 'production')
            try:
                self.do_import(self.a, 'beta', confirm='MAL')
            except fiscal_credentials.CredentialError:
                pass
        self.assert_no_leak('\n'.join(logs.output))
        self.assert_no_leak(repr(list(AdminAuditLog.objects.values_list('metadata', flat=True))))


class ProductionCertificateTest(_Base):
    def test_a_self_signed_certificate_is_not_copied_to_production(self):
        console(SELF_A)
        review = fiscal_credentials.installation_review(self.a, 'production')
        self.assertEqual(review['state'], fiscal_credentials.IMPORT_BLOCKED)
        self.assertTrue(any('autofirmado' in problem for problem in review['problems']), review)
        with self.assertRaises(fiscal_credentials.CredentialError):
            self.do_import(self.a, 'production')
        self.assertFalse(FiscalCredential.objects.exists())
        # BETA accepts it (SUNAT BETA does not check the certificate).
        self.assertEqual(self.do_import(self.a, 'beta')['outcome'], 'created')

    def test_a_certificate_of_another_ruc_is_not_copied_to_production(self):
        console(_p12_from_pem(ca_issued_pem(RUC_B)))
        review = fiscal_credentials.installation_review(self.a, 'production')
        self.assertTrue(any('no lleva el RUC' in problem for problem in review['problems']), review)
        with self.assertRaises(fiscal_credentials.CredentialError):
            self.do_import(self.a, 'production')

    def test_no_installation_credentials(self):
        review = fiscal_credentials.installation_review(self.a, 'beta')
        self.assertEqual(review['state'], fiscal_credentials.IMPORT_UNAVAILABLE)
        with self.assertRaises(fiscal_credentials.Blocked):
            self.do_import(self.a, 'beta')


class CommandTest(_Base):
    def setUp(self):
        super().setUp()
        console()

    def run_command(self, *args):
        out = io.StringIO()
        call_command('fiscal_credentials_from_installation', '--company', self.a.slug, *args, stdout=out)
        return out.getvalue()

    def test_production_dry_run_then_apply_then_retry(self):
        dry = self.run_command('--environment', 'production')
        self.assertIn('ENSAYO', dry)
        self.assertIn('estado: pending', dry)
        self.assertIn(f'MIGRAR PRODUCCION {RUC_A}', dry)
        self.assertFalse(FiscalCredential.objects.exists())
        with self.assertRaises(CommandError):
            self.run_command('--environment', 'production', '--apply', '--confirm', f'MIGRAR {RUC_A}')
        done = self.run_command('--environment', 'production', '--apply', '--confirm', f'MIGRAR PRODUCCION {RUC_A}')
        self.assertIn('Borrador creado', done)
        self.assertIn('correcta', done)
        again = self.run_command('--environment', 'production', '--apply', '--confirm', f'MIGRAR PRODUCCION {RUC_A}')
        self.assertIn('ya están copiadas', again)
        self.assertEqual(FiscalCredential.objects.filter(company=self.a, environment='production').count(), 1)
        for text in (dry, done, again):
            self.assert_no_leak(text)

    def test_default_environment_is_the_consoles(self):
        output = self.run_command('--apply', '--confirm', f'MIGRAR {RUC_A}')
        self.assertIn('ambiente del borrador: beta', output)
        self.assertEqual(FiscalCredential.objects.get(company=self.a).environment, 'beta')


class OverviewApiTest(_Base):
    def setUp(self):
        super().setUp()
        console()

    def test_only_the_master_reads_it(self):
        member, _ = _p2d_member(self.a, 'gestor_a', ['company.view', 'sales.fiscal.credentials.manage',
                                                     'sales.fiscal.credentials.view'])
        self.assertEqual(self.client_for(member).get(f'{OVERVIEW}?company={self.a.pk}').status_code, 403)
        self.assertEqual(APIClient().get(f'{OVERVIEW}?company={self.a.pk}').status_code, 401)

    def test_it_shows_the_real_state_and_no_secret(self):
        response = self.client_for(self.master).get(f'{OVERVIEW}?company={self.a.pk}')
        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()
        self.assert_no_leak(response.content.decode())
        self.assertEqual(data['console']['environment'], 'beta')
        self.assertTrue(data['console']['enabled'])
        self.assertFalse(data['switches']['company_credentials_enabled'])
        self.assertEqual(data['effective']['environment'], 'beta')
        by_env = {env['environment']: env for env in data['environments']}
        self.assertEqual(by_env['production']['import']['state'], 'pending')
        self.assertIsNone(by_env['production']['own_active'])
        self.assertEqual(by_env['production']['preflight']['verdict'], 'NO-GO')    # the switch is off
        self.assertEqual(by_env['beta']['issuing_source'], 'installation')

    def test_a_draft_is_never_shown_as_active(self):
        self.do_import(self.a, 'production')
        data = self.client_for(self.master).get(f'{OVERVIEW}?company={self.a.pk}').json()
        production = {env['environment']: env for env in data['environments']}['production']
        self.assertIsNone(production['own_active'])
        self.assertEqual(production['own_draft']['status'], 'draft')
        self.assertEqual(production['import']['state'], 'prepared')

    @override_settings(FISCAL_COMPANY_CREDENTIALS_ENABLED=True)
    def test_with_g6_on_another_company_has_no_silent_fallback(self):
        data = self.client_for(self.master).get(f'{OVERVIEW}?company={self.b.pk}').json()
        self.assertEqual({env['issuing_source'] for env in data['environments']}, {'none'})
        self.assertEqual({env['import']['state'] for env in data['environments']}, {'not_owner'})
        self.assertNotIn(CONSOLE_USER, repr(data['environments']))

    def test_import_through_the_api_is_master_only_and_returns_no_secret(self):
        member, _ = _p2d_member(self.a, 'gestor_a2', ['company.view', 'sales.fiscal.credentials.manage',
                                                      'sales.fiscal.credentials.view'])
        url = f'{CREDENTIALS}production/import/?company={self.a.pk}'
        word = fiscal_credentials.import_word(self.a, 'production')
        refused = self.client_for(member).post(url, {'confirm': word}, format='json')
        self.assertEqual(refused.status_code, 403)
        self.assertFalse(FiscalCredential.objects.exists())
        done = self.client_for(self.master).post(url, {'confirm': word}, format='json')
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()['outcome'], 'created')
        self.assert_no_leak(done.content.decode())
        again = self.client_for(self.master).post(url, {'confirm': word}, format='json')
        self.assertEqual(again.json()['outcome'], 'already_prepared')
        wrong = self.client_for(self.master).post(f'{CREDENTIALS}beta/import/?company={self.a.pk}',
                                                  {'confirm': word}, format='json')
        self.assertEqual(wrong.status_code, 400)
        self.assertEqual(FiscalCredential.objects.filter(company=self.a).count(), 1)


class NoSchemaChangeTest(TestCase):
    def test_no_pending_migration(self):
        out = io.StringIO()
        call_command('makemigrations', 'store', '--check', '--dry-run', stdout=out)
