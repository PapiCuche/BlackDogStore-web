"""
UNIT-HOLD-01 — the photo hold of ONE device, over HTTP (`UnitEvidenceHold`, MEDIA-OPT-01; docs/adr-media-retention.md
§4, check 6). While a hold is active the sold-used-device photo policy neither compacts nor removes any photo of it.

    GET  /api/admin/inventory/units/<pk>/evidence-holds/           the device's holds: the active one first, then history
    POST /api/admin/inventory/units/<pk>/evidence-holds/           place one: {kind, reason}
    POST /api/admin/inventory/units/<pk>/evidence-holds/release/   release the active one: {reason}
    GET  /api/admin/inventory/evidence-holds/?state=active|released|all   the company's holds (the screen)

AUTHORITY. Reading a device's holds is for whoever sees the device (`inventory.view`, like the device itself);
`can_manage` says whether the caller also holds `inventory.units.evidence_hold` — an EXPLICIT grant no preset holds.
Placing, releasing and the company list need that capability (403 otherwise). The rules (a reason, one active hold
per device, the company) and the audit live in `used_photo_retention.hold/release`, never here: their refusal is
answered in their words and with their status.

TENANT. The company comes from the session (a `?company=` only selects, and tenancy checks it). A device of another
company, or of a branch the caller does not reach, answers 404 like one that does not exist. The company list and the
release cover, for a company-wide caller, devices in a branch deactivated since the hold (it must stay releasable);
a member limited to some branches keeps their branch scope. A new hold is placed only on a USED device in a branch
where work happens: the policy is about used-device photos.

No payload carries a full IMEI: the device is named by its product, its internal code and the last 4 digits.
"""
from __future__ import annotations

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import used_photo_retention as retention
from .inventory_views import CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES, _company_context
from .models import StockUnit, UnitEvidenceHold
from .tenancy import has_capability, has_company_wide_scope, visible_branches
from .throttles import AdminInventoryReportsThrottle, AdminStockMovementsThrottle
from .trade_in_tariff_views import _body, _person

STATES = ('active', 'released', 'all')
LIMIT = 200
NOT_FOUND = 'Equipo no encontrado.'
NO_PERMISSION = 'No tienes permiso para retener las fotos de un equipo.'
USED_ONLY = 'Sólo se retienen las fotos de un equipo seminuevo.'
#: The capability never reaches a pre-SaaS operator (legacy role): only a membership grant or the platform master.
_NO_LEGACY = frozenset()


def kinds() -> list[dict]:
    return [{'value': value, 'label': label} for value, label in UnitEvidenceHold.KIND_CHOICES]


def unit_summary(unit) -> dict:
    """What names the device to a person on the screen: never its full IMEI nor its serial."""
    return {
        'id': unit.pk, 'product_id': unit.product_id, 'product_name': unit.product.name,
        'condition_line': unit.product.condition_line, 'branch_name': unit.branch.name,
        'status': unit.status, 'status_label': unit.get_status_display(),
        'label_code': unit.label_code or '', 'imei_last4': (unit.imei or '')[-4:],
        'branch_active': unit.branch.is_active,
    }


def hold_payload(row, *, with_unit: bool = False) -> dict:
    payload = {
        'id': row.pk, 'kind': row.kind, 'kind_label': row.get_kind_display(), 'reason': row.reason,
        'active': row.released_at is None,
        'placed_by': _person(row.placed_by), 'placed_at': row.placed_at,
        'release_reason': row.release_reason, 'released_by': _person(row.released_by), 'released_at': row.released_at,
    }
    if with_unit:
        payload['unit'] = unit_summary(row.unit)
    return payload


def _holds():
    return UnitEvidenceHold.objects.select_related('placed_by', 'released_by')


def _refused(exc: retention.UnitHoldError) -> Response:
    return Response({'detail': str(exc)}, status=exc.status)


def _not_found() -> Response:
    return Response({'detail': NOT_FOUND}, status=status.HTTP_404_NOT_FOUND)


def _manager_company(request):
    """(company, error): the caller's company, if they hold the capability in it."""
    company, error = _company_context(request, retention.CAP_UNIT_EVIDENCE_HOLD, _NO_LEGACY)
    if error is not None and error.status_code == status.HTTP_403_FORBIDDEN:
        error = Response({'detail': NO_PERMISSION}, status=status.HTTP_403_FORBIDDEN)
    return company, error


