"""
MEDIA-OPT-01 · C+D (docs/adr-media-retention.md §4) — the COMMERCIAL photos of a used device whose sale concluded.

Two steps, each the company's choice (`CompanySettings`), neither on by default:

  * COMPACT (`used_photo_compact_after_sale`): once the sale concluded, each commercial photo is re-encoded to a
    compact copy (longest side 1600 px). The photo's address moves to the copy; the old file goes only when nothing
    else names it (`storefront_media.release`).
  * REMOVE (`used_photo_retention_months`, calendar months from the handover; a legal term, when longer, prevails):
    the commercial photos are removed, except the PRIMARY one, which stays as a 480 px history thumbnail (an order
    line shows it).

A photo is never touched when any check fails, and the reason is said (`decide`):
  the sale did not conclude (not sold, not handed over, refunded or cancelled, a return open), a hold is active, a
  service order on the same device is open, the photo is a «Defecto» photo (evidence of the state sold), its file is
  shared with another row, or — for the removal — the warranty is running or has no known term, or the term has not
  passed. Trade-in photos, service evidence and fiscal documents are outside this policy.

Simulation unless `apply`. One pass at a time (a session advisory lock; busy → `RetentionBusy`, code 75 in the
command). Each photo in its own transaction with its device locked: a hold placed during the pass wins. Idempotent and
resumable: an interrupted pass leaves the photos it committed done, and the next pass goes on.
"""
from __future__ import annotations

import calendar
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from zoneinfo import ZoneInfo

from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from . import evidence_storage as storage
from . import storefront_media
from .models import (
    AdminAuditLog, CompanySettings, Device, MediaRetentionEvent, MediaRetentionRun, Order, OrderReturn, OrderUnit,
    RepairOrder, RepairStatusCode, StockUnit, StorefrontImage, UnitEvidenceHold, UnitPhoto,
)

logger = logging.getLogger(__name__)

COMPACT_EDGE = 1600
COMPACT_QUALITY = 80
THUMBNAIL_EDGE = 480
THUMBNAIL_QUALITY = 80

#: One pass at a time, across processes. «USPH» in ASCII inside a signed int4 (the trade-in purge uses «TIPH»).
LOCK_CLASS = 0x55535048
LOCK_KEY = 0

CAP_UNIT_EVIDENCE_HOLD = 'inventory.units.evidence_hold'
_CLOSED_SERVICE = (RepairStatusCode.DELIVERED, RepairStatusCode.CANCELLED)
_OPEN_RETURN = (OrderReturn.STATUS_REQUESTED, OrderReturn.STATUS_RECEIVED)

#: Why a photo was kept, in words for the panel and the command.
REASONS = {
    'not_sold': 'el equipo no está vendido',
    'not_delivered': 'el equipo no fue entregado',
    'sale_reversed': 'la venta fue reembolsada o cancelada',
    'open_return': 'hay una devolución abierta',
    'hold': 'el equipo tiene una retención activa',
    'open_service': 'hay una orden de servicio abierta sobre el equipo',
    'evidence_defect': 'es una foto de defecto: prueba del estado vendido',
    'shared_file': 'el archivo lo usa otro registro',
    'warranty_unknown': 'la garantía no tiene plazo definido',
    'warranty_active': 'la garantía sigue vigente',
    'term_pending': 'todavía no se cumple el plazo de conservación',
    'compact_off': 'la empresa no compacta fotos tras la venta',
    'removal_off': 'la empresa no definió un plazo de eliminación',
    'done': 'ya está en su forma final',
    'not_managed': 'no es un archivo de la tienda',
}


class RetentionBusy(Exception):
    """Another pass holds the lock. Nothing was done."""


class UnitHoldError(Exception):
    def __init__(self, message: str, *, status: int = 400):
        super().__init__(message)
        self.status = status


def add_months(day: date, months: int) -> date:
    """Calendar months: 31 Aug + 6 = 28 (or 29) Feb, never a fixed number of days."""
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


@dataclass
class Decision:
    photo_id: int
    unit_id: int
    company_id: int
    action: str                         # 'compact' | 'thumbnail' | 'purge' | 'keep'
    reasons: list[str] = field(default_factory=list)
    sold_at: object = None
    eligible_on: date | None = None


@dataclass
class Policy:
    compact: bool
    months: int | None
    legal_months: int | None
    warranty_days: int | None
    tz: ZoneInfo

    @property
    def term(self) -> int | None:
        if not self.months:
            return None
        return max(self.months, self.legal_months or 0)


