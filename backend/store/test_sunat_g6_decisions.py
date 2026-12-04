"""
G6-1 — the owner's DEFINITIVE decisions of 2026-11-30 (`docs/adr-g6-fiscal-credentials-per-company.md` §9), pinned.

- P1: the MASTER manages the credentials and is the only one who grants `sales.fiscal.credentials.view` /
  `.manage`, to a person it designates. No preset, seeded role, legacy role or existing administrator holds them,
  and whoever holds them cannot hand them on.
- P2: in G6-1 only the MASTER activates, revokes or discards PRODUCTION credentials; `.manage` is not enough.
- P3: rotating destroys the replaced version's secrets and keeps its history (metadata, fingerprint, actors). The
  new version is validated in full BEFORE anything rotates: a failure leaves the active version as it was.
- P6: one RUC, one active issuing company per installation. Checked under a lock when a company takes a RUC
  (created, changed or reactivated) and when a credential is activated; backed by a partial unique index on the
  active credentials; the refusals say nothing about the other company. 0201 stops on existing duplicates.

NO NETWORK (as in `test_sunat_company_credentials`): `socket.connect` refused; certificates generated here.
"""
import threading
import time
from importlib import import_module
from unittest import mock

from django.apps import apps as live_apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import IntegrityError, connection, transaction
from django.forms.models import model_to_dict
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient

from store import fiscal_credentials
from store.capabilities import (
    DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES, FISCAL_CREDENTIAL_CODES, MASTER_GRANT_ONLY_CODES,
)
from store.company_provisioning import PRESET_ROLES
from store.fiscal.testing import ca_issued_pem
from store.fiscal.testing import self_signed_pem as self_signed
from store.fiscal_config import FiscalConfigError, resolve_credentials
from store.models import AdminAuditLog, Company, CompanyRole, FiscalCredential, Membership, MembershipRoleAssignment
from store.tenancy import LEGACY_ROLE_CAPABILITIES, has_capability
from store.test_sunat_company_credentials import (
    BASE_SETTINGS, LEAK_MARKERS, MANAGE, P12_B, P12_PASSWORD, RUC_A, RUC_B, SOL_B, SWITCH_ON, URL, VIEW, _active,
    _NoNetwork, _p12, _revoke, _verify, installation_settings,
)
from store.models import FiscalDocument
from store.test_sunat_issuer_gate import MATCHING as _GATE_MATCHING
from store.test_sunat_issuer_gate import _Base as _GateBase
from store.tests import _p2d_member, _p3_company

User = get_user_model()
MIGRATION = 'store.migrations.0201_fiscal_credential'
#: What a collision may NOT say: the other company's name, legal name, slug, nor the RUC itself.
FOREIGN = ('Empresa A', 'EMPRESA A SAC', 'emisor-a', RUC_A)


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


def _master():
    return User.objects.create_superuser('master_g6_p', 'mp@example.invalid', 'Pass123!')


def _draft_and_verify(company, *, p12=P12_B, sol=SOL_B, environment='beta'):
    fiscal_credentials.save_draft(company, environment, actor=None, sol_user='USUARIOB',
                                  secrets={'sol_password': sol, 'certificate_p12': p12,
                                           'certificate_password': P12_PASSWORD}, version=None)
    outcome = _verify(company, environment, actor=None)
    return outcome, FiscalCredential.objects.get(company=company, environment=environment, status='draft')


# -- P1 ----------------------------------------------------------------------------------------------------------

