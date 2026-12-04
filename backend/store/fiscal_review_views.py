"""
SUNAT 1033 — the administrative review, over HTTP (docs/adr-fiscal-1033-review.md).

    GET  /api/admin/fiscal-documents/{pk}/administrative-reviews/                       history (sales.fiscal.view)
    POST /api/admin/fiscal-documents/{pk}/administrative-reviews/                       record one (MASTER only)
    GET  /api/admin/fiscal-documents/{pk}/administrative-reviews/evidence/{id}/         one evidence (MASTER only)

The document is resolved exactly as every fiscal route does (`fiscal_views._fiscal_document`): the caller's
company, the caller's branches. Another company's document answers 404, as one that does not exist. Only then is
the MASTER asked for: a company member — whatever capabilities their roles hold — is refused (403) and audited. No
capability exists for this, so no role can ever be given it.

Nothing here changes the document, sends it or frees its number: see `fiscal_review_services`.
"""
from __future__ import annotations

from django.http import FileResponse
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import evidence_storage as storage
from . import fiscal_review_services as svc
from .fiscal_views import CAP_FISCAL_VIEW, _fiscal_document
from .models import AdminAuditLog, FiscalAdministrativeReviewEvidence
from .tenancy import is_platform_admin
from .throttles import FiscalIssueThrottle, FiscalReadThrottle

#: Fields the refusal audit may name (never their values).
_FIELDS = ('confirm', 'outcome', 'accountant_name', 'accountant_registration', 'portal_result', 'notes', 'corrects',
           'evidence')


def _refuse(request, document, *, reason: str, detail: str, errors=None, http_status=status.HTTP_400_BAD_REQUEST):
    AdminAuditLog.log(
        actor=request.user, action='fiscal_1033_review_refused', target_type='fiscal_document',
        target_id=document.pk,
        metadata={'identifier': document.document_id, 'reason': reason,
                  'fields': sorted(name for name in (errors or {}) if name in _FIELDS)},
        request=request, company=document.company)
    body = {'detail': detail}
    if errors:
        body['errors'] = errors
    return Response(body, status=http_status)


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
        return Response({
            'identifier': document.document_id,
            'applies': not reason,
            'can_record': master and not reason,
            'can_download_evidence': master,
            'notice': svc.NOTICE,
            'outcomes': [{'value': value, 'label': label}
                         for value, label in svc.FiscalAdministrativeReview.OUTCOME_CHOICES],
            'reviews': [svc.describe(review) for review in svc.reviews_of(document)],
        })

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
        except storage.EvidenceStorageError as exc:
            # The storage's own sentence: it never carries credentials.
            return _refuse(request, document, reason='storage_unavailable', detail=str(exc),
                           http_status=status.HTTP_503_SERVICE_UNAVAILABLE)

        evidence = list(review.evidence.all())
        AdminAuditLog.log(
            actor=request.user, action='fiscal_1033_review_recorded', target_type='fiscal_document',
            target_id=document.pk,
            # No free text: the accountant's name, the portal result and the notes live in the row.
            metadata={'identifier': document.document_id, 'review_id': review.pk, 'sequence': review.sequence,
                      'outcome': review.outcome, 'corrects': review.corrects_id,
                      'document_status': review.document_status,
                      'evidence_count': len(evidence), 'evidence_sha256': [item.sha256 for item in evidence]},
            request=request, company=document.company)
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
        try:
            stream = storage.open_stream(evidence.storage_key)
        except storage.EvidenceStorageError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        AdminAuditLog.log(
            actor=request.user, action='fiscal_1033_review_evidence_downloaded', target_type='fiscal_document',
            target_id=document.pk,
            metadata={'identifier': document.document_id, 'review_id': evidence.review_id,
                      'evidence_id': evidence.pk, 'sha256': evidence.sha256},
            request=request, company=document.company)
        name = (f'revision-1033-{document.document_id}-{evidence.review.sequence}-{evidence.pk}.'
                f'{svc.EXTENSION.get(evidence.mime_type, "bin")}')
        # Always an attachment, never rendered inline by the browser; private, never cached.
        response = FileResponse(stream, content_type=evidence.mime_type, as_attachment=True, filename=name)
        response['Cache-Control'] = 'private, max-age=0, no-store'
        response['Pragma'] = 'no-cache'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
