"""
La superficie interna del Resumen Diario de Boletas. Backend, sin frontend aún.

QUÉ HACE Y QUÉ NO
-----------------
Listar, ver, generar, enviar y consultar resúmenes. NO acepta una lista de ids de
documentos desde el cliente (§59): el backend SELECCIONA las boletas elegibles por
un criterio determinista (empresa + fecha + tipo + firmadas + no informadas). El
cliente sólo dice para qué fecha, no qué documentos.

Generar y enviar CAMBIAN estado y salen a SUNAT: exigen `sales.fiscal.issue`
(§56). Listar y ver son de consulta: `sales.fiscal.view`.
"""

from __future__ import annotations

import logging
from datetime import date

from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from .fiscal_config import (
    FiscalConfigError, resolve_environment, resolve_provider,
)
from .fiscal_services import FiscalError
from .fiscal_summary_services import (
    FiscalSummaryInProgress, FiscalSummaryInterrupted, FiscalSummaryRunBusy, generate_and_sign_daily_summaries,
    poll_daily_summary, submit_daily_summary, summary_run_lock,
)
from .fiscal_views import (
    CAP_FISCAL_ISSUE, CAP_FISCAL_VIEW, _NO_LEGACY_BRIDGE, issuing_credentials, provider_or_refusal,
)
from .inventory_views import _company_context
from .models import AdminAuditLog, FiscalDailySummary

#: Los bytes del CDR y el ZIP de SUNAT: evidencia que una lista no necesita.
EVIDENCE_BLOBS = ('cdr_raw', 'cdr_zip')
from .throttles import FiscalIssueThrottle, FiscalReadThrottle

logger = logging.getLogger(__name__)


def _summary_issuer(summary: FiscalDailySummary) -> str:
    """El RUC emisor de las boletas del resumen; vacío si no tiene (entonces, el de la empresa)."""
    from .fiscal_summary_services import _issuer_ruc

    try:
        return _issuer_ruc(summary)
    except FiscalError:
        return ''


def _listed(queryset):
    """The summaries with what `summary_payload` reads from their lines, in the same query."""
    from django.db.models import Count, Exists, OuterRef

    from .models import FiscalDailySummaryDocument

    return queryset.annotate(
        line_count=Count('lines'),
        void_lines=Exists(FiscalDailySummaryDocument.objects.filter(summary=OuterRef('pk'), condition_code='3')),
        note_lines=Exists(FiscalDailySummaryDocument.objects.filter(
            summary=OuterRef('pk'), document__document_type__in=('07', '08'))))


def summary_payload(summary: FiscalDailySummary) -> dict:
    """
    Los metadatos del resumen. Sin el XML, sin el CDR, sin secretos.

    Las banderas de acción son la autoridad del backend, no una cortesía (§19): un
    resumen con resultado INCIERTO NO ofrece `can_submit=true`; ofrece
    `can_recover` para señalar que requiere revisión manual, no reenvío automático.
    """
    from .models import FiscalSummaryStatus

    # Una marca de envío puesta: o hay un envío en curso, o uno murió a mitad y pudo
    # salir (revisión de #497). En ninguno de los dos casos se ofrece enviar.
    # Una marca vieja (envío interrumpido) es incierta: se ofrece revisar, nunca enviar.
    from .fiscal_summary_services import (
        CLAIM_IN_PROGRESS, CLAIM_INTERRUPTED, KIND_BOLETAS, KIND_NOTES, claim_state, is_void_summary, summary_kind,
    )

    claim = claim_state(summary) if not summary.ticket else ''
    submission_in_progress = claim == CLAIM_IN_PROGRESS
    submission_interrupted = claim == CLAIM_INTERRUPTED
    # FISCAL-ANNUL-01 PR-5: a boleta's baja (condition 3) is sent by its annulment request, never from here.
    # The list annotates both (`_listed`): one query for every row, not one per row (re-review of #514).
    void_summary = summary.void_lines if hasattr(summary, 'void_lines') else is_void_summary(summary)
    line_count = summary.line_count if hasattr(summary, 'line_count') else summary.lines.count()
    # PR-6: the boletas' summary or the separate one of their notes.
    kind = ((KIND_NOTES if summary.note_lines else KIND_BOLETAS) if hasattr(summary, 'note_lines')
            else summary_kind(summary))
    can_submit = summary.status in (
        FiscalSummaryStatus.SIGNED, FiscalSummaryStatus.SUBMISSION_ERROR) and not claim and not void_summary
    can_poll = bool(summary.ticket) and summary.status == FiscalSummaryStatus.SUBMITTED
    can_recover = summary.status == FiscalSummaryStatus.SUBMISSION_UNKNOWN or submission_interrupted
    return {
        'id': summary.pk,
        'identifier': summary.identifier,
        'correlativo': summary.correlativo,
        'reference_date': summary.reference_date,
        'issue_date': summary.issue_date,
        'environment': summary.environment,
        'status': summary.status,
        'status_label': summary.get_status_display(),
        'ticket': summary.ticket,
        'lines': line_count,
        'is_void_summary': void_summary,
        'kind': kind,
        'response_code': summary.sunat_response_code,
        'response_message': summary.sunat_response_message,
        'is_accepted': summary.is_accepted,
        'has_xml': bool(summary.signed_xml),
        'has_cdr': bool(summary.cdr_xml),
        # Banderas de acción; el backend las vuelve a comprobar.
        'can_submit': can_submit,
        'submission_interrupted': submission_interrupted,
        'submission_in_progress': submission_in_progress,
        'can_poll': can_poll,
        # Resultado incierto: requiere investigar en SUNAT, no reenviar (§17/§19).
        'can_recover': can_recover,
        'created_at': summary.created_at,
    }