@override_settings(**installation_settings(**SWITCH_ON))
class P1OnlyTheMasterGrantsTheCredentialsTest(_NoNetwork):
    def test_no_preset_seeded_or_legacy_role_holds_them(self):
        self.assertLessEqual(FISCAL_CREDENTIAL_CODES, EXPLICIT_GRANT_CODES)
        self.assertLessEqual(FISCAL_CREDENTIAL_CODES, MASTER_GRANT_ONLY_CODES)
        self.assertFalse(FISCAL_CREDENTIAL_CODES & DEFAULT_ADMIN_CAPABILITY_CODES)
        for _name, slug, _desc, caps in PRESET_ROLES:
            self.assertFalse(set(caps) & FISCAL_CREDENTIAL_CODES, slug)
        for role, caps in LEGACY_ROLE_CAPABILITIES.items():
            self.assertFalse(set(caps) & FISCAL_CREDENTIAL_CODES, role)

    def test_a_new_company_is_provisioned_without_them(self):
        company = _p3_company('p1-nueva', 'Nueva P1', tax_id='20555555551')
        roles = CompanyRole.objects.filter(company=company)
        self.assertTrue(roles.exists())
        for role in roles:
            self.assertFalse(set(role.capabilities or []) & FISCAL_CREDENTIAL_CODES, role.slug)

    def test_an_existing_company_administrator_does_not_get_them(self):
        seeded = CompanyRole.objects.get(company=self.b, slug='administrador')
        admin = User.objects.create_user('admin_preset_b', password='Pass123!')
        membership = Membership.objects.create(user=admin, company=self.b, role='admin', is_active=True,
                                               branch_access_mode=Membership.ACCESS_MODE_ALL)
        MembershipRoleAssignment.objects.create(membership=membership, role=seeded, is_active=True)
        legacy = User.objects.create_user('admin_legado_b', password='Pass123!')
        Membership.objects.create(user=legacy, company=self.b, role='admin', is_active=True,
                                  branch_access_mode=Membership.ACCESS_MODE_ALL)
        for user in (admin, legacy):
            with self.subTest(user=user.username):
                self.assertFalse(any(has_capability(user, self.b, code) for code in FISCAL_CREDENTIAL_CODES))
                self.assertEqual(_client(user).get(f'{URL}?company={self.b.pk}').status_code, 403)

    def test_only_the_master_grants_them_and_only_to_the_person_it_designates(self):
        # Even somebody who holds them, with roles.manage and memberships.manage, cannot hand them on.
        officer, _ = _p2d_member(self.b, 'oficial_b', ['company.view', 'roles.manage', 'memberships.manage',
                                                       MANAGE, VIEW])
        colleague, colleague_membership = _p2d_member(self.b, 'colega_b', ['company.view'])
        designated, designated_membership = _p2d_member(self.b, 'designada_b', ['company.view'])
        officer_client = _client(officer)
        refused = officer_client.post('/api/admin/roles/', {
            'company': self.b.pk, 'name': 'Fiscal B', 'slug': 'fiscal-b', 'capabilities': ['company.view', VIEW],
        }, format='json')
        self.assertEqual(refused.status_code, 403, refused.data)
        self.assertFalse(CompanyRole.objects.filter(company=self.b, slug='fiscal-b').exists())

        master = _client(_master())
        created = master.post('/api/admin/roles/', {
            'company': self.b.pk, 'name': 'Oficial fiscal', 'slug': 'oficial-fiscal',
            'capabilities': ['company.view', VIEW, MANAGE],
        }, format='json')
        self.assertEqual(created.status_code, 201, created.data)
        role = created.data['id']
        granted = master.post('/api/admin/membership-role-assignments/',
                              {'membership': designated_membership.pk, 'role': role}, format='json')
        self.assertEqual(granted.status_code, 201, granted.data)
        self.assertEqual(_client(designated).get(f'{URL}?company={self.b.pk}').status_code, 200)
        self.assertEqual(_client(colleague).get(f'{URL}?company={self.b.pk}').status_code, 403)

        # The officer cannot assign that role to a colleague, edit it, nor switch it back on.
        handed = officer_client.post('/api/admin/membership-role-assignments/',
                                     {'membership': colleague_membership.pk, 'role': role}, format='json')
        self.assertEqual(handed.status_code, 403, handed.data)
        edited = officer_client.patch(f'/api/admin/roles/{role}/', {'capabilities': ['company.view', VIEW]},
                                      format='json')
        self.assertEqual(edited.status_code, 403, edited.data)
        CompanyRole.objects.filter(pk=role).update(is_active=False)
        revived = officer_client.patch(f'/api/admin/roles/{role}/', {'is_active': True}, format='json')
        self.assertEqual(revived.status_code, 403, revived.data)
        self.assertEqual(_client(colleague).get(f'{URL}?company={self.b.pk}').status_code, 403)

    def test_no_other_path_hands_them_on(self):
        """Adding them to an ordinary role, reactivating an assignment, inviting with them, accepting later."""
        from store.models import StaffInvitation
        from store.staff_services import StaffError, accept_invitation, create_invitation

        officer, _ = _p2d_member(self.b, 'oficial_rutas_b', ['company.view', 'roles.manage', 'memberships.manage',
                                                             MANAGE, VIEW])
        client = _client(officer)
        plain = CompanyRole.objects.create(company=self.b, name='Caja', slug='caja-g6', capabilities=['company.view'])
        added = client.patch(f'/api/admin/roles/{plain.pk}/', {'capabilities': ['company.view', VIEW]}, format='json')
        self.assertEqual(added.status_code, 403, added.data)

        fiscal = CompanyRole.objects.create(company=self.b, name='Fiscal', slug='fiscal-g6',
                                            capabilities=['company.view', VIEW])
        _person, person_membership = _p2d_member(self.b, 'persona_b', ['company.view'])
        assignment = MembershipRoleAssignment.objects.create(membership=person_membership, role=fiscal,
                                                             is_active=False)
        revived = client.patch(f'/api/admin/membership-role-assignments/{assignment.pk}/', {'is_active': True},
                               format='json')
        self.assertEqual(revived.status_code, 403, revived.data)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)

        invited = client.post('/api/admin/staff/invitations/', {
            'company': self.b.pk, 'email': 'fiscal.invitada@example.invalid', 'first_name': 'Fiscal',
            'last_name': 'Invitada', 'role': fiscal.pk}, format='json')
        self.assertEqual(invited.status_code, 403, invited.data)
        self.assertFalse(StaffInvitation.objects.filter(email='fiscal.invitada@example.invalid').exists())

        # Invited to an ordinary role that gains the codes before being accepted: not handed over.
        invitation, _raw, _created = create_invitation(
            company=self.b, email='tarde@example.invalid', first_name='Tarde', last_name='Prueba', role_id=plain.pk,
            invited_by=officer)
        CompanyRole.objects.filter(pk=plain.pk).update(capabilities=['company.view', VIEW])
        late = User.objects.create_user('tarde_b', email='tarde@example.invalid', password='Pass123!')
        with self.assertRaises(StaffError):
            accept_invitation(invitation, late)
        self.assertFalse(has_capability(late, self.b, VIEW))

        # Not even the master's invitation carries them: the grant is a separate act, to the person once inside.
        master = _master()
        with self.assertRaises(StaffError):
            create_invitation(company=self.b, email='elegida@example.invalid', first_name='Elegida',
                              last_name='Prueba', role_id=fiscal.pk, invited_by=master)
        invitation, _raw, _created = create_invitation(
            company=self.b, email='elegida@example.invalid', first_name='Elegida', last_name='Prueba',
            role_id=CompanyRole.objects.create(company=self.b, name='Base', slug='base-g6',
                                               capabilities=['company.view']).pk, invited_by=master)
        chosen = User.objects.create_user('elegida_b', email='elegida@example.invalid', password='Pass123!')
        accept_invitation(invitation, chosen)
        chosen_membership = Membership.objects.get(user=chosen, company=self.b)
        master_client = _client(master)
        granted = master_client.post('/api/admin/membership-role-assignments/',
                                     {'membership': chosen_membership.pk, 'role': fiscal.pk}, format='json')
        self.assertEqual(granted.status_code, 201, granted.data)
        self.assertTrue(has_capability(chosen, self.b, VIEW))

        # Deactivating and reactivating the person retires the grant; it is not handed back.
        for active in (False, True):
            response = master_client.patch(f'/api/admin/staff/{chosen_membership.pk}/',
                                           {'company': self.b.pk, 'is_active': active}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(has_capability(chosen, self.b, VIEW))

    def test_a_resent_invitation_whose_role_gained_the_codes_is_refused_on_acceptance(self):
        """Review #478 #1: resending keeps `invited_by` (the master) and anybody with memberships.manage resends."""
        from store.models import StaffInvitation
        from store.staff_services import StaffError, accept_invitation, create_invitation, resend_invitation

        master = _master()
        plain = CompanyRole.objects.create(company=self.b, name='Plano', slug='plano-g6', capabilities=['company.view'])
        invitation, _raw, _created = create_invitation(
            company=self.b, email='reenvio@example.invalid', first_name='Re', last_name='Envio', role_id=plain.pk,
            invited_by=master)
        admin, _ = _p2d_member(self.b, 'admin_reenvio_b', ['company.view', 'memberships.manage'])
        resent = _client(admin).post(f'/api/admin/staff/invitations/{invitation.pk}/resend/',
                                     {'company': self.b.pk}, format='json')
        self.assertEqual(resent.status_code, 200, resent.data)
        CompanyRole.objects.filter(pk=plain.pk).update(capabilities=['company.view', VIEW, MANAGE])
        invitation = StaffInvitation.objects.get(pk=invitation.pk)
        self.assertEqual(invitation.invited_by, master)
        person = User.objects.create_user('reenvio_b', email='reenvio@example.invalid', password='Pass123!')
        with self.assertRaises(StaffError):
            accept_invitation(invitation, person)
        self.assertFalse(Membership.objects.filter(user=person).exists())
        self.assertFalse(has_capability(person, self.b, VIEW))
        # Nor is a link that could only fail sent again: resending is refused too (re-review of #478, b).
        token = StaffInvitation.objects.get(pk=invitation.pk).token_hash
        again = _client(admin).post(f'/api/admin/staff/invitations/{invitation.pk}/resend/',
                                    {'company': self.b.pk}, format='json')
        self.assertEqual(again.status_code, 400, again.data)
        self.assertEqual(StaffInvitation.objects.get(pk=invitation.pk).token_hash, token, 'no new link')
        with self.assertRaises(StaffError):
            resend_invitation(StaffInvitation.objects.get(pk=invitation.pk))

    def test_the_designated_officer_reaches_only_their_company(self):
        officer, _ = _p2d_member(self.b, 'oficial_solo_b', ['company.view', MANAGE, VIEW])
        client = _client(officer)
        self.assertEqual(client.get(f'{URL}?company={self.b.pk}').status_code, 200)
        self.assertEqual(client.get(f'{URL}?company={self.a.pk}').status_code, 403)
        response = client.put(f'{URL}beta/draft/?company={self.a.pk}', {'sol_user': 'X', 'secrets': {}},
                              format='json')
        self.assertEqual(response.status_code, 403)
        self.assertFalse(FiscalCredential.objects.filter(company=self.a).exists())


class P1FreshInstallStripTest(_NoNetwork):
    """0201 takes from a FRESH install's seeded Administrador what 0061 gave it by reading the live catalogue."""

    def run_0201_strip(self):
        import_module(MIGRATION).strip(live_apps, None)

    def test_a_fresh_install_loses_them_a_database_in_use_keeps_every_grant(self):
        Membership.objects.all().delete()
        seeded = CompanyRole.objects.get(company=self.b, slug='administrador')
        seeded.capabilities = sorted({*seeded.capabilities, *FISCAL_CREDENTIAL_CODES})
        seeded.save(update_fields=['capabilities'])
        chosen = CompanyRole.objects.create(company=self.b, name='Oficial', slug='oficial-0201',
                                            capabilities=['company.view', VIEW])
        self.run_0201_strip()
        seeded.refresh_from_db()
        chosen.refresh_from_db()
        self.assertFalse(set(seeded.capabilities) & FISCAL_CREDENTIAL_CODES)
        self.assertIn(VIEW, chosen.capabilities, 'only the seeded Administrador is repaired')

        _p2d_member(self.b, 'alguien_0201', ['company.view'])       # somebody works here now
        seeded.capabilities = sorted({*seeded.capabilities, VIEW})
        seeded.save(update_fields=['capabilities'])
        self.run_0201_strip()
        seeded.refresh_from_db()
        self.assertIn(VIEW, seeded.capabilities, 'a grant in a live database is a decision: kept')


# -- P2 ----------------------------------------------------------------------------------------------------------

@override_settings(**installation_settings(**SWITCH_ON, FISCAL_PRODUCTION_ENABLED=True))
class P2ProductionIsTheMastersTest(_NoNetwork):
    """A holder of `.manage` prepares a PRODUCTION draft; activating, revoking or discarding it is the master's."""

    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.a, 'gestor_prod_a', ['company.view', MANAGE, VIEW])
        self.master = _master()
        self.p12 = _p12(ca_issued_pem(RUC_A))

    def prepare(self, client):
        response = client.put(f'{URL}production/draft/?company={self.a.pk}', {
            'sol_user': 'USUARIOP', 'version': None,
            'secrets': {'sol_password': 'clave-prod-NoEsReal', 'certificate_p12': self.p12,
                        'certificate_password': P12_PASSWORD},
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        verified = client.post(f'{URL}production/verify/?company={self.a.pk}',
                               {'id': response.data['id'], 'version': response.data['row_version']}, format='json')
        self.assertTrue(verified.data['ok'], verified.data)
        return FiscalCredential.objects.get(company=self.a, environment='production', status='draft')

    def test_manage_prepares_but_never_activates_discards_or_revokes_production(self):
        manager = _client(self.manager)
        state = manager.get(f'{URL}?company={self.a.pk}').data
        self.assertTrue(state['can_manage'])
        self.assertFalse(state['can_manage_production'])
        draft = self.prepare(manager)
        word = f'PRODUCCION {RUC_A}'
        activate = manager.post(f'{URL}production/activate/?company={self.a.pk}',
                                {'id': draft.pk, 'version': draft.row_version, 'confirm': word}, format='json')
        self.assertEqual(activate.status_code, 403)
        discard = manager.delete(f'{URL}production/draft/?company={self.a.pk}',
                                 {'id': draft.pk, 'version': draft.row_version}, format='json')
        self.assertEqual(discard.status_code, 403)
        self.assertTrue(FiscalCredential.objects.filter(pk=draft.pk, status='draft').exists())

        master = _client(self.master)
        self.assertTrue(master.get(f'{URL}?company={self.a.pk}').data['can_manage_production'])
        done = master.post(f'{URL}production/activate/?company={self.a.pk}',
                           {'id': draft.pk, 'version': draft.row_version, 'confirm': word}, format='json')
        self.assertEqual(done.status_code, 200, done.data)

        revoke = manager.post(f'{URL}production/revoke/?company={self.a.pk}',
                              {'confirm': 'REVOCAR', 'id': done.data['id'], 'version': done.data['row_version']},
                              format='json')
        self.assertEqual(revoke.status_code, 403)
        active = FiscalCredential.objects.get(company=self.a, environment='production', status='active')
        self.assertTrue(active.sealed_secrets, 'a refused revocation destroys nothing')
        refusals = AdminAuditLog.objects.filter(company=self.a, metadata__detail='master_required')
        self.assertEqual(set(refusals.values_list('action', flat=True)),
                         {'fiscal_credential_activation_refused', 'fiscal_credential_revoke_refused'})

    def test_a_production_decision_without_a_version_is_still_403_and_audited(self):
        """Re-review (c): who may act is decided before anything else, a missing version included."""
        manager = _client(self.manager)
        draft = self.prepare(manager)
        activate = manager.post(f'{URL}production/activate/?company={self.a.pk}',
                                {'confirm': f'PRODUCCION {RUC_A}'}, format='json')
        self.assertEqual(activate.status_code, 403, activate.data)
        discard = manager.delete(f'{URL}production/draft/?company={self.a.pk}', {}, format='json')
        self.assertEqual(discard.status_code, 403, discard.data)
        fiscal_credentials.activate(self.a, 'production', actor=None, version=draft.row_version,
                                    confirm=f'PRODUCCION {RUC_A}', platform_admin=True)
        revoke = manager.post(f'{URL}production/revoke/?company={self.a.pk}', {'confirm': 'REVOCAR'}, format='json')
        self.assertEqual(revoke.status_code, 403, revoke.data)
        refusals = AdminAuditLog.objects.filter(company=self.a, metadata__detail='master_required')
        self.assertEqual(set(refusals.values_list('action', flat=True)),
                         {'fiscal_credential_activation_refused', 'fiscal_credential_revoke_refused'})
        # The master without a version: a conflict, nothing revoked.
        master = _client(self.master)
        missing = master.post(f'{URL}production/revoke/?company={self.a.pk}', {'confirm': 'REVOCAR'}, format='json')
        self.assertEqual(missing.status_code, 409, missing.data)
        self.assertTrue(FiscalCredential.objects.filter(company=self.a, environment='production',
                                                        status='active').exists())

    def test_beta_stays_with_the_holder_of_manage(self):
        manager = _client(self.manager)
        manager.put(f'{URL}beta/draft/?company={self.a.pk}', {
            'sol_user': 'USUARIOA', 'version': None,
            'secrets': {'sol_password': 'clave-beta-NoEsReal', 'certificate_p12': _p12(ca_issued_pem(RUC_A)),
                        'certificate_password': P12_PASSWORD},
        }, format='json')
        seen = FiscalCredential.objects.get(company=self.a, environment='beta', status='draft')
        manager.post(f'{URL}beta/verify/?company={self.a.pk}', {'id': seen.pk, 'version': seen.row_version},
                     format='json')
        draft = FiscalCredential.objects.get(company=self.a, environment='beta', status='draft')
        response = manager.post(f'{URL}beta/activate/?company={self.a.pk}',
                                {'id': draft.pk, 'version': draft.row_version, 'confirm': 'ACTIVAR'}, format='json')
        self.assertEqual(response.status_code, 200, response.data)


# -- P3 ----------------------------------------------------------------------------------------------------------

def _row_text(credential) -> str:
    """Every column of the row as text: where a secret that survived its version would show."""
    return repr(model_to_dict(credential)) + repr(credential.secret_meta)


@override_settings(**installation_settings(**SWITCH_ON))
class P3RotationTest(_NoNetwork):
    def setUp(self):
        super().setUp()
        self.actor = User.objects.create_user('rotador_b', password='Pass123!')
        self.first = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B, actor=self.actor)

    def assert_first_untouched(self):
        self.first.refresh_from_db()
        self.assertEqual(self.first.status, 'active')
        self.assertTrue(self.first.sealed_secrets)
        self.assertEqual(resolve_credentials(self.b, signing=True)['sol_password'], SOL_B)

    def test_the_replaced_version_keeps_its_history_and_no_recoverable_secret(self):
        fingerprint = self.first.certificate_fingerprint
        _outcome, draft = _draft_and_verify(self.b, sol='clave-nueva-NoEsReal')
        fiscal_credentials.activate(self.b, 'beta', actor=self.actor, version=draft.row_version, confirm='ACTIVAR',
                                    platform_admin=False)
        self.first.refresh_from_db()
        self.assertEqual((self.first.status, self.first.end_reason, self.first.sealed_secrets),
                         ('retired', 'rotated', ''))
        # History: who, when, which certificate.
        self.assertEqual(self.first.certificate_fingerprint, fingerprint)
        self.assertEqual((self.first.activated_by, self.first.ended_by), (self.actor, self.actor))
        self.assertIsNotNone(self.first.ended_at)
        self.assertEqual((self.first.ruc, self.first.sol_user, self.first.version), (RUC_B, 'USUARIOB', 1))
        # Never a value: no column holds one, and nothing opens.
        text = _row_text(self.first)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, text)
        self.assertEqual(fiscal_credentials._open(self.first), {}, 'nothing left to open')
        described = fiscal_credentials.describe_row(self.first)
        self.assertFalse(any(state['configured'] for state in described['secrets'].values()))

    def test_a_draft_that_fails_verification_rotates_nothing(self):
        expired = _p12(ca_issued_pem(RUC_B, days_after=-1))
        outcome, draft = _draft_and_verify(self.b, p12=expired)
        self.assertFalse(outcome['ok'])
        with self.assertRaises(fiscal_credentials.Conflict):
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm='ACTIVAR',
                                        platform_admin=True)
        self.assert_first_untouched()

    def test_a_certificate_that_does_not_open_is_never_even_a_draft(self):
        with self.assertRaises(fiscal_credentials.CredentialError):
            fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                          secrets={'certificate_p12': P12_B, 'certificate_password': 'otra'},
                                          version=None)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b, status='draft').exists())
        self.assert_first_untouched()

    def test_the_draft_is_validated_again_right_before_rotating(self):
        _outcome, draft = _draft_and_verify(self.b, sol='clave-nueva-NoEsReal')
        with mock.patch.object(fiscal_credentials, '_local_problems', return_value=['El certificado venció.']):
            with self.assertRaises(fiscal_credentials.CredentialError):
                fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version,
                                            confirm='ACTIVAR', platform_admin=True)
        self.assert_first_untouched()
        self.assertTrue(FiscalCredential.objects.filter(pk=draft.pk, status='draft').exists())

    def test_a_failure_in_the_middle_of_the_rotation_rolls_it_all_back(self):
        _outcome, draft = _draft_and_verify(self.b, sol='clave-nueva-NoEsReal')
        real = fiscal_credentials._audit

        def failing(action, *args, **kwargs):
            if action == 'fiscal_credential_activated':
                raise RuntimeError('fallo simulado tras retirar la versión anterior')
            return real(action, *args, **kwargs)

        with mock.patch.object(fiscal_credentials, '_audit', side_effect=failing):
            with self.assertRaises(RuntimeError):
                fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version,
                                            confirm='ACTIVAR', platform_admin=True)
        self.assert_first_untouched()
        self.assertTrue(FiscalCredential.objects.filter(pk=draft.pk, status='draft').exists())

    def test_revoking_keeps_the_history_and_destroys_the_secrets(self):
        _revoke(self.b, 'beta', actor=self.actor, confirm='REVOCAR', platform_admin=True)
        self.first.refresh_from_db()
        self.assertEqual((self.first.status, self.first.end_reason, self.first.sealed_secrets),
                         ('revoked', 'revoked', ''))
        self.assertEqual(self.first.ended_by, self.actor)
        self.assertTrue(self.first.certificate_fingerprint)
        for marker in LEAK_MARKERS:
            self.assertNotIn(marker, _row_text(self.first))
        with self.assertRaises(FiscalConfigError):
            resolve_credentials(self.b, signing=True)


