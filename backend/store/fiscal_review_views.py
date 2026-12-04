"""
SUNAT 1033 — the administrative review, over HTTP (docs/adr-fiscal-1033-review.md).

    GET  /api/admin/fiscal-documents/{pk}/administrative-reviews/                       summary (sales.fiscal.view);
                                                                                        full history: MASTER only
    POST /api/admin/fiscal-documents/{pk}/administrative-reviews/                       record one (MASTER only)
    GET  /api/admin/fiscal-documents/{pk}/administrative-reviews/evidence/{id}/         one evidence (MASTER only)

The document is resolved exactly as every fiscal route does (`fiscal_views._fiscal_document`): the caller's
company, the caller's branches. Another company's document answers 404, as one that does not exist. Only then is
the MASTER asked for: a company member — whatever capabilities their roles hold — is refused (403) and audited. No
capability exists for this, so no role can ever be given it.

Nothing here changes the document, sends it or frees its number: see `fiscal_review_services`.
"""
from __future__ import annotations

import hashlib
import logging

from django.http import HttpResponse
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import evidence_storage as storage
from . import fiscal_review_services as svc
from .fiscal_views import CAP_FISCAL_VIEW, _fiscal_document
from .models import AdminAuditLog, FiscalAdministrativeReviewEvidence
from .tenancy import is_platform_admin
from .throttles import FiscalIssueThrottle, FiscalReadThrottle

logger = logging.getLogger(__name__)

#: Fields the refusal audit may name (never their values).
_FIELDS = ('confirm', 'outcome', 'accountant_name', 'accountant_registration', 'portal_result', 'notes', 'corrects',
           'evidence')


def _audit(request, document, action: str, metadata: dict):
    """
    A PLATFORM-ONLY audit row (owner decision P3, review I1). The row names the reviewer, the review's number and the
    evidence hashes: whoever reads the company's audit log (`memberships.view`) must not see it. So the row carries
    no `company` — `AdminAuditLogListView` shows such rows to platform administrators only — and the company is kept
    in the metadata, so nothing about who and where is lost. A deliberate exception to «audit with company»
    (docs/adr-fiscal-1033-review.md §3.6).
    """
    AdminAuditLog.log(
        actor=request.user, action=action, target_type='fiscal_document', target_id=document.pk,
        metadata={'company_id': document.company_id, 'identifier': document.document_id, **metadata},
        request=request, company=None)