def _summary(request, pk, capability):
    """El resumen, dentro del tenant de quien llama. Ajeno = inexistente."""
    company, error = _company_context(request, capability, _NO_LEGACY_BRIDGE)
    if error:
        return None, None, error
    summary = FiscalDailySummary.objects.filter(company=company, pk=pk).first()
    if summary is None:
        return None, None, Response(
            {'detail': 'No se encontró el resumen.'},
            status=status.HTTP_404_NOT_FOUND)
    return company, summary, None


class AdminFiscalSummaryListView(APIView):
    """
    GET  /api/admin/fiscal-summaries/        — los resúmenes de la empresa.
    POST /api/admin/fiscal-summaries/        — generar (y firmar) para una fecha.
    """

    permission_classes = [permissions.IsAuthenticated]

    def get_throttles(self):
        return [FiscalIssueThrottle()] if self.request.method == 'POST' \
            else [FiscalReadThrottle()]

    def get(self, request):
        company, error = _company_context(request, CAP_FISCAL_VIEW, _NO_LEGACY_BRIDGE)
        if error:
            return error
        summaries = (
            _listed(FiscalDailySummary.objects.filter(company=company)).defer(*EVIDENCE_BLOBS)
            .order_by('-reference_date', '-correlativo')[:200]
        )
        return Response([summary_payload(s) for s in summaries])

    def post(self, request):
        company, error = _company_context(request, CAP_FISCAL_ISSUE, _NO_LEGACY_BRIDGE)
        if error:
            return error

        raw = (request.data or {}).get('reference_date')
        if not raw:
            return Response(
                {'detail': 'Falta la fecha de referencia (reference_date).'},
                status=status.HTTP_400_BAD_REQUEST)
        try:
            reference_date = date.fromisoformat(str(raw))
        except ValueError:
            return Response(
                {'detail': 'La fecha de referencia debe ser AAAA-MM-DD.'},
                status=status.HTTP_400_BAD_REQUEST)

        # H-01/H-07 (FISCAL-PROD-02): el interruptor, las credenciales y el par de
        # firma ANTES de generar. Al revés, un resumen sin firmar quedaba en
        # GENERATED con sus boletas tomadas y sin ningún camino para firmarlo.
        credentials, refused = issuing_credentials(request, company, endpoint='fiscal_summary')
        if refused:
            return refused
        try:
            environment = resolve_environment(company)
            # Generar y firmar es UN acto: si la firma falla, no queda ningún RC y
            # las boletas vuelven a estar disponibles (revisión de #176). Bajo el candado
            # del resumen de la empresa, el de los comandos (revisión de #514): un número
            # de resumen nunca choca con una pasada programada o manual.
            with summary_run_lock(company):
                signed = generate_and_sign_daily_summaries(
                    company, reference_date, environment,
                    key_pem=credentials['key_pem'], cert_pem=credentials['cert_pem'],
                    credentials_environment=credentials.get('environment'))
        except FiscalSummaryRunBusy as exc:
            return Response({'detail': str(exc), 'code': 'summary_run_busy'}, status=status.HTTP_409_CONFLICT)
        except FiscalConfigError as exc:
            return Response(
                {'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:  # noqa: BLE001 — la firma deshizo todo; se dice, sin el texto
            logger.error('La firma del resumen falló (%s); no se creó ningún RC.', type(exc).__name__)
            # 503, not 500: nothing was created, the boletas are free again and the same
            # request can be repeated once the signing material is fixed (review of #468).
            return Response(
                {'detail': 'No se pudo firmar el resumen. No se creó ningún resumen y las '
                           'boletas siguen disponibles.'},
                status=status.HTTP_503_SERVICE_UNAVAILABLE)

        for s in signed:
            AdminAuditLog.log(
                actor=request.user, action='fiscal_summary_generated',
                target_type='fiscal_daily_summary', target_id=s.pk,
                metadata={'identifier': s.identifier, 'lines': s.lines.count(),
                          'reference_date': str(s.reference_date)},
                request=request, company=company)
        return Response([summary_payload(s) for s in signed],
                        status=status.HTTP_201_CREATED)


class AdminFiscalSummaryDetailView(APIView):
    """GET /api/admin/fiscal-summaries/{pk}/ — un resumen."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]

    def get(self, request, pk):
        _company, summary, error = _summary(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        return Response(summary_payload(summary))


class AdminFiscalSummarySubmitView(APIView):
    """POST /api/admin/fiscal-summaries/{pk}/submit/ — enviar (sendSummary)."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        company, summary, error = _summary(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error
        from .fiscal_summary_services import is_void_summary
        from .fiscal_views import audit_refusal
        from .models import FiscalEnvironment
        from .tenancy import has_capability

        if (is_void_summary(summary) and summary.environment == FiscalEnvironment.PRODUCTION
                and not has_capability(request.user, company, 'sales.fiscal.annul')):
            # Review of #514: a boleta's baja asks the annulment authority too in production (ADR Q8); and whoever
            # sends it, `submit_daily_summary` applies the void's gate under the boletas' locks.
            audit_refusal(request, company, action='fiscal_annul_refused', reason='missing_capability',
                          endpoint=request.path, target_type='fiscal_daily_summary', target_id=summary.pk)
            return Response({'detail': 'En producción, enviar la baja de una boleta exige el permiso «Anular o '
                                       'ajustar comprobantes electrónicos».', 'code': 'annul_capability_required'},
                            status=status.HTTP_403_FORBIDDEN)
        provider, refused = provider_or_refusal(
            request, company, resolver=resolve_provider, issuer_tax_id=_summary_issuer(summary),
            environment=summary.environment, endpoint='fiscal_summary',
            target_type='fiscal_daily_summary', target_id=summary.pk)
        if refused:
            return refused
        try:
            summary = submit_daily_summary(summary, provider, actor=request.user)
        except (FiscalSummaryInProgress, FiscalSummaryInterrupted) as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        # Auditoría del envío. Para un resultado INCIERTO (§18) queda constancia
        # exacta de QUÉ pudo enviarse: el hash del XML firmado y la fecha de
        # referencia identifican el resumen y su contenido sin guardar secretos.
        AdminAuditLog.log(
            actor=request.user, action='fiscal_summary_submitted',
            target_type='fiscal_daily_summary', target_id=summary.pk,
            metadata={'identifier': summary.identifier, 'status': summary.status,
                      'ticket': summary.ticket,
                      'response_code': summary.sunat_response_code,
                      'safe_message': summary.sunat_response_message,
                      'reference_date': str(summary.reference_date),
                      'signed_xml_sha256': summary.signed_xml_sha256},
            request=request, company=company)
        return Response(summary_payload(summary))


class AdminFiscalSummaryStatusView(APIView):
    """POST /api/admin/fiscal-summaries/{pk}/status/ — consultar el ticket."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalIssueThrottle]

    def post(self, request, pk):
        company, summary, error = _summary(request, pk, CAP_FISCAL_ISSUE)
        if error:
            return error
        provider, refused = provider_or_refusal(
            request, company, resolver=resolve_provider, issuer_tax_id=_summary_issuer(summary),
            environment=summary.environment, endpoint='fiscal_summary',
            target_type='fiscal_daily_summary', target_id=summary.pk)
        if refused:
            return refused
        try:
            outcome = poll_daily_summary(summary, provider, actor=request.user)
        except FiscalSummaryInterrupted as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except FiscalError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        AdminAuditLog.log(
            actor=request.user, action='fiscal_summary_polled',
            target_type='fiscal_daily_summary', target_id=summary.pk,
            metadata={'identifier': outcome.summary.identifier,
                      'poll_action': outcome.action,
                      'status': outcome.summary.status,
                      'response_code': outcome.sunat_code},
            request=request, company=company)
        return Response(summary_payload(outcome.summary))