# -- P6 ----------------------------------------------------------------------------------------------------------

def _assert_says_nothing_foreign(test, text):
    for value in FOREIGN:
        test.assertNotIn(value, str(text))


@override_settings(**BASE_SETTINGS)
class P6OneRucOneActiveCompanyTest(_NoNetwork):
    """Applies whatever the switches say: a RUC belongs to one active company of the installation."""

    def setUp(self):
        super().setUp()
        self.master = _client(_master())
        self.owner_b, _ = _p2d_member(self.b, 'dueno_b', ['company.view', 'company.manage'])

    def test_a_company_cannot_take_the_ruc_of_another_active_company(self):
        response = _client(self.owner_b).patch(f'/api/admin/company-settings/?company={self.b.pk}',
                                               {'tax_id': RUC_A}, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['code'], 'ruc_unavailable')
        _assert_says_nothing_foreign(self, response.data)
        self.b.refresh_from_db()
        self.assertEqual(self.b.tax_id, RUC_B)

        response = self.master.patch(f'/api/admin/companies/{self.b.pk}/', {'tax_id': RUC_A}, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        _assert_says_nothing_foreign(self, response.data)
        self.b.refresh_from_db()
        self.assertEqual(self.b.tax_id, RUC_B)

    def test_a_new_company_cannot_take_it(self):
        response = self.master.post('/api/admin/companies/', {'name': 'Copia', 'slug': 'copia-ruc', 'tax_id': RUC_A},
                                    format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertEqual(response.data['code'], 'ruc_unavailable')
        _assert_says_nothing_foreign(self, response.data)
        self.assertFalse(Company.objects.filter(slug='copia-ruc').exists())

    def test_reactivating_a_company_whose_ruc_is_now_in_use_is_refused(self):
        old = Company.objects.create(name='Antigua', slug='antigua-ruc', tax_id=RUC_A, is_active=False)
        response = self.master.patch(f'/api/admin/companies/{old.pk}/', {'is_active': True}, format='json')
        self.assertEqual(response.status_code, 409, response.data)
        _assert_says_nothing_foreign(self, response.data)
        old.refresh_from_db()
        self.assertFalse(old.is_active)

    def test_the_ruc_of_a_deactivated_company_is_free_unless_its_credentials_still_run(self):
        _active(self.a, sol_user='USUARIOA', sol_password='clave-a-NoEsReal', p12=_p12(ca_issued_pem(RUC_A)))
        Company.objects.filter(pk=self.a.pk).update(is_active=False)
        self.a.refresh_from_db()
        response = self.master.patch(f'/api/admin/companies/{self.b.pk}/', {'tax_id': RUC_A}, format='json')
        self.assertEqual(response.status_code, 409, 'its active credentials still hold the RUC')
        _revoke(self.a, 'beta', actor=None, confirm='REVOCAR', platform_admin=True)
        response = self.master.patch(f'/api/admin/companies/{self.b.pk}/', {'tax_id': RUC_A}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_historical_duplicates_are_left_alone_and_do_not_block_other_edits(self):
        twin = Company.objects.create(name='Gemela', slug='gemela-hist', tax_id=RUC_B)   # behind every screen
        response = _client(self.owner_b).patch(f'/api/admin/company-settings/?company={self.b.pk}',
                                               {'name': 'Empresa B renombrada', 'tax_id': RUC_B}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        twin.refresh_from_db()
        self.assertEqual((twin.tax_id, twin.is_active), (RUC_B, True), 'nothing is merged or deactivated')

    def test_a_blank_ruc_is_nobodys(self):
        Company.objects.filter(pk=self.a.pk).update(tax_id='')
        response = _client(self.owner_b).patch(f'/api/admin/company-settings/?company={self.b.pk}',
                                               {'tax_id': ''}, format='json')
        self.assertEqual(response.status_code, 200, response.data)

    def test_activating_a_credential_whose_ruc_another_active_company_uses_is_refused(self):
        Company.objects.create(name='Empresa A', slug='gemela-b', tax_id=RUC_B, legal_name='EMPRESA A SAC')
        outcome, draft = _draft_and_verify(self.b)
        self.assertTrue(outcome['ok'], outcome)
        with self.assertRaises(fiscal_credentials.CredentialError) as caught:
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm='ACTIVAR',
                                        platform_admin=True)
        self.assertEqual(caught.exception.errors['ruc'], fiscal_credentials.RUC_UNAVAILABLE)
        _assert_says_nothing_foreign(self, caught.exception.errors)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b, status='active').exists())
        refusal = AdminAuditLog.objects.filter(action='fiscal_credential_activation_refused', company=self.b).get()
        self.assertEqual(refusal.metadata['fields'], ['ruc'])

    def test_an_inactive_company_activates_nothing(self):
        _outcome, draft = _draft_and_verify(self.b)
        Company.objects.filter(pk=self.b.pk).update(is_active=False)
        self.b.refresh_from_db()
        with self.assertRaises(fiscal_credentials.CredentialError):
            fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version, confirm='ACTIVAR',
                                        platform_admin=True)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b, status='active').exists())

    def test_the_database_refuses_two_companies_running_one_ruc_in_one_environment(self):
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        other = Company.objects.create(name='Otra', slug='otra-indice', tax_id='', is_active=False)
        with self.assertRaises(IntegrityError), transaction.atomic():
            FiscalCredential.objects.create(company=other, environment='beta', version=1, status='active',
                                            ruc=RUC_B, sol_user='OTRO')
        # Another environment, or a version that no longer runs, is not a collision.
        FiscalCredential.objects.create(company=other, environment='production', version=1, status='active',
                                        ruc=RUC_B, sol_user='OTRO')
        FiscalCredential.objects.create(company=other, environment='beta', version=2, status='retired',
                                        ruc=RUC_B, sol_user='OTRO')

    def test_the_index_is_the_backstop_when_the_check_is_bypassed(self):
        """If two activations ever got past the lock, the index refuses the second and nothing rotates."""
        first = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        _outcome, draft = _draft_and_verify(self.b, sol='clave-nueva-NoEsReal')
        ghost = Company.objects.create(name='Fantasma', slug='fantasma', tax_id='', is_active=False)
        with mock.patch.object(fiscal_credentials, 'ruc_taken', return_value=False):
            first.refresh_from_db()
            # Simulate the other activation landing between our check and our write.
            original_save = FiscalCredential.save

            def interleaved(instance, *args, **kwargs):
                if instance.pk == draft.pk and instance.status == 'active':
                    FiscalCredential.objects.create(company=ghost, environment='beta', version=1, status='active',
                                                    ruc=RUC_B, sol_user='OTRO')
                return original_save(instance, *args, **kwargs)

            with mock.patch.object(FiscalCredential, 'save', interleaved):
                with self.assertRaises(fiscal_credentials.CredentialError) as caught:
                    fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version,
                                                confirm='ACTIVAR', platform_admin=True)
        self.assertEqual(caught.exception.errors['ruc'], fiscal_credentials.RUC_UNAVAILABLE)
        first.refresh_from_db()
        self.assertEqual(first.status, 'active')
        self.assertTrue(first.sealed_secrets, 'the previous version keeps running')
        self.assertFalse(FiscalCredential.objects.filter(company=ghost).exists(), 'rolled back with the rest')


