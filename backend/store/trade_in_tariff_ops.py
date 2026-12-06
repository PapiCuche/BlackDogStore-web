"""
TRADE-IN V2 · slice D1 — operations on the company's reception tariff (docs/adr-trade-in-v2-cotizador.md §3.1, §5.1).

Base prices are per COMPANY (owner's decision, 2026-12-05): every branch reads the same tariff.

  * BULK % CHANGE: on an EXPLICIT basis (the version in force today, or the latest approved one), of the fields
    named (base, maximum), rounded as told (step and mode). It is a batch like an Excel file: a preview that writes
    nothing of the tariff, then an all-or-nothing apply that only PROPOSES versions through the tariff's own approval
    (`trade_in_tariff_io._check_row` and `apply`): a rise above the company's tolerance waits for an approver, a cut is
    approved by the policy, and a tariff that moved after the preview is `preview_stale`.
  * DUPLICATE THE TARIFF: the same amounts with a new validity, as a new draft batch, through the same flow.
  * DUPLICATE ONE DEVICE into another configuration: a new entry whose first price (copied) waits for an approver.
  * DEACTIVATE devices the company no longer buys, together, with a reason (each one audited, all or nothing).

Nothing here buys, pays, credits or moves stock.
"""
from __future__ import annotations

import hashlib
import json
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from . import trade_in_tariff as tariff
from . import trade_in_tariff_io as tariff_io
from .models import AdminAuditLog, TradeInTariffEntry, TradeInTariffImport, TradeInTariffVersion

TariffError = tariff.TariffError

BASIS_IN_FORCE = 'in_force'
BASIS_LATEST = 'latest_approved'
BASES = (BASIS_IN_FORCE, BASIS_LATEST)
FIELDS = {'base': 'base_reception_value', 'max': 'max_reception_value'}
MODES = {'half_up': ROUND_HALF_UP, 'down': ROUND_FLOOR, 'up': ROUND_CEILING}
MIN_PERCENT, MAX_PERCENT = Decimal('-90'), Decimal('200')
MAX_STEP = Decimal('10000')
MAX_ENTRIES = 500
CENT = Decimal('0.01')


def _entries(company, raw) -> list[TradeInTariffEntry]:
    if not isinstance(raw, list) or not raw:
        raise TariffError('Elige los equipos del tarifario.', field='entries')
    if len(raw) > MAX_ENTRIES:
        raise TariffError(f'Hasta {MAX_ENTRIES} equipos por vez.', field='entries')
    try:
        ids = sorted({int(value) for value in raw})
    except (TypeError, ValueError):
        raise TariffError('Lista de equipos no válida.', field='entries') from None
    found = list(TradeInTariffEntry.objects.filter(company=company, pk__in=ids).order_by('brand', 'model_name', 'pk'))
    if len(found) != len(ids):
        raise TariffError('No encontrado.', code='not_found', field='entries')
    return found


def _decimal(raw, field, label, *, required=False, low=None, high=None, positive=False):
    text = str(raw if raw is not None else '').strip().replace(',', '.')
    if not text:
        if required:
            raise TariffError(f'Indica {label}.', code='required', field=field)
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise TariffError(f'{label.capitalize()} no es un número.', field=field) from None
    if not value.is_finite() or (low is not None and value < low) or (high is not None and value > high) \
            or (positive and value <= 0):
        raise TariffError(f'{label.capitalize()} está fuera de rango.', field=field)
    return value


def round_amount(amount: Decimal, step: Decimal | None, mode: str) -> Decimal:
    """`amount` to the step (0.01 when there is none), in the mode asked: half up, down or up."""
    rounding = MODES[mode]
    if step:
        return ((amount / step).quantize(Decimal('1'), rounding=rounding) * step).quantize(CENT)
    return amount.quantize(CENT, rounding=rounding)


def _reference(entry, basis, today):
    return tariff.effective_version(entry, on=today) if basis == BASIS_IN_FORCE else tariff.latest_approved(entry)


