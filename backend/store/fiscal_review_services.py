"""
SUNAT 1033 — the administrative review (docs/adr-fiscal-1033-review.md).

    A REVIEW IS NOT A FISCAL VERDICT.

SUNAT answers 1033 («El comprobante fue registrado previamente con otros datos») when it already holds THIS number
with OTHER content. Since G5 the document stays `submission_unknown`, is never sent again and no CDR verdict lands on
it without proof of content. What a person can do is RECORD that the MASTER reviewed it with the accountant: what was
seen on SUNAT's portal, the outcome, the evidence.

WHAT THIS MODULE NEVER DOES: change the document (status or any other field), send or resend it, consult SUNAT,
touch a series' correlative, or create another document. Nothing in issuing, sending, notes, voids or the preflight
reads a review to DECIDE anything; the preflight only shows it, and stays NO-GO.
"""
from __future__ import annotations

import hashlib
import logging
import posixpath
import uuid

from django.conf import settings
from django.db import transaction
from django.db.models import Max

from . import evidence_storage as storage
from .fiscal_services import registered_with_other_data
from .models import (
    FiscalAdministrativeReview, FiscalAdministrativeReviewEvidence, FiscalDocument, FiscalDocumentStatus,
)

logger = logging.getLogger(__name__)

#: Said wherever a review is shown. The words of the owner's rule.
NOTICE = ('La revisión administrativa no es una aceptación ni un rechazo ante SUNAT. No cambia el estado del '
          'comprobante, no lo reenvía y no libera su número.')

#: With one of these SUNAT gave a verdict that proved OUR content: nothing uncertain is left to review.
VERDICT_STATUSES = frozenset({
    FiscalDocumentStatus.ACCEPTED, FiscalDocumentStatus.ACCEPTED_WITH_OBSERVATION, FiscalDocumentStatus.REJECTED,
})

MAX_ACCOUNTANT_NAME = 150
MAX_ACCOUNTANT_REGISTRATION = 60
MAX_TEXT = 2000
MAX_EVIDENCE_FILES = 3
DEFAULT_EVIDENCE_MAX_BYTES = 5 * 1024 * 1024

