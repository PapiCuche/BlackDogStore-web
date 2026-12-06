"""
TRADE-IN V2 · slice F — private condition photos of an assessment (docs/adr-trade-in-v2-cotizador.md §3.4, §5.1).

  * ONE PIPELINE: the file is read only up to `MAX_UPLOAD_BYTES` (the proxy's general limit is 1 MiB: no change of
    `deploy/` without its own GO), decoded by `evidence_images` — the decoder decides the type, never the name —,
    oriented, flattened, re-encoded from its pixels (no EXIF, no GPS, no camera data), reduced and compressed;
  * PRIVATE: the object goes to the private evidence storage (`evidence_storage`, the same one as the service
    evidence, the fiscal logo and the 1033 review evidence) under a key the server makes (company, assessment, a
    UUID; never the uploader's file name). The key is an address, not an authorisation: every read is authorised by
    the view (the assessment's company and a branch the caller reaches);
  * D6 PENDING: a photo that may show an identifier (the IMEI screen, the SIM tray, the box label) is refused here and
    by the database;
  * REQUIRED SHOTS: front, back, edges, screen on — and damage evidence when an answer reports damage. The company's
    policy decides whether a calculation needs them; the calculation freezes the live photos by id and hash;
  * REMOVED: the row stays with its hash (what was valued), its object leaves the storage. Photos of assessments
    cancelled long ago are purged by `purge_trade_in_photos` (dry run by default). `purged_at` says the object is
    GONE: a delete that fails leaves it empty and the next purge retries it.

Nothing here buys, pays or receives a device.
"""
from __future__ import annotations

import posixpath
import uuid
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import evidence_images
from . import evidence_storage as storage
from . import trade_in_assessment as assessments
from . import trade_in_tariff as tariff
from .models import AdminAuditLog, TradeInAssessment, TradeInAssessmentAnswer, TradeInAssessmentPhoto

TariffError = tariff.TariffError

#: Below the proxy's general request limit (1 MiB): the phone reduces the photo before sending it.
MAX_UPLOAD_BYTES = 960 * 1024
MAX_PER_ASSESSMENT = 12
REQUIRED = (TradeInAssessmentPhoto.VIEW_FRONT, TradeInAssessmentPhoto.VIEW_BACK, TradeInAssessmentPhoto.VIEW_EDGES,
            TradeInAssessmentPhoto.VIEW_SCREEN_ON)
#: A technical check that says the part is not as it should be: its damage is photographed.
DAMAGE_OUTCOMES = frozenset({'detail', 'not_working', 'replaced'})
VIEWS = dict(TradeInAssessmentPhoto.VIEW_CHOICES)
MAX_NOTE = 200


class PhotoTooLarge(TariffError):
    status = 413


def _audit(*, actor, company, action, photo, request=None, **metadata):
    # Ids, the shot and the hash: never the storage key, the file name or the note.
    AdminAuditLog.log(actor=actor if getattr(actor, 'is_authenticated', False) else None, action=action,
                      target_type='trade_in_assessment_photo', target_id=photo.pk,
                      metadata={'company_id': company.pk, 'assessment_id': photo.assessment_id, 'photo_id': photo.pk,
                                'view': photo.view, **metadata},
                      request=request, company=company)


def live(assessment):
    return TradeInAssessmentPhoto.objects.filter(assessment=assessment, deleted_at__isnull=True).order_by('pk')


def damage_reported(assessment) -> bool:
    """Whether an answer of a technical check says something is damaged, replaced or not working."""
    return TradeInAssessmentAnswer.objects.filter(
        assessment=assessment, factor__input='check', value__in=sorted(DAMAGE_OUTCOMES)).exists()


def requirements(assessment) -> dict:
    """The shots this assessment needs and the ones still missing, in the order they are taken."""
    required = list(REQUIRED) + ([TradeInAssessmentPhoto.VIEW_DAMAGE] if damage_reported(assessment) else [])
    have = set(live(assessment).values_list('view', flat=True))
    return {'required': required, 'missing': [view for view in required if view not in have]}


