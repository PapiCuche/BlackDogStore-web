"""
Configurable areas, roles and role assignments — SaaS Phase 2A.1.

Isolation model (same rules as tenant_views.py):
  - Reads are SCOPED to the caller's companies; a caller with no membership gets
    an empty view, never the unfiltered one.
  - Every id in a payload is UNTRUSTED and re-validated against the caller's own
    tenant before anything is written.
  - A company the caller cannot see answers exactly like one that does not exist.

Anti-escalation:
  A company administrator may only put into a role capabilities they themselves
  hold. Without that rule a limited administrator could author a powerful role,
  assign it to themselves and escalate. A platform master is exempt.

Nothing here can write `User.is_superuser`, `User.is_staff` or `UserProfile.role`.
"""

import logging

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .capabilities import serialise_catalog
from .models import (
    AdminAuditLog, Company, CompanyArea, CompanyRole, Membership,
    MembershipRoleAssignment,
)
from .permissions import HasCompanyMembership
from .serializers import (
    CompanyAreaSerializer,
    CompanyRoleSerializer,
    MembershipRoleAssignmentSerializer,
    MembershipRoleAssignmentUpdateSerializer,
    MembershipRoleAssignmentWriteSerializer,
)
from .tenancy import (
    BRANCH_SCOPE_NOT_GRANTABLE,
    CrossTenantError,
    NoTenantError,
    active_memberships,
    can_delegate_capabilities,
    covers_membership_scope,
    describe_branch_scope,
    legacy_catalog_company,
    has_capability,
    is_platform_admin,
    resolve_capabilities,
    resolve_company_for_user,
    scope_queryset,
    user_areas,
    visible_companies,
)
from .throttles import AdminInventoryReportsThrottle, AdminUsersThrottle

logger = logging.getLogger(__name__)

_NOT_FOUND = 'No encontrado o sin acceso.'
_NEEDS_AUTHORITY = 'No tienes autoridad para esta acción en la empresa indicada.'
_CANNOT_DELEGATE = (
    'No puedes otorgar a un rol capacidades que tú mismo no tienes. '
    'Pide a un administrador con esas capacidades que lo haga.'
)
# SEC-RBAC-01: taking a role away is the mirror of handing it over.
_CANNOT_REVOKE = (
    'No puedes retirar ni desactivar un rol con capacidades que tú mismo no tienes. '
    'Pide a un administrador con esas capacidades que lo haga.'
)

CAP_AREAS_MANAGE = 'areas.manage'
CAP_ROLES_MANAGE = 'roles.manage'
CAP_MEMBERSHIPS_MANAGE = 'memberships.manage'


CAP_MEMBERSHIPS_VIEW = 'memberships.view'

# What it takes to READ each administrative surface — M11.
#
# WHY READS ARE GATED AT ALL. Until this phase every GET here asked only "are
# you a member of this company". That let any technician with an active
# membership enumerate the whole payroll: who works here, what each person may
# do, which roles exist and what they grant. Belonging to a company is not a
# reason to be handed its personnel file.
#
# Each surface accepts MORE THAN ONE capability on purpose. Reading the role
# catalogue is a legitimate part of assigning roles, so `memberships.manage`
# opens it too; otherwise the personnel console would need a capability whose
# name has nothing to do with the job it is doing.
#
# `memberships.view` already existed in the catalogue and is reused rather than
# invented — see the capability list, not this file, for what a tenant may
# grant.
READ_MEMBERSHIPS = (CAP_MEMBERSHIPS_VIEW, CAP_MEMBERSHIPS_MANAGE)
READ_ROLES = (CAP_ROLES_MANAGE, CAP_MEMBERSHIPS_VIEW, CAP_MEMBERSHIPS_MANAGE)
READ_AREAS = (CAP_AREAS_MANAGE, CAP_MEMBERSHIPS_VIEW, CAP_MEMBERSHIPS_MANAGE)


_ASSIGNMENT_EXISTS = 'Esa asignación ya existe.'

# What "this assignment is already recorded" looks like, PER BACKEND.
#
# THE TWO DATABASES DO NOT SAY THE SAME THING, and assuming they did is a bug
# that hides where it cannot be seen. PostgreSQL names the constraint:
#
#   duplicate key value violates unique constraint
#   "unique_role_assignment_without_area"
#
# SQLite names the COLUMNS and never the constraint:
#
#   UNIQUE constraint failed:
#   store_membershiproleassignment.membership_id,
#   store_membershiproleassignment.role_id
#
# Matching only on the constraint name works in production and silently fails
# in the test suite — which is the wrong way round, because it means the
# 500 nobody wants is the one nobody tests. Both shapes are recognised.
_DUPLICATE_ASSIGNMENT_CONSTRAINTS = (
    'unique_role_assignment_per_area',
    'unique_role_assignment_without_area',
)
_ASSIGNMENT_TABLE = 'store_membershiproleassignment'


def _is_duplicate_assignment(exc) -> bool:
    """
    Whether this IntegrityError is the duplicate one, and not some other.

    Kept NARROW on purpose. A broad "any IntegrityError means duplicate" would
    report a genuine data fault to the operator as "esa asignación ya existe",
    which is a lie that hides the real problem.
    """
    message = str(exc)
    if any(name in message for name in _DUPLICATE_ASSIGNMENT_CONSTRAINTS):
        return True
    # SQLite: it must be a uniqueness failure, on THIS table, mentioning the
    # columns these constraints are built from.
    lowered = message.lower()
    return (
        'unique constraint failed' in lowered
        and _ASSIGNMENT_TABLE in lowered
        and f'{_ASSIGNMENT_TABLE}.membership_id' in lowered
        and f'{_ASSIGNMENT_TABLE}.role_id' in lowered
    )


def _readable_company_ids(user, codes):
    """
    Companies where the caller may READ the surface guarded by `codes`.

    Returns a list of ids, or None meaning "no restriction" for a platform
    master. A LIST rather than a boolean because one person may hold a
    membership in several companies and be an administrator in only one of
    them: the answer is per company, so filtering the queryset is the honest
    shape. A flat 403 would hide the companies they are entitled to see.
    """
    if is_platform_admin(user):
        return None
    allowed = []
    for membership in active_memberships(user):
        caps = resolve_capabilities(user, membership.company)
        if any(code in caps for code in codes):
            allowed.append(membership.company_id)
    return allowed


