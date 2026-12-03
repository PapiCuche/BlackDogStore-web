"""
SUNAT G5 (docs/sunat-estado-2026-11.md) — an uncertain invoice send gets its own status, and a discarded CDR is
kept on its attempt.

Schema, all additive:
- `FiscalDocument.status` gains the choice `submission_unknown`. Choices only: no SQL.
- `FiscalSubmissionAttempt.discarded_cdr` (bytea, NULL) and `discarded_cdr_sha256` (`db_default` '', so the previous
  release keeps inserting attempts), with a CHECK bounding the bytes to 256 KiB.

NO DATA FORWARD (review of #467). The previous release cannot read `submission_unknown`: its accounting maps the
status with `DOCUMENT_STATUS[document.status]` and no fallback (a KeyError, HTTP 500, on the accounting views), and
its `fiscal_preflight` only looks at `submission_error` (the row would vanish from the gate). It keeps serving
between `migrate` and the switch of the containers, so this node writes no such row. A document the previous release
left in `submission_error` whose last attempt was uncertain stays as it is: this release reads the doubt from that
attempt (`submission_uncertainty`), turns it into the status the moment somebody asks to send, and
`manage.py fiscal_submission_unknown --mark --apply`, run AFTER the switch, does it for every row at once.

Until `--mark` runs, such a legacy row still reads «Error de envío: se reintenta el mismo documento» in the
accounting views, although a send refuses it (and turns it `submission_unknown`).

ROLLBACK (docs/despliegue-produccion.md §6.1.3h). The previous release reads a `submission_error` row's doubt from
its last attempt (FISCAL-PROD-02, already in production), but cannot read `submission_unknown`, which this release
writes. So:
- code-only (the normal way back), in this order: (1) stop this release's backend, so it writes no new
  `submission_unknown`; (2) run `manage.py fiscal_submission_unknown --unmark --apply` as a one-off with THIS
  release's image (or the equivalent `UPDATE store_fiscaldocument SET status='submission_error' WHERE
  status='submission_unknown'`): every `submission_unknown` → `submission_error`, the doubt stays readable from the
  last attempt; (3) start the previous release. It ignores the two columns. Skipped, the previous release answers
  HTTP 500 on its accounting views for such a row and its preflight does not see it; it still never transmits it
  again (it reads the doubt from the last attempt).
- schema too (`migrate store 0199_trade_in_quote_print`): the reverse of this node does the same `--unmark` itself,
  but refuses first while any discarded CDR (its bytes or only its hash) is kept, since the columns would be dropped.
  Like every node since 0189 it runs the quote-ticket guard first and, like every node since
  0199_trade_in_quote_print, the trade-in-ticket guard right after it.
In production, run with `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'`.

Numbered 0200 (first written as 0199, renumbered when 0199_trade_in_quote_print reached master first): it depends on
that node so the store graph keeps exactly one leaf.
"""

import django.db.models.functions.text
import django.db.models.lookups
from django.db import migrations, models

#: Frozen copies: a migration does not import the code that will change after it.
SUBMISSION_ERROR = 'submission_error'
SUBMISSION_UNKNOWN = 'submission_unknown'


def unmark_uncertain(apps, schema_editor):
    """Reverse only: hand every `submission_unknown` back as the `submission_error` the previous release reads."""
    FiscalDocument = apps.get_model('store', 'FiscalDocument')
    FiscalDocument.objects.filter(status=SUBMISSION_UNKNOWN).update(status=SUBMISSION_ERROR)


def refuse_reverse_with_discarded_cdrs(apps, schema_editor):
    """Reverse guard: dropping the columns would lose every CDR kept as evidence, its bytes or (when it was over
    the bound) only its hash."""
    from django.db.models import Q

    FiscalSubmissionAttempt = apps.get_model('store', 'FiscalSubmissionAttempt')
    kept = FiscalSubmissionAttempt.objects.filter(
        Q(discarded_cdr__isnull=False) | ~Q(discarded_cdr_sha256='')).count()
    if kept:
        raise RuntimeError(
            f'0200: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt. '
            f'Vuelva atrás sólo con el código (antes, manage.py fiscal_submission_unknown --unmark --apply; la '
            f'versión anterior ignora las columnas) o expórtelos antes.')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard: `_v2` refuses any `trade_in_quote_ticket` row. Every node from 0199_trade_in_quote_print to the
    leaf carries this second to last (before the quote-ticket guard), so a reverse refuses before anything is undone."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0200: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard: the pre-0189 print-job check refuses any `sales_quote_ticket` row, so going back with one
    would stop halfway (rehearsal R13). Every node from 0189 to the leaf carries it LAST, so a reverse from ANY
    of them refuses before anything is undone. A future node after 0200 must carry it too."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0200: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0199_trade_in_quote_print'),
    ]

    operations = [
        migrations.AlterField(
            model_name='fiscaldocument',
            name='status',
            field=models.CharField(choices=[('pending', 'Pendiente de generar'), ('generated', 'XML generado'), ('signed', 'Firmado'), ('submitted', 'Enviado'), ('accepted', 'Aceptado por SUNAT'), ('accepted_observed', 'Aceptado con observaciones'), ('rejected', 'Rechazado por SUNAT'), ('submission_error', 'Error de envío'), ('submission_unknown', 'Envío con resultado incierto')], db_index=True, default='pending', max_length=24),
        ),
        migrations.AddField(
            model_name='fiscalsubmissionattempt',
            name='discarded_cdr',
            field=models.BinaryField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='fiscalsubmissionattempt',
            name='discarded_cdr_sha256',
            field=models.CharField(blank=True, db_default='', default='', max_length=64),
        ),
        migrations.AddConstraint(
            model_name='fiscalsubmissionattempt',
            constraint=models.CheckConstraint(condition=django.db.models.lookups.LessThanOrEqual(django.db.models.functions.text.Length('discarded_cdr'), 262144), name='fiscal_attempt_discarded_cdr_bounded'),
        ),
        # No data forward: the previous release still serves until the switch. Reverse: hand the rows back.
        migrations.RunPython(migrations.RunPython.noop, unmark_uncertain),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        # Second to last: on reverse it runs right after the quote-ticket guard, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        # Last: on reverse it runs FIRST, before any data is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]