class P6MigrationStopsOnDuplicatesTest(_NoNetwork):
    """0201 audits before constraining: it stops on duplicate active RUCs and never fixes data."""

    def run_guard(self):
        import_module(MIGRATION).refuse_duplicate_active_rucs(live_apps, None)

    def test_it_passes_without_duplicates_and_stops_with_them(self):
        self.run_guard()
        Company.objects.create(name='Empresa A', slug='copia-a', tax_id=f' {RUC_A} ', legal_name='EMPRESA A SAC')
        with self.assertRaises(RuntimeError) as caught:
            self.run_guard()
        message = str(caught.exception)
        self.assertIn('0201', message)
        self.assertIn('no corrige', message)
        _assert_says_nothing_foreign(self, message)
        self.assertEqual(Company.objects.filter(tax_id__contains=RUC_A).count(), 2, 'nothing was changed')

    def test_inactive_and_blank_ones_are_not_duplicates(self):
        Company.objects.create(name='Vieja', slug='vieja-a', tax_id=RUC_A, is_active=False)
        Company.objects.create(name='Sin RUC 1', slug='sin-ruc-1', tax_id='')
        Company.objects.create(name='Sin RUC 2', slug='sin-ruc-2', tax_id='  ')
        self.run_guard()

    def test_it_runs_before_the_table_is_created(self):
        operations = import_module(MIGRATION).Migration.operations
        self.assertEqual(operations[0].code.__name__, 'refuse_duplicate_active_rucs')


