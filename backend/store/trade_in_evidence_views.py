"""
TRADE-IN PHOTO RETENTION — `/api/admin/trade-in/evidence-holds/` (owner, 2026-12-07;
docs/politica-conservacion-fotos-parte-de-pago.md).

    GET  evidence-holds/?state=active|released|all   the holds of the caller's company, in the branches they reach
    POST evidence-holds/                              place one: {assessment: id or «EVA-000123», kind, reason}
    POST evidence-holds/{pk}/release/                 release it: {reason}

AUTHORITY: `sales.tradein.evidence_hold` for the three — an EXPLICIT grant (no preset holds it; the platform master
resolves it). Without it every endpoint answers 403 and the screen does not open: there is no read-only view, because
the reasons are the record of a dispute or a legal obligation. The company comes from the session; an assessment of
another company, or of a branch the caller does not reach, answers 404 like one that does not exist.

The audit keeps that there was a reason and its length, never its text (`trade_in_photos._hold_audit`).
"""
from __future__ import annotations

import re

from django.db.models import Count, Q
from rest_framework import status
from rest_framework.response import Response

from . import trade_in_photos as photos
from .models import TradeInAssessment
from .trade_in_assessment_views import _Base
from .trade_in_tariff_views import _body, _company, _not_found, _person

STATES = ('active', 'released', 'all')
LIMIT = 200
_LABEL = re.compile(r'^EVA-0*(\d{1,9})$', re.IGNORECASE)
_NUMBER = re.compile(r'^0*(\d{1,9})$')


def hold_payload(a) -> dict:
    return {
        'id': a.pk, 'number': a.label, 'status': a.status, 'status_label': a.get_status_display(),
        'branch_name': a.branch.name,
        'device': ' '.join(p for p in (a.brand, a.model_name, a.capacity) if p),
        'held': a.evidence_hold, 'kind': a.evidence_hold_kind,
        'kind_label': photos.EVIDENCE_KINDS.get(a.evidence_hold_kind, ''),
        'reason': a.evidence_hold_reason, 'held_by': _person(a.evidence_hold_by), 'held_at': a.evidence_hold_at,
        'release_reason': a.evidence_hold_release_reason, 'released_by': _person(a.evidence_hold_released_by),
        'released_at': a.evidence_hold_released_at,
        'photos_stored': a.photos_stored if hasattr(a, 'photos_stored') else a.photos.filter(
            purged_at__isnull=True).count(),
    }


def _reachable(user, company):
    """This company's assessments in the branches the caller may hold in (`trade_in_photos.hold_branches`)."""
    return (TradeInAssessment.objects.filter(company=company, branch__in=photos.hold_branches(user, company))
            .select_related('branch', 'company', 'device_check', 'evidence_hold_by', 'evidence_hold_released_by')
            .annotate(photos_stored=Count('photos', filter=Q(photos__purged_at__isnull=True))))


def _find(user, company, raw):
    """An assessment of this company in a branch the caller reaches, by the number the screen shows: «EVA-000123» or
    «123». Never by database id: a number typed by a person must not reach another assessment."""
    text = str(raw if raw is not None else '').strip()
    found = _LABEL.match(text) or _NUMBER.match(text)
    if not found:
        return None
    return _reachable(user, company).filter(number=int(found.group(1))).first()


def _no_assessment() -> Response:
    return Response({'detail': 'No encontrado.', 'field': 'assessment', 'code': 'not_found'},
                    status=status.HTTP_404_NOT_FOUND)


def _refused(exc: photos.EvidenceHoldError) -> Response:
    body = {'detail': str(exc), 'code': exc.code}
    if exc.field:
        body['field'] = exc.field
    return Response(body, status=exc.status)


class AdminTradeInEvidenceHoldListView(_Base):
    def get(self, request):
        company, error = _company(request, photos.CAP_EVIDENCE_HOLD)
        if error:
            return error
        state = request.query_params.get('state') or 'active'
        if state not in STATES:
            return Response({'detail': 'Estado inválido.', 'field': 'state'}, status=status.HTTP_400_BAD_REQUEST)
        rows = _reachable(request.user, company)
        if state == 'active':
            rows = rows.filter(evidence_hold=True).order_by('-evidence_hold_at', '-pk')
        elif state == 'released':
            rows = rows.filter(evidence_hold=False, evidence_hold_released_at__isnull=False).order_by(
                '-evidence_hold_released_at', '-pk')
        else:
            rows = rows.filter(evidence_hold_at__isnull=False).order_by('-evidence_hold_at', '-pk')
        count = rows.count()
        return Response({'count': count, 'results': [hold_payload(a) for a in rows[:LIMIT]],
                         'kinds': [{'value': value, 'label': label} for value, label in photos.EVIDENCE_KINDS.items()]})

    def post(self, request):
        company, error = _company(request, photos.CAP_EVIDENCE_HOLD)
        if error:
            return error
        data = _body(request)
        found = _find(request.user, company, data.get('assessment'))
        if found is None:
            return _no_assessment()
        try:
            done = photos.hold_evidence(actor=request.user, assessment=found, kind=data.get('kind'),
                                        reason=data.get('reason'), request=request)
        except photos.EvidenceHoldError as exc:
            return _refused(exc)
        return Response(hold_payload(_reachable(request.user, company).get(pk=done.pk)),
                        status=status.HTTP_201_CREATED)


class AdminTradeInEvidenceHoldReleaseView(_Base):
    def post(self, request, pk):
        company, error = _company(request, photos.CAP_EVIDENCE_HOLD)
        if error:
            return error
        found = _reachable(request.user, company).filter(pk=pk).first()
        if found is None:
            return _not_found()
        try:
            photos.release_evidence(actor=request.user, assessment=found, reason=_body(request).get('reason'),
                                    request=request)
        except photos.EvidenceHoldError as exc:
            return _refused(exc)
        return Response(hold_payload(_reachable(request.user, company).get(pk=pk)))
