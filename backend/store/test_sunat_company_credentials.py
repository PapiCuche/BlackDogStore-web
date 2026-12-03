"""
G6 — each company's own SUNAT identity: SOL credentials and certificate per company
(`docs/adr-g6-fiscal-credentials-per-company.md`).

What is pinned here:

- with `FISCAL_COMPANY_CREDENTIALS_ENABLED` off (the default) issuing resolves exactly as
  before: the installation's credentials, and only the company with their RUC;
- switched on, a company issues with ITS active version and never with another's; the
  installation's credentials remain a fallback ONLY for the one active company with their
  RUC, and everybody else is refused with a sentence that names no foreign RUC;
- versions rotate (the old one loses its secrets at once), are revoked with a typed word,
  and production needs the master, the installation switch and a typed `PRODUCCION <RUC>`;
- every change is audited under the company, and no secret reaches a response, the audit
  trail or a log line;
- the controlled import of the installation's credentials writes nothing unless told to,
  and then only a DRAFT.

NO NETWORK: every test runs with `socket.connect` refused. Certificates are generated at
test time; no real credential is used.
"""
import base64
import io
import json
import logging
import socket
from unittest import mock

from cryptography import x509
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from store import fiscal_config, fiscal_credentials
from store.capabilities import DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES
from store.fiscal.testing import ca_issued_pem, self_signed_pem
from store.fiscal_config import FiscalConfigError, resolve_credentials, resolve_series
from store.models import (
    AdminAuditLog, Company, FiscalCredential, FiscalDocumentType, FiscalEnvironment, FiscalSeries,
)
from store.tests import _p2d_member, _p3_company

URL = '/api/admin/fiscal-credentials/'
RUC_A = '20100066603'
RUC_B = '20999999991'
SOL_A = 'clave-sol-A-NoEsReal'
SOL_B = 'clave-sol-B-NoEsReal'
SOL_INSTALL = 'clave-sol-instalacion-NoEsReal'
P12_PASSWORD = 'clave-p12-NoEsReal'
MANAGE = 'sales.fiscal.credentials.manage'
VIEW = 'sales.fiscal.credentials.view'

BASE_SETTINGS = dict(
    FISCAL_ENABLED=False, FISCAL_ENVIRONMENT='beta', FISCAL_SOL_RUC='', FISCAL_SOL_USER='', FISCAL_SOL_PASSWORD='',
    FISCAL_CERT_PEM='', FISCAL_KEY_PEM='', FISCAL_CERT_P12_PATH='', FISCAL_CERT_P12_PASSWORD='',
    FISCAL_CONSULT_ENDPOINT='', FISCAL_PRODUCTION_ENABLED=False, FISCAL_CONSULT_ENABLED=False,
    FISCAL_COMPANY_CREDENTIALS_ENABLED=False, APP_CONFIG_ENCRYPTION_KEY=Fernet.generate_key().decode(),
)


def _p12(key_cert, password=P12_PASSWORD) -> str:
    key_pem, cert_pem = key_cert
    key = serialization.load_pem_private_key(key_pem, password=None)
    cert = x509.load_pem_x509_certificate(cert_pem)
    data = pkcs12.serialize_key_and_certificates(
        b'cdt', key, cert, None, serialization.BestAvailableEncryption(password.encode()))
    return base64.b64encode(data).decode()


CERT_A = self_signed_pem(RUC_A)
CERT_B = self_signed_pem(RUC_B)
CA_A = ca_issued_pem(RUC_A)
P12_A = _p12(CERT_A)
P12_B = _p12(CERT_B)
P12_CA_A = _p12(CA_A)
#: A slice of each sealed value that would betray a leak anywhere it appeared.
LEAK_MARKERS = (SOL_A, SOL_B, SOL_INSTALL, P12_PASSWORD, P12_A[40:80], P12_B[40:80], P12_CA_A[40:80])


def installation_settings(ruc=RUC_A, key_cert=CERT_A, **extra):
    """The legacy installation credentials (the `FISCAL_*` variables), switched on."""
    key, cert = key_cert
    return dict(BASE_SETTINGS, FISCAL_ENABLED=True, FISCAL_SOL_RUC=ruc, FISCAL_SOL_USER='INSTALA',
                FISCAL_SOL_PASSWORD=SOL_INSTALL, FISCAL_CERT_PEM=cert.decode(), FISCAL_KEY_PEM=key.decode(),
                **extra)


SWITCH_ON = dict(FISCAL_COMPANY_CREDENTIALS_ENABLED=True)


