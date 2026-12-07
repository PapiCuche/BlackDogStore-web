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
  * REMOVED: the row stays with its hash (what was valued), its object leaves the storage. `purged_at` says the object
    is GONE: a delete that fails leaves it empty and the next purge retries it.
  * RETENTION (docs/politica-conservacion-fotos-parte-de-pago.md): `purge_trade_in_photos` (dry run by default, one
    run at a time) purges the photos of assessments cancelled at least `RETENTION_DAYS` (90) ago that were NEVER
    approved — neither the assessment nor any of its quotes —, and retries the withdrawn photos whose delete failed.
    An approved one is kept forever, and so is one whose device was received through a completed sale; an EVIDENCE
    HOLD (a device received, a dispute, a legal obligation, an administrative hold) keeps every photo of its assessment
    until it is released (`hold_evidence` / `release_evidence`, audited; `sales.tradein.evidence_hold`, an explicit
    grant).

Nothing here buys, pays or receives a device.
"""
from __future__ import annotations

import logging
import posixpath
import re
import uuid
from contextlib import contextmanager
from datetime import timedelta

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import evidence_images
from . import evidence_storage as storage
from . import trade_in_assessment as assessments
from . import trade_in_eligibility as eligibility
from . import trade_in_tariff as tariff
from .models import (
    AdminAuditLog,
    Branch,
    SalesQuote,
    TradeInAssessment,
    TradeInAssessmentAnswer,
    TradeInAssessmentPhoto,
    TradeInQuote,
)
from .tenancy import has_capability, is_platform_admin, visible_branches

logger = logging.getLogger(__name__)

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
        if locked.evidence_hold:
            # The hold keeps the evidence (a device received, a case in dispute): a withdrawal would delete it now.
            raise tariff.TariffStateError('La evidencia de esta evaluación está retenida (equipo recibido, disputa u '
                                          'obligación legal): sus fotos no se retiran hasta que se libere.',
                                          code='evidence_held')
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


#: The owner's internal term (rule 1): a cancelled, never-approved assessment keeps its photos this many days after it
#: was cancelled. The floor of every run: a longer legal or contractual term may be passed, never a shorter one.
RETENTION_DAYS = 90

#: One purge at a time, across processes (rule 5): a SESSION advisory lock (the run commits photo by photo). «TIPH»
#: in ASCII, inside a signed int4; the second half is fixed (one purge for the whole installation).
PURGE_LOCK_CLASS = 0x54495048
PURGE_LOCK_KEY = 0

#: Quote statuses that only exist after an approval (rule 2). `superseded` and `cancelled` may follow an approval or
#: not: their approval fields say which.
_APPROVED_ONLY_STATUSES = (TradeInQuote.STATUS_APPROVED, TradeInQuote.STATUS_ISSUED, TradeInQuote.STATUS_ACCEPTED,
                           TradeInQuote.STATUS_DECLINED, TradeInQuote.STATUS_EXPIRED)


class PurgeBusy(Exception):
    """Another purge holds the lock. Nothing was done."""


#: What a hold writes (and nothing else): the model accepts exactly these on any status.
HOLD_WRITES = frozenset({'evidence_hold', 'evidence_hold_kind', 'evidence_hold_reason', 'evidence_hold_by',
                         'evidence_hold_at', 'evidence_hold_release_reason', 'evidence_hold_released_by',
                         'evidence_hold_released_at'})


class EvidenceHoldError(Exception):
    """The hold (or its release) is refused. Nothing was written. `status`, `code` and `field` for the API."""

    def __init__(self, message: str, *, code: str = 'invalid', field: str | None = None, status: int = 400):
        super().__init__(message)
        self.code, self.field, self.status = code, field, status


#: Owner, 2026-12-07: placing and releasing a hold is an explicit grant (the platform master resolves it).
CAP_EVIDENCE_HOLD = 'sales.tradein.evidence_hold'
EVIDENCE_KINDS = dict(TradeInAssessment.EVIDENCE_HOLD_KIND_CHOICES)


@contextmanager
def purge_lock():
    """
    One purge at a time: busy → `PurgeBusy`, at once, without waiting. Released on the way out, whatever happened.
    Without PostgreSQL (the SQLite copy of the E2E pass) there is nothing to lock against and it does not lock.
    """
    if connection.vendor != 'postgresql':
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [PURGE_LOCK_CLASS, PURGE_LOCK_KEY])
        acquired = cursor.fetchone()[0]
    if not acquired:
        raise PurgeBusy('Otra purga de fotos de parte de pago está en curso: ocupado. No se hizo nada; repita cuando '
                        'termine.')
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [PURGE_LOCK_CLASS, PURGE_LOCK_KEY])
        except Exception:  # noqa: BLE001 — closing the session releases it anyway
            logger.warning('No se pudo soltar el candado de la purga de fotos de parte de pago.')


def ever_approved_assessment_ids():
    """
    The assessments that were EVER approved (rule 2), as a subquery: the assessment itself (any of its approval
    fields), or any of its quotes (any approval field, or a status that only exists after an approval). Conservative
    on purpose: one trace is enough, and an approved quote's frozen snapshot never points at a purged file.
    """
    quoted = TradeInQuote.objects.filter(
        Q(approved_at__isnull=False) | Q(approved_by__isnull=False) | ~Q(approval_kind='')
        | Q(status__in=_APPROVED_ONLY_STATUSES)).values('assessment_id')
    return TradeInAssessment.objects.filter(
        Q(approved_at__isnull=False) | Q(approved_by__isnull=False) | ~Q(approval_kind='')
        | Q(pk__in=quoted)).values('pk')


def device_received_assessment_ids():
    """
    The assessments whose device was received (owner's decision 4), by the links the schema has today: a trade-towards
    assessment whose sales quote became a sale (`converted`, or with its order). There is no reception model yet
    (TRADE-IN-01B is blocked) and no stock unit or order points at an assessment: until there is, a device received
    any other way is held by hand with the «reception» kind, and the reception slice must hold it (or be read here).
    """
    return TradeInAssessment.objects.filter(
        Q(target_sales_quote__status=SalesQuote.STATUS_CONVERTED)
        | Q(target_sales_quote__converted_order__isnull=False)).values('pk')


def _due(days: int, now):
    """The photos a purge would take now: still in the storage, of an assessment never approved and not held, and
    either cancelled at least `days` ago or already withdrawn (a delete that failed)."""
    cancelled = Q(assessment__status=TradeInAssessment.STATUS_CANCELLED,
                  assessment__cancelled_at__lt=now - timedelta(days=days))
    return (TradeInAssessmentPhoto.objects
            .filter(cancelled | Q(deleted_at__isnull=False), purged_at__isnull=True)
            .exclude(assessment__evidence_hold=True)
            .exclude(assessment_id__in=ever_approved_assessment_ids())
            .exclude(assessment_id__in=device_received_assessment_ids()))


def _check_days(days) -> int:
    if isinstance(days, bool) or not isinstance(days, int) or days < RETENTION_DAYS:
        raise ValueError(f'La conservación mínima es de {RETENTION_DAYS} días; un plazo legal o contractual mayor '
                         f'prevalece, uno menor no se admite.')
    return days


def purge(*, days: int = RETENTION_DAYS, apply: bool = False, now=None) -> int:
    """
    The photos of assessments cancelled at least `days` (≥ 90) ago and never approved, and the photos already
    withdrawn whose object is still there (a delete that failed): their objects leave the storage and the rows say when.
    Never an assessment that was ever approved, never one under an evidence hold. Dry run unless `apply`. One run at a
    time (`PurgeBusy`). Idempotent. A delete that fails leaves its row unpurged, so the next run retries it. Returns
    how many were (or would be) purged.
    """
    days = _check_days(days)
    now = now or timezone.now()
    with purge_lock():
        candidates = list(_due(days, now).order_by('pk').values_list('pk', 'assessment_id'))
        if not apply:
            return len(candidates)
        purged = 0
        for photo_id, assessment_id in candidates:
            with transaction.atomic():
                # The assessment's row, as `hold_evidence` takes it: a hold set since the list was read wins.
                TradeInAssessment.objects.select_for_update().filter(pk=assessment_id).values_list('pk').first()
                photo = _due(days, now).filter(pk=photo_id).select_related('assessment__company').first()
                if photo is None or not storage.delete_quietly(photo.storage_key):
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
                                                                'assessment_id': photo.assessment_id,
                                                                'retention_days': days},
                                  company=photo.assessment.company)
        return purged


#: Contact data a hold reason never carries (it describes the case, not the person): an e-mail address, or something
#: shaped like a phone — a Peruvian mobile (9 and eight more digits, optionally after 51 or +51), any number written
#: with a leading «+», or a landline after an area code in brackets («(01) 234-5678»). Single spaces, dots or dashes
#: may separate the digits. Read after dates and times are removed, so dates, times and the reference numbers a legal
#: or dispute hold cites («Carta notarial 2026-001234») pass. Identifiers (IMEI, serial) are refused before, as such.
_EMAIL = re.compile(r'[^\s@]+@[^\s@]+\.[^\s@]+')
_SEP = r'[ .\-]?'
_PHONE = re.compile(
    rf'(?<![0-9])(?:\+?51{_SEP})?9[0-9]{{2}}{_SEP}[0-9]{{3}}{_SEP}[0-9]{{3}}(?![0-9])'
    rf'|\+[0-9]{{1,3}}{_SEP}[0-9](?:{_SEP}[0-9]){{6,}}'
    rf'|\(\s*0?[0-9]{{1,2}}\s*\)\s*[0-9]{{3}}{_SEP}[0-9]{{3,4}}(?![0-9])')


def _looks_like_contact(text: str) -> bool:
    if _EMAIL.search(text):
        return True
    without_dates = eligibility._DATES_AND_TIMES.sub(eligibility._real_date_or_time, text)
    return bool(_PHONE.search(without_dates))


def _hold_reason(reason, assessment) -> str:
    reason = ' '.join(str(reason or '').split())
    if not reason or len(reason) > 300:
        raise EvidenceHoldError('Indica el motivo (hasta 300 caracteres).', code='reason_required', field='reason')
    try:
        # First, so an identifier is said as one (never as a phone).
        assessments._refuse_identifiers(reason, 'reason', assessment.device_check)
    except TariffError as exc:
        raise EvidenceHoldError(str(exc), code=exc.code, field='reason') from None
    if _looks_like_contact(reason):
        raise EvidenceHoldError('El motivo no lleva correos ni teléfonos: describe el caso, no a la persona.',
                                code='contact_in_reason', field='reason')
    return reason


def _hold_kind(kind) -> str:
    kind = str(kind or '').strip()
    if kind not in EVIDENCE_KINDS:
        raise EvidenceHoldError('Elige por qué se retiene: equipo recibido, disputa, obligación legal o contractual, '
                                'o retención administrativa.', code='kind_required', field='kind')
    return kind


def hold_branches(actor, company):
    """The branches whose assessments `actor` may hold: the ones they reach; the platform master, every branch of the
    company, deactivated ones included (a hold placed there must stay releasable)."""
    if is_platform_admin(actor):
        return Branch.objects.filter(company=company)
    return visible_branches(actor, company)


def _hold_actor(actor, assessment):
    # Owner, 2026-12-07: an active holder of the explicit grant in the assessment's company (the master resolves it),
    # in a branch they reach — the same rule as the screen's API, for the command too.
    if (actor is None or not getattr(actor, 'is_authenticated', False) or not actor.is_active
            or not has_capability(actor, assessment.company, CAP_EVIDENCE_HOLD)):
        raise EvidenceHoldError('Retener o liberar la evidencia necesita el permiso «Retener evidencia de parte de '
                                'pago».', code='forbidden', status=403)
    if not hold_branches(actor, assessment.company).filter(pk=assessment.branch_id).exists():
        raise EvidenceHoldError('No encontrado.', code='not_found', field='assessment', status=404)


def _hold_audit(*, actor, assessment, action, reason, request=None, **metadata):
    # Like the other trade-in audits: that there is a reason and its length, never its text (it lives on the row).
    AdminAuditLog.log(actor=actor, action=action, target_type='trade_in_assessment', target_id=assessment.pk,
                      metadata={'company_id': assessment.company_id, 'assessment_id': assessment.pk,
                                'status': assessment.status, 'has_reason': bool(reason),
                                'reason_length': len(reason), **metadata},
                      request=request, company=assessment.company)


def _not_held(assessment):
    return EvidenceHoldError(f'{assessment.label} no tiene la evidencia retenida.', code='not_held', status=409)


def _already_held(assessment):
    return EvidenceHoldError(f'{assessment.label} ya tiene la evidencia retenida.', code='already_held', status=409)


def check_hold(*, actor, assessment, reason, kind=None, release: bool = False) -> str:
    """What `hold_evidence` / `release_evidence` would refuse, without writing (the command's dry run). Returns the
    cleaned reason."""
    _hold_actor(actor, assessment)
    if not release:
        _hold_kind(kind)
    reason = _hold_reason(reason, assessment)
    if release and not assessment.evidence_hold:
        raise _not_held(assessment)
    if not release and assessment.evidence_hold:
        raise _already_held(assessment)
    return reason


def hold_evidence(*, actor, assessment, kind, reason, request=None) -> TradeInAssessment:
    """
    Keep every photo of this assessment out of the purge and out of a withdrawal (a device received, a dispute, a legal
    or contractual obligation, an administrative hold), whatever its status and whatever the retention term. Refused
    when it is already held (the first reason stays). A new hold clears the previous release. Audited with its
    company (its kind; never the reason's text).
    """
    _hold_actor(actor, assessment)
    kind = _hold_kind(kind)
    reason = _hold_reason(reason, assessment)
    with transaction.atomic():
        locked = TradeInAssessment.objects.select_for_update(of=('self',)).select_related('company').get(
            pk=assessment.pk)
        if locked.evidence_hold:
            raise _already_held(locked)
        locked.evidence_hold, locked.evidence_hold_kind, locked.evidence_hold_reason = True, kind, reason
        locked.evidence_hold_by, locked.evidence_hold_at = actor, timezone.now()
        locked.evidence_hold_release_reason = ''
        locked.evidence_hold_released_by, locked.evidence_hold_released_at = None, None
        locked.save(update_fields=sorted(HOLD_WRITES))
        _hold_audit(actor=actor, assessment=locked, action='trade_in_evidence_hold_set', reason=reason,
                    request=request, kind=kind)
    return locked


def release_evidence(*, actor, assessment, reason, request=None) -> TradeInAssessment:
    """
    Release the hold: the photos follow the retention rules again (an approved assessment stays out forever). The last
    hold stays readable (kind, who, when, why) next to who released it, when and why. Audited without the reason's
    text.
    """
    _hold_actor(actor, assessment)
    reason = _hold_reason(reason, assessment)
    with transaction.atomic():
        locked = TradeInAssessment.objects.select_for_update(of=('self',)).select_related('company').get(
            pk=assessment.pk)
        if not locked.evidence_hold:
            raise _not_held(locked)
        locked.evidence_hold = False
        locked.evidence_hold_release_reason = reason
        locked.evidence_hold_released_by, locked.evidence_hold_released_at = actor, timezone.now()
        locked.save(update_fields=['evidence_hold', 'evidence_hold_release_reason', 'evidence_hold_released_by',
                                   'evidence_hold_released_at'])
        _hold_audit(actor=actor, assessment=locked, action='trade_in_evidence_hold_released', reason=reason,
                    request=request, kind=locked.evidence_hold_kind, held_by=locked.evidence_hold_by_id,
                    held_at=locked.evidence_hold_at.isoformat() if locked.evidence_hold_at else None)
    return locked
