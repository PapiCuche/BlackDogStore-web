"""
FISCAL-ANNUL-01 — «Facturación → Anulaciones y ajustes SUNAT», the API (docs/adr-fiscal-anulaciones-ajustes.md §8–§9).

    POST admin/fiscal-annulments/preview/        the decision and its consequences          sales.fiscal.view
    GET  admin/fiscal-annulments/                list (status, mechanism, search, dates)     sales.fiscal.view
    GET  admin/fiscal-annulments/{pk}/           detail with its events                      sales.fiscal.view
    POST admin/fiscal-annulments/                confirm: create, prepare and send           sales.fiscal.annul
    POST admin/fiscal-annulments/{pk}/check/     resume a safe step or ask SUNAT              sales.fiscal.annul
    POST admin/fiscal-annulments/{pk}/withdraw/  withdraw what never reached SUNAT, reason   sales.fiscal.annul

SCOPE. The document is resolved like every fiscal action (`_fiscal_document`): company AND branch of whoever asks;
another company's or an invisible branch's answers 404. A request inherits that scope from its document.

AUTHORITY. `sales.fiscal.annul` is an explicit grant: no preset holds it (owner, 2026-12-05). The platform master
holds every capability, as today. Asking SUNAT also needs the issuing credentials (`issuing_credentials`), checked
before any number is reserved.
"""
from __future__ import annotations

import logging
from datetime import date

from django.db.models import Prefetch, Q
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import fiscal_annulment_services as engine
from .fiscal_annulment_rules import INTENTS
from .fiscal_config import FiscalConfigError, resolve_consult_provider, resolve_provider
from .fiscal_services import FiscalError
from .fiscal_views import (
    CAP_FISCAL_VIEW, _NO_LEGACY_BRIDGE, _fiscal_document, config_refusal, issuing_credentials,
    may_attest_not_granted, provider_or_refusal,
)
from .inventory_views import _company_context
from .fiscal_void_services import FiscalVoidInProgress
from .models import (
    FiscalAnnulmentRequest, FiscalAnnulmentStatus as S, FiscalDailySummaryDocument,
    FiscalVoidCommunicationDocument,
)
from .tenancy import visible_orders
from .throttles import FiscalIssueThrottle, FiscalReadThrottle

logger = logging.getLogger(__name__)

CAP_FISCAL_ANNUL = 'sales.fiscal.annul'
ENDPOINT = 'fiscal_annulment'


def _iso_date(value):
    try:
        return date.fromisoformat(str(value or '').strip()) if value else None
    except ValueError:
        return None


def _body(request) -> dict:
    return request.data if isinstance(request.data, dict) else {}


def _document_from_body(request, capability):
    raw = _body(request).get('document_id')
    try:
        pk = int(raw)
    except (TypeError, ValueError):
        return None, Response({'detail': 'Indique el comprobante (document_id).'},
                              status=status.HTTP_400_BAD_REQUEST)
    return _fiscal_document(request, pk, capability)


def _scoped(request, pk, capability):
    company, error = _company_context(request, capability, _NO_LEGACY_BRIDGE)
    if error:
        return None, error
    req = (FiscalAnnulmentRequest.objects
           .filter(company=company, pk=pk, document__order__in=visible_orders(request.user, company))
           .select_related('document', 'void_communication', 'credit_note', 'summary_line__summary').first())
    if req is None:
        return None, Response({'detail': 'No se encontró la solicitud.'}, status=status.HTTP_404_NOT_FOUND)
    return req, None


def _send_provider(request, req):
    """The sender for the request's artifact, or the 503 that refuses it (audited)."""
    document = req.document
    return provider_or_refusal(
        request, req.company, resolver=resolve_provider, issuer_tax_id=document.issuer_tax_id,
        environment=req.environment, endpoint=ENDPOINT, target_type='fiscal_annulment_request', target_id=req.pk)