def _another_backend_waits_on_an_advisory_lock(timeout=60) -> bool:
    """Whether another session of THIS database is seen queued on an advisory lock within `timeout` seconds."""
    deadline = time.monotonic() + timeout
    with connection.cursor() as cursor:
        while time.monotonic() < deadline:
            cursor.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() "
                           "AND pid <> pg_backend_pid() AND wait_event_type = 'Lock' AND wait_event = 'advisory'")
            if cursor.fetchone()[0]:
                return True
            time.sleep(0.05)                          # a polling interval; the answer does not depend on it
    return False


@override_settings(**BASE_SETTINGS)
class TwoClaimsOfOneRucAtOnceTest(TransactionTestCase):
    """P6 under concurrency: two companies take the same RUC at the same instant; the lock lets exactly one."""

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Only PostgreSQL has the advisory locks this test is about.')
        cache.clear()
        self.x = _p3_company('carrera-x', 'Carrera X')
        self.y = _p3_company('carrera-y', 'Carrera Y')

    def test_one_wins_the_other_is_refused(self):
        start = threading.Barrier(2)
        outcomes, saw_the_other_waiting = [], []

        def claim(company):
            try:
                start.wait(30)
                with transaction.atomic():
                    problem = fiscal_credentials.claim_ruc_problem(company, tax_id=RUC_B, is_active=True)
                    if not problem:
                        # A handshake with the database, not a sleep: write only once the OTHER claim is seen
                        # queued on the RUC lock. Without the lock it never queues (it passes the check as well),
                        # this returns False and both write, which the assertions below catch.
                        saw_the_other_waiting.append(_another_backend_waits_on_an_advisory_lock())
                        Company.objects.filter(pk=company.pk).update(tax_id=RUC_B)
                outcomes.append(problem or 'ok')
            except Exception as exc:  # noqa: BLE001 — the test reads it
                outcomes.append(repr(exc))
            finally:
                connection.close()

        threads = [threading.Thread(target=claim, args=(company,)) for company in (self.x, self.y)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(saw_the_other_waiting, [True], 'the second claim did not queue on the RUC lock')
        self.assertEqual(sorted(outcomes), sorted(['ok', fiscal_credentials.RUC_UNAVAILABLE]), outcomes)
        self.assertEqual(Company.objects.filter(tax_id=RUC_B, is_active=True).count(), 1)

    def test_a_credential_operation_never_blocks_a_document_being_written_for_the_company(self):
        """The company lock is FOR NO KEY UPDATE: an insert that references the company does not wait on it."""
        from store.models import Branch

        held, inserted = threading.Event(), threading.Event()
        finished_while_held = []

        def credential_operation():
            try:
                with transaction.atomic():
                    fiscal_credentials.claim_ruc_problem(self.x, tax_id=RUC_B, is_active=True)
                    held.set()
                    # Keeps the lock until the insert says it is done; a blocked insert never says so.
                    finished_while_held.append(inserted.wait(60))
            finally:
                connection.close()

        def insert_referencing_the_company():
            try:
                held.wait(60)
                with transaction.atomic():
                    Branch.objects.create(company=self.x, name='Mientras tanto', is_active=True)
                inserted.set()
            finally:
                connection.close()

        threads = [threading.Thread(target=credential_operation), threading.Thread(target=insert_referencing_the_company)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(120)
        self.assertEqual(finished_while_held, [True], 'the insert waited for the credential lock')

    def test_a_claim_outside_a_transaction_is_a_programming_error(self):
        with self.assertRaises(RuntimeError):
            fiscal_credentials.claim_ruc_problem(self.x, tax_id=RUC_B, is_active=True)


# -- the environment a credential was resolved for (coordinator's review item) ----------------------------------

@override_settings(**installation_settings(**SWITCH_ON))
class OneEnvironmentFromResolvingToSigningTest(_NoNetwork):
    """
    The version chosen, the rules it is judged by and the document it signs share ONE environment: the
    document's, or the server's read once. A change of environment in between never signs a BETA document with
    production credentials, nor the other way round.
    """

    def test_the_environment_is_read_once_for_choosing_and_judging(self):
        from store import fiscal_config

        _active(self.a, sol_user='USUARIOA', sol_password='clave-beta-A-NoEsReal', p12=_p12(self_signed(RUC_A)))
        # The console switches between two readings: the BETA version must not be judged by PRODUCTION rules.
        with mock.patch.object(fiscal_config, 'resolve_environment', side_effect=['beta', 'production']) as reads:
            credentials = resolve_credentials(self.a, signing=True)
        self.assertEqual(reads.call_count, 1)
        self.assertEqual((credentials['sol_password'], credentials['environment']), ('clave-beta-A-NoEsReal', 'beta'))

    def test_the_credentials_carry_the_environment_they_were_resolved_for(self):
        _active(self.a, sol_user='USUARIOA', sol_password='clave-beta-A-NoEsReal', p12=_p12(self_signed(RUC_A)))
        self.assertEqual(resolve_credentials(self.a, signing=True)['environment'], 'beta')
        with override_settings(FISCAL_COMPANY_CREDENTIALS_ENABLED=False):
            self.assertEqual(resolve_credentials(self.a, signing=True)['environment'], 'beta')

    def test_a_document_is_never_signed_with_credentials_of_another_environment(self):
        from store.fiscal_config import FiscalConfigError as ConfigError
        from store.fiscal_note_services import sign_fiscal_note
        from store.fiscal_services import sign_fiscal_document
        from store.fiscal_summary_services import sign_daily_summary
        from store.fiscal_void_services import sign_void_communication
        from store.models import FiscalDailySummary, FiscalDocument, FiscalVoidCommunication

        cases = (
            (sign_fiscal_document, FiscalDocument(company=self.a, environment='beta')),
            (sign_fiscal_note, FiscalDocument(company=self.a, environment='beta', document_type='07')),
            (sign_daily_summary, FiscalDailySummary(company=self.a, environment='beta', status='generated')),
            (sign_void_communication, FiscalVoidCommunication(company=self.a, environment='beta')),
        )
        for signer, artefact in cases:
            with self.subTest(signer=signer.__name__), self.assertRaises(ConfigError) as caught:
                signer(artefact, key_pem=b'-', cert_pem=b'-', credentials_environment='production')
            self.assertIn('otro ambiente', str(caught.exception))

    def test_every_signing_view_hands_the_mark_to_the_signer(self):
        import inspect

        from store import fiscal_summary_views, fiscal_views, fiscal_void_views

        # fiscal_views: «Emitir» and note signing, plus the note's numbering (C3b, #476).
        for module, calls in ((fiscal_views, 3), (fiscal_summary_views, 1), (fiscal_void_views, 1)):
            with self.subTest(module=module.__name__):
                self.assertEqual(inspect.getsource(module).count("credentials_environment="), calls)


# -- independent review of #478 (findings 2–12) ------------------------------------------------------------------

@override_settings(**installation_settings(**SWITCH_ON))
class StaleVersionsAreConflictsTest(_NoNetwork):
    """Review #3: verify and revoke act on the version on the caller's screen, never on whatever runs now."""

    def setUp(self):
        super().setUp()
        self.manager, _ = _p2d_member(self.b, 'gestor_rev_b', ['company.view', MANAGE, VIEW])
        self.client_b = _client(self.manager)

    def test_revoking_what_was_seen_never_destroys_a_version_activated_meanwhile(self):
        seen = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        _outcome, draft = _draft_and_verify(self.b, sol='clave-nueva-NoEsReal')
        newer = fiscal_credentials.activate(self.b, 'beta', actor=None, version=draft.row_version,
                                            confirm='ACTIVAR', platform_admin=True)
        # Both rows went draft → verified → active: the same row_version. Only the id tells them apart.
        self.assertEqual(seen.row_version, newer.row_version)
        response = self.client_b.post(f'{URL}beta/revoke/?company={self.b.pk}',
                                      {'confirm': 'REVOCAR', 'id': seen.pk, 'version': seen.row_version},
                                      format='json')
        self.assertEqual(response.status_code, 409, response.data)
        newer.refresh_from_db()
        self.assertEqual(newer.status, 'active')
        self.assertTrue(newer.sealed_secrets)
        self.assertTrue(AdminAuditLog.objects.filter(action='fiscal_credential_revoke_refused',
                                                     metadata__detail='stale').exists())
        missing = self.client_b.post(f'{URL}beta/revoke/?company={self.b.pk}', {'confirm': 'REVOCAR'}, format='json')
        self.assertEqual(missing.status_code, 409)
        done = self.client_b.post(f'{URL}beta/revoke/?company={self.b.pk}',
                                  {'confirm': 'REVOCAR', 'id': newer.pk, 'version': newer.row_version}, format='json')
        self.assertEqual(done.status_code, 200, done.data)

    def test_verifying_another_draft_with_the_same_row_version_is_a_conflict(self):
        first = fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                              secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                                       'certificate_password': P12_PASSWORD}, version=None)
        fiscal_credentials.discard_draft(self.b, 'beta', actor=None, version=first.row_version, platform_admin=True)
        second = fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                               secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                                        'certificate_password': P12_PASSWORD}, version=None)
        self.assertEqual(first.row_version, second.row_version)
        response = self.client_b.post(f'{URL}beta/verify/?company={self.b.pk}',
                                      {'id': first.pk, 'version': first.row_version}, format='json')
        self.assertEqual(response.status_code, 409, response.data)

    def test_verifying_a_draft_that_changed_meanwhile_is_a_conflict(self):
        first = fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                              secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                                       'certificate_password': P12_PASSWORD}, version=None)
        seen = first.row_version
        fiscal_credentials.save_draft(self.b, 'beta', actor=None, secrets={'sol_password': 'otra-NoEsReal'},
                                      version=seen)
        response = self.client_b.post(f'{URL}beta/verify/?company={self.b.pk}', {'id': first.pk, 'version': seen},
                                      format='json')
        self.assertEqual(response.status_code, 409, response.data)
        self.assertFalse(FiscalCredential.objects.get(company=self.b, status='draft').validated)