def snapshot(assessment) -> list[dict]:
    """The live photos as a calculation freezes them: by id and hash (the content), never by address."""
    return [{'id': pk, 'view': view, 'sha256': digest}
            for pk, view, digest in live(assessment).values_list('pk', 'view', 'sha256')]


def _key(company_id: int, assessment_id: int) -> str:
    """Generated on the server: a UUID, never the uploader's file name (it may carry personal data)."""
    return posixpath.join('companies', str(int(company_id)), 'trade-in', str(int(assessment_id)),
                          f'{uuid.uuid4().hex}.{evidence_images.OUTPUT_EXTENSION}')


def _truthy(raw) -> bool:
    return raw is True or str(raw or '').strip().lower() in ('true', '1', 'si', 'sí')


def add(*, actor, company, assessment, upload, data, request=None) -> TradeInAssessmentPhoto:
    """Process, store privately and record one condition photo of an editable assessment."""
    assessments._require(actor, company, assessments.CAP_VALUE, 'No tienes permiso para valorizar equipos usados.')
    if assessment.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    view = str(data.get('view') or '').strip()
    if view not in VIEWS:
        raise TariffError('Elige qué muestra la foto.', field='view')
    if view == TradeInAssessmentPhoto.VIEW_IDENTITY or _truthy(data.get('may_show_identifier')):
        raise tariff.TariffStateError('Las fotos que pueden mostrar el IMEI o la serie no se guardan hasta que la '
                                      'empresa decida cómo conservarlas (D6).', code='identifier_photo_blocked',
                                      field='view')
    if upload is None:
        raise TariffError('Adjunta la foto.', code='required', field='file')
    if (getattr(upload, 'size', 0) or 0) > MAX_UPLOAD_BYTES:
        raise PhotoTooLarge(f'La foto pesa más de {MAX_UPLOAD_BYTES // 1024} KB: tómala otra vez o redúcela.',
                            code='file_too_large', field='file')
    raw = upload.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise PhotoTooLarge(f'La foto pesa más de {MAX_UPLOAD_BYTES // 1024} KB.', code='file_too_large', field='file')
    note = ' '.join(str(data.get('note') or '').split())
    if len(note) > MAX_NOTE:
        raise TariffError(f'La nota admite hasta {MAX_NOTE} caracteres.', field='note')
    assessments._refuse_identifiers(note, 'note', assessment.device_check)
    factor_code = _factor_code(company, assessment, data.get('factor'))
    try:
        processed = evidence_images.process(raw)
    except evidence_images.EvidenceImageError as exc:
        raise TariffError(str(exc), code='invalid_image', field='file') from None
    key = ''
    try:
        with transaction.atomic():
            locked = assessments._editable(company, assessment)
            if live(locked).count() >= MAX_PER_ASSESSMENT:
                raise tariff.TariffConflict(f'Hasta {MAX_PER_ASSESSMENT} fotos por evaluación: retira alguna antes.',
                                            code='too_many_photos')
            key = storage.save(_key(company.pk, locked.pk), processed.content).key
            photo = TradeInAssessmentPhoto.objects.create(
                company=company, assessment=locked, view=view, factor_code=factor_code, note=note, storage_key=key,
                mime_type=processed.mime_type, byte_size=processed.byte_size, width=processed.width,
                height=processed.height, sha256=processed.sha256,
                uploaded_by=actor if getattr(actor, 'is_authenticated', False) else None)
            # The calculation freezes the photos: a new one sends a calculated assessment back to draft.
            fields = assessments._back_to_draft(locked)
            if fields:
                locked.save(update_fields=[*fields, 'updated_at'])
            _audit(actor=actor, company=company, action='trade_in_photo_added', photo=photo, request=request,
                   sha256=photo.sha256, byte_size=photo.byte_size)
    except Exception:
        # Compensation: an object whose row did not commit is an orphan (wasted, not leaked: the bucket is private).
        if key:
            storage.delete_quietly(key)
        raise
    return photo