def _advance(request, req, *, credentials=None):
    """
    One safe step forward, in order: prepare what is not signed, send what is ready, ask SUNAT about what is
    pending. Each step is the existing service's, with its own guards; nothing is resent blindly.
    """
    req = engine.sync(req, actor=request.user, request=request)
    if req.status in engine.STICKY and engine.derived_status(req) in (S.AWAITING_RESPONSE, S.UNCERTAIN):
        # Stopped for review after it was sent: SUNAT is still asked, so its verdict shows (re-review of #507).
        return _poll(request, req)
    if req.status == S.SENT:
        # A claim that never finished: uncertain through #497's helper, then reconciled. Never resent.
        req = engine.settle_stale_send(req, actor=request.user, request=request)
    if req.status in (S.REQUESTED, S.VALIDATION_PENDING):
        if credentials is None:
            credentials, refused = issuing_credentials(
                request, req.company, endpoint=ENDPOINT, target_type='fiscal_annulment_request', target_id=req.pk)
            if refused:
                # Visible, never left «solicitada»: the request stops for a person, with its code.
                engine.intervene(req, 'credentials_refused', str(refused.data.get('detail', ''))
                                 or 'Credenciales de emisión no disponibles.', actor=request.user, request=request)
                return req, refused
        req = engine.prepare(req, credentials=credentials, actor=request.user, request=request)
    if req.status == S.READY_TO_SEND and engine.note_by_summary(req.credit_note):
        # PR-6: a boleta's note waits for the daily summary (the scheduled run sends it): nothing to send from here.
        return req, None
    if req.status == S.READY_TO_SEND:
        provider, refused = _send_provider(request, req)
        if refused:
            return req, refused
        req = engine.send(req, provider, actor=request.user, request=request)
    elif req.status in (S.AWAITING_RESPONSE, S.UNCERTAIN):
        return _poll(request, req)
    return req, None


def _poll(request, req):
    """Ask SUNAT about a sent artifact: the RA's ticket, or the note's CDR. Never resends."""
    # An RA, a baja summary or a boleta's note (PR-6, its summary): a ticket, asked with sendSummary's provider.
    if req.void_communication_id or req.summary_line_id or engine.note_by_summary(req.credit_note):
        provider, refused = _send_provider(request, req)
        if refused:
            return req, refused
    else:
        try:
            provider = resolve_consult_provider(req.company, environment=req.environment,
                                                issuer_tax_id=req.document.issuer_tax_id)
        except FiscalConfigError as exc:
            return req, config_refusal(request, req.company, exc, endpoint=ENDPOINT,
                                       target_type='fiscal_annulment_request', target_id=req.pk)
    return engine.poll(req, provider, actor=request.user, request=request), None


def _for_caller(request, data: dict, document) -> dict:
    """The caller's own hint on a payload: whether `not-granted/` would accept them (review of #512)."""
    can_attest = may_attest_not_granted(request.user, document)
    if 'actions' in data:
        data['actions'] = {**data['actions'], 'can_attest': can_attest}
    else:
        data['can_attest'] = can_attest
    return data


def _answer(request, req, *, code=status.HTTP_200_OK):
    req = FiscalAnnulmentRequest.objects.select_related('document', 'void_communication', 'credit_note', 'summary_line__summary').get(
        pk=req.pk)
    return Response(_for_caller(request, engine.payload(req), req.document), status=code)


class AdminFiscalAnnulmentPreviewView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    def post(self, request):
        document, error = _document_from_body(request, CAP_FISCAL_VIEW)
        if error:
            return error
        intent = str(_body(request).get('intent', '')).strip()
        if intent not in INTENTS:
            return Response({'detail': 'Indique qué pasó con la venta.', 'intents': INTENTS},
                            status=status.HTTP_400_BAD_REQUEST)
        return Response(_for_caller(request, engine.preview(document, intent=intent), document))