def policy_for(company_id: int) -> Policy:
    row = CompanySettings.objects.filter(company_id=company_id).values(
        'used_photo_compact_after_sale', 'used_photo_retention_months', 'used_photo_legal_retention_months',
        'used_warranty_days', 'timezone').first() or {}
    try:
        tz = ZoneInfo(row.get('timezone') or 'America/Lima')
    except Exception:  # noqa: BLE001 — an unknown zone name falls back to the platform's
        tz = ZoneInfo('America/Lima')
    return Policy(compact=bool(row.get('used_photo_compact_after_sale')), months=row.get('used_photo_retention_months'),
                  legal_months=row.get('used_photo_legal_retention_months'),
                  warranty_days=row.get('used_warranty_days'), tz=tz)


def _sale(unit) -> tuple[OrderUnit | None, list[str]]:
    """
    The handover of the CURRENT sale of `unit` (its `order`), or why there is none. Never an earlier one (review of
    #529): a device returned after its handover keeps that row and that order stays paid; sold again, it is `sold`
    with the new order and no handover row until it leaves — the old sale must not stand for it.
    """
    if unit.status != StockUnit.Status.SOLD:
        return None, ['not_sold']
    if unit.order_id is None:
        return None, ['not_delivered']
    handed = (OrderUnit.objects.filter(unit=unit, order_id=unit.order_id, left_at__isnull=False)
              .select_related('order').order_by('-left_at', '-pk').first())
    if handed is None:
        return None, ['not_delivered']
    reasons = []
    if handed.order.status != Order.Status.PAID:
        reasons.append('sale_reversed')
    if OrderReturn.objects.filter(order_id=handed.order_id, status__in=_OPEN_RETURN).exists():
        reasons.append('open_return')
    return handed, reasons


def _open_service(unit) -> bool:
    """A service order not closed on a device of the same company carrying this unit's serial or IMEI."""
    identifiers = {value.strip().upper() for value in (unit.serial_number, unit.imei, unit.imei2) if value}
    if not identifiers:
        return False
    devices = Device.objects.filter(company_id=unit.company_id).filter(
        Q(serial_number__in=identifiers) | Q(imei__in=identifiers) | Q(imei2__in=identifiers))
    return RepairOrder.objects.filter(device__in=devices).exclude(status__in=_CLOSED_SERVICE).exists()


def held(unit) -> bool:
    return UnitEvidenceHold.objects.filter(unit=unit, released_at__isnull=True).exists()


def _unit_checks(unit) -> tuple[OrderUnit | None, tuple[str, ...]]:
    """The device-level checks: its current sale (handover), a hold, an open service order."""
    handed, reasons = _sale(unit)
    if held(unit):
        reasons.append('hold')
    if _open_service(unit):
        reasons.append('open_service')
    return handed, tuple(reasons)


def decide(photo: UnitPhoto, *, now, policy: Policy, unit_cache: dict | None = None) -> Decision:
    """
    What the policy would do with `photo` now, and why not when it would do nothing. `unit_cache` lets the
    read-only simulation check each device once for all its photos (review of #530); the apply path never passes it,
    so it always checks again under the device lock.
    """
    unit = photo.unit
    decision = Decision(photo_id=photo.pk, unit_id=unit.pk, company_id=photo.company_id, action='keep')
    if storefront_media.managed_public_id(photo.image_url) is None:
        decision.reasons = ['not_managed']
        return decision
    # Nothing left to do: a thumbnail is final, and a compact non-primary photo only waits for a removal the company
    # has not set. Answered before the costly checks (review of #529: the panel runs this for every sold device).
    if photo.retention_stage == UnitPhoto.STAGE_THUMBNAIL or (
            photo.retention_stage == UnitPhoto.STAGE_COMPACT and policy.term is None):
        decision.reasons = ['done']
        return decision
    if unit_cache is None:
        handed, unit_reasons = _unit_checks(unit)
    else:
        if unit.pk not in unit_cache:
            unit_cache[unit.pk] = _unit_checks(unit)
        handed, unit_reasons = unit_cache[unit.pk]
    reasons = list(unit_reasons)
    if handed is not None:
        decision.sold_at = handed.left_at
    if photo.view == UnitPhoto.VIEW_DEFECT:
        reasons.append('evidence_defect')
    if reasons:
        decision.reasons = reasons
        return decision
    decision = _policy_decision(photo, decision, handed=handed, unit=unit, now=now, policy=policy)
    # Audit of R23 (P2): a file another record also names is never changed. The search runs over every image field
    # of every company, so it is asked last and only of a photo the policy would act on: with the policy off (as
    # created) the storage panel never runs it.
    if decision.action != 'keep' and storefront_media.reference_count(
            storefront_media.managed_public_id(photo.image_url)) > 1:
        decision.action = 'keep'
        decision.reasons = ['shared_file']
    return decision