def remove(*, actor, company, assessment, photo, reason, request=None) -> TradeInAssessmentPhoto:
    """Withdraw a photo of an editable assessment: the row stays with its hash, the object leaves the storage."""
    assessments._require(actor, company, assessments.CAP_VALUE, 'No tienes permiso para valorizar equipos usados.')
    reason = ' '.join(str(reason or '').split())
    if not reason or len(reason) > 300:
        raise TariffError('Indica por qué se retira la foto (hasta 300 caracteres).', code='reason_required',
                          field='reason')
    assessments._refuse_identifiers(reason, 'reason', assessment.device_check)
    with transaction.atomic():
        locked = assessments._editable(company, assessment)
        photo = TradeInAssessmentPhoto.objects.select_for_update().filter(
            pk=photo.pk, assessment=locked, deleted_at__isnull=True).first()
        if photo is None:
            raise TariffError('No encontrado.', code='not_found')
        photo.deleted_at, photo.deleted_by, photo.delete_reason = timezone.now(), actor, reason
        photo.save(update_fields=['deleted_at', 'deleted_by', 'delete_reason'])
        fields = assessments._back_to_draft(locked)
        if fields:
            locked.save(update_fields=[*fields, 'updated_at'])
        _audit(actor=actor, company=company, action='trade_in_photo_removed', photo=photo, request=request,
               sha256=photo.sha256)
        pk, key = photo.pk, photo.storage_key
        # `purged_at` is set only once the object really left the storage; a failed delete is retried by `purge`.
        transaction.on_commit(lambda: _drop_object(pk, key))
    return photo


def _factor_code(company, assessment, raw) -> str:
    """The question a photo illustrates: empty, or the code of one of THIS assessment's questions — never free
    text, and never an identifier."""
    code = ' '.join(str(raw or '').split())
    if not code:
        return ''
    assessments._refuse_identifiers(code, 'factor', assessment.device_check)
    try:
        codes = {question['code'] for question in assessments.questions(company, assessment)}
    except TariffError:
        codes = set()
    if code not in codes:
        raise TariffError('Esa pregunta no es de esta evaluación.', code='invalid_factor', field='factor')
    return code


def _drop_object(pk, key) -> bool:
    """Delete the object and, only when that worked, record when on the row (once)."""
    if not storage.delete_quietly(key):
        return False
    TradeInAssessmentPhoto.objects.filter(pk=pk, purged_at__isnull=True).update(purged_at=timezone.now())
    return True


def purge(*, days: int, apply: bool = False, now=None) -> int:
    """
    The photos of assessments cancelled more than `days` ago, and the photos already withdrawn whose object is still
    there (a delete that failed): their objects leave the storage and the rows say when. Dry run unless `apply`.
    Idempotent. A delete that fails leaves its row unpurged, so the next run retries it. Returns how many were (or
    would be) purged.
    """
    now = now or timezone.now()
    cancelled = Q(assessment__status=TradeInAssessment.STATUS_CANCELLED,
                  assessment__cancelled_at__lt=now - timedelta(days=days))
    due = (TradeInAssessmentPhoto.objects.filter(cancelled | Q(deleted_at__isnull=False), purged_at__isnull=True)
           .select_related('assessment'))
    rows = list(due)
    if not apply:
        return len(rows)
    purged = 0
    for photo in rows:
        if not storage.delete_quietly(photo.storage_key):
            continue
        purged += 1
        fields = ['purged_at']
        photo.purged_at = now
        if photo.deleted_at is None:
            photo.deleted_at, photo.delete_reason = now, 'Purga: evaluación anulada'
            fields += ['deleted_at', 'delete_reason']
        photo.save(update_fields=fields)
        AdminAuditLog.log(actor=None, action='trade_in_photo_purged', target_type='trade_in_assessment_photo',
                          target_id=photo.pk, metadata={'company_id': photo.company_id, 'photo_id': photo.pk,
                                                        'assessment_id': photo.assessment_id},
                          company=photo.assessment.company)
    return purged