def _verify(company, environment, *, actor=None, now=None):
    """`fiscal_credentials.verify` on the draft as it is now (its row_version), or NotFound without one."""
    row = FiscalCredential.objects.filter(company=company, environment=environment, status='draft').first()
    return fiscal_credentials.verify(company, environment, actor=actor, now=now,
                                     credential_id=row.pk if row is not None else None,
                                     version=row.row_version if row is not None else None)


def _revoke(company, environment, *, actor=None, confirm='REVOCAR', platform_admin=True):
    """`fiscal_credentials.revoke` on the active version as it is now (its row_version)."""
    row = FiscalCredential.objects.filter(company=company, environment=environment, status='active').first()
    return fiscal_credentials.revoke(company, environment, actor=actor, confirm=confirm, platform_admin=platform_admin,
                                     credential_id=row.pk if row is not None else None,
                                     version=row.row_version if row is not None else None)


def _active(company, *, sol_user, sol_password, p12, environment=FiscalEnvironment.BETA, actor=None):
    """An ACTIVE version for `company`, through the service (draft → verify → activate)."""
    fiscal_credentials.save_draft(
        company, environment, actor=actor, sol_user=sol_user,
        secrets={'sol_password': sol_password, 'certificate_p12': p12, 'certificate_password': P12_PASSWORD},
        version=None)
    outcome = _verify(company, environment, actor=actor)
    assert outcome['ok'], outcome
    draft = FiscalCredential.objects.get(company=company, environment=environment, status='draft')
    word = fiscal_credentials.activation_word(company, environment)
    return fiscal_credentials.activate(company, environment, actor=actor, version=draft.row_version, confirm=word,
                                       platform_admin=True)


class _NoNetwork(TestCase):
    def setUp(self):
        cache.clear()
        guard = mock.patch.object(socket.socket, 'connect', side_effect=AssertionError('red prohibida'))
        guard.start()
        self.addCleanup(guard.stop)
        self.a = _p3_company('emisor-a', 'Empresa A', tax_id=RUC_A, legal_name='EMPRESA A SAC')
        self.b = _p3_company('emisor-b', 'Empresa B', tax_id=RUC_B, legal_name='EMPRESA B SAC')