@override_settings(**installation_settings(**SWITCH_ON))
class SealingAndParsingTest(_NoNetwork):
    def test_the_sealed_text_is_bound_to_its_environment_too(self):
        """Review #7."""
        from store.integrations import secret_store

        version = _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        self.assertEqual(fiscal_credentials._open(version)['sol_password'], SOL_B)
        version.environment = 'production'           # the same text read as another environment's
        with self.assertRaises(secret_store.SecretStoreError):
            fiscal_credentials._open(version)

    def test_an_unexpected_parser_error_is_a_generic_field_error(self):
        """Review #11: never the library's message (it may quote the input), never a chained traceback."""
        with mock.patch('store.fiscal.certificate.pkcs12.load_key_and_certificates',
                        side_effect=TypeError(f'entrada {SOL_B} {P12_PASSWORD}')):
            with self.assertRaises(fiscal_credentials.CredentialError) as caught:
                fiscal_credentials.save_draft(self.b, 'beta', actor=None, sol_user='USUARIOB',
                                              secrets={'sol_password': SOL_B, 'certificate_p12': P12_B,
                                                       'certificate_password': P12_PASSWORD}, version=None)
        text = str(caught.exception.errors)
        self.assertNotIn(SOL_B, text)
        self.assertNotIn(P12_PASSWORD, text)
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertFalse(FiscalCredential.objects.filter(company=self.b).exists())

    def test_reseal_takes_the_companies_first_then_the_rows_in_order(self):
        """Review #6: the documented lock order, so a rotation of the root key never cycles with an activation."""
        from django.test.utils import CaptureQueriesContext

        _active(self.a, sol_user='USUARIOA', sol_password='clave-a-NoEsReal', p12=_p12(ca_issued_pem(RUC_A)))
        _active(self.b, sol_user='USUARIOB', sol_password=SOL_B, p12=P12_B)
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(fiscal_credentials.reseal_all(), 2)
        sql = [query['sql'] for query in queries.captured_queries]
        companies = next(i for i, q in enumerate(sql) if 'FROM "store_company"' in q and 'FOR NO KEY UPDATE' in q)
        rows = next(i for i, q in enumerate(sql) if 'FROM "store_fiscalcredential"' in q and 'FOR UPDATE' in q)
        self.assertLess(companies, rows)
        self.assertIn('ORDER BY "store_fiscalcredential"."company_id" ASC, "store_fiscalcredential"."id" ASC',
                      sql[rows])
        self.assertEqual(resolve_credentials(self.b, signing=True)['sol_password'], SOL_B)