def _scope_readable(queryset, user, codes, *, company_field='company'):
    """`scope_queryset` narrowed further to where the caller may read."""
    ids = _readable_company_ids(user, codes)
    if ids is None:
        return queryset
    if not ids:
        return queryset.none()
    return queryset.filter(**{f'{company_field}__in': ids})


def _may_read(user, company, codes) -> bool:
    if is_platform_admin(user):
        return True
    caps = resolve_capabilities(user, company)
    return any(code in caps for code in codes)


def _company_or_none(request, company_id):
    """Resolve an untrusted company id against what the caller can actually see."""
    if company_id is None:
        return None
    return visible_companies(request.user).filter(pk=company_id).first()


def _deny_not_found():
    return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)


def _deny_authority():
    return Response({'detail': _NEEDS_AUTHORITY}, status=status.HTTP_403_FORBIDDEN)


# ---------------------------------------------------------------------------
# Capability catalogue (read-only)
# ---------------------------------------------------------------------------

class CapabilityCatalogView(APIView):
    """
    GET /api/admin/capabilities/ — the platform's capability catalogue.

    Read-only by design: tenants choose FROM this list, they never extend it.
    Also reports which of them the caller currently holds, so a UI can grey out
    what the caller may not delegate.
    """

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        company = _company_or_none(request, request.query_params.get('company'))
        held = sorted(resolve_capabilities(request.user, company)) if company else []
        return Response({
            'capabilities': serialise_catalog(),
            'held_by_me': held,
            'is_platform_admin': is_platform_admin(request.user),
        })


# ---------------------------------------------------------------------------
# Areas
# ---------------------------------------------------------------------------