def _clean(data, kind) -> dict:
    basis = str(data.get('basis') or '').strip()
    if basis not in BASES:
        raise TariffError('Indica sobre qué precio se calcula: el vigente hoy o el último aprobado.',
                          code='required', field='basis')
    reason = ' '.join(str(data.get('reason') or '').split())
    if not reason or len(reason) > tariff.MAX_REASON:
        raise TariffError('Indica el motivo (hasta 300 caracteres).', code='required', field='reason')
    params = {'basis': basis, 'reason': reason, 'valid_from': str(data.get('valid_from') or '').strip(),
              'valid_until': str(data.get('valid_until') or '').strip()}
    if kind == TradeInTariffImport.KIND_COPY:
        if not params['valid_from']:
            raise TariffError('Un duplicado lleva su propia vigencia: indica desde cuándo.', code='required',
                              field='valid_from')
        return {**params, 'fields': [], 'percent': '0', 'rounding_step': None, 'rounding_mode': 'half_up'}
    fields = data.get('fields')
    if not isinstance(fields, list) or not fields or any(f not in FIELDS for f in fields):
        raise TariffError('Elige qué cambia: el valor base, el máximo o los dos.', field='fields')
    percent = _decimal(data.get('percent'), 'percent', 'el porcentaje', required=True, low=MIN_PERCENT,
                       high=MAX_PERCENT)
    step = _decimal(data.get('rounding_step'), 'rounding_step', 'el redondeo', positive=True, high=MAX_STEP)
    # Whole cents only, from 0.01 (review of #511): a finer step double-rounds (mode «up» could end lower) and an
    # exponent like 1e-30 cannot be quantized.
    if step is not None and (step < CENT or step != step.quantize(CENT)):
        raise TariffError('El redondeo es un importe en céntimos: de 0.01 a 10 000, con dos decimales como máximo.',
                          field='rounding_step')
    mode = str(data.get('rounding_mode') or 'half_up').strip()
    if mode not in MODES:
        raise TariffError('Redondeo no reconocido (half_up, down o up).', field='rounding_mode')
    return {**params, 'fields': sorted(set(fields)), 'percent': str(percent),
            'rounding_step': None if step is None else str(step), 'rounding_mode': mode}


def _row_data(entry, reference, params) -> dict:
    """The row as the Excel import reads it: the device's words and the new terms, all as text."""
    factor = Decimal('1') + Decimal(params['percent']) / Decimal('100')
    step = Decimal(params['rounding_step']) if params['rounding_step'] else None
    changed = {FIELDS[name] for name in params['fields']}
    data = {field: getattr(entry, field) for field in tariff.IDENTITY_FIELDS}
    for field in tariff.MONEY_FIELDS:
        value = getattr(reference, field)
        if value is not None and field in changed:
            value = round_amount(value * factor, step, params['rounding_mode'])
            if value <= 0:
                # A price of nothing is not a price (review of #511): the row says so, nothing is proposed.
                raise TariffError(f'El resultado de «{tariff.MONEY_LABELS[field]}» queda en {value}: revisa el '
                                  'porcentaje o el redondeo.', code='not_positive', field=field)
        data[field] = '' if value is None else str(value)
    data.update(valid_from=params['valid_from'], valid_until=params['valid_until'], reason=params['reason'])
    return data