@override_settings(**BASE_SETTINGS)
class P6EverywhereTest(_NoNetwork):
    def test_a_ruc_with_surrounding_whitespace_is_the_same_ruc(self):
        """Review #9 and re-review (d): spaces, tabs and newlines, as Python's strip() in the 0201 audit."""
        for stored in (f' {RUC_A} ', f'\t{RUC_A}\n', f'\r\n {RUC_A}\t '):
            with self.subTest(stored=repr(stored)):
                Company.objects.filter(pk=self.a.pk).update(tax_id=stored)
                self.assertTrue(fiscal_credentials.ruc_taken(self.b, RUC_A))
                with transaction.atomic():
                    self.assertEqual(fiscal_credentials.claim_ruc_problem(self.b, tax_id=f'\t{RUC_A} ', is_active=True),
                                     fiscal_credentials.RUC_UNAVAILABLE)

    def test_the_django_admin_cannot_take_a_ruc_in_use(self):
        """Review #8."""
        from django.core.exceptions import PermissionDenied
        from django.test import RequestFactory

        from store.admin import CompanyAdmin, CompanyAdminForm

        form = CompanyAdminForm(instance=self.b, data={'name': self.b.name, 'slug': self.b.slug,
                                                       'legal_name': self.b.legal_name, 'tax_id': RUC_A,
                                                       'is_active': True})
        self.assertFalse(form.is_valid())
        self.assertEqual(form.errors['tax_id'], [fiscal_credentials.RUC_UNAVAILABLE])
        # And again under the lock, at the write (the form's answer could have been overtaken).
        from django.contrib.admin.sites import AdminSite

        request = RequestFactory().post('/')
        request.user = User.objects.create_superuser('admin_dj_g6', 'dj@example.invalid', 'Pass123!')
        self.b.tax_id = RUC_A
        with self.assertRaises(PermissionDenied):
            CompanyAdmin(Company, AdminSite()).save_model(request, self.b, form, change=True)
        self.assertEqual(Company.objects.get(pk=self.b.pk).tax_id, RUC_B)


class TheBetaSmokeStaysInBetaTest(_NoNetwork):
    """Review #2: the BETA smoke command pins BETA in every resolver and signer, and refuses anything else."""

    def setUp(self):
        super().setUp()
        from store.models import FiscalDocumentType, FiscalSeries

        FiscalSeries.objects.create(company=self.a, document_type=FiscalDocumentType.INVOICE, series='F001')

    def run_smoke(self, credentials_environment='beta'):
        from django.core.management import call_command

        from store.management.commands import fiscal_beta_smoke as smoke

        credentials = {'ruc': RUC_A, 'sol_user': 'U', 'sol_password': 'p', 'cert_pem': b'-', 'key_pem': b'-',
                       'environment': credentials_environment}
        document = mock.Mock(document_id='F001-1', environment='beta')
        with override_settings(FISCAL_BETA_SMOKE_ENABLED=True), \
                mock.patch.object(smoke, 'fiscal_enabled', return_value=True), \
                mock.patch.object(smoke, 'resolve_credentials', return_value=credentials) as resolved, \
                mock.patch.object(smoke.Command, '_paid_order', return_value=mock.Mock()), \
                mock.patch.object(smoke.Command, '_report_document'), \
                mock.patch.object(smoke, 'get_or_create_fiscal_document', return_value=(document, True)), \
                mock.patch.object(smoke, 'sign_fiscal_document', return_value=document) as signed, \
                mock.patch.object(smoke, 'submit_fiscal_document', return_value=document), \
                mock.patch.object(smoke, 'resolve_provider') as provider:
            call_command('fiscal_beta_smoke', '--company-tax-id', RUC_A, stdout=mock.Mock())
        return resolved, signed, provider

    def test_every_resolver_and_signer_is_asked_for_beta(self):
        resolved, signed, provider = self.run_smoke()
        self.assertEqual(resolved.call_args.kwargs['environment'], 'beta')
        self.assertEqual(signed.call_args.kwargs['credentials_environment'], 'beta')
        self.assertEqual(provider.call_args.kwargs['environment'], 'beta')

    def test_credentials_of_another_environment_stop_it_before_anything(self):
        from django.core.management import CommandError

        with self.assertRaises(CommandError):
            self.run_smoke(credentials_environment='production')


class SubmissionUnknownGuardTest(SimpleTestCase):
    """
    Review #4, ready for the re-point: once #467's 0200 is in the graph, every store node that depends on it carries
    `refuse_reverse_with_discarded_cdrs`, placed so that on reverse it runs before any schema operation of the node is
    undone (a later index than every non-RunPython operation). Inert until 0200 exists.
    """

    ROOT = ('store', '0200_fiscal_submission_unknown')

    def test_every_node_below_0200_refuses_before_dropping_anything(self):
        from django.db import migrations
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        if self.ROOT not in loader.graph.node_map:
            self.skipTest('0200_fiscal_submission_unknown (#467) is not on this branch yet.')
        seen, todo = set(), list(loader.graph.node_map[self.ROOT].children)
        while todo:
            node = todo.pop()
            if node.key not in seen:
                seen.add(node.key)
                todo.extend(node.children)
        for key in sorted(key for key in seen if key[0] == 'store'):
            with self.subTest(node=key[1]):
                operations = loader.disk_migrations[key].operations
                guards = [index for index, op in enumerate(operations) if isinstance(op, migrations.RunPython)
                          and getattr(op.reverse_code, '__name__', '') == 'refuse_reverse_with_discarded_cdrs']
                self.assertTrue(guards, 'falta la guarda de 0200')
                schema = [index for index, op in enumerate(operations) if not isinstance(op, migrations.RunPython)]
                self.assertGreater(guards[-1], max(schema, default=-1))


@override_settings(**dict(BASE_SETTINGS, **_GATE_MATCHING))
class SwitchOffDifferencesStayHarmlessTest(_GateBase):
    """
    Review #5, the one behaviour that changes with the switch OFF: credentials resolved for one environment never sign
    a document of another. Since C3b (#476) «Emitir» pins the environment the credentials were resolved for, so the
    difference is refused BEFORE anything is reserved (409 `environment_changed`): no number is spent, and the retry
    issues and signs ONE document with the first number.
    """

    def test_the_retry_signs_the_same_document_with_the_same_number(self):
        from store import fiscal_views

        real = fiscal_views.issuing_credentials
        calls = []

        def flipped(*args, **kwargs):
            credentials, refused = real(*args, **kwargs)
            calls.append(1)
            if credentials is not None and len(calls) == 1:
                credentials = {**credentials, 'environment': 'production'}   # the console moved meanwhile
            return credentials, refused

        order = self.order()
        with mock.patch.object(fiscal_views, 'issuing_credentials', side_effect=flipped):
            first = self.issue(order)
            self.assertEqual((first.status_code, first.data['code']), (409, 'environment_changed'), first.data)
            self.assertFalse(FiscalDocument.objects.filter(company=self.company).exists())
            self.series.refresh_from_db()
            self.assertEqual(self.series.next_number, 1)
            second = self.issue(order)
        self.assertIn(second.status_code, (200, 201), second.data)
        documents = FiscalDocument.objects.filter(company=self.company)
        self.assertEqual(documents.count(), 1)
        self.assertEqual(documents.get().document_id, 'F001-1')
        self.assertTrue(documents.get().signed_xml)
        self.series.refresh_from_db()
        self.assertEqual(self.series.next_number, 2)