def _refuse(request, document, *, reason: str, detail: str, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    _audit(request, document, 'fiscal_1033_review_refused',
           {'reason': reason, 'fields': sorted(name for name in (errors or {}) if name in _FIELDS)})
    body = {'detail': detail}
    if errors:
        body['errors'] = errors
    return Response(body, status=http_status)


#: The storage's own sentences speak of images (they serve the service photos): these are neutral.
STORAGE_SAVE_FAILED = ('No se pudo guardar el archivo de evidencia en el almacenamiento privado. No se registró '
                       'nada: vuelva a intentarlo.')
STORAGE_READ_FAILED = 'No se pudo leer el archivo de evidencia del almacenamiento privado. Vuelva a intentarlo.'
EVIDENCE_MISSING = ('El archivo de evidencia ya no está en el almacenamiento: no se entrega. Avise al responsable '
                    'para restaurarlo desde la copia protegida.')
EVIDENCE_CHANGED = ('El archivo de evidencia guardado no coincide con su huella: no se entrega. Avise al responsable '
                    'para restaurarlo desde la copia protegida.')


class AdminFiscalDocumentReviewView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    http_method_names = ['get', 'post', 'options']

    def get_throttles(self):
        return [FiscalIssueThrottle()] if self.request.method == 'POST' else [FiscalReadThrottle()]

    def get(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        reason, _sentence = svc.eligibility_problem(document)
        master = is_platform_admin(request.user)
        payload = {
            'identifier': document.document_id,
            'applies': not reason,
            'can_record': master and not reason,
            'can_download_evidence': master,
            'notice': svc.NOTICE,
            'summary': svc.summary(document),
        }
        if master:
            # P3: the full history (accountant, notes, portal text, evidence, corrections, reviewer) is the MASTER's
            # alone. Anybody else gets the summary above, decided HERE, not by what the screen hides.
            payload['outcomes'] = [{'value': value, 'label': label}
                                   for value, label in svc.FiscalAdministrativeReview.OUTCOME_CHOICES]
            payload['reviews'] = [svc.describe(review) for review in svc.reviews_of(document)]
        return Response(payload)

    def post(self, request, pk):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        if not is_platform_admin(request.user):
            return _refuse(request, document, reason='not_master', http_status=status.HTTP_403_FORBIDDEN,
                           detail='Sólo el MASTER de la plataforma registra una revisión administrativa.')
        data = request.data if hasattr(request.data, 'get') else {}
        files = request.FILES.getlist('evidence') if hasattr(request, 'FILES') else []
        try:
            review = svc.record_review(document, actor=request.user, data=data, files=files)
        except svc.ReviewRefused as exc:
            return _refuse(request, document, reason=exc.reason, detail=str(exc), errors=exc.errors,
                           http_status=status.HTTP_409_CONFLICT if exc.conflict else status.HTTP_400_BAD_REQUEST)
        except storage.EvidenceStorageError:
            return _refuse(request, document, reason='storage_unavailable', detail=STORAGE_SAVE_FAILED,
                           http_status=status.HTTP_503_SERVICE_UNAVAILABLE)

        evidence = list(review.evidence.all())
        # No free text: the accountant's name, the portal result and the notes live in the row.
        _audit(request, document, 'fiscal_1033_review_recorded', {
            'review_id': review.pk, 'sequence': review.sequence, 'outcome': review.outcome,
            'corrects': review.corrects_id, 'document_status': review.document_status,
            'evidence_count': len(evidence), 'evidence_sha256': [item.sha256 for item in evidence]})
        return Response({'notice': svc.NOTICE, 'review': svc.describe(review)}, status=status.HTTP_201_CREATED)


class AdminFiscalDocumentReviewEvidenceView(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [FiscalReadThrottle]
    http_method_names = ['get', 'options']

    def get(self, request, pk, evidence_id):
        document, error = _fiscal_document(request, pk, CAP_FISCAL_VIEW)
        if error:
            return error
        if not is_platform_admin(request.user):
            return _refuse(request, document, reason='evidence_not_master', http_status=status.HTTP_403_FORBIDDEN,
                           detail='Sólo el MASTER de la plataforma descarga las evidencias de una revisión.')
        evidence = (FiscalAdministrativeReviewEvidence.objects
                    .filter(pk=evidence_id, company_id=document.company_id, review__document=document)
                    .select_related('review').first())
        if evidence is None:
            return Response({'detail': 'No se encontró la evidencia.'}, status=status.HTTP_404_NOT_FOUND)
        where = {'review_id': evidence.review_id, 'evidence_id': evidence.pk, 'expected_sha256': evidence.sha256}
        try:
            with storage.open_stream(evidence.storage_key) as stream:
                content = stream.read(evidence.byte_size + 1)
        except storage.EvidenceStorageError:
            try:
                missing = not storage.get_storage().exists(evidence.storage_key)
            except Exception as exc:  # the storage cannot even answer: not proof that the file is gone
                logger.error('Almacenamiento de evidencias sin respuesta (%s).', type(exc).__name__)
                missing = False
            if missing:
                # P4, review I2: a file gone from storage is an integrity failure, never a «try later».
                logger.error('Evidencia %s de la revisión %s: el archivo no está en el almacenamiento.',
                             evidence.pk, evidence.review_id)
                _audit(request, document, 'fiscal_1033_review_evidence_integrity_failed',
                       {**where, 'missing': True, 'found_sha256': None})
                return Response({'detail': EVIDENCE_MISSING}, status=status.HTTP_409_CONFLICT)
            _audit(request, document, 'fiscal_1033_review_evidence_storage_unavailable', where)
            return Response({'detail': STORAGE_READ_FAILED}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        # P4: the file is served only if it is still the one recorded (its SHA-256, kept on the row).
        found = hashlib.sha256(content).hexdigest()
        if found != evidence.sha256:
            logger.error('Evidencia %s de la revisión %s no coincide con su huella guardada.',
                         evidence.pk, evidence.review_id)
            _audit(request, document, 'fiscal_1033_review_evidence_integrity_failed',
                   {**where, 'missing': False, 'found_sha256': found})
            return Response({'detail': EVIDENCE_CHANGED}, status=status.HTTP_409_CONFLICT)
        _audit(request, document, 'fiscal_1033_review_evidence_downloaded',
               {'review_id': evidence.review_id, 'evidence_id': evidence.pk, 'sha256': evidence.sha256})
        name = (f'revision-1033-{document.document_id}-{evidence.review.sequence}-{evidence.pk}.'
                f'{svc.EXTENSION.get(evidence.mime_type, "bin")}')
        # Always an attachment, never rendered inline by the browser; private, never cached.
        response = HttpResponse(content, content_type=evidence.mime_type)
        response['Content-Disposition'] = f'attachment; filename="{name}"'
        response['Cache-Control'] = 'private, max-age=0, no-store'
        response['Pragma'] = 'no-cache'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