def _unit(request, company, pk):
    """The device, if it is this company's and in a branch the caller reaches; else None (answered as 404)."""
    return (StockUnit.objects.filter(company=company, pk=pk, branch__in=visible_branches(request.user, company))
            .select_related('product', 'branch', 'company').first())


def _held_units(request, company):
    """
    The devices whose holds a capability holder lists and releases. Company-wide scope (platform master, membership
    in mode ALL) covers every device of the company, INCLUDING those in a branch deactivated since: a hold placed
    there must stay visible and releasable. A member limited to some branches keeps exactly their branch scope.
    """
    units = StockUnit.objects.filter(company=company)
    if has_company_wide_scope(request.user, company):
        return units
    return units.filter(branch__in=visible_branches(request.user, company))


def _text_fields(data, *names):
    """A 400 for a field that came as something other than text (a list, a number, an object); else None."""
    for name in names:
        value = data.get(name)
        if value is not None and not isinstance(value, str):
            return Response({'detail': 'El tipo y el motivo deben enviarse como texto.', 'field': name},
                            status=status.HTTP_400_BAD_REQUEST)
    return None


class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        if self.request.method == 'POST':
            return [AdminStockMovementsThrottle()]
        return [AdminInventoryReportsThrottle()]


class UnitEvidenceHoldView(_Base):
    def get(self, request, pk):
        company, error = _company_context(request, CAP_INVENTORY_VIEW, _LEGACY_INVENTORY_VIEW_ROLES)
        if error:
            return error
        unit = _unit(request, company, pk)
        if unit is None:
            return _not_found()
        rows = list(_holds().filter(unit=unit))
        rows.sort(key=lambda row: row.released_at is not None)       # stable: the active one first, then by date
        active = next((row for row in rows if row.released_at is None), None)
        return Response({
            'unit': unit_summary(unit),
            'can_manage': has_capability(request.user, company, retention.CAP_UNIT_EVIDENCE_HOLD),
            'active': hold_payload(active) if active else None,
            'results': [hold_payload(row) for row in rows],
            'kinds': kinds(),
        })

    def post(self, request, pk):
        company, error = _manager_company(request)
        if error:
            return error
        unit = _unit(request, company, pk)
        if unit is None:
            return _not_found()
        if unit.product.condition_line != 'used':
            # The policy keeps the photos of USED devices; a new device's hold would be shown nowhere.
            return Response({'detail': USED_ONLY, 'code': 'not_used_line'}, status=status.HTTP_400_BAD_REQUEST)
        data = _body(request)
        refused = _text_fields(data, 'kind', 'reason')
        if refused:
            return refused
        try:
            row = retention.hold(actor=request.user, unit=unit, kind=data.get('kind'), reason=data.get('reason'),
                                 request=request)
        except retention.UnitHoldError as exc:
            return _refused(exc)
        return Response(hold_payload(_holds().get(pk=row.pk)), status=status.HTTP_201_CREATED)


class UnitEvidenceHoldReleaseView(_Base):
    def post(self, request, pk):
        company, error = _manager_company(request)
        if error:
            return error
        unit = _held_units(request, company).filter(pk=pk).select_related('product', 'branch', 'company').first()
        if unit is None:
            return _not_found()
        data = _body(request)
        refused = _text_fields(data, 'reason')
        if refused:
            return refused
        try:
            row = retention.release(actor=request.user, unit=unit, reason=data.get('reason'), request=request)
        except retention.UnitHoldError as exc:
            return _refused(exc)
        return Response(hold_payload(_holds().get(pk=row.pk)))


class UnitEvidenceHoldListView(_Base):
    def get(self, request):
        company, error = _manager_company(request)
        if error:
            return error
        state = request.query_params.get('state') or 'active'
        if state not in STATES:
            return Response({'detail': 'Estado inválido.', 'field': 'state'}, status=status.HTTP_400_BAD_REQUEST)
        rows = (_holds().filter(company=company, unit__in=_held_units(request, company))
                .select_related('unit', 'unit__product', 'unit__branch'))
        if state == 'active':
            rows = rows.filter(released_at__isnull=True).order_by('-placed_at', '-pk')
        elif state == 'released':
            rows = rows.filter(released_at__isnull=False).order_by('-released_at', '-pk')
        else:
            rows = rows.order_by('-placed_at', '-pk')
        return Response({'count': rows.count(), 'results': [hold_payload(row, with_unit=True) for row in rows[:LIMIT]],
                         'kinds': kinds()})