def _policy_decision(photo: UnitPhoto, decision: Decision, *, handed, unit, now, policy: Policy) -> Decision:
    """The company's policy applied to a photo nothing blocks."""
    # Removal: the company's term (a legal one prevails), the warranty over, the term passed.
    removal_reasons = []
    term = policy.term
    if term is None:
        removal_reasons.append('removal_off')
    else:
        decision.eligible_on = add_months(timezone.localtime(handed.left_at, policy.tz).date(), term)
        days = unit.warranty_days if unit.warranty_days is not None else policy.warranty_days
        if days is None:
            removal_reasons.append('warranty_unknown')
        elif now < handed.left_at + timedelta(days=days):
            removal_reasons.append('warranty_active')
        if timezone.localtime(now, policy.tz).date() < decision.eligible_on:
            removal_reasons.append('term_pending')
    if not removal_reasons:
        if not photo.is_primary:
            decision.action = 'purge'
            return decision
        if photo.retention_stage != UnitPhoto.STAGE_THUMBNAIL:
            decision.action = 'thumbnail'
            return decision
        decision.reasons = ['done']
        return decision

    if photo.retention_stage == UnitPhoto.STAGE_ORIGINAL:
        if policy.compact:
            decision.action = 'compact'
            decision.reasons = removal_reasons      # why it is compacted, not removed
            return decision
        removal_reasons.append('compact_off')
    else:
        removal_reasons.append('done')
    decision.reasons = removal_reasons
    return decision


def candidates(company=None):
    """The photos of sold used devices (the only ones the policy can ever act on)."""
    rows = (UnitPhoto.objects.filter(unit__status=StockUnit.Status.SOLD)
            .select_related('unit').order_by('company_id', 'unit_id', 'pk'))
    return rows.filter(company=company) if company is not None else rows


def plan(*, company=None, now=None) -> list[Decision]:
    """Every decision, without writing anything: the simulation."""
    now = now or timezone.now()
    policies: dict[int, Policy] = {}
    units: dict = {}
    out = []
    for photo in candidates(company):
        if photo.company_id not in policies:
            policies[photo.company_id] = policy_for(photo.company_id)
        out.append(decide(photo, now=now, policy=policies[photo.company_id], unit_cache=units))
    return out


def summarise(decisions) -> dict:
    """Per company: how many photos each action would take, and the reasons the others are kept."""
    summary: dict[str, dict] = {}
    for decision in decisions:
        row = summary.setdefault(str(decision.company_id), {'compact': 0, 'thumbnail': 0, 'purge': 0, 'keep': 0,
                                                            'reasons': {}})
        row[decision.action] += 1
        if decision.action == 'keep':
            for reason in decision.reasons:
                row['reasons'][reason] = row['reasons'].get(reason, 0) + 1
    return summary


@contextmanager
def retention_lock():
    if connection.vendor != 'postgresql':
        yield
        return
    with connection.cursor() as cursor:
        cursor.execute('SELECT pg_try_advisory_lock(%s, %s)', [LOCK_CLASS, LOCK_KEY])
        acquired = cursor.fetchone()[0]
    if not acquired:
        raise RetentionBusy('Otra pasada de fotos de seminuevos vendidos está en curso: ocupado. No se hizo nada.')
    try:
        yield
    finally:
        try:
            with connection.cursor() as cursor:
                cursor.execute('SELECT pg_advisory_unlock(%s, %s)', [LOCK_CLASS, LOCK_KEY])
        except Exception:  # noqa: BLE001 — closing the session releases it anyway
            logger.warning('No se pudo soltar el candado de las fotos de seminuevos vendidos.')


def _stored(photo) -> StorefrontImage | None:
    return StorefrontImage.objects.filter(public_id=storefront_media.managed_public_id(photo.image_url),
                                          company_id=photo.company_id).first()