#: The type is decided by the bytes, never by the name or the browser's Content-Type.
_SIGNATURES = (
    (b'%PDF-', 'application/pdf', 'pdf'),
    (b'\x89PNG\r\n\x1a\n', 'image/png', 'png'),
    (b'\xff\xd8\xff', 'image/jpeg', 'jpg'),
)
EXTENSION = {'application/pdf': 'pdf', 'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}


class ReviewRefused(Exception):
    """A refusal with its audited reason. `errors` names the fields, never their values."""

    def __init__(self, message: str, *, reason: str, errors: dict | None = None, conflict: bool = False):
        super().__init__(message)
        self.reason = reason
        self.errors = errors or {}
        self.conflict = conflict


def evidence_max_bytes() -> int:
    return int(getattr(settings, 'FISCAL_REVIEW_EVIDENCE_MAX_BYTES', DEFAULT_EVIDENCE_MAX_BYTES))


def eligibility_problem(document: FiscalDocument) -> tuple[str, str]:
    """`(reason, sentence)` when this procedure does not apply to `document`; `('', '')` when it does."""
    if not registered_with_other_data(document):
        return ('not_registered_elsewhere',
                'Ningún envío de este comprobante recibió el código 1033 de SUNAT: este procedimiento no aplica.')
    if document.status in VERDICT_STATUSES:
        return ('has_verdict',
                'El comprobante ya tiene un veredicto de SUNAT que prueba su contenido: no queda nada incierto que '
                'revisar con este procedimiento.')
    return '', ''


def _text(data, name: str, *, limit: int, required: bool, errors: dict) -> str:
    raw = data.get(name, '')
    value = str(raw if raw is not None else '').strip()
    if required and not value:
        errors[name] = 'Es obligatorio.'
    elif len(value) > limit:
        errors[name] = f'Admite hasta {limit} caracteres.'
    return value


def _sniff(head: bytes) -> str:
    for signature, mime, _ext in _SIGNATURES:
        if head.startswith(signature):
            return mime
    if len(head) >= 12 and head[:4] == b'RIFF' and head[8:12] == b'WEBP':
        return 'image/webp'
    return ''


def _read_evidence(files) -> list[tuple[bytes, str]]:
    """`[(bytes, mime)]`, or `ReviewRefused`. The size is checked before reading."""
    files = list(files or [])
    if len(files) > MAX_EVIDENCE_FILES:
        raise ReviewRefused('Demasiadas evidencias.', reason='invalid', errors={
            'evidence': f'Adjunta como máximo {MAX_EVIDENCE_FILES} archivos.'})
    limit = evidence_max_bytes()
    read = []
    for upload in files:
        if upload.size is None or upload.size > limit:
            raise ReviewRefused('Evidencia demasiado grande.', reason='invalid', errors={
                'evidence': f'Cada archivo admite hasta {limit // (1024 * 1024) or 1} MB.'})
        content = upload.read(limit + 1)
        if len(content) > limit or not content:
            raise ReviewRefused('Evidencia inválida.', reason='invalid', errors={
                'evidence': 'El archivo está vacío o supera el tamaño admitido.'})
        mime = _sniff(content[:16])
        if not mime:
            raise ReviewRefused('Tipo de evidencia no admitido.', reason='invalid', errors={
                'evidence': 'Sólo se admiten PDF, PNG, JPEG o WebP.'})
        read.append((content, mime))
    return read


def _evidence_key(document: FiscalDocument, mime: str) -> str:
    """Generated on the server: a UUID, never the uploader's file name (it may carry personal data)."""
    return posixpath.join('companies', str(int(document.company_id)), 'fiscal', str(int(document.pk)),
                          'review', f'{uuid.uuid4().hex}.{EXTENSION[mime]}')


def _next_sequence(document: FiscalDocument) -> int:
    current = FiscalAdministrativeReview.objects.filter(document=document).aggregate(top=Max('sequence'))['top']
    return (current or 0) + 1


def record_review(document: FiscalDocument, *, actor, data, files=()) -> FiscalAdministrativeReview:
    """
    Record one review of `document`. The caller already checked that `actor` is the MASTER and reaches the
    document. Raises `ReviewRefused` (with its audited reason) and writes nothing when anything is wrong.
    """
    # Whether the procedure applies at all comes first (409): a confirmation cannot make it apply.
    reason, sentence = eligibility_problem(document)
    if reason:
        raise ReviewRefused(sentence, reason=reason, conflict=True)

    if str(data.get('confirm', '') or '').strip() != document.document_id:
        raise ReviewRefused(
            f'Para registrar la revisión escribe exactamente el identificador del comprobante ({document.document_id}).',
            reason='confirmation_mismatch', errors={'confirm': 'No coincide con el identificador del comprobante.'})

    errors: dict = {}
    outcome = str(data.get('outcome', '') or '').strip()
    if outcome not in dict(FiscalAdministrativeReview.OUTCOME_CHOICES):
        errors['outcome'] = 'Elige un resultado de la lista.'
    accountant_name = _text(data, 'accountant_name', limit=MAX_ACCOUNTANT_NAME, required=True, errors=errors)
    accountant_registration = _text(data, 'accountant_registration', limit=MAX_ACCOUNTANT_REGISTRATION,
                                    required=False, errors=errors)
    portal_result = _text(data, 'portal_result', limit=MAX_TEXT, required=True, errors=errors)
    notes = _text(data, 'notes', limit=MAX_TEXT, required=False, errors=errors)

    corrects = None
    raw_corrects = str(data.get('corrects', '') or '').strip()
    if raw_corrects:
        corrects = (FiscalAdministrativeReview.objects.filter(document=document, pk=int(raw_corrects)).first()
                    if raw_corrects.isdigit() and len(raw_corrects) <= 18 else None)
        if corrects is None:
            errors['corrects'] = 'Sólo se corrige una revisión anterior de este mismo comprobante.'
    if errors:
        raise ReviewRefused('Revisa los datos de la revisión.', reason='invalid', errors=errors)

    evidence = _read_evidence(files)

    # The files go to the private storage first (no network call is held under the lock); if the rows do not
    # commit, they are removed again.
    stored: list[tuple[str, bytes, str]] = []
    try:
        for content, mime in evidence:
            key = storage.save(_evidence_key(document, mime), content).key
            stored.append((key, content, mime))
        with transaction.atomic():
            locked = FiscalDocument.objects.select_for_update().get(pk=document.pk)
            # Re-read under the lock: a verdict that landed meanwhile closes the procedure.
            reason, sentence = eligibility_problem(locked)
            if reason:
                raise ReviewRefused(sentence, reason=reason, conflict=True)
            review = FiscalAdministrativeReview.objects.create(
                company_id=locked.company_id, document=locked, sequence=_next_sequence(locked),
                corrects=corrects, outcome=outcome, accountant_name=accountant_name,
                accountant_registration=accountant_registration, portal_result=portal_result, notes=notes,
                document_status=locked.status, reviewed_by=actor,
                reviewed_by_name=(getattr(actor, 'get_username', lambda: '')() or '')[:150] or '—')
            for key, content, mime in stored:
                FiscalAdministrativeReviewEvidence.objects.create(
                    company_id=locked.company_id, review=review, storage_key=key, mime_type=mime,
                    byte_size=len(content), sha256=hashlib.sha256(content).hexdigest())
    except BaseException:
        for key, _content, _mime in stored:
            storage.delete_quietly(key)
        raise
    return review


def reviews_of(document: FiscalDocument):
    return (FiscalAdministrativeReview.objects.filter(company_id=document.company_id, document=document)
            .select_related('corrects').prefetch_related('evidence').order_by('-sequence'))


def describe(review: FiscalAdministrativeReview) -> dict:
    """The shape a review leaves the server in. Never a storage key nor a URL."""
    return {
        'id': review.pk,
        'sequence': review.sequence,
        'outcome': review.outcome,
        'outcome_label': review.get_outcome_display(),
        'accountant_name': review.accountant_name,
        'accountant_registration': review.accountant_registration,
        'portal_result': review.portal_result,
        'notes': review.notes,
        'document_status': review.document_status,
        'document_status_label': dict(FiscalDocumentStatus.choices).get(review.document_status,
                                                                        review.document_status),
        'corrects': review.corrects_id,
        'corrects_sequence': review.corrects.sequence if review.corrects_id else None,
        'reviewed_by': review.reviewed_by_name,
        'created_at': review.created_at,
        'evidence': [{'id': item.pk, 'mime_type': item.mime_type, 'byte_size': item.byte_size,
                      'sha256': item.sha256} for item in review.evidence.all()],
    }


def summary(document: FiscalDocument) -> dict:
    """
    What a fiscal viewer may read (owner decision P3): whether the incident was reviewed, when and with what result.
    No accountant, no notes, no portal text, no evidence, no reviewer, no corrections.
    """
    from django.utils import timezone

    latest = (FiscalAdministrativeReview.objects.filter(company_id=document.company_id, document=document)
              .order_by('-sequence').only('outcome', 'created_at').first())
    if latest is None:
        return {'reviewed': False, 'last_reviewed_at': None, 'last_outcome': '', 'last_outcome_label': '',
                'text': '1033 — sin revisión administrativa'}
    label = latest.get_outcome_display()
    return {'reviewed': True, 'last_reviewed_at': latest.created_at, 'last_outcome': latest.outcome,
            'last_outcome_label': label,
            'text': f'1033 — revisión administrativa registrada el '
                    f'{timezone.localtime(latest.created_at):%d/%m/%Y}: {label}'}


def latest_reviews(document_ids) -> dict[int, FiscalAdministrativeReview]:
    """The latest review of each document, for the preflight. Informational only."""
    latest: dict[int, FiscalAdministrativeReview] = {}
    for review in FiscalAdministrativeReview.objects.filter(document_id__in=list(document_ids)).order_by(
            'document_id', '-sequence'):
        latest.setdefault(review.document_id, review)
    return latest
