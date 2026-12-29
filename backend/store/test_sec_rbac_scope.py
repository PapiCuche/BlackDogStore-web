"""
SEC-RBAC-01 — branch scope and delegation on the paths that TAKE AWAY access,
and company-wide scope on company singletons that F2 left out.

The WHERE axis (BRANCH-03) already guarded granting a branch; the WHAT axis
(RBAC-G3) already guarded granting a capability. These tests pin the mirror
image: a member restricted to some branches, or holding fewer capabilities, may
not remove, deactivate or re-shape the access of somebody who reaches further
than they do, nor change a setting whose effect spans the whole company. Each
refusal comes with the proper caller and the platform master still succeeding.
"""
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase
from rest_framework import status
from rest_framework.test import APIClient

from store.models import (
    Coupon,
    CompanyDocumentDesign,
    Membership,
    MembershipRoleAssignment,
)
from store.tenancy import LEGACY_ROLE_CAPABILITIES
from store.tests import _assign, _p2d_branch, _p2d_company, _p2d_member, _role

User = get_user_model()

ADMIN_CAPS = [
    'company.view', 'memberships.view', 'memberships.manage', 'roles.manage',
    'products.view', 'reports.view',
]


def _as(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


class _ScopeFixture(TestCase):
    """
    One company with B1 and B2.

      selected  SELECTED on B1, ADMIN_CAPS
      wide      ALL, ADMIN_CAPS
      platform  `is_superuser`, no membership
      boss      ALL — reaches further than `selected`
      peer      SELECTED on B1 — within `selected`'s reach
    """

    CALLER_CAPS = ADMIN_CAPS

    def setUp(self):
        cache.clear()
        self.company = _p2d_company('sec-rbac')
        self.b1 = _p2d_branch(self.company, 'SEC B1')
        self.b2 = _p2d_branch(self.company, 'SEC B2')
        self.selected, self.selected_m = _p2d_member(
            self.company, 'sec_selected', self.CALLER_CAPS, branches=[self.b1],
        )
        self.wide, self.wide_m = _p2d_member(self.company, 'sec_wide', self.CALLER_CAPS)
        self.platform = User.objects.create_superuser(
            username='sec_platform', email='sec-platform@example.invalid', password='Pass123!',
        )
        self.boss, self.boss_m = _p2d_member(self.company, 'sec_boss', ['products.view'])
        self.peer, self.peer_m = _p2d_member(
            self.company, 'sec_peer', ['products.view'], branches=[self.b1],
        )
        cache.clear()

    def _assignment(self, membership):
        return MembershipRoleAssignment.objects.get(membership=membership)


# ---------------------------------------------------------------------------
# A-01 · A-03 — role assignments
# ---------------------------------------------------------------------------

class SecRbacAssignmentScopeTest(_ScopeFixture):
    URL = '/api/admin/membership-role-assignments/'

    def _detail(self, assignment):
        return f'{self.URL}{assignment.pk}/'

    # -- DELETE ---------------------------------------------------------------

    def test_a_selected_member_cannot_revoke_the_role_of_someone_reaching_further(self):
        assignment = self._assignment(self.boss_m)
        res = _as(self.selected).delete(self._detail(assignment))
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

    def test_a_selected_member_may_revoke_the_role_of_someone_within_reach(self):
        assignment = self._assignment(self.peer_m)
        res = _as(self.selected).delete(self._detail(assignment))
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)

    def test_a_company_wide_member_and_the_platform_may_revoke_it(self):
        for caller, target in ((self.wide, self.boss_m), (self.platform, self.peer_m)):
            with self.subTest(caller=caller.username):
                assignment = self._assignment(target)
                res = _as(caller).delete(self._detail(assignment))
                self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)
                assignment.refresh_from_db()
                self.assertFalse(assignment.is_active)

    def test_nobody_revokes_a_role_they_could_not_have_granted(self):
        strong = _role(self.company, 'Fuerte', ['company.manage'], slug='sec-fuerte')
        assignment = _assign(self.peer_m, strong)
        res = _as(self.wide).delete(self._detail(assignment))
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

        res = _as(self.platform).delete(self._detail(assignment))
        self.assertEqual(res.status_code, status.HTTP_204_NO_CONTENT)

    # -- PATCH ----------------------------------------------------------------

    def test_a_selected_member_cannot_deactivate_the_role_of_someone_reaching_further(self):
        assignment = self._assignment(self.boss_m)
        res = _as(self.selected).patch(
            self._detail(assignment), {'is_active': False}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

    def test_a_patch_deactivation_needs_the_capabilities_of_the_role(self):
        strong = _role(self.company, 'Fuerte', ['company.manage'], slug='sec-fuerte')
        assignment = _assign(self.peer_m, strong)
        res = _as(self.wide).patch(
            self._detail(assignment), {'is_active': False}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        assignment.refresh_from_db()
        self.assertTrue(assignment.is_active)

    def test_proper_callers_may_deactivate_through_patch(self):
        for caller, target in (
            (self.selected, self.peer_m), (self.wide, self.boss_m), (self.platform, self.boss_m),
        ):
            with self.subTest(caller=caller.username):
                assignment = self._assignment(target)
                assignment.is_active = True
                assignment.save(update_fields=['is_active'])
                res = _as(caller).patch(
                    self._detail(assignment), {'is_active': False}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                assignment.refresh_from_db()
                self.assertFalse(assignment.is_active)

    def test_a_selected_member_cannot_reactivate_the_role_of_someone_reaching_further(self):
        assignment = self._assignment(self.boss_m)
        assignment.is_active = False
        assignment.save(update_fields=['is_active'])
        res = _as(self.selected).patch(
            self._detail(assignment), {'is_active': True}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        assignment.refresh_from_db()
        self.assertFalse(assignment.is_active)

    # -- POST (A-03) ----------------------------------------------------------

    def test_a_selected_member_cannot_assign_a_role_to_someone_reaching_further(self):
        role = _role(self.company, 'Lectura', ['products.view'], slug='sec-lectura')
        res = _as(self.selected).post(
            self.URL, {'membership': self.boss_m.pk, 'role': role.pk}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(
            MembershipRoleAssignment.objects.filter(membership=self.boss_m, role=role).exists()
        )

    def test_proper_callers_may_assign(self):
        role = _role(self.company, 'Lectura', ['products.view'], slug='sec-lectura')
        for caller, target in (
            (self.selected, self.peer_m), (self.wide, self.boss_m), (self.platform, self.wide_m),
        ):
            with self.subTest(caller=caller.username):
                res = _as(caller).post(
                    self.URL, {'membership': target.pk, 'role': role.pk}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.content)


# ---------------------------------------------------------------------------
# A-01 — switching a role off
# ---------------------------------------------------------------------------

class SecRbacRoleDeactivationTest(_ScopeFixture):

    def _url(self, role):
        return f'/api/admin/roles/{role.pk}/'

    def test_nobody_switches_off_a_role_they_could_not_have_granted(self):
        strong = _role(self.company, 'Fuerte', ['company.manage'], slug='sec-fuerte')
        res = _as(self.wide).patch(self._url(strong), {'is_active': False}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        strong.refresh_from_db()
        self.assertTrue(strong.is_active)

    def test_a_role_within_the_callers_capabilities_may_be_switched_off(self):
        role = _role(self.company, 'Lectura', ['products.view'], slug='sec-lectura')
        res = _as(self.wide).patch(self._url(role), {'is_active': False}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        role.refresh_from_db()
        self.assertFalse(role.is_active)

    def test_the_platform_may_switch_off_any_role(self):
        strong = _role(self.company, 'Fuerte', ['company.manage'], slug='sec-fuerte')
        res = _as(self.platform).patch(self._url(strong), {'is_active': False}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        strong.refresh_from_db()
        self.assertFalse(strong.is_active)


# ---------------------------------------------------------------------------
# A-01 · A-02 — membership detail (tenant_views)
# ---------------------------------------------------------------------------

def _legacy_membership(company, username, role, *, is_active=False):
    """A pre-RBAC membership: a legacy `role` and no assignment history."""
    user = User.objects.create_user(username=username, password='Pass123!')
    return Membership.objects.create(
        user=user, company=company, role=role, is_active=is_active,
        branch_access_mode=Membership.ACCESS_MODE_ALL,
    )


class SecRbacMembershipDetailScopeTest(_ScopeFixture):

    def _url(self, membership):
        return f'/api/admin/memberships/{membership.pk}/'

    def test_a_selected_member_cannot_deactivate_someone_reaching_further(self):
        res = _as(self.selected).patch(self._url(self.boss_m), {'is_active': False}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.boss_m.refresh_from_db()
        self.assertTrue(self.boss_m.is_active)
        self.assertTrue(self._assignment(self.boss_m).is_active)

    def test_a_selected_member_cannot_change_the_role_of_someone_reaching_further(self):
        # `customer` confers nothing, so only the branch scope can refuse it.
        self.boss_m.role = 'sales'
        self.boss_m.save(update_fields=['role'])
        res = _as(self.selected).patch(self._url(self.boss_m), {'role': 'customer'}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.boss_m.refresh_from_db()
        self.assertEqual(self.boss_m.role, 'sales')

    def test_proper_callers_may_deactivate(self):
        for caller, target in (
            (self.selected, self.peer_m), (self.wide, self.boss_m), (self.platform, self.selected_m),
        ):
            with self.subTest(caller=caller.username):
                res = _as(caller).patch(self._url(target), {'is_active': False}, format='json')
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                target.refresh_from_db()
                self.assertFalse(target.is_active)

    def test_nobody_deactivates_their_own_membership(self):
        for caller, own in ((self.selected, self.selected_m), (self.wide, self.wide_m)):
            with self.subTest(caller=caller.username):
                res = _as(caller).patch(self._url(own), {'is_active': False}, format='json')
                self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
                own.refresh_from_db()
                self.assertTrue(own.is_active)

    def test_reactivating_a_legacy_admin_needs_authority_to_grant_admin(self):
        legacy = _legacy_membership(self.company, 'sec_legacy_admin', 'admin')
        res = _as(self.wide).patch(self._url(legacy), {'is_active': True}, format='json')
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_active)

        res = _as(self.platform).patch(self._url(legacy), {'is_active': True}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_active)

    def test_reactivating_a_legacy_role_the_caller_could_grant_is_allowed(self):
        caps = sorted(set(ADMIN_CAPS) | set(LEGACY_ROLE_CAPABILITIES['inventory']))
        able, _ = _p2d_member(self.company, 'sec_able', caps)
        legacy = _legacy_membership(self.company, 'sec_legacy_inv', 'inventory')
        res = _as(able).patch(self._url(legacy), {'is_active': True}, format='json')
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_active)


# ---------------------------------------------------------------------------
# A-01 · A-02 — staff toggle (staff_views)
# ---------------------------------------------------------------------------

class SecRbacStaffToggleScopeTest(_ScopeFixture):

    def _patch(self, caller, membership, active):
        return _as(caller).patch(
            f'/api/admin/staff/{membership.pk}/',
            {'company': self.company.pk, 'is_active': active}, format='json',
        )

    def test_a_selected_member_cannot_deactivate_someone_reaching_further(self):
        res = self._patch(self.selected, self.boss_m, False)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.boss_m.refresh_from_db()
        self.assertTrue(self.boss_m.is_active)
        self.assertTrue(self._assignment(self.boss_m).is_active)

    def test_proper_callers_may_deactivate(self):
        for caller, target in (
            (self.selected, self.peer_m), (self.wide, self.boss_m), (self.platform, self.selected_m),
        ):
            with self.subTest(caller=caller.username):
                res = self._patch(caller, target, False)
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                target.refresh_from_db()
                self.assertFalse(target.is_active)

    def test_reactivating_a_legacy_admin_needs_authority_to_grant_admin(self):
        legacy = _legacy_membership(self.company, 'sec_staff_legacy_admin', 'admin')
        res = self._patch(self.wide, legacy, True)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        legacy.refresh_from_db()
        self.assertFalse(legacy.is_active)

        res = self._patch(self.platform, legacy, True)
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_active)

    def test_reactivating_a_legacy_role_the_caller_could_grant_is_allowed(self):
        caps = sorted(set(ADMIN_CAPS) | set(LEGACY_ROLE_CAPABILITIES['inventory']))
        able, _ = _p2d_member(self.company, 'sec_staff_able', caps)
        legacy = _legacy_membership(self.company, 'sec_staff_legacy_inv', 'inventory')
        res = self._patch(able, legacy, True)
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        legacy.refresh_from_db()
        self.assertTrue(legacy.is_active)


# ---------------------------------------------------------------------------
# C-01 · A-04 — company singletons
# ---------------------------------------------------------------------------

class SecRbacCompanySingletonScopeTest(_ScopeFixture):
    CALLER_CAPS = ['company.view', 'company.manage']

    DESIGN = '/api/admin/document-design/'
    LABELS = '/api/admin/label-settings/'

    def _q(self):
        return f'?company={self.company.pk}'

    def test_a_selected_member_cannot_change_the_document_design(self):
        res = _as(self.selected).patch(
            self.DESIGN + self._q(), {'thank_you_message': 'Cambiado'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(CompanyDocumentDesign.objects.filter(company=self.company).exists())

    def test_a_selected_member_is_told_it_cannot_manage_the_design(self):
        res = _as(self.selected).get(self.DESIGN + self._q())
        self.assertEqual(res.status_code, status.HTTP_200_OK)
        self.assertFalse(res.json()['can_manage'])
        self.assertTrue(_as(self.wide).get(self.DESIGN + self._q()).json()['can_manage'])

    def test_company_wide_callers_change_the_document_design(self):
        for caller in (self.wide, self.platform):
            with self.subTest(caller=caller.username):
                res = _as(caller).patch(
                    self.DESIGN + self._q(),
                    {'thank_you_message': f'Gracias {caller.username}'}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)

    def test_a_selected_member_cannot_change_the_label_settings(self):
        from store import unit_codes

        res = _as(self.selected).patch(
            self.LABELS + self._q(), {'device_symbol': 'imei1'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(unit_codes.settings_for(self.company).device_symbol, 'internal')
        self.assertFalse(_as(self.selected).get(self.LABELS + self._q()).json()['can_manage'])

    def test_company_wide_callers_change_the_label_settings(self):
        for caller, symbol in ((self.wide, 'imei1'), (self.platform, 'internal')):
            with self.subTest(caller=caller.username):
                res = _as(caller).patch(
                    self.LABELS + self._q(), {'device_symbol': symbol}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                self.assertEqual(res.json()['device_symbol'], symbol)


# ---------------------------------------------------------------------------
# A-05 — coupons are company-wide
# ---------------------------------------------------------------------------

class SecRbacCouponScopeTest(_ScopeFixture):
    CALLER_CAPS = ['sales.promotions.view', 'sales.promotions.manage']
    URL = '/api/admin/sales/coupons/'

    def _q(self):
        return f'?company={self.company.pk}'

    def _coupon(self, code='SEC10'):
        return Coupon.objects.create(company=self.company, code=code, discount_percent=10)

    def test_a_selected_member_cannot_create_a_coupon(self):
        res = _as(self.selected).post(
            self.URL + self._q(), {'code': 'SEC20', 'discount_percent': 20}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(Coupon.objects.filter(company=self.company).exists())

    def test_a_selected_member_cannot_edit_a_coupon(self):
        coupon = self._coupon()
        res = _as(self.selected).patch(
            f'{self.URL}{coupon.pk}/{self._q()}', {'discount_percent': 90}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        coupon.refresh_from_db()
        self.assertEqual(coupon.discount_percent, 10)

    def test_a_selected_member_is_told_it_cannot_manage_coupons(self):
        self.assertFalse(_as(self.selected).get(self.URL + self._q()).json()['can_manage'])
        self.assertTrue(_as(self.wide).get(self.URL + self._q()).json()['can_manage'])

    def test_company_wide_callers_create_and_edit_coupons(self):
        for caller, code in ((self.wide, 'WIDE'), (self.platform, 'MASTER')):
            with self.subTest(caller=caller.username):
                res = _as(caller).post(
                    self.URL + self._q(), {'code': code, 'discount_percent': 15}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_201_CREATED, res.content)
                res = _as(caller).patch(
                    f'{self.URL}{res.json()["id"]}/{self._q()}',
                    {'discount_percent': 25}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                self.assertEqual(res.json()['discount_percent'], 25)

    def test_is_active_is_parsed_as_a_boolean_not_by_truthiness(self):
        coupon = self._coupon()
        for raw, expected in (
            ('false', False), ('true', True), ('0', False), ('1', True),
            (False, False), (True, True),
        ):
            with self.subTest(raw=raw):
                res = _as(self.wide).patch(
                    f'{self.URL}{coupon.pk}/{self._q()}', {'is_active': raw}, format='json',
                )
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                coupon.refresh_from_db()
                self.assertIs(coupon.is_active, expected)

    def test_an_unreadable_is_active_is_refused(self):
        coupon = self._coupon()
        res = _as(self.wide).patch(
            f'{self.URL}{coupon.pk}/{self._q()}', {'is_active': 'quizá'}, format='json',
        )
        self.assertEqual(res.status_code, status.HTTP_400_BAD_REQUEST)
        coupon.refresh_from_db()
        self.assertTrue(coupon.is_active)


# ---------------------------------------------------------------------------
# C-02 — commission rates
# ---------------------------------------------------------------------------

class SecRbacCommissionScopeTest(_ScopeFixture):
    CALLER_CAPS = ['sales.commissions.view', 'sales.commissions.manage']

    def _patch(self, caller, membership, rate='7.50'):
        return _as(caller).patch(
            f'/api/admin/sales/commission-settings/{membership.pk}/?company={self.company.pk}',
            {'commission_rate_percent': rate}, format='json',
        )

    def _rate(self, membership):
        membership.refresh_from_db()
        return str(membership.commission_rate_percent)

    def test_a_selected_member_cannot_set_their_own_rate(self):
        before = self._rate(self.selected_m)
        res = self._patch(self.selected, self.selected_m)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self._rate(self.selected_m), before)

    def test_a_selected_member_cannot_set_the_rate_of_someone_out_of_reach(self):
        before = self._rate(self.boss_m)
        res = self._patch(self.selected, self.boss_m)
        self.assertEqual(res.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(self._rate(self.boss_m), before)

    def test_a_selected_member_may_set_the_rate_of_someone_within_reach(self):
        res = self._patch(self.selected, self.peer_m)
        self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
        self.assertEqual(self._rate(self.peer_m), '7.50')

    def test_company_wide_callers_may_set_any_rate_including_their_own(self):
        for caller, target in (
            (self.wide, self.wide_m), (self.wide, self.boss_m), (self.platform, self.boss_m),
        ):
            with self.subTest(caller=caller.username, target=target.pk):
                res = self._patch(caller, target, rate='3.25')
                self.assertEqual(res.status_code, status.HTTP_200_OK, res.content)
                self.assertEqual(self._rate(target), '3.25')
