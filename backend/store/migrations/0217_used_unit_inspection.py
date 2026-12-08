"""
USED-INTAKE-01, the per-device inspection of a used device, part by part — five `StockUnit` columns:

  * `screen_state`, `biometrics_state` (Face ID / Touch ID), `cameras_state` — the trade-in assessment's closed
    vocabulary of a technical check (works, detail, not_working, replaced, not_verified, not_applicable);
  * `repairs` (none, repaired, not_verified) and `repairs_detail` (which ones, staff only).

'' is «por inspeccionar» on every column; a CHECK holds each vocabulary. Staff only: no public payload carries them.

Additive and rollback-compatible: every column has `default=''` and `db_default=''`, so the code before 0217 (R23)
keeps inserting units on the new schema, and every existing row reads «por inspeccionar». Its reverse drops what
somebody inspected: this node's guard refuses it while any device carries a reading (roll back the code alone
instead: the version before ignores the columns), then the chain copied from 0216 in its order, each naming this node
(test_migration_reverse_guards).
"""
from django.db import migrations, models


def refuse_reverse_with_unit_inspection(apps, schema_editor):
    """This node: the reverse drops what somebody read of each part of a used device."""
    from django.db.models import Q

    StockUnit = apps.get_model('store', 'StockUnit')
    held = StockUnit.objects.filter(
        ~Q(screen_state='') | ~Q(biometrics_state='') | ~Q(cameras_state='') | ~Q(repairs='')
        | ~Q(repairs_detail='')).count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} equipo(s) con la inspección por partes registrada (pantalla, Face ID / Touch ID, '
            'cámaras o reparaciones); la reversa la perdería. Vuelva atrás sólo con el código (la versión anterior '
            'ignora las columnas).')


def refuse_reverse_with_decision_channels(apps, schema_editor):
    """This node: the reverse drops the channel of each answer and the colour and legend frozen on each paper."""
    from django.db.models import Q

    TradeInQuote = apps.get_model('store', 'TradeInQuote')
    held = TradeInQuote.objects.filter(~Q(decision_channel='') | ~Q(device_colour='') | ~Q(legend_text='')).count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} cotización(es) de recepción con el canal de la respuesta, el color o la leyenda '
            'congelados; la reversa los perdería y cambiaría sus reimpresiones. Vuelva atrás sólo con el código (la '
            'versión anterior ignora las columnas).')


def refuse_reverse_with_unit_holds(apps, schema_editor):
    """This node: an active hold, or a photo already compacted or removed, is a record the reverse would lose."""
    Hold = apps.get_model('store', 'UnitEvidenceHold')
    Event = apps.get_model('store', 'MediaRetentionEvent')
    holds, events = Hold.objects.filter(released_at__isnull=True).count(), Event.objects.count()
    if holds or events:
        raise RuntimeError(
            f'0217: hay {holds} retención(es) activas de fotos de equipos y {events} registro(s) de la política de '
            'fotos de seminuevos vendidos; la reversa los perdería. Vuelva atrás sólo con el código (la versión '
            'anterior ignora columnas y tablas) y no programe `retain_used_unit_photos` con ella.')


def refuse_reverse_with_evidence_holds(apps, schema_editor):
    """This node: an active hold is the only record that a device was received or a case is in dispute."""
    TradeInAssessment = apps.get_model('store', 'TradeInAssessment')
    held = TradeInAssessment.objects.filter(evidence_hold=True).count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} evaluación(es) de parte de pago con retención de evidencia activa; la reversa la '
            'perdería y la purga podría borrar sus fotos. Vuelva atrás sólo con el código (la versión anterior ignora '
            'las columnas, pero su purga NO respeta la retención: no la programe) o libere antes cada retención '
            '(`hold_trade_in_evidence --release`).')


def refuse_reverse_with_photos(apps, schema_editor):
    """Reverse guard of the chain (0212), asked here before this node drops anything: see 0212_trade_in_photos."""
    TradeInAssessmentPhoto = apps.get_model('store', 'TradeInAssessmentPhoto')
    held = TradeInAssessmentPhoto.objects.count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} foto(s) de evaluaciones de parte de pago. Vuelva atrás sólo con el código (la versión '
            'anterior ignora la tabla) o purgue antes sus objetos (`purge_trade_in_photos`).')


def refuse_reverse_with_void_lines(apps, schema_editor):
    """Reverse guard: the old single index cannot hold a boleta that is both informed and voided."""
    Line = apps.get_model('store', 'FiscalDailySummaryDocument')
    held = Line.objects.filter(superseded=False, condition_code='3').count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} línea(s) vivas de baja de boletas (estado 3) en resúmenes diarios; el índice anterior '
            'no las admite. Vuelva atrás sólo con el código (la versión anterior ignora la columna y no escribe el '
            'estado 3).')