def _reencode(photo, stored: StorefrontImage, *, edge: int, quality: int) -> StorefrontImage | None:
    """A smaller copy of the photo's file, with its provenance and verification; None when it would not be smaller."""
    with storage.open_stream(stored.storage_key) as handle:
        raw = handle.read()
    provenance = {'source_kind': stored.source_kind, 'license': stored.license, 'source_url': stored.source_url,
                  'attribution': stored.attribution, 'license_verified_by': stored.license_verified_by,
                  'license_verified_at': stored.license_verified_at}
    copy = storefront_media.store(company=photo.company, actor=None, raw=raw, audit=False, provenance=provenance,
                                  prefer_webp=True, quality=quality, max_edge=edge)
    # The file is written now; its row lives only if the photo's transaction commits (review of #529).
    _ON_ROLLBACK.append(copy.storage_key)
    if copy.byte_size >= stored.byte_size:
        key = copy.storage_key
        copy.delete()
        transaction.on_commit(lambda: storage.delete_quietly(key))
        return None
    return copy


def _event(run, photo, decision, action, *, before=None, after=None, detail=''):
    # `decision.photo_id`, not `photo.pk`: a removed row has lost its pk by now.
    return MediaRetentionEvent.objects.create(
        run=run, company_id=photo.company_id, unit_id=photo.unit_id, photo_id=decision.photo_id, view=photo.view,
        action=action, file_before=before.public_id if before else '', file_after=after.public_id if after else '',
        bytes_before=before.byte_size if before else 0, bytes_after=after.byte_size if after else 0,
        sold_at=decision.sold_at, eligible_on=decision.eligible_on, detail=detail[:300])


#: Files written inside the current photo's transaction: removed if it rolls back (their rows never existed).
_ON_ROLLBACK: list[str] = []


def _apply_one(run, photo_id, *, now, policies) -> str | None:
    """One photo, under its device's lock, decided again there. Returns the action taken (None = nothing)."""
    _ON_ROLLBACK.clear()
    try:
        return _apply_one_locked(run, photo_id, now=now, policies=policies)
    except Exception:
        for key in _ON_ROLLBACK:
            storage.delete_quietly(key)
        raise
    finally:
        _ON_ROLLBACK.clear()


def _apply_one_locked(run, photo_id, *, now, policies) -> str | None:
    with transaction.atomic():
        unit_id = UnitPhoto.objects.filter(pk=photo_id).values_list('unit_id', flat=True).first()
        if unit_id is None:
            return None
        StockUnit.objects.select_for_update(of=('self',)).filter(pk=unit_id).values_list('pk').first()
        photo = UnitPhoto.objects.select_for_update(of=('self',)).select_related('unit', 'company').filter(
            pk=photo_id).first()
        if photo is None:
            return None
        policy = policies.setdefault(photo.company_id, policy_for(photo.company_id))
        decision = decide(photo, now=now, policy=policy)
        if decision.action == 'keep':
            return None
        before = _stored(photo)
        if before is None:
            return None
        old_address = photo.image_url
        if decision.action == 'purge':
            photo.delete()
            storefront_media.release([old_address], company=photo.company, reason='used_photo_retention')
            _event(run, photo, decision, MediaRetentionEvent.ACTION_PURGED, before=before)
            action = 'purge'
        else:
            edge, quality = ((COMPACT_EDGE, COMPACT_QUALITY) if decision.action == 'compact'
                             else (THUMBNAIL_EDGE, THUMBNAIL_QUALITY))
            copy = _reencode(photo, before, edge=edge, quality=quality)
            photo.retention_stage = (UnitPhoto.STAGE_COMPACT if decision.action == 'compact'
                                     else UnitPhoto.STAGE_THUMBNAIL)
            fields = ['retention_stage']
            if copy is not None:
                if photo.original_byte_size is None:
                    photo.original_byte_size = before.byte_size
                photo.image_url, photo.width, photo.height = copy.url, copy.width, copy.height
                fields += ['original_byte_size', 'image_url', 'width', 'height']
            photo.save(update_fields=fields)
            if copy is not None:
                storefront_media.release([old_address], company=photo.company, reason='used_photo_retention')
            _event(run, photo, decision,
                   MediaRetentionEvent.ACTION_COMPACTED if decision.action == 'compact'
                   else MediaRetentionEvent.ACTION_THUMBNAIL,
                   before=before, after=copy or before, detail='' if copy else 'sin ahorro: se conserva el archivo')
            action = decision.action
        AdminAuditLog.log(actor=None, action=f'used_unit_photo_{action}', target_type='unit_photo', target_id=photo_id,
                          metadata={'unit_id': photo.unit_id, 'run_id': run.pk, 'view': photo.view},
                          company=photo.company)
        return action