@override_settings(**installation_settings())
class SwitchOffKeepsTodaysResolutionTest(_NoNetwork):
    def test_the_installation_owner_still_issues_with_the_installation_credentials(self):
        credentials = resolve_credentials(self.a, signing=True)
        self.assertEqual(credentials['sol_password'], SOL_INSTALL)

    def test_another_company_is_refused_as_before_even_with_its_own_active_version(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.b, signing=True)
        self.assertIn('no son del RUC de esta empresa', str(caught.exception))

    def test_an_own_version_of_the_owner_is_not_used_while_the_switch_is_off(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        self.assertEqual(resolve_credentials(self.a, signing=True)['sol_password'], SOL_INSTALL)


@override_settings(**installation_settings(**SWITCH_ON))
class EachCompanyIssuesWithItsOwnTest(_NoNetwork):
    def test_each_company_resolves_its_own_active_version(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        a, b = resolve_credentials(self.a, signing=True), resolve_credentials(self.b, signing=True)
        self.assertEqual((a['ruc'], a['sol_user'], a['sol_password']), (RUC_A, 'USUARIOA', SOL_A))
        self.assertEqual((b['ruc'], b['sol_user'], b['sol_password']), (RUC_B, 'USUARIOB', SOL_B))
        self.assertNotEqual(a['cert_pem'], b['cert_pem'])

    def test_a_company_never_receives_another_companys_version(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        # B has nothing of its own and does not own the installation's RUC: refused, and the
        # sentence names neither A's RUC nor anything of A's credentials.
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.b, signing=True)
        message = str(caught.exception)
        self.assertIn('no tiene credenciales SUNAT propias', message)
        self.assertNotIn(RUC_A, message)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, message)

    def test_sending_a_document_of_another_ruc_is_refused_even_with_own_credentials(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(FiscalConfigError):
            resolve_credentials(self.b, signing=False, issuer_tax_id=RUC_A)

    def test_series_stay_with_their_company(self):
        FiscalSeries.objects.create(company=self.a, document_type=FiscalDocumentType.INVOICE, series='F001')
        with self.assertRaises(FiscalConfigError):
            resolve_series(self.b, document_type=FiscalDocumentType.INVOICE)
        own = FiscalSeries.objects.create(company=self.b, document_type=FiscalDocumentType.INVOICE, series='F001')
        self.assertEqual(resolve_series(self.b, document_type=FiscalDocumentType.INVOICE), own)

    def test_a_beta_version_is_not_used_for_another_environment(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        self.assertIsNone(fiscal_credentials.active_for(self.b, FiscalEnvironment.PRODUCTION))

    def test_a_sealed_value_moved_to_another_row_does_not_open(self):
        mine = _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        theirs = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        FiscalCredential.objects.filter(pk=theirs.pk).update(sealed_secrets=mine.sealed_secrets)
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.b, signing=True)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, str(caught.exception))


@override_settings(**installation_settings(**SWITCH_ON))
class CompatibilityFallbackTest(_NoNetwork):
    def test_the_owner_of_the_installation_ruc_falls_back_to_the_installation_credentials(self):
        self.assertEqual(resolve_credentials(self.a, signing=True)['sol_password'], SOL_INSTALL)

    def test_its_own_active_version_wins_over_the_installation(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        self.assertEqual(resolve_credentials(self.a, signing=True)['sol_password'], SOL_A)

    def test_no_fallback_when_two_active_companies_share_the_installation_ruc(self):
        _p3_company('copia', 'Copia de A', tax_id=RUC_A, legal_name='COPIA SAC')
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.a, signing=True)
        self.assertIn('no tiene credenciales SUNAT propias', str(caught.exception))

    def test_another_company_never_falls_back(self):
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.b, signing=True)
        self.assertNotIn(RUC_A, str(caught.exception))

    def test_the_installation_switch_still_rules(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with override_settings(FISCAL_ENABLED=False):
            with self.assertRaises(FiscalConfigError) as caught:
                resolve_credentials(self.b, signing=True)
        self.assertIn('no está habilitada', str(caught.exception))


@override_settings(**installation_settings(**SWITCH_ON))
class RotationAndRevocationTest(_NoNetwork):
    def test_rotating_retires_the_previous_version_and_destroys_its_secrets(self):
        first = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        draft = fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                              secrets={'sol_password': 'clave-rotada-NoEsReal'}, version=None)
        # A new draft starts from what runs: the certificate came along.
        self.assertTrue(draft.secret_meta.get('certificate_p12'))
        self.assertTrue(_verify(self.b, 'beta', actor=None)['ok'])
        draft.refresh_from_db()
        second = fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version,
                                             confirm=fiscal_credentials.activation_word(self.b, 'beta'),
                                             platform_admin=False)
        first.refresh_from_db()
        self.assertEqual((first.status, first.end_reason, first.sealed_secrets), ('retired', 'rotated', ''))
        self.assertEqual((second.status, second.version), ('active', 2))
        self.assertEqual(resolve_credentials(self.b, signing=True)['sol_password'], 'clave-rotada-NoEsReal')
        rotated = AdminAuditLog.objects.get(action='fiscal_credential_rotated')
        self.assertEqual(rotated.company, self.b)
        self.assertEqual((rotated.metadata['from_version'], rotated.metadata['to_version']), (1, 2))

    def test_an_unverified_or_stale_draft_is_not_activated(self):
        fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                      secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                               'certificate_password': P12_PASSWORD}, version=None)
        draft = FiscalCredential.objects.get(company=self.b, status='draft')
        word = fiscal_credentials.activation_word(self.b, 'beta')
        with self.assertRaises(fiscal_credentials.Conflict):
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm=word,
                                        platform_admin=True)
        _verify(self.b, 'beta', actor=None)
        with self.assertRaises(fiscal_credentials.Conflict):
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm=word,
                                        platform_admin=True)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b, status='active').exists())

    def test_activation_needs_the_typed_word(self):
        fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                      secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                               'certificate_password': P12_PASSWORD}, version=None)
        _verify(self.b, 'beta', actor=None)
        draft = FiscalCredential.objects.get(company=self.b, status='draft')
        with self.assertRaises(fiscal_credentials.CredentialError) as caught:
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm='si',
                                        platform_admin=True)
        self.assertIn('confirm', caught.exception.errors)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_activation_refused',
                                                     company=self.b).exists())

    def test_a_draft_whose_company_changed_its_ruc_is_not_activated(self):
        fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                      secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                               'certificate_password': P12_PASSWORD}, version=None)
        _verify(self.b, 'beta', actor=None)
        draft = FiscalCredential.objects.get(company=self.b, status='draft')
        word = fiscal_credentials.activation_word(self.b, 'beta')
        Company.objects.filter(pk=self.b.pk).update(tax_id='20555555551')
        self.b.refresh_from_db()
        with self.assertRaises(fiscal_credentials.CredentialError):
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm=word,
                                        platform_admin=True)

    def test_revoking_needs_the_word_destroys_the_secrets_and_leaves_no_foreign_fallback(self):
        version = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(fiscal_credentials.CredentialError):
            _revoke(self.b, 'beta', actor=None, confirm='no', platform_admin=True)
        _revoke(self.b, 'beta', actor=None, confirm='REVOCAR', platform_admin=True)
        version.refresh_from_db()
        self.assertEqual((version.status, version.sealed_secrets), ('revoked', ''))
        with self.assertRaises(FiscalConfigError):
            resolve_credentials(self.b, signing=True)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_revoked', company=self.b).exists())

    def test_revoking_the_owners_version_goes_back_to_the_installation(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        _revoke(self.a, 'beta', actor=None, confirm='REVOCAR', platform_admin=True)
        self.assertEqual(resolve_credentials(self.a, signing=True)['sol_password'], SOL_INSTALL)

    def test_the_database_refuses_secrets_on_a_retired_version(self):
        from django.db import IntegrityError, transaction

        version = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        sealed = version.sealed_secrets
        with self.assertRaises(IntegrityError), transaction.atomic():
            FiscalCredential.objects.filter(pk=version.pk).update(status='retired', sealed_secrets=sealed)

    def test_the_database_refuses_two_active_versions(self):
        from django.db import IntegrityError, transaction

        version = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FiscalCredential.objects.create(company=self.b, environment='beta', version=2, status='active',
                                            ruc=RUC_B, sol_user='OTRO', sealed_secrets=version.sealed_secrets)


@override_settings(**installation_settings(**SWITCH_ON))
class ProductionVersionsTest(_NoNetwork):
    def _draft(self, p12=P12_CA_A):
        fiscal_credentials.save_draft(self.a, 'production', actor=None, sol_user='USUARIOA',
                                      secrets={'sol_password': SOL_A, 'certificate_p12': p12,
                                               'certificate_password': P12_PASSWORD}, version=None)
        return _verify(self.a, 'production', actor=None)

    def test_the_activation_word_names_the_ruc(self):
        self.assertEqual(fiscal_credentials.activation_word(self.a, 'production'), f'PRODUCCION {RUC_A}')

    def test_a_self_signed_certificate_does_not_verify_for_production(self):
        outcome = self._draft(P12_A)
        self.assertFalse(outcome['ok'])
        self.assertIn('autofirmado', outcome['message'])

    def test_only_the_master_and_only_with_the_installation_switch(self):
        self.assertTrue(self._draft()['ok'])
        draft = FiscalCredential.objects.get(company=self.a, status='draft')
        word = f'PRODUCCION {RUC_A}'
        with self.assertRaises(fiscal_credentials.Forbidden):
            fiscal_credentials.activate(self.a, 'production', actor=None, version=draft.row_version, confirm=word,
                                        platform_admin=False)
        with self.assertRaises(fiscal_credentials.CredentialError) as caught:
            fiscal_credentials.activate(self.a, 'production', actor=None, version=draft.row_version, confirm=word,
                                        platform_admin=True)
        self.assertIn('FISCAL_PRODUCTION_ENABLED', caught.exception.errors['environment'])
        with override_settings(FISCAL_PRODUCTION_ENABLED=True):
            active = fiscal_credentials.activate(self.a, 'production', actor=None, version=draft.row_version,
                                                 confirm=word, platform_admin=True)
        self.assertEqual(active.status, 'active')

    def test_revoking_production_is_refused_with_production_documents(self):
        self._draft()
        draft = FiscalCredential.objects.get(company=self.a, status='draft')
        with override_settings(FISCAL_PRODUCTION_ENABLED=True):
            fiscal_credentials.activate(self.a, 'production', actor=None, version=draft.row_version,
                                        confirm=f'PRODUCCION {RUC_A}', platform_admin=True)
        with mock.patch.object(fiscal_credentials, '_has_documents', return_value=True):
            with self.assertRaises(fiscal_credentials.Blocked):
                _revoke(self.a, 'production', actor=None, confirm='REVOCAR', platform_admin=True)


class _Api(_NoNetwork):
    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.b, 'gestor_b', ['company.view', MANAGE, VIEW])
        self.viewer, _ = _p2d_member(self.b, 'lector_b', ['company.view', VIEW])
        self.stranger, _ = _p2d_member(self.a, 'admin_a', ['company.view', MANAGE, VIEW])
        self.master = get_user_model().objects.create_superuser('master_g6', 'm@example.invalid', 'Pass123!')

    def as_(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client

    def put_draft(self, client, environment='beta', p12=P12_B, sol=SOL_B, version=None):
        return client.put(f'{URL}{environment}/draft/?company={self.b.pk}', {
            'sol_user': 'USUARIOB', 'version': version,
            'secrets': {'sol_password': sol, 'certificate_p12': p12, 'certificate_password': P12_PASSWORD},
        }, format='json')


@override_settings(**installation_settings(**SWITCH_ON))
class ApiPermissionsTest(_Api):
    def test_without_the_capability_nothing_is_read_or_written(self):
        nobody, _ = _p2d_member(self.b, 'sin_permiso', ['company.view'])
        self.assertEqual(self.as_(nobody).get(f'{URL}?company={self.b.pk}').status_code, 403)
        self.assertEqual(self.put_draft(self.as_(nobody)).status_code, 403)

    def test_view_reads_but_does_not_write(self):
        self.assertEqual(self.as_(self.viewer).get(f'{URL}?company={self.b.pk}').status_code, 200)
        self.assertEqual(self.put_draft(self.as_(self.viewer)).status_code, 403)

    def test_another_companys_member_cannot_reach_this_company(self):
        client = self.as_(self.stranger)
        self.assertEqual(client.get(f'{URL}?company={self.b.pk}').status_code, 403)
        self.assertEqual(self.put_draft(client).status_code, 403)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b).exists())

    def test_the_capabilities_are_explicit_grants(self):
        self.assertLessEqual({MANAGE, VIEW}, EXPLICIT_GRANT_CODES)
        self.assertFalse({MANAGE, VIEW} & DEFAULT_ADMIN_CAPABILITY_CODES)

    def test_a_company_manager_cannot_activate_production(self):
        client = self.as_(self.manager)
        self.assertEqual(self.put_draft(client, 'production', p12=_p12(ca_issued_pem(RUC_B))).status_code, 200)
        seen = FiscalCredential.objects.get(company=self.b, environment='production', status='draft')
        self.assertEqual(client.post(f'{URL}production/verify/?company={self.b.pk}',
                                     {'id': seen.pk, 'version': seen.row_version},
                                     format='json').status_code,
                         200)
        draft = FiscalCredential.objects.get(company=self.b, status='draft')
        with override_settings(FISCAL_PRODUCTION_ENABLED=True):
            response = client.post(f'{URL}production/activate/?company={self.b.pk}',
                                   {'id': draft.pk, 'version': draft.row_version, 'confirm': f'PRODUCCION {RUC_B}'},
                                   format='json')
        self.assertEqual(response.status_code, 403)

    def test_an_unknown_environment_is_not_found(self):
        response = self.as_(self.manager).post(f'{URL}staging/verify/?company={self.b.pk}', {}, format='json')
        self.assertEqual(response.status_code, 404)