class AdminAreaListView(APIView):
    """
    GET  /api/admin/areas/  — areas of the caller's companies.
    POST /api/admin/areas/ — create one. Requires `areas.manage` in that company.
    """

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        qs = _scope_readable(
            CompanyArea.objects.select_related('company'), request.user, READ_AREAS,
        ).annotate(
            member_count=Count(
                'role_assignments', filter=Q(role_assignments__is_active=True), distinct=True,
            )
        )

        company_id = request.query_params.get('company')
        if company_id:
            try:
                qs = qs.filter(company_id=int(company_id))
            except (ValueError, TypeError):
                return Response(
                    {'detail': 'Parámetro "company" inválido.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return Response({'results': CompanyAreaSerializer(qs, many=True).data, 'count': qs.count()})

    def post(self, request):
        ser = CompanyAreaSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        company = _company_or_none(request, ser.validated_data['company'].pk)
        if not company:
            return _deny_not_found()
        if not has_capability(request.user, company, CAP_AREAS_MANAGE):
            return _deny_authority()

        area = ser.save()
        AdminAuditLog.log(
            actor=request.user, action='area_created', target_type='company_area',
            target_id=area.pk,
            metadata={'area_id': area.pk, 'company_id': company.pk,
                      'name': area.name, 'slug': area.slug},
            request=request, company=company,
        )
        return Response(CompanyAreaSerializer(area).data, status=status.HTTP_201_CREATED)


class AdminAreaDetailView(APIView):
    """GET / PATCH /api/admin/areas/{pk}/"""

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def _scoped(self, request, pk):
        return scope_queryset(
            CompanyArea.objects.select_related('company'), request.user,
        ).filter(pk=pk).first()

    def get(self, request, pk):
        area = self._scoped(request, pk)
        if not area:
            return _deny_not_found()
        if not _may_read(request.user, area.company, READ_AREAS):
            # 404, not 403: a caller who may not read this surface should not
            # learn which ids exist on it.
            return _deny_not_found()
        return Response(CompanyAreaSerializer(area).data)

    def patch(self, request, pk):
        area = self._scoped(request, pk)
        if not area:
            return _deny_not_found()
        if not has_capability(request.user, area.company, CAP_AREAS_MANAGE):
            return _deny_authority()

        ser = CompanyAreaSerializer(area, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        updated = ser.save()

        AdminAuditLog.log(
            actor=request.user, action='area_updated', target_type='company_area',
            target_id=updated.pk,
            metadata={'area_id': updated.pk, 'company_id': updated.company_id,
                      'name': updated.name, 'is_active': updated.is_active},
            request=request, company=updated.company,
        )
        return Response(CompanyAreaSerializer(updated).data)


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------

class AdminRoleListView(APIView):
    """
    GET  /api/admin/roles/  — roles of the caller's companies.
    POST /api/admin/roles/ — create one. Requires `roles.manage`, and the caller
                             may only delegate capabilities they hold.
    """

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        # M11 — reading the role catalogue is administrative, not a membership
        # perk: it says what every role in the company is allowed to do.
        qs = _scope_readable(
            CompanyRole.objects.select_related('company'), request.user, READ_ROLES,
        ).annotate(
            assignment_count=Count(
                'assignments', filter=Q(assignments__is_active=True), distinct=True,
            )
        )

        company_id = request.query_params.get('company')
        if company_id:
            try:
                qs = qs.filter(company_id=int(company_id))
            except (ValueError, TypeError):
                return Response(
                    {'detail': 'Parámetro "company" inválido.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return Response({'results': CompanyRoleSerializer(qs, many=True).data, 'count': qs.count()})

    def post(self, request):
        ser = CompanyRoleSerializer(data=request.data)
        ser.is_valid(raise_exception=True)

        company = _company_or_none(request, ser.validated_data['company'].pk)
        if not company:
            return _deny_not_found()
        if not has_capability(request.user, company, CAP_ROLES_MANAGE):
            return _deny_authority()

        capabilities = ser.validated_data.get('capabilities', [])
        if not can_delegate_capabilities(request.user, company, capabilities):
            return Response({'detail': _CANNOT_DELEGATE}, status=status.HTTP_403_FORBIDDEN)

        role = ser.save()
        AdminAuditLog.log(
            actor=request.user, action='company_role_created', target_type='company_role',
            target_id=role.pk,
            metadata={'role_id': role.pk, 'company_id': company.pk,
                      'name': role.name, 'capabilities': sorted(role.capabilities or [])},
            request=request, company=company,
        )
        return Response(CompanyRoleSerializer(role).data, status=status.HTTP_201_CREATED)


class AdminRoleDetailView(APIView):
    """GET / PATCH /api/admin/roles/{pk}/"""

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def _scoped(self, request, pk):
        return scope_queryset(
            CompanyRole.objects.select_related('company'), request.user,
        ).filter(pk=pk).first()

    def get(self, request, pk):
        role = self._scoped(request, pk)
        if not role:
            return _deny_not_found()
        if not _may_read(request.user, role.company, READ_ROLES):
            return _deny_not_found()
        return Response(CompanyRoleSerializer(role).data)

    def patch(self, request, pk):
        role = self._scoped(request, pk)
        if not role:
            return _deny_not_found()
        if not has_capability(request.user, role.company, CAP_ROLES_MANAGE):
            return _deny_authority()

        ser = CompanyRoleSerializer(role, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)

        before = sorted(role.capabilities or [])
        capabilities_changed = 'capabilities' in ser.validated_data
        if capabilities_changed:
            requested = ser.validated_data['capabilities']
            # Both the capabilities being ADDED and those already present must be
            # within the caller's own authority: otherwise an admin could keep a
            # role they cannot fully delegate alive while editing around it.
            if not can_delegate_capabilities(
                request.user, role.company, set(requested) | set(before),
            ):
                return Response({'detail': _CANNOT_DELEGATE}, status=status.HTTP_403_FORBIDDEN)

        # G3 — SWITCHING A ROLE BACK ON IS A GRANT, AND IT WAS NOT CHECKED.
        #
        # The block above runs only when the body carries a `capabilities` key,
        # so `{"is_active": true}` skipped it entirely. Combined with the empty
        # `capability_set` of an inactive role, that gave a limited admin a
        # complete escalation: turn the role off, assign it to themselves
        # against a vacuous check, turn it back on. Every step authorised; the
        # composition was the hole.
        #
        # Turning a role ON hands its capabilities to everybody already holding
        # it, so it is exactly as much a delegation as raising them.
        if ser.validated_data.get('is_active') and not role.is_active:
            if not can_delegate_capabilities(request.user, role.company, set(before)):
                return Response({'detail': _CANNOT_DELEGATE}, status=status.HTTP_403_FORBIDDEN)

        # SEC-RBAC-01 — and switching it OFF takes those capabilities away from
        # everybody holding it. A caller may not revoke what they could not
        # have granted: otherwise a limited admin strips a stronger colleague.
        if ser.validated_data.get('is_active') is False and role.is_active:
            if not can_delegate_capabilities(request.user, role.company, set(before)):
                return Response({'detail': _CANNOT_REVOKE}, status=status.HTTP_403_FORBIDDEN)

        updated = ser.save()
        action = 'role_permissions_updated' if capabilities_changed else 'company_role_updated'
        AdminAuditLog.log(
            actor=request.user, action=action, target_type='company_role',
            target_id=updated.pk,
            metadata={
                'role_id': updated.pk, 'company_id': updated.company_id,
                'name': updated.name, 'is_active': updated.is_active,
                'capabilities_before': before,
                'capabilities_after': sorted(updated.capabilities or []),
            },
            request=request, company=updated.company,
        )
        return Response(CompanyRoleSerializer(updated).data)


# ---------------------------------------------------------------------------
# Role assignments
# ---------------------------------------------------------------------------

class AdminRoleAssignmentListView(APIView):
    """
    GET  /api/admin/membership-role-assignments/
    POST /api/admin/membership-role-assignments/

    Requires `memberships.manage` in the target company. The membership, role and
    area must all belong to that same company — a valid id from another tenant is
    rejected, not honoured.
    """

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def _scoped_qs(self, request):
        # M11 — "who holds which role" is personnel data. Membership alone is
        # not a reason to be handed the company's authority map.
        return _scope_readable(
            MembershipRoleAssignment.objects.select_related(
                'membership__user', 'membership__company', 'role', 'area',
            ),
            request.user,
            READ_MEMBERSHIPS,
            company_field='membership__company',
        )

    def get(self, request):
        qs = self._scoped_qs(request)

        membership_id = request.query_params.get('membership')
        if membership_id:
            try:
                qs = qs.filter(membership_id=int(membership_id))
            except (ValueError, TypeError):
                return Response(
                    {'detail': 'Parámetro "membership" inválido.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        return Response({
            'results': MembershipRoleAssignmentSerializer(qs, many=True).data,
            'count': qs.count(),
        })

    def post(self, request):
        ser = MembershipRoleAssignmentWriteSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        membership = scope_queryset(
            Membership.objects.select_related('company'), request.user,
        ).filter(pk=data['membership']).first()
        if not membership:
            return _deny_not_found()

        company = membership.company
        if not has_capability(request.user, company, CAP_MEMBERSHIPS_MANAGE):
            return _deny_authority()

        # The role must belong to the SAME company as the membership. Scoping by
        # the caller's companies is not enough when the caller sees several.
        role = CompanyRole.objects.filter(pk=data['role'], company=company).first()
        if not role:
            return _deny_not_found()

        # Assigning a role hands over its capabilities, so the same delegation
        # limit applies as when authoring one.
        #
        # G3 — `role.capabilities`, NOT `role.capability_set`. The latter is
        # empty while the role is inactive, which is the right answer for
        # RESOLUTION and the wrong input for DELEGATION: this is a question
        # about what the role would grant, and an inactive role is one PATCH
        # away from granting it. Checking the live view made the whole guard
        # vacuous against any role somebody had just switched off.
        if not can_delegate_capabilities(
            request.user, company, set(role.capabilities or []),
        ):
            return Response({'detail': _CANNOT_DELEGATE}, status=status.HTTP_403_FORBIDDEN)

        # SEC-RBAC-01 · BRANCH-03 on the WHAT axis: nobody re-shapes the
        # authority of somebody who reaches branches they do not.
        if not covers_membership_scope(request.user, membership):
            return Response(
                {'detail': BRANCH_SCOPE_NOT_GRANTABLE}, status=status.HTTP_403_FORBIDDEN,
            )

        area = None
        if data.get('area'):
            area = CompanyArea.objects.filter(pk=data['area'], company=company).first()
            if not area:
                return _deny_not_found()

        if MembershipRoleAssignment.objects.filter(
            membership=membership, role=role, area=area,
        ).exists():
            return Response(
                {'detail': _ASSIGNMENT_EXISTS}, status=status.HTTP_400_BAD_REQUEST
            )

        # THE CHECK ABOVE IS THE FRIENDLY ANSWER; THE CONSTRAINT IS THE REAL ONE.
        #
        # `.exists()` then `.create()` is a read before a write, so two requests
        # arriving together both pass it and both insert. Since M11 the database
        # refuses the second — which is the point of putting it there — and an
        # uncaught IntegrityError would surface to the loser as a 500: an
        # alarming answer to a request whose only fault was arriving twice.
        #
        # So the known violation becomes the same 400 the pre-check gives, and
        # EVERY OTHER IntegrityError is re-raised untouched. Swallowing all of
        # them would hide a genuine data problem behind a validation message.
        try:
            with transaction.atomic():
                assignment = MembershipRoleAssignment.objects.create(
                    membership=membership, role=role, area=area,
                    is_active=data.get('is_active', True), assigned_by=request.user,
                )
        except IntegrityError as exc:
            if not _is_duplicate_assignment(exc):
                raise
            return Response(
                {'detail': _ASSIGNMENT_EXISTS}, status=status.HTTP_400_BAD_REQUEST
            )

        AdminAuditLog.log(
            actor=request.user, action='role_assignment_created',
            target_type='membership_role_assignment', target_id=assignment.pk,
            metadata={
                'assignment_id': assignment.pk, 'company_id': company.pk,
                'membership_id': membership.pk, 'role_id': role.pk,
                'role_name': role.name, 'area_id': area.pk if area else None,
            },
            request=request, company=company,
        )
        return Response(
            MembershipRoleAssignmentSerializer(assignment).data,
            status=status.HTTP_201_CREATED,
        )


class AdminRoleAssignmentDetailView(APIView):
    """
    GET / PATCH / DELETE /api/admin/membership-role-assignments/{pk}/

    DELETE deactivates rather than destroys: an assignment is part of the
    company's access history, and PROTECT on `role` means a hard delete would be
    refused anyway once the role is in use elsewhere.
    """

    permission_classes = [permissions.IsAuthenticated, HasCompanyMembership]
    throttle_classes = [AdminUsersThrottle]

    def _scoped(self, request, pk):
        return scope_queryset(
            MembershipRoleAssignment.objects.select_related(
                'membership__user', 'membership__company', 'role', 'area',
            ),
            request.user,
            company_field='membership__company',
        ).filter(pk=pk).first()

    def get(self, request, pk):
        assignment = self._scoped(request, pk)
        if not assignment:
            return _deny_not_found()
        if not _may_read(
            request.user, assignment.membership.company, READ_MEMBERSHIPS,
        ):
            return _deny_not_found()
        return Response(MembershipRoleAssignmentSerializer(assignment).data)

    def patch(self, request, pk):
        assignment = self._scoped(request, pk)
        if not assignment:
            return _deny_not_found()

        company = assignment.membership.company
        if not has_capability(request.user, company, CAP_MEMBERSHIPS_MANAGE):
            return _deny_authority()

        ser = MembershipRoleAssignmentUpdateSerializer(data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        # SEC-RBAC-01. Editing somebody's role assignment is operating on them:
        # their branch scope must be within the caller's.
        if not covers_membership_scope(request.user, assignment.membership):
            return Response(
                {'detail': BRANCH_SCOPE_NOT_GRANTABLE}, status=status.HTTP_403_FORBIDDEN,
            )

        if 'area' in data:
            if data['area'] is None:
                assignment.area = None
            else:
                area = CompanyArea.objects.filter(pk=data['area'], company=company).first()
                if not area:
                    return _deny_not_found()
                assignment.area = area

        if 'is_active' in data:
            # Re-activating hands the capabilities back, so re-check delegation.
            # G3: against the role's OWN capabilities, for the reason given on
            # the assignment POST above — `capability_set` is empty while the
            # role is off, and checking it there let an inactive role through.
            if data['is_active'] and not can_delegate_capabilities(
                request.user, company, set(assignment.role.capabilities or []),
            ):
                return Response({'detail': _CANNOT_DELEGATE}, status=status.HTTP_403_FORBIDDEN)
            # SEC-RBAC-01: and switching it off is revoking it — same limit.
            if not data['is_active'] and not can_delegate_capabilities(
                request.user, company, set(assignment.role.capabilities or []),
            ):
                return Response({'detail': _CANNOT_REVOKE}, status=status.HTTP_403_FORBIDDEN)
            assignment.is_active = data['is_active']

        assignment.save()

        AdminAuditLog.log(
            actor=request.user,
            action='role_assignment_updated',
            target_type='membership_role_assignment', target_id=assignment.pk,
            metadata={
                'assignment_id': assignment.pk, 'company_id': company.pk,
                'role_id': assignment.role_id,
                'area_id': assignment.area_id, 'is_active': assignment.is_active,
            },
            request=request, company=company,
        )
        return Response(MembershipRoleAssignmentSerializer(assignment).data)

    def delete(self, request, pk):
        assignment = self._scoped(request, pk)
        if not assignment:
            return _deny_not_found()

        company = assignment.membership.company
        if not has_capability(request.user, company, CAP_MEMBERSHIPS_MANAGE):
            return _deny_authority()

        # SEC-RBAC-01. A caller may not revoke a role they could not have
        # granted (G3, mirrored), nor from somebody reaching further than they
        # do (BRANCH-03, mirrored).
        if not can_delegate_capabilities(
            request.user, company, set(assignment.role.capabilities or []),
        ):
            return Response({'detail': _CANNOT_REVOKE}, status=status.HTTP_403_FORBIDDEN)
        if not covers_membership_scope(request.user, assignment.membership):
            return Response(
                {'detail': BRANCH_SCOPE_NOT_GRANTABLE}, status=status.HTTP_403_FORBIDDEN,
            )

        assignment.is_active = False
        assignment.save(update_fields=['is_active', 'updated_at'])

        AdminAuditLog.log(
            actor=request.user, action='role_assignment_disabled',
            target_type='membership_role_assignment', target_id=assignment.pk,
            metadata={
                'assignment_id': assignment.pk, 'company_id': company.pk,
                'role_id': assignment.role_id, 'membership_id': assignment.membership_id,
            },
            request=request, company=company,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class MyCompanyAccessView(APIView):
    """
    GET /api/me/company-access/ — the caller's own areas, roles and capabilities.

    Self-scoped: it never accepts a user id, so it cannot enumerate anyone else.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get(self, request):
        from .tenancy import active_memberships, user_areas

        results = []
        for membership in active_memberships(request.user):
            company = membership.company
            assignments = membership.role_assignments.filter(
                is_active=True, role__is_active=True,
            ).select_related('role', 'area')
            results.append({
                'company': company.pk,
                'company_name': company.name,
                'legacy_role': membership.role,
                'roles': [
                    {'id': a.role.pk, 'name': a.role.name, 'slug': a.role.slug,
                     'area': a.area.name if a.area else None}
                    for a in assignments
                ],
                'areas': [{'id': a.pk, 'name': a.name, 'slug': a.slug}
                          for a in user_areas(request.user, company)],
                'capabilities': sorted(resolve_capabilities(request.user, company)),
                'source': 'custom_roles' if assignments.exists() else 'legacy_role',
            })

        return Response({
            'results': results,
            'count': len(results),
            'is_platform_admin': is_platform_admin(request.user),
        })


# ---------------------------------------------------------------------------
# Internal control dashboard — Phase 2A.2
# ---------------------------------------------------------------------------

# How many companies the switcher will list. A platform master can see every
# tenant; the list is for a dropdown, not for enumeration.
_MAX_SWITCHER_COMPANIES = 100


def _money(value):
    """Normalise an aggregate that may be None into a 2-decimal amount."""
    from decimal import Decimal
    return (value or Decimal('0')).quantize(Decimal('0.01'))


class InternalDashboardView(APIView):
    """
    GET /api/me/internal-dashboard/[?company=<id>]

    One safe snapshot of the caller's company context, so the internal control
    shell does not need four round trips to render its header.

    WHAT IT DELIBERATELY DOES NOT RETURN
    ------------------------------------
    No sales totals, revenue, order counts, stock levels, profit, best-selling
    products or customer counts. `Product`, `Order` and `StockMovement` have no
    `company` column yet, so any such number would be a PLATFORM-WIDE figure
    displayed inside a per-company dashboard. Showing a global number in a
    tenant frame is worse than showing nothing: it reads as this company's data.
    Those KPIs arrive when the models are tenantised (Phase 2B/2C).

    TENANT RESOLUTION
    -----------------
    `?company=` is untrusted input. It is passed through
    tenancy.resolve_company_for_user(), which only ever SELECTS among companies
    the caller already has access to; a foreign id answers exactly like a
    non-existent one.
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminInventoryReportsThrottle]

    def get(self, request):
        user = request.user
        platform_admin = is_platform_admin(user)
        memberships = list(active_memberships(user))

        # Business access is never implied by authentication alone, and never by
        # the legacy UserProfile.role.
        if not platform_admin and not memberships:
            # QUIÉN ES LEGACY LO DICE EL SERVIDOR — H4.1.2B, ACCESSGUARD-403-LEGACY-01.
            #
            # Este 403 lo reciben dos personas muy distintas: el operador
            # pre-SaaS que todavía cruza el puente, y alguien a quien le
            # revocaron la membresía. El panel no puede distinguirlos por su
            # cuenta, y antes deducía «legacy» del propio 403: un rechazo se
            # convertía en autoridad, y el rol global volvía a mandar sobre una
            # cuenta revocada.
            #
            # Así que se dice explícitamente, y lo calcula quien puede saberlo.
            # No concede nada: cada endpoint sigue decidiendo por su cuenta.
            return Response(
                {
                    'detail': 'No tienes acceso al control interno de ninguna empresa.',
                    'legacy_bridge': legacy_catalog_company(user) is not None,
                },
                status=status.HTTP_403_FORBIDDEN,
            )

        switcher = self._switcher_companies(user, platform_admin)

        requested = request.query_params.get('company')
        if requested is not None:
            try:
                requested_id = int(requested)
            except (TypeError, ValueError):
                return Response(
                    {'detail': 'Parámetro "company" inválido.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            try:
                company = resolve_company_for_user(user, requested_id)
            except CrossTenantError:
                # Same answer for "does not exist" and "not yours".
                return Response({'detail': _NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)
            except NoTenantError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        elif not platform_admin and len(memberships) == 1:
            company = memberships[0].company
        else:
            # Several companies, or a platform master with none chosen: the
            # caller must pick. Returning an arbitrary company here would show
            # someone another tenant's context by accident.
            return Response({
                'company': None,
                'membership': None,
                # Sin empresa resuelta no hay sucursales que describir. Null dice
                # «todavía no se sabe»; una lista vacía diría «ninguna», que es
                # otra cosa.
                'branch_scope': None,
                'access': {
                    'is_platform_admin': platform_admin,
                    'legacy_role': None,
                    'roles': [],
                    'areas': [],
                    'capabilities': [],
                },
                'organization': None,
                'catalog': None,
                'sales': None,
                'inventory': None,
                'configuration': None,
                'available_companies': switcher,
                'requires_company_selection': True,
                'alerts': [],
            })

        return Response(self._snapshot(user, company, platform_admin, switcher))

    # -- helpers --------------------------------------------------------------

    def _switcher_companies(self, user, platform_admin):
        """Companies the caller may open. Never wider than visible_companies()."""
        qs = visible_companies(user).order_by('name')[:_MAX_SWITCHER_COMPANIES]
        return [
            {'id': c.pk, 'name': c.name, 'slug': c.slug, 'is_active': c.is_active}
            for c in qs
        ]

    def _snapshot(self, user, company, platform_admin, switcher):
        from .models import Branch, CompanyArea, CompanyRole, Membership

        membership = (
            Membership.objects
            .filter(user=user, company=company, is_active=True)
            .select_related('branch')
            .first()
        )

        assignments = []
        if membership is not None:
            assignments = list(
                membership.role_assignments
                .filter(is_active=True, role__is_active=True)
                .select_related('role', 'area')
            )

        capabilities = sorted(resolve_capabilities(user, company))

        # Organisation counters are themselves company information: only a caller
        # who may view the company gets them.
        organization = None
        if 'company.view' in capabilities:
            organization = {
                'active_branches': Branch.objects.filter(
                    company=company, is_active=True).count(),
                'active_memberships': Membership.objects.filter(
                    company=company, is_active=True).count(),
                'active_areas': CompanyArea.objects.filter(
                    company=company, is_active=True).count(),
                'active_roles': CompanyRole.objects.filter(
                    company=company, is_active=True).count(),
                # Series for the dashboard charts. Same capability gate as the
                # counters above — a distribution is company information too.
                'assignments_per_area': self._assignments_per_area(company),
                'assignments_per_role': self._assignments_per_role(company),
            }

        # Catalogue counters — safe from Phase 2B onward because Category and
        # Product now belong to a company, so these are genuinely per-tenant and
        # not a platform-wide figure wearing a tenant's frame.
        #
        # Still ABSENT on purpose: stock totals, inventory value, sales, orders
        # and profit. Order and StockMovement have no company column yet.
        catalog = None
        if 'products.view' in capabilities:
            catalog = self._catalog_snapshot(company)

        # Commercial KPIs — real from Phase 2C, because Order now belongs to a
        # company. Gated by the sales capability: revenue is not something every
        # member of a company should see.
        #
        # BRANCH-SCOPED since H4.1.2 (decision D3), through the same boundary as
        # the order list: someone granted two of five shops sees the revenue of
        # two shops, never a company total they could not open order by order.
        sales = None
        if 'sales.orders.view' in capabilities:
            sales = self._sales_snapshot(user, company)

        # Inventory KPIs — real from Phase 2D, and BRANCH-SCOPED.
        #
        # Every figure is computed over the branches this caller may operate, so
        # a person granted two of five shops sees the totals of two shops. That
        # is not a filtered version of the company's number; for them it IS the
        # number, and `scope` in the payload says which branches it covers so no
        # heading claims more than it counted.
        inventory = None
        if 'inventory.view' in capabilities or 'inventory.reports' in capabilities:
            inventory = self._inventory_snapshot(user, company)

        # Phase 3: what this company still has to configure. Advisory only —
        # nothing here blocks an operation — and gated by the same capability as
        # the rest of the company's own information.
        configuration = None
        if 'company.view' in capabilities:
            from .company_settings import company_configuration_status
            configuration = company_configuration_status(company)

        return {
            'company': {
                'id': company.pk,
                'name': company.name,
                'slug': company.slug,
                'is_active': company.is_active,
            },
            'membership': None if membership is None else {
                'id': membership.pk,
                'branch': None if membership.branch_id is None else {
                    'id': membership.branch_id,
                    'name': membership.branch.name,
                },
            },
            # WHERE THIS PERSON MAY WORK — H4.1.2A, and deliberately NOT inside
            # `inventory`. That snapshot only exists for a caller holding an
            # inventory capability, so reading the branch line from it told a
            # technician with a branch that they had none. Branch scope is access
            # context: ids and names, no stock and no figures.
            'branch_scope': describe_branch_scope(user, company),
            'access': {
                'is_platform_admin': platform_admin,
                'legacy_role': membership.role if membership else None,
                'roles': [
                    {
                        'id': a.role.pk, 'name': a.role.name, 'slug': a.role.slug,
                        'area': a.area.name if a.area else None,
                    }
                    for a in assignments
                ],
                'areas': [
                    {'id': a.pk, 'name': a.name, 'slug': a.slug}
                    for a in user_areas(user, company)
                ],
                'capabilities': capabilities,
                'source': 'custom_roles' if assignments else 'legacy_role',
            },
            'organization': organization,
            'catalog': catalog,
            'sales': sales,
            'inventory': inventory,
            'configuration': configuration,
            'available_companies': switcher,
            'requires_company_selection': False,
            'alerts': self._alerts(company, membership, assignments, capabilities,
                                   platform_admin),
        }

    # -- chart series (Phase 2B.1) -------------------------------------------
    #
    # Every series below is computed with an explicit `company=` filter. They are
    # DISTRIBUTIONS of data this dashboard already reports as totals, so they add
    # no new exposure — but they are gated by the same capability all the same,
    # because "how your catalogue is shaped" is company information.
    #
    # Deliberately NOT here: anything derived from Order or StockMovement. Those
    # models have no company column, so a chart built on them would be a
    # platform-wide figure drawn inside a tenant's dashboard.

    _MAX_SERIES_BUCKETS = 8

    def _catalog_snapshot(self, company):
        from django.db.models import Count, Q

        from .models import Category, Product

        total = Product.objects.filter(company=company).count()
        active = Product.objects.filter(company=company, is_active=True).count()

        # Products per category, biggest first. Uncategorised products are shown
        # as their own bucket rather than dropped — a chart that silently omits
        # rows misrepresents the total it sits next to.
        rows = list(
            Category.objects
            .filter(company=company)
            .annotate(product_count=Count('product', filter=Q(product__company=company)))
            .order_by('-product_count', 'name')
            .values('id', 'name', 'product_count')[:self._MAX_SERIES_BUCKETS]
        )
        series = [
            {'label': r['name'], 'value': r['product_count']} for r in rows
        ]
        uncategorised = Product.objects.filter(
            company=company, category__isnull=True,
        ).count()
        if uncategorised:
            series.append({'label': 'Sin categoría', 'value': uncategorised})

        return {
            'products': total,
            'active_products': active,
            'inactive_products': total - active,
            'categories': Category.objects.filter(company=company).count(),
            'products_per_category': series,
        }

    # -- commercial KPIs (Phase 2C) ------------------------------------------
    #
    # WHAT COUNTS AS A SALE
    # ---------------------
    # A PAID order, and nothing else. `pending_payment`, `failed`, `cancelled`,
    # `expired` and `refunded` are not revenue — counting them would inflate every
    # figure on this dashboard and make it useless for decisions.
    #
    # Revenue is dated by `paid_at`, not `created_at`: an order created yesterday
    # and paid today is today's money. Dates are computed in the project timezone
    # (settings.TIME_ZONE), so "today" means the operator's today.
    #
    # NOT SHOWN, ON PURPOSE: profit or margin. There is no cost model in the
    # system, so any "profit" figure would be revenue with a made-up subtraction.
    # A dashboard that guesses is worse than one that stays silent.

    SALES_TREND_DAYS = 7

    def _sales_snapshot(self, user, company):
        from django.db.models import Avg, Count, Sum
        from django.utils import timezone as dj_timezone

        from .models import Order
        from .tenancy import visible_orders

        # ONE base queryset, scoped once. Every figure below — today, totals,
        # ticket, pipeline, trend and distribution — derives from it, so no
        # metric can be computed over a wider set than the rest.
        pipeline = visible_orders(user, company)
        paid = pipeline.filter(status=Order.Status.PAID, paid=True)
        today = dj_timezone.localdate()

        today_paid = paid.filter(paid_at__date=today)
        today_agg = today_paid.aggregate(revenue=Sum('total'), orders=Count('id'))
        all_agg = paid.aggregate(revenue=Sum('total'), orders=Count('id'), ticket=Avg('total'))

        return {
            'today_revenue': str(_money(today_agg['revenue'])),
            'today_orders': today_agg['orders'] or 0,
            'total_revenue': str(_money(all_agg['revenue'])),
            'total_paid_orders': all_agg['orders'] or 0,
            # Average of nothing is 0, not a division error.
            'average_ticket': str(_money(all_agg['ticket'])),
            'pending_payment': pipeline.filter(
                status=Order.Status.PENDING_PAYMENT).count(),
            'awaiting_fulfillment': paid.filter(
                fulfillment_status__in=[
                    Order.FulfillmentStatus.PENDING,
                    Order.FulfillmentStatus.CONFIRMED,
                    Order.FulfillmentStatus.PREPARING,
                ],
            ).count(),
            'revenue_trend': self._revenue_trend(paid),
            'orders_by_status': self._orders_by_status(pipeline),
            # FINANCIAL-CLOSURE: the money of cancelled orders, apart from the sales above.
            'collections': self._collections(pipeline),
        }

    def _collections(self, pipeline):
        """
        FINANCIAL-CLOSURE (owner, 2026-10-16), over the caller's scoped orders,
        all time like `total_revenue`. A cancelled order is not a sale, but the
        money taken for it stays collected until a refund is CONFIRMED:

            cancelled_paid     orders cancelled after being paid, and their total;
            refunds_confirmed  money given back (`OrderRefund`, confirmed);
            refunds_pending    money owed back, not given back yet — said, not subtracted;
            cancelled_held     cancelled paid totals + late charges filed as
                               duplicates on cancelled orders (never TEST keys)
                               − confirmed refunds: still in the shop's hands.
        """
        from decimal import Decimal

        from django.db.models import Count, Sum

        from .models import Order, OrderRefund, PaymentTransaction
        from .order_refunds import TEST_ENVIRONMENT

        cancelled = pipeline.filter(status=Order.Status.CANCELLED)
        paid = cancelled.filter(paid=True).aggregate(n=Count('id'), amount=Sum('total'))
        late = PaymentTransaction.objects.filter(
            order__in=cancelled, status=PaymentTransaction.Status.DUPLICATE,
        ).exclude(environment=TEST_ENVIRONMENT).aggregate(amount=Sum('amount'))['amount'] or Decimal('0')
        refunds = OrderRefund.objects.filter(order__in=pipeline)
        confirmed = refunds.filter(status=OrderRefund.STATUS_CONFIRMED).aggregate(
            amount=Sum('amount'))['amount'] or Decimal('0')
        pending = refunds.filter(status=OrderRefund.STATUS_PENDING).aggregate(
            amount=Sum('amount'))['amount'] or Decimal('0')
        given_back = refunds.filter(order__in=cancelled, status=OrderRefund.STATUS_CONFIRMED).aggregate(
            amount=Sum('amount'))['amount'] or Decimal('0')
        return {
            'cancelled_paid': {'orders': paid['n'] or 0, 'amount': str(_money(paid['amount']))},
            'refunds_confirmed': str(_money(confirmed)),
            'refunds_pending': str(_money(pending)),
            'cancelled_held': str(_money((paid['amount'] or Decimal('0')) + late - given_back)),
        }

    def _revenue_trend(self, paid):
        """
        Paid revenue per day for the last week, oldest first. Empty days show 0.

        `paid` is the caller's already-scoped paid orders; this never widens it.
        """
        from datetime import timedelta

        from django.db.models import Sum
        from django.utils import timezone as dj_timezone

        today = dj_timezone.localdate()
        start = today - timedelta(days=self.SALES_TREND_DAYS - 1)

        rows = (
            paid
            .filter(paid_at__date__gte=start, paid_at__date__lte=today)
            .values('paid_at__date')
            .annotate(revenue=Sum('total'))
        )
        by_day = {row['paid_at__date']: row['revenue'] for row in rows}

        # Days with no sales are rendered as zero rather than skipped: a gap in a
        # trend line reads as missing data, not as a quiet day.
        series = []
        for offset in range(self.SALES_TREND_DAYS):
            day = start + timedelta(days=offset)
            series.append({
                'label': day.strftime('%d/%m'),
                'value': float(_money(by_day.get(day))),
            })
        return series

    def _orders_by_status(self, orders):
        """Order count per payment status over the caller's already-scoped `orders`."""
        from django.db.models import Count

        from .models import Order

        counts = dict(
            orders
            .values_list('status')
            .annotate(n=Count('id'))
        )
        labels = dict(Order.Status.choices)
        # Fixed order so the chart does not reshuffle between refreshes.
        return [
            {'label': labels[value], 'value': counts.get(value, 0)}
            for value, _label in Order.Status.choices
        ]

    # -- inventory KPIs (Phase 2D) -------------------------------------------
    #
    # WHAT IS NOT HERE, ON PURPOSE
    # Profit, margin and "capital invertido". The platform has no purchase cost,
    # so all three would be a subtraction from a number nobody supplied. The one
    # money figure shown is stock × SALE price, and it is labelled as such both
    # here (`value_basis`) and in the UI. A dashboard that guesses is worse than
    # one that stays quiet.

    def _inventory_snapshot(self, user, company):
        from .inventory_services import (
            DEFAULT_LOW_STOCK_THRESHOLD,
            get_inventory_summary,
            get_low_stock_by_branch,
            get_pending_counts_count,
            get_stock_by_branch,
            get_transfers_in_transit_count,
        )
        from .tenancy import visible_branches

        branches = visible_branches(user, company)
        if not branches.exists():
            # A real state, not an error: SELECTED mode with no grants yet. The
            # dashboard says "no branches" rather than showing zeros that read
            # like an empty warehouse.
            return {
                'has_branch_access': False,
                'branches': [],
                'total_units': 0,
                'out_of_stock_count': 0,
                'low_stock_count': 0,
                'stocked_count': 0,
                'inventory_value': '0.00',
                'value_basis': 'sale_price',
                'transfers_in_transit': 0,
                'pending_counts': 0,
                'equipment_available': 0,
                'equipment_reserved': 0,
                'stock_by_branch': [],
                'low_stock_by_branch': [],
            }

        summary = get_inventory_summary(
            company=company, branches=branches,
            low_stock_threshold=DEFAULT_LOW_STOCK_THRESHOLD,
        )
        return {
            'has_branch_access': True,
            'branches': [{'id': b.pk, 'name': b.name} for b in branches],
            'total_units': summary['total_units'],
            'out_of_stock_count': summary['out_of_stock_count'],
            'low_stock_count': summary['low_stock_count'],
            'stocked_count': summary['stocked_count'],
            'inventory_value': summary['inventory_value'],
            'value_basis': 'sale_price',
            'transfers_in_transit': get_transfers_in_transit_count(branches),
            'pending_counts': get_pending_counts_count(branches),
            # Devices tracked by serial. A SUBSET of `total_units`, not more
            # stock on top of it: an available device is one of those units.
            'equipment_available': summary['equipment_available'],
            'equipment_reserved': summary['equipment_reserved'],
            'stock_by_branch': get_stock_by_branch(branches),
            'low_stock_by_branch': get_low_stock_by_branch(branches),
        }

    def _assignments_per_area(self, company):
        from django.db.models import Count, Q

        from .models import CompanyArea

        rows = (
            CompanyArea.objects
            .filter(company=company, is_active=True)
            .annotate(member_count=Count(
                'role_assignments',
                filter=Q(role_assignments__is_active=True,
                         role_assignments__membership__is_active=True),
                distinct=True,
            ))
            .order_by('-member_count', 'sort_order', 'name')
            .values('id', 'name', 'member_count')[:self._MAX_SERIES_BUCKETS]
        )
        return [{'label': r['name'], 'value': r['member_count']} for r in rows]

    def _assignments_per_role(self, company):
        from django.db.models import Count, Q

        from .models import CompanyRole

        rows = (
            CompanyRole.objects
            .filter(company=company, is_active=True)
            .annotate(member_count=Count(
                'assignments',
                filter=Q(assignments__is_active=True,
                         assignments__membership__is_active=True),
                distinct=True,
            ))
            .order_by('-member_count', 'name')
            .values('id', 'name', 'member_count')[:self._MAX_SERIES_BUCKETS]
        )
        return [{'label': r['name'], 'value': r['member_count']} for r in rows]

    def _alerts(self, company, membership, assignments, capabilities, platform_admin):
        """
        Real, safely-derivable conditions only.

        No fabricated commercial alerts ("3 productos sin stock"): inventory is
        not tenantised, so such a count would be platform-wide.
        """
        alerts = []

        if not company.is_active:
            alerts.append({
                'level': 'critical', 'code': 'company_inactive',
                'title': 'Empresa desactivada',
                'detail': 'Esta empresa está desactivada; su personal no tiene acceso operativo.',
            })

        if membership is None and platform_admin:
            alerts.append({
                'level': 'info', 'code': 'platform_admin_no_membership',
                'title': 'Acceso de plataforma',
                'detail': 'Estás viendo esta empresa como administrador de plataforma, '
                          'sin pertenecer a ella.',
            })

        # Phase 2D: branch scope is explicit now, so the alert states the real
        # rule instead of the old "pending" placeholder.
        if membership is not None:
            from .models import Membership
            from .tenancy import visible_branches

            if membership.branch_access_mode == Membership.ACCESS_MODE_ALL:
                alerts.append({
                    'level': 'info', 'code': 'branch_scope_all',
                    'title': 'Alcance: todas las sucursales',
                    'detail': 'Tu acceso incluye automáticamente las sucursales '
                              'que se abran en el futuro.',
                })
            elif not visible_branches(membership.user, company).exists():
                alerts.append({
                    'level': 'warning', 'code': 'no_branch_access',
                    'title': 'Sin sucursales asignadas',
                    'detail': 'Tu alcance está limitado a sucursales seleccionadas '
                              'y todavía no tienes ninguna. No puedes operar '
                              'inventario hasta que un administrador te asigne una.',
                })

        if membership is not None and not assignments and not capabilities:
            alerts.append({
                'level': 'warning', 'code': 'no_capabilities',
                'title': 'Sin permisos efectivos',
                'detail': 'Tu membresía no tiene capacidades. Pide a un administrador '
                          'de la empresa que te asigne un rol.',
            })

        # Phase 3 — configuration gaps that actually change behaviour.
        #
        # Only the CONSEQUENTIAL ones raise an alert: no notification email means
        # this company's sales go unannounced, and no fulfillment branch means it
        # cannot check out at all. A missing logo is a gap, not an alarm, and
        # putting it here would train people to ignore the panel.
        if 'company.view' in capabilities:
            from .company_settings import company_configuration_status

            status_info = company_configuration_status(company)
            if status_info['consequential']:
                labels = {
                    m['field']: m['label'] for m in status_info['missing']
                }
                missing = ', '.join(
                    labels[f] for f in status_info['consequential'] if f in labels
                )
                alerts.append({
                    'level': 'warning', 'code': 'configuration_incomplete',
                    'title': 'Configuración empresarial incompleta',
                    'detail': f'Falta configurar: {missing}. Ve a Administración → '
                              f'Configuración.',
                })

        for assignment in assignments:
            if not assignment.role.capability_set:
                alerts.append({
                    'level': 'warning', 'code': 'role_without_capabilities',
                    'title': f'Rol sin permisos: {assignment.role.name}',
                    'detail': 'Este rol no concede ninguna capacidad.',
                })

        return alerts