def refuse_reverse_with_annulments(apps, schema_editor):
    """Reverse guard: dropping the tables loses who asked to annul what, the decision and its steps."""
    Request = apps.get_model('store', 'FiscalAnnulmentRequest')
    held = Request.objects.count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} solicitud(es) de anulación o ajuste registradas; la reversa perdería quién las pidió, '
            'la decisión y su historial. Vuelva atrás sólo con el código (la versión anterior ignora las tablas).')


def refuse_reverse_with_copies(apps, schema_editor):
    """Reverse guard: dropping the table loses the record of which documents were copied, and when."""
    Delivery = apps.get_model('store', 'FiscalDocumentMailDelivery')
    held = Delivery.objects.count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} copia(s) de comprobantes por correo registradas; la reversa las perdería y '
            'borraría el correo de copia configurado. Vuelva atrás sólo con el código (la versión anterior ignora '
            'la columna y la tabla).')


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard of the chain (0202), asked here before this node drops anything: see 0202."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
            'append-only y se perderían: vuelva atrás sólo con el código (la versión anterior ignora las tablas) '
            'o expórtelas antes (docs/adr-fiscal-1033-review.md §6).')


def refuse_reverse_with_discarded_cdrs(apps, schema_editor):
    """Reverse guard of the chain (0200), asked here before this node drops anything: see 0200_fiscal_submission_unknown."""
    from django.db.models import Q

    FiscalSubmissionAttempt = apps.get_model('store', 'FiscalSubmissionAttempt')
    kept = FiscalSubmissionAttempt.objects.filter(
        Q(discarded_cdr__isnull=False) | ~Q(discarded_cdr_sha256='')).count()
    if kept:
        raise RuntimeError(
            f'0217: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0217: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0217: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0217: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


class Migration(migrations.Migration):

    dependencies = [
        ('store', '0216_trade_in_ticket'),
    ]

    operations = [
        migrations.AddField(
            model_name='stockunit',
            name='biometrics_state',
            field=models.CharField(blank=True, choices=[('works', 'Funciona'), ('detail', 'Con detalle'), ('not_working', 'No funciona'), ('replaced', 'Reemplazado'), ('not_verified', 'Sin verificar'), ('not_applicable', 'No aplica')], db_default='', default='', max_length=16),
        ),
        migrations.AddField(
            model_name='stockunit',
            name='cameras_state',
            field=models.CharField(blank=True, choices=[('works', 'Funciona'), ('detail', 'Con detalle'), ('not_working', 'No funciona'), ('replaced', 'Reemplazado'), ('not_verified', 'Sin verificar'), ('not_applicable', 'No aplica')], db_default='', default='', max_length=16),
        ),
        migrations.AddField(
            model_name='stockunit',
            name='repairs',
            field=models.CharField(blank=True, choices=[('none', 'Sin reparaciones'), ('repaired', 'Con reparaciones'), ('not_verified', 'Sin verificar')], db_default='', default='', max_length=16),
        ),
        migrations.AddField(
            model_name='stockunit',
            name='repairs_detail',
            field=models.CharField(blank=True, db_default='', default='', max_length=300),
        ),
        migrations.AddField(
            model_name='stockunit',
            name='screen_state',
            field=models.CharField(blank=True, choices=[('works', 'Funciona'), ('detail', 'Con detalle'), ('not_working', 'No funciona'), ('replaced', 'Reemplazado'), ('not_verified', 'Sin verificar'), ('not_applicable', 'No aplica')], db_default='', default='', max_length=16),
        ),
        migrations.AddConstraint(
            model_name='stockunit',
            constraint=models.CheckConstraint(condition=models.Q(('screen_state__in', ['', 'works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable'])), name='stock_unit_screen_state_valid'),
        ),
        migrations.AddConstraint(
            model_name='stockunit',
            constraint=models.CheckConstraint(condition=models.Q(('biometrics_state__in', ['', 'works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable'])), name='stock_unit_biometrics_state_valid'),
        ),
        migrations.AddConstraint(
            model_name='stockunit',
            constraint=models.CheckConstraint(condition=models.Q(('cameras_state__in', ['', 'works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable'])), name='stock_unit_cameras_state_valid'),
        ),
        migrations.AddConstraint(
            model_name='stockunit',
            constraint=models.CheckConstraint(condition=models.Q(('repairs__in', ['', 'none', 'repaired', 'not_verified'])), name='stock_unit_repairs_valid'),
        ),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_unit_inspection),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_decision_channels),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_unit_holds),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_evidence_holds),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_photos),
        # The fiscal chain (0209, 0205, 0203, 0202, 0200, 0201), in 0209's order: on reverse they run before
        # anything is undone here.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_void_lines),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_annulments),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_copies),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_reviews),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_discarded_cdrs),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_fiscal_credentials),
        # Second to last.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_trade_in_tickets),
        # Last: on reverse it runs FIRST, before anything is undone.
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_quote_tickets),
    ]