@override_settings(**installation_settings(**SWITCH_ON))
class ApiFlowAndSecrecyTest(_Api):
    def test_the_whole_flow_and_no_secret_in_any_response_audit_or_log(self):
        client = self.as_(self.manager)
        records = []
        handler = logging.Handler(level=logging.DEBUG)
        handler.emit = lambda record: records.append(record.getMessage())
        root = logging.getLogger()
        previous = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        try:
            bodies = []
            saved = self.put_draft(client)
            self.assertEqual(saved.status_code, 200, saved.content)
            bodies.append(saved.content)
            verified = client.post(f'{URL}beta/verify/?company={self.b.pk}',
                                   {'id': saved.data['id'], 'version': saved.data['row_version']},
                                   format='json')
            self.assertEqual(verified.status_code, 200, verified.content)
            self.assertTrue(verified.data['ok'])
            bodies.append(verified.content)
            listing = client.get(f'{URL}?company={self.b.pk}')
            bodies.append(listing.content)
            draft = listing.data['environments'][0]['draft']
            activated = client.post(f'{URL}beta/activate/?company={self.b.pk}',
                                    {'id': draft['id'], 'version': draft['row_version'],
                                     'confirm': listing.data['environments'][0][
                                        'activation_word']}, format='json')
            self.assertEqual(activated.status_code, 200, activated.content)
            bodies.append(activated.content)
            listing = client.get(f'{URL}?company={self.b.pk}')
            bodies.append(listing.content)
        finally:
            root.removeHandler(handler)
            root.setLevel(previous)

        beta = listing.data['environments'][0]
        self.assertEqual(beta['active']['version'], 1)
        self.assertEqual(beta['active']['secrets']['sol_password'], {
            'configured': True, 'updated_at': mock.ANY, 'updated_by': 'gestor_b'})
        self.assertNotEqual(beta['active']['sol_user'], 'USUARIOB')        # masked
        self.assertTrue(listing.data['switch_enabled'])
        self.assertFalse(listing.data['installation_owner'])
        self.assertEqual(resolve_credentials(self.b, signing=True)['sol_password'], SOL_B)

        audit = json.dumps(list(AdminAuditLog.objects.filter(company=self.b).values('action', 'metadata')))
        for marker in LEAK_MARKERS:
            for body in bodies:
                self.assertNotIn(marker, body.decode())
            self.assertNotIn(marker, audit)
            self.assertNotIn(marker, '\n'.join(records))
        actions = set(AdminAuditLog.objects.filter(company=self.b, target_type='fiscal_credential')
                      .values_list('action', flat=True))
        self.assertEqual(actions, {'fiscal_credential_draft_saved', 'fiscal_credential_verified',
                                   'fiscal_credential_activated'})

    def test_a_secret_cannot_be_read_back_nor_sent_as_a_public_field(self):
        client = self.as_(self.manager)
        response = client.put(f'{URL}beta/draft/?company={self.b.pk}',
                              {'sol_user': 'USUARIOB', 'sol_password': SOL_B, 'secrets': {}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertNotIn(SOL_B, response.content.decode())

    def test_a_certificate_that_does_not_open_is_refused_without_echoing_it(self):
        response = self.put_draft(self.as_(self.manager), p12=_p12(CERT_B, password='otra-clave-NoEsReal'))
        self.assertEqual(response.status_code, 400)
        self.assertIn('certificate_p12', response.data['errors'])
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, response.content.decode())

    def test_a_stale_version_is_a_conflict(self):
        client = self.as_(self.manager)
        self.put_draft(client)
        self.assertEqual(self.put_draft(client, version=99).status_code, 409)

    def test_discarding_a_draft(self):
        client = self.as_(self.manager)
        saved = self.put_draft(client).data
        response = client.delete(f'{URL}beta/draft/?company={self.b.pk}',
                                 {'id': saved['id'], 'version': saved['row_version']}, format='json')
        self.assertEqual(response.status_code, 204)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b).exists())
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_draft_discarded').exists())

    def test_the_master_manages_any_company(self):
        client = self.as_(self.master)
        self.assertEqual(self.put_draft(client).status_code, 200)
        listing = client.get(f'{URL}?company={self.b.pk}')
        self.assertTrue(listing.data['can_manage_production'])