def preview(*, actor, company, data, kind, request=None) -> TradeInTariffImport:
    """Stage what a bulk change (or a duplicate) would propose, row by row. Writes nothing of the tariff."""
    tariff._require(actor, company, tariff.CAP_MANAGE, 'No tienes permiso para editar el tarifario de parte de pago.')
    entries = _entries(company, data.get('entries'))
    params = _clean(data, kind)
    today = tariff.company_today(company)
    policy = tariff.policy_of(company)
    seen: dict[str, int] = {}
    staged = []
    counts = {tariff_io.ACTION_CREATE: 0, tariff_io.ACTION_UPDATE: 0, tariff_io.ACTION_UNCHANGED: 0,
              tariff_io.ACTION_ERROR: 0, 'needs_approval': 0}
    for number, entry in enumerate(entries, start=1):
        reference = _reference(entry, params['basis'], today)
        try:
            if reference is None:
                raise TariffError('Este equipo no tiene un precio aprobado sobre el que calcular.', code='no_price')
            outcome = tariff_io._check_row(company, _row_data(entry, reference, params), today=today, policy=policy,
                                           seen=seen, row_number=number)
            outcome['basis_version'] = reference.pk
        except TariffError as exc:
            outcome = {'action': tariff_io.ACTION_ERROR, 'error': str(exc), 'field': exc.field, 'code': exc.code}
        outcome.update(row=number, entry=entry.pk,
                       device=' '.join(p for p in (entry.brand, entry.model_name, entry.capacity, entry.sim,
                                                   entry.region) if p))
        counts[outcome['action']] += 1
        if outcome['action'] in (tariff_io.ACTION_CREATE, tariff_io.ACTION_UPDATE) and outcome.get('reasons'):
            counts['needs_approval'] += 1
        staged.append(outcome)
    stored = {**params, 'entries': [entry.pk for entry in entries]}
    batch = TradeInTariffImport.objects.create(
        company=company, kind=kind, params=stored, rows=staged, summary=counts,
        file_sha256=hashlib.sha256(json.dumps(stored, sort_keys=True).encode()).hexdigest(),
        created_by=actor if getattr(actor, 'is_authenticated', False) else None)
    AdminAuditLog.log(actor=actor, action='trade_in_tariff_bulk_previewed', target_type='trade_in_tariff_import',
                      target_id=batch.pk, metadata={'company_id': company.pk, 'import_id': batch.pk, 'kind': kind,
                                                    'basis': params['basis'], 'fields': params['fields'],
                                                    'percent': params['percent'], **counts},
                      request=request, company=company)
    return batch


def copy_entry(*, actor, company, entry, data, request=None):
    """One device into another configuration: a NEW entry whose first price (the reference's, copied) waits for an
    approver. (entry, version)."""
    tariff._require(actor, company, tariff.CAP_MANAGE, 'No tienes permiso para editar el tarifario de parte de pago.')
    if entry.company_id != company.pk:
        raise TariffError('No encontrado.', code='not_found')
    reference = tariff.latest_approved(entry)
    if reference is None:
        raise TariffError('Este equipo no tiene un precio aprobado que copiar.', code='no_price')
    words = {field: data[field] if field in data else getattr(entry, field) for field in tariff.IDENTITY_FIELDS}
    terms = {field: '' if getattr(reference, field) is None else str(getattr(reference, field))
             for field in tariff.MONEY_FIELDS}
    return tariff.create_entry(
        actor=actor, company=company, request=request, source=TradeInTariffVersion.SOURCE_COPY,
        data={**words, **terms, 'product_model': entry.product_model_id,
              'valid_from': str(data.get('valid_from') or ''), 'valid_until': str(data.get('valid_until') or ''),
              'reason': data.get('reason') or ''})


def deactivate_many(*, actor, company, data, request=None) -> dict:
    """Devices the company no longer buys leave the tariff together, with one reason; all or nothing."""
    tariff._require(actor, company, tariff.CAP_MANAGE, 'No tienes permiso para editar el tarifario de parte de pago.')
    reason = ' '.join(str(data.get('reason') or '').split())
    if not reason:
        raise TariffError('Indica por qué se desactivan.', code='reason_required', field='reason')
    entries = _entries(company, data.get('entries'))
    with transaction.atomic():
        for entry in entries:
            tariff.deactivate_entry(actor=actor, company=company, entry=entry, reason=reason, request=request)
        AdminAuditLog.log(actor=actor, action='trade_in_tariff_bulk_deactivated', target_type='trade_in_tariff',
                          target_id=company.pk, metadata={'company_id': company.pk, 'entries': [e.pk for e in entries],
                                                          'reason': reason}, request=request, company=company)
    return {'deactivated': len(entries)}