@override_settings(**dict(BASE_SETTINGS, **_GATE_MATCHING, **SWITCH_ON))
class SwitchOnSignsWithTheCompanysOwnCertificateTest(_GateBase):
    """Review #12: issuing an order end to end with the switch ON signs with the company's OWN certificate."""

    def test_the_signature_carries_the_companys_certificate_not_the_installations(self):
        import base64 as b64

        from cryptography import x509 as x509_
        from cryptography.hazmat.primitives import serialization as ser

        from store.test_sunat_company_credentials import CERT_A, P12_A

        _active(self.company, sol_user='PROPIO', sol_password='clave-propia-NoEsReal', p12=P12_A)
        response = self.issue(self.order())
        self.assertEqual(response.status_code, 201, response.data)
        signed = FiscalDocument.objects.get(pk=response.data['id']).signed_xml
        signed = signed.decode() if isinstance(signed, bytes) else signed

        def der(pem):
            return b64.b64encode(x509_.load_pem_x509_certificate(pem).public_bytes(ser.Encoding.DER)).decode()

        own = der(CERT_A[1])
        installation = der(_GATE_MATCHING['FISCAL_CERT_PEM'].encode())
        self.assertIn(own, ''.join(signed.split()))
        self.assertNotIn(installation, ''.join(signed.split()))


@override_settings(**dict(BASE_SETTINGS, **_GATE_MATCHING, **SWITCH_ON))
class ActivationAgainstIssuingTest(TransactionTestCase):
    """Review #12: an activation holding its locks never makes an invoice being issued for the company wait."""

    def setUp(self):
        if connection.vendor != 'postgresql':
            self.skipTest('Only PostgreSQL has the lock modes this test is about.')
        cache.clear()
        self.gate = _GateBase()
        self.gate.setUp()

    def test_issuing_does_not_wait_for_an_activation(self):
        from store.fiscal_services import get_or_create_fiscal_document
        from store.test_sunat_company_credentials import P12_A

        company = self.gate.company
        fiscal_credentials.save_draft(company, 'beta', actor=None, sol_user='PROPIO',
                                      secrets={'sol_password': 'clave-NoEsReal', 'certificate_p12': P12_A,
                                               'certificate_password': P12_PASSWORD}, version=None)
        draft = FiscalCredential.objects.get(company=company, status='draft')
        self.assertTrue(fiscal_credentials.verify(company, 'beta', actor=None, credential_id=draft.pk,
                                                  version=draft.row_version)['ok'])
        draft.refresh_from_db()
        order = self.gate.order()
        held, issued, finished_while_held, outcomes = threading.Event(), threading.Event(), [], []

        def slow_local_problems(*args, **kwargs):
            # Inside the activation, with every lock it takes held: wait for the invoice to be written. If issuing
            # were blocked by these locks it would never say so, and this records False.
            held.set()
            finished_while_held.append(issued.wait(60))
            return []

        def activation():
            try:
                fiscal_credentials.activate(company, 'beta', actor=None, version=draft.row_version,
                                            confirm='ACTIVAR', platform_admin=True)
                outcomes.append('activated')
            except Exception as exc:  # noqa: BLE001 — the test reads it
                outcomes.append(repr(exc))
            finally:
                connection.close()

        def issuing():
            try:
                held.wait(60)
                with transaction.atomic():
                    get_or_create_fiscal_document(order, expected_environment='beta')
                issued.set()
            except Exception as exc:  # noqa: BLE001 — the test reads it
                outcomes.append(repr(exc))
            finally:
                connection.close()

        with mock.patch.object(fiscal_credentials, '_local_problems', side_effect=slow_local_problems):
            threads = [threading.Thread(target=activation), threading.Thread(target=issuing)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(150)
        self.assertEqual(outcomes, ['activated'], (outcomes, [thread.is_alive() for thread in threads]))
        self.assertEqual(finished_while_held, [True], 'issuing waited for the activation')


@override_settings(**installation_settings(**SWITCH_ON))
class TheDjangoAdminAsksWhatThePanelAsksTest(_NoNetwork):
    """Re-review (f): with the switch on, the installation's RUC is not moved from the Django admin either."""

    def test_the_owner_of_the_installation_ruc_cannot_change_or_drop_it_there(self):
        from django.contrib.admin.sites import AdminSite
        from django.core.exceptions import PermissionDenied
        from django.test import RequestFactory

        from store.admin import CompanyAdmin, CompanyAdminForm

        for new in ('20555555551', ''):
            with self.subTest(new=new):
                form = CompanyAdminForm(instance=Company.objects.get(pk=self.a.pk), data={
                    'name': self.a.name, 'slug': self.a.slug, 'legal_name': self.a.legal_name, 'tax_id': new,
                    'is_active': True})
                self.assertFalse(form.is_valid())
                self.assertIn('tax_id', form.errors)
                request = RequestFactory().post('/')
                request.user = User.objects.filter(is_superuser=True).first() or User.objects.create_superuser(
                    'admin_dj_g6f', 'djf@example.invalid', 'Pass123!')
                company = Company.objects.get(pk=self.a.pk)
                company.tax_id = new
                with self.assertRaises(PermissionDenied):
                    CompanyAdmin(Company, AdminSite()).save_model(request, company, form, change=True)
                self.assertEqual(Company.objects.get(pk=self.a.pk).tax_id, RUC_A)
        # Any other company's change that is not a claim of a RUC in use still goes through.
        form = CompanyAdminForm(instance=Company.objects.get(pk=self.b.pk), data={
            'name': self.b.name, 'slug': self.b.slug, 'legal_name': self.b.legal_name, 'tax_id': '20555555551',
            'is_active': True})
        self.assertTrue(form.is_valid(), form.errors)


class TheDiscardedCdrGuardTravelsWithTheChainTest(SimpleTestCase):
    """0201 asks 0200's question on reverse, the same way, before dropping its table."""

    def test_the_copy_refuses_like_the_original_and_names_this_node(self):
        from django.db.models import Q

        copy = import_module(MIGRATION).refuse_reverse_with_discarded_cdrs
        original = import_module('store.migrations.0200_fiscal_submission_unknown').refuse_reverse_with_discarded_cdrs
        for guard, node in ((copy, '0201'), (original, '0200')):
            with self.subTest(node=node):
                apps = mock.Mock()
                model = apps.get_model.return_value
                model.objects.filter.return_value.count.return_value = 1
                with self.assertRaises(RuntimeError) as caught:
                    guard(apps, None)
                self.assertIn(node, str(caught.exception))
                apps.get_model.assert_called_once_with('store', 'FiscalSubmissionAttempt')
                (condition,), _kwargs = model.objects.filter.call_args
                self.assertEqual(condition, Q(discarded_cdr__isnull=False) | ~Q(discarded_cdr_sha256=''))
                model.objects.filter.return_value.count.return_value = 0
                self.assertIsNone(guard(apps, None))

    def test_0201_is_on_the_one_leafs_chain_and_depends_on_0200(self):
        from django.db.migrations.loader import MigrationLoader

        loader = MigrationLoader(None, ignore_no_migrations=True)
        leaves = [key for key in loader.graph.leaf_nodes() if key[0] == 'store']
        self.assertEqual(len(leaves), 1, leaves)
        # A later node (0202, the 1033 review) may be the leaf; 0201 stays on its chain.
        self.assertIn(('store', '0201_fiscal_credential'), loader.graph.forwards_plan(leaves[0]))
        self.assertIn(('store', '0200_fiscal_submission_unknown'),
                      loader.disk_migrations[('store', '0201_fiscal_credential')].dependencies)