@override_settings(**installation_settings(**SWITCH_ON))
class PreflightReadsTheSameSourceTest(_NoNetwork):
    def _lines(self, company):
        from store import fiscal_preflight

        return fiscal_preflight.run(company, target=FiscalEnvironment.BETA)

    def test_an_own_version_is_named_as_the_origin(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        checks = [c for c in self._lines(self.b) if c.area == 'credenciales']
        self.assertTrue(any('credenciales propias de la empresa' in c.detail and c.level == 'GO' for c in checks),
                        checks)

    def test_a_company_without_its_own_and_not_the_owner_is_no_go(self):
        checks = [c for c in self._lines(self.b) if c.area == 'credenciales']
        self.assertTrue(any(c.level == 'NO-GO' and 'no tiene credenciales SUNAT propias' in c.detail
                            for c in checks), checks)
        self.assertFalse(any(RUC_A in c.detail for c in self._lines(self.b)))


@override_settings(**installation_settings())
class ControlledImportTest(_NoNetwork):
    def run_command(self, *args):
        out = io.StringIO()
        call_command('fiscal_credentials_from_installation', '--company', self.a.slug, *args, stdout=out)
        return out.getvalue()

    def test_the_default_is_a_dry_run_that_writes_nothing_and_prints_no_secret(self):
        output = self.run_command()
        self.assertIn('ENSAYO', output)
        self.assertFalse(FiscalCredential.objects.exists())
        self.assertFalse(AdminAuditLog.objects.filter(target_type='fiscal_credential').exists())
        for marker in (*LEAK_MARKERS, 'INSTALA'):
            self.assertNotIn(marker, output)

    def test_apply_needs_the_typed_confirmation(self):
        with self.assertRaises(CommandError):
            self.run_command('--apply', '--confirm', 'MIGRAR 20000000000')
        self.assertFalse(FiscalCredential.objects.exists())

    def test_apply_creates_a_draft_never_an_active_version(self):
        output = self.run_command('--apply', '--confirm', f'MIGRAR {RUC_A}')
        version = FiscalCredential.objects.get(company=self.a)
        self.assertEqual((version.status, version.environment, version.sol_user), ('draft', 'beta', 'INSTALA'))
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_imported', company=self.a).exists())
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, output)

    def test_another_company_cannot_take_the_installation_credentials(self):
        out = io.StringIO()
        with self.assertRaises(CommandError):
            call_command('fiscal_credentials_from_installation', '--company', self.b.slug, '--apply',
                         '--confirm', f'MIGRAR {RUC_B}', stdout=out)
        self.assertFalse(FiscalCredential.objects.exists())