class AdminFiscalAnnulmentListView(APIView):
    """GET the list; POST confirms a new request (create, prepare, send)."""

    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        return [FiscalIssueThrottle()] if self.request.method == 'POST' else [FiscalReadThrottle()]

    def get(self, request):
        company, error = _company_context(request, CAP_FISCAL_VIEW, _NO_LEGACY_BRIDGE)
        if error:
            return error
        rows = (FiscalAnnulmentRequest.objects
                .filter(company=company, document__order__in=visible_orders(request.user, company))
                .select_related('document', 'void_communication', 'credit_note', 'summary_line__summary')
                # What `fiscal_states.state` derives the original's SUNAT state from, and the history: a fixed
                # number of queries for the page, whatever its length.
                .prefetch_related(
                    Prefetch('document__summary_inclusions',
                             queryset=FiscalDailySummaryDocument.objects.select_related('summary').order_by('pk')),
                    Prefetch('document__void_inclusions',
                             queryset=FiscalVoidCommunicationDocument.objects.select_related('void_communication')
                             .order_by('pk')),
                    # PR-6: the summaries that carry a boleta's note (its status and its artifact).
                    Prefetch('credit_note__summary_inclusions',
                             queryset=FiscalDailySummaryDocument.objects.select_related('summary').order_by('pk')),
                    'events'))
        params = request.query_params
        if params.get('status'):
            rows = rows.filter(status=params['status'])
        if params.get('mechanism'):
            rows = rows.filter(mechanism=params['mechanism'])
        # The day the request was made, in the company's local time (TIME_ZONE). A malformed date is ignored.
        since, until = _iso_date(params.get('date_from')), _iso_date(params.get('date_to'))
        if since:
            rows = rows.filter(created_at__date__gte=since)
        if until:
            rows = rows.filter(created_at__date__lte=until)
        query = (params.get('q') or '').strip()
        if query:
            series, _dash, number = query.partition('-')
            match = Q(document__customer_legal_name__icontains=query)
            if number.isdigit():
                match |= Q(document__series__iexact=series, document__number=int(number))
            if query.isdigit():
                match |= Q(document__order_id=int(query))
            rows = rows.filter(match)
        # The attestation hint depends only on the caller and the environment: asked once per environment.
        hints: dict = {}

        def row(req):
            data = engine.payload(req)
            if req.environment not in hints:
                hints[req.environment] = may_attest_not_granted(request.user, req.document)
            data['actions'] = {**data['actions'], 'can_attest': hints[req.environment]}
            return data

        return Response({'results': [row(r) for r in rows[:100]]})

    def post(self, request):
        document, error = _document_from_body(request, CAP_FISCAL_ANNUL)
        if error:
            return error
        body = _body(request)
        try:
            req, created = engine.create_request(
                document, intent=str(body.get('intent', '')).strip(), reason=body.get('reason', ''),
                request_key=body.get('request_key', ''), confirm=body.get('confirm', ''),
                expected=body.get('expected'),
                actor=request.user, request=request)
        except engine.DecisionChanged as exc:
            # Nothing was created: the person sees the fresh decision and confirms again (review of #512).
            return Response({'detail': str(exc), 'code': 'decision_changed',
                             'preview': _for_caller(request, exc.preview, document)},
                            status=status.HTTP_409_CONFLICT)
        except engine.AnnulmentConflict as exc:
            data = {'detail': str(exc), 'code': 'annulment_conflict'}
            if exc.existing is not None:
                data['existing_id'] = exc.existing.pk
            return Response(data, status=status.HTTP_409_CONFLICT)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if not created:
            return _answer(request, req)
        if req.mechanism == 'blocked':
            return _answer(request, req, code=status.HTTP_201_CREATED)

        try:
            req, refused = _advance(request, req)
        except FiscalConfigError as exc:
            return config_refusal(request, req.company, exc, endpoint=ENDPOINT,
                                  target_type='fiscal_annulment_request', target_id=req.pk)
        except (FiscalError, FiscalVoidInProgress) as exc:
            fresh = FiscalAnnulmentRequest.objects.get(pk=req.pk)
            data = _for_caller(request, engine.payload(fresh), fresh.document)
            data['detail'] = str(exc)
            return Response(data, status=status.HTTP_201_CREATED)
        if refused is not None:
            return refused
        return _answer(request, req, code=status.HTTP_201_CREATED)


class AdminFiscalAnnulmentDetailView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    def get(self, request, pk):
        req, error = _scoped(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        return _answer(request, req)


class AdminFiscalAnnulmentWithdrawView(APIView):
    """
    Withdraw a request nothing sent to SUNAT, with a reason (ADR §5). Its RA or note number stays spent; the document
    is free for a new request. What may have reached SUNAT answers 409: it is reconciled, never withdrawn. Authority:
    `sales.fiscal.annul` (the platform master holds it, as every capability).
    """

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        req, error = _scoped(request, pk, CAP_FISCAL_ANNUL)
        if error:
            return error
        try:
            req = engine.withdraw(req, reason=_body(request).get('reason', ''), actor=request.user, request=request)
        except engine.AnnulmentConflict as exc:
            return Response({'detail': str(exc), 'code': 'annulment_conflict'}, status=status.HTTP_409_CONFLICT)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return _answer(request, req)


class AdminFiscalAnnulmentCheckView(APIView):
    """Resume a safe step (sign, send what was never transmitted) or ask SUNAT. Never resends blindly."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        req, error = _scoped(request, pk, CAP_FISCAL_ANNUL)
        if error:
            return error
        try:
            req, refused = _advance(request, req)
        except FiscalConfigError as exc:
            return config_refusal(request, req.company, exc, endpoint=ENDPOINT,
                                  target_type='fiscal_annulment_request', target_id=req.pk)
        except (FiscalError, FiscalVoidInProgress) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        if refused is not None:
            return refused
        return _answer(request, req)