def run(*, apply: bool = False, company=None, now=None) -> dict:
    """
    The pass. Simulation (nothing written) unless `apply`. Returns the per-company summary of the decisions made at the
    start; with `apply`, also `done` (what was actually done) and `errors`.
    """
    now = now or timezone.now()
    with retention_lock():
        decisions = plan(company=company, now=now)
        summary = summarise(decisions)
        if not apply:
            return {'summary': summary}
        record = MediaRetentionRun.objects.create(started_at=now, summary=summary)
        done: dict[str, int] = {}
        errors = 0
        policies: dict[int, Policy] = {}
        for decision in decisions:
            if decision.action == 'keep':
                continue
            try:
                action = _apply_one(record, decision.photo_id, now=now, policies=policies)
            except Exception as exc:  # noqa: BLE001 — one photo never stops the pass; it is recorded and retried
                errors += 1
                logger.exception('Fotos de seminuevos vendidos: falló la foto %s', decision.photo_id)
                MediaRetentionEvent.objects.create(
                    run=record, company_id=decision.company_id, unit_id=decision.unit_id,
                    photo_id=decision.photo_id, action=MediaRetentionEvent.ACTION_ERROR,
                    detail=type(exc).__name__[:300], sold_at=decision.sold_at, eligible_on=decision.eligible_on)
                continue
            if action:
                done[action] = done.get(action, 0) + 1
        record.finished_at = timezone.now()
        record.error = f'{errors} foto(s) con error' if errors else ''
        record.save(update_fields=['finished_at', 'error'])
        return {'summary': summary, 'done': done, 'errors': errors, 'run_id': record.pk}


# ---------------------------------------------------------------------------
# Holds (check 6)
# ---------------------------------------------------------------------------

def _hold_actor(actor, unit):
    from .tenancy import has_capability

    if actor is None or not has_capability(actor, unit.company, CAP_UNIT_EVIDENCE_HOLD):
        raise UnitHoldError('No tienes permiso para retener las fotos de un equipo.', status=403)


def _clean(text: str, label: str) -> str:
    if text is not None and not isinstance(text, str):
        raise UnitHoldError('El motivo debe ser un texto.')
    text = (text or '').strip()
    if not text:
        raise UnitHoldError(f'Escribe el motivo de la {label}.')
    if len(text) > 300:
        raise UnitHoldError('El motivo admite hasta 300 caracteres.')
    return text


def hold(*, actor, unit, kind: str, reason: str, request=None) -> UnitEvidenceHold:
    _hold_actor(actor, unit)
    if not isinstance(kind, str) or kind not in dict(UnitEvidenceHold.KIND_CHOICES):
        raise UnitHoldError('Elige el tipo de retención.')
    reason = _clean(reason, 'retención')
    with transaction.atomic():
        locked = StockUnit.objects.select_for_update(of=('self',)).select_related('company').get(pk=unit.pk)
        if held(locked):
            raise UnitHoldError('El equipo ya tiene una retención activa.', status=409)
        row = UnitEvidenceHold.objects.create(company=locked.company, unit=locked, kind=kind, reason=reason,
                                              placed_by=actor)
        AdminAuditLog.log(actor=actor, action='unit_evidence_hold_set', target_type='stock_unit', target_id=locked.pk,
                          metadata={'kind': kind, 'hold_id': row.pk}, request=request, company=locked.company)
    return row


def release(*, actor, unit, reason: str, request=None) -> UnitEvidenceHold:
    _hold_actor(actor, unit)
    reason = _clean(reason, 'liberación')
    with transaction.atomic():
        locked = StockUnit.objects.select_for_update(of=('self',)).select_related('company').get(pk=unit.pk)
        row = UnitEvidenceHold.objects.select_for_update().filter(unit=locked, released_at__isnull=True).first()
        if row is None:
            raise UnitHoldError('El equipo no tiene una retención activa.', status=409)
        row.released_at, row.released_by, row.release_reason = timezone.now(), actor, reason
        row.save(update_fields=['released_at', 'released_by', 'release_reason'])
        AdminAuditLog.log(actor=actor, action='unit_evidence_hold_released', target_type='stock_unit',
                          target_id=locked.pk, metadata={'kind': row.kind, 'hold_id': row.pk}, request=request,
                          company=locked.company)
    return row
