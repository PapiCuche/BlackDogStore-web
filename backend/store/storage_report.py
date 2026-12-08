"""
MEDIA-OPT-01 · E (docs/adr-media-retention.md §5) — Configuración › Almacenamiento: what a company's pictures take,
what the sold-device photo policy saved and would do now, and its last pass. Read-only: the «simulation» is
`used_photo_retention.plan`, which writes nothing. Only the company of the request: every figure is filtered by it.
"""
from __future__ import annotations

from django.db.models import Count, F, Q, Sum

from . import used_photo_retention as retention
from .models import (
    MediaRetentionEvent, MediaRetentionRun, RepairEvidence, StorefrontImage, TradeInAssessmentPhoto, UnitPhoto,
)

_SAVING_ACTIONS = (MediaRetentionEvent.ACTION_COMPACTED, MediaRetentionEvent.ACTION_THUMBNAIL,
                   MediaRetentionEvent.ACTION_PURGED)


def _total(rows, field='byte_size') -> dict:
    found = rows.aggregate(count=Count('pk'), bytes=Sum(field))
    return {'count': found['count'] or 0, 'bytes': found['bytes'] or 0}


def report(company) -> dict:
    events = MediaRetentionEvent.objects.filter(company=company)
    saved = events.filter(action__in=_SAVING_ACTIONS).aggregate(
        bytes=Sum(F('bytes_before') - F('bytes_after')))['bytes'] or 0
    summary = retention.summarise(retention.plan(company=company)).get(str(company.pk), {})
    reasons = summary.get('reasons', {})
    last = MediaRetentionRun.objects.filter(Q(summary__has_key=str(company.pk)) | Q(events__company=company)) \
        .distinct().order_by('-started_at', '-pk').first()
    last_events = events.filter(run=last) if last else events.none()
    policy = retention.policy_for(company.pk)
    return {
        'storage': {
            'commercial': _total(StorefrontImage.objects.filter(company=company)),
            'evidence': {
                'service': _total(RepairEvidence.objects.filter(company=company)),
                'trade_in': _total(TradeInAssessmentPhoto.objects.filter(company=company, purged_at__isnull=True)),
            },
        },
        'optimised': {
            'photos': UnitPhoto.objects.filter(company=company).exclude(
                retention_stage=UnitPhoto.STAGE_ORIGINAL).count(),
            'bytes_saved': max(0, saved),
        },
        'policy': {
            'compact_after_sale': policy.compact,
            'retention_months': policy.months,
            'legal_retention_months': policy.legal_months,
            'used_warranty_days': policy.warranty_days,
        },
        'simulation': {
            'compact': summary.get('compact', 0),
            'thumbnail': summary.get('thumbnail', 0),
            'purge': summary.get('purge', 0),
            'kept': summary.get('keep', 0),
            'kept_by_reason': [{'code': code, 'label': retention.REASONS.get(code, code), 'count': n}
                               for code, n in sorted(reasons.items(), key=lambda item: (-item[1], item[0]))],
        },
        'last_run': None if last is None else {
            'started_at': last.started_at,
            'finished_at': last.finished_at,
            'done': {row['action']: row['n'] for row in last_events.values('action').annotate(n=Count('pk'))
                     if row['action'] != MediaRetentionEvent.ACTION_ERROR},
            'errors': last_events.filter(action=MediaRetentionEvent.ACTION_ERROR).count(),
            'bytes_freed': max(0, last_events.filter(action__in=_SAVING_ACTIONS).aggregate(
                bytes=Sum(F('bytes_before') - F('bytes_after')))['bytes'] or 0),
        },
        'recent_errors': [
            {'at': row.created_at, 'photo_id': row.photo_id, 'detail': row.detail}
            for row in events.filter(action=MediaRetentionEvent.ACTION_ERROR).order_by('-created_at', '-pk')[:5]
        ],
    }