@override_settings(**installation_settings())
class ResealTest(_NoNetwork):
    def test_the_reseal_command_also_reseals_company_credentials(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        before = FiscalCredential.objects.get(company=self.b).sealed_secrets
        new_key = Fernet.generate_key().decode()
        from django.conf import settings
        with override_settings(APP_CONFIG_ENCRYPTION_KEY=new_key,
                               APP_CONFIG_ENCRYPTION_KEYS_PREVIOUS=settings.APP_CONFIG_ENCRYPTION_KEY):
            out = io.StringIO()
            call_command('reseal_integration_secrets', stdout=out)
            self.assertIn('credenciales SUNAT por empresa: 1', out.getvalue())
        after = FiscalCredential.objects.get(company=self.b).sealed_secrets
        self.assertNotEqual(before, after)
        with override_settings(APP_CONFIG_ENCRYPTION_KEY=new_key, APP_CONFIG_ENCRYPTION_KEYS_PREVIOUS='',
                               **SWITCH_ON):
            self.assertEqual(resolve_credentials(self.b, signing=True)['sol_password'], SOL_B)


class MigrationReverseGuardTest(SimpleTestCase):
    def test_the_reverse_refuses_while_a_credential_holds_secrets(self):
        from importlib import import_module

        module = import_module('store.migrations.0201_fiscal_credential')
        model = mock.Mock()
        model.objects.exclude.return_value.count.return_value = 2
        apps = mock.Mock()
        apps.get_model.return_value = model
        with self.assertRaises(RuntimeError) as caught:
            module.refuse_reverse_with_fiscal_credentials(apps, None)
        self.assertIn('0201', str(caught.exception))
        model.objects.exclude.return_value.count.return_value = 0
        self.assertIsNone(module.refuse_reverse_with_fiscal_credentials(apps, None))

    def test_the_chain_guards_stay_last(self):
        from importlib import import_module

        operations = import_module('store.migrations.0201_fiscal_credential').Migration.operations
        names = [getattr(op.reverse_code, '__name__', '') for op in operations[-3:]]
        self.assertEqual(names, ['refuse_reverse_with_fiscal_credentials', 'refuse_reverse_with_trade_in_tickets',
                                 'refuse_reverse_with_quote_tickets'])


# -- review findings (independent review of the G6 diff) ------------------------------------

def _production_version(company, *, sol_password, key_cert):
    fiscal_credentials.save_draft(company, 'production', actor=None, sol_user='USUARIOP',
                                  secrets={'sol_password': sol_password, 'certificate_p12': _p12(key_cert),
                                           'certificate_password': P12_PASSWORD}, version=None)
    assert _verify(company, 'production', actor=None)['ok']
    draft = FiscalCredential.objects.get(company=company, environment='production', status='draft')
    with override_settings(FISCAL_PRODUCTION_ENABLED=True):
        return fiscal_credentials.activate(company, 'production', actor=None, version=draft.row_version,
                                           confirm=f'PRODUCCION {company.tax_id}', platform_admin=True)


@override_settings(**installation_settings(**SWITCH_ON))
class TheDocumentsEnvironmentPicksTheVersionTest(_NoNetwork):
    """Review #1: consulting a PRODUCTION document never carries the BETA SOL password."""

    def test_sending_or_consulting_uses_the_version_of_the_documents_environment(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        _production_version(self.a, sol_password='clave-prod-A-NoEsReal', key_cert=CA_A)
        self.assertEqual(resolve_credentials(self.a, signing=False)['sol_password'], SOL_A)
        self.assertEqual(resolve_credentials(self.a, signing=False, environment='production')['sol_password'],
                         'clave-prod-A-NoEsReal')

    def test_a_beta_version_never_answers_for_production(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(FiscalConfigError) as caught:
            resolve_credentials(self.b, signing=False, environment='production')
        self.assertIn('«production»', str(caught.exception))

    def test_the_consult_provider_takes_the_production_version_while_the_server_runs_beta(self):
        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        _production_version(self.a, sol_password='clave-prod-A-NoEsReal', key_cert=CA_A)
        with override_settings(FISCAL_CONSULT_ENABLED=True):
            provider = fiscal_config.resolve_consult_provider(self.a, environment='production')
        self.assertEqual(provider._password, 'clave-prod-A-NoEsReal')
        self.assertEqual(provider._username, f'{RUC_A}USUARIOP')


@override_settings(**installation_settings(**SWITCH_ON))
class TheInstallationRucIsNotUpForGrabsTest(_NoNetwork):
    """Review #2: with the switch on, nobody takes or drops the RUC of the installation's credentials."""

    def test_another_company_cannot_take_the_installation_ruc(self):
        self.assertTrue(fiscal_config.tax_id_change_problem(self.b, RUC_A))
        self.assertTrue(fiscal_config.tax_id_change_problem(None, RUC_A))

    def test_the_owner_cannot_drop_it(self):
        self.assertTrue(fiscal_config.tax_id_change_problem(self.a, '20555555551'))

    def test_any_other_ruc_change_is_not_this_rules_business(self):
        self.assertEqual(fiscal_config.tax_id_change_problem(self.b, '20555555551'), '')

    def test_with_the_switch_off_nothing_changes(self):
        with override_settings(FISCAL_COMPANY_CREDENTIALS_ENABLED=False):
            self.assertEqual(fiscal_config.tax_id_change_problem(self.b, RUC_A), '')


@override_settings(**installation_settings(**SWITCH_ON))
class ProductionStaysWithTheMasterAndTheIssuerTest(_NoNetwork):
    """Review #4, #5."""

    def test_production_for_a_company_that_is_not_the_console_issuer_is_refused(self):
        fiscal_credentials.save_draft(self.b, 'production', actor=None, sol_user='USUARIOB',
                                      secrets={'sol_password': SOL_B, 'certificate_p12': _p12(ca_issued_pem(RUC_B)),
                                               'certificate_password': P12_PASSWORD}, version=None)
        self.assertTrue(_verify(self.b, 'production', actor=None)['ok'])
        draft = FiscalCredential.objects.get(company=self.b, status='draft')
        with override_settings(FISCAL_PRODUCTION_ENABLED=True):
            with self.assertRaises(fiscal_credentials.CredentialError) as caught:
                fiscal_credentials.activate(self.b, 'production', actor=None, version=draft.row_version,
                                            confirm=f'PRODUCCION {RUC_B}', platform_admin=True)
        self.assertIn('G6-2', caught.exception.errors['environment'])

    def test_only_the_master_discards_a_production_draft(self):
        fiscal_credentials.save_draft(self.a, 'production', actor=None, sol_user='USUARIOA',
                                      secrets={'sol_password': SOL_A}, version=None)
        draft = FiscalCredential.objects.get(company=self.a, status='draft')
        with self.assertRaises(fiscal_credentials.Forbidden):
            fiscal_credentials.discard_draft(self.a, 'production', actor=None, version=draft.row_version,
                                             platform_admin=False)
        fiscal_credentials.discard_draft(self.a, 'production', actor=None, version=draft.row_version,
                                         platform_admin=True)
        self.assertFalse(FiscalCredential.objects.filter(company=self.a).exists())


@override_settings(**installation_settings(**SWITCH_ON))
class HistoryAndRefusalsTest(_NoNetwork):
    """Review #7, #9, and #6 (the console judges its own credentials)."""

    def test_a_retired_version_says_nothing_is_configured(self):
        first = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        _active(self.b, sol_user='USUARIOB', sol_password='otra-NoEsReal', p12=P12_B)
        first.refresh_from_db()
        described = fiscal_credentials.describe_row(first)
        self.assertEqual({state['configured'] for state in described['secrets'].values()}, {False})

    def test_a_refused_revocation_is_audited(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with self.assertRaises(fiscal_credentials.CredentialError):
            _revoke(self.b, 'beta', actor=None, confirm='no', platform_admin=False)
        refused = AdminAuditLog.objects.get(action='fiscal_credential_revoke_refused')
        self.assertEqual((refused.company, refused.metadata['detail']), (self.b, 'confirm'))

    def test_the_console_preflight_ignores_the_companys_own_version(self):
        from store import fiscal_preflight

        _active(self.a, sol_user='USUARIOA', sol_password=SOL_A, p12=P12_A)
        own = [c.detail for c in fiscal_preflight.run(self.a) if c.area == 'credenciales']
        console = [c.detail for c in fiscal_preflight.run(self.a, console_only=True) if c.area == 'credenciales']
        self.assertTrue(any('credenciales propias' in line for line in own))
        self.assertFalse(any('credenciales propias' in line for line in console))
