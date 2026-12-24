"""
POS-CUSTOM-01 (docs/adr-pos-custom-lines.md) — custom lines at the till.

Columns with `db_default`: the previous release keeps inserting lines while this migrates and every line it
writes is a catalogue line. The partial unique index of a catalogue line is rebuilt with one more condition, so
several custom lines can share their company's system product.

THE CAPABILITY `sales.pos.custom_lines` is an EXPLICIT grant (`capabilities.EXPLICIT_GRANT_CODES`): no preset holds
it. FRESH-INSTALL REPAIR, as 0213/0215 do: 0061 builds the seeded `Administrador` from the LIVE catalogue; `strip`
undoes that only on a database nobody works in yet (no `Membership`). Its reverse is a no-op.

THE WAY BACK is code only, keeping 0218, and only once `check_custom_line_rollback` answers 0 (no unsigned receipt of
a custom sale, no role with the capability): this node's guard refuses the reverse while any custom line exists
(the old unique index would meet two lines of one system product), then the chain copied from 0217 in its order,
each naming this node (test_migration_reverse_guards).
"""

from django.db import migrations, models


CODE = 'sales.pos.custom_lines'
ADMIN_SLUG = 'administrador'


def strip(apps, schema_editor):
    """A fresh install's seeded Administrador loses the code 0061 gave it by reading the live catalogue."""
    CompanyRole = apps.get_model('store', 'CompanyRole')
    Membership = apps.get_model('store', 'Membership')

    if Membership.objects.exists():
        return
    stripped = 0
    for role in CompanyRole.objects.filter(slug=ADMIN_SLUG).iterator():
        held = frozenset(role.capabilities or [])
        if CODE not in held:
            continue
        role.capabilities = sorted(held - {CODE})
        role.save(update_fields=['capabilities', 'updated_at'])
        stripped += 1
    if stripped:
        print(f'\n  POS-CUSTOM-01 — {stripped} rol(es) de instalación nueva sin «Vender productos o servicios '
              'personalizados»')


def refuse_reverse_with_custom_lines(apps, schema_editor):
    """This node: a custom line points at its company's system product; the old index refuses two of them."""
    from django.db.models import Q

    OrderItem = apps.get_model('store', 'OrderItem')
    Product = apps.get_model('store', 'Product')
    lines = OrderItem.objects.filter(~Q(line_kind='catalog')).count()
    system = Product.objects.filter(~Q(system_role='')).count()
    if lines or system:
        raise RuntimeError(
            f'0218: hay {lines} línea(s) de venta personalizada y {system} producto(s) de sistema; la reversa los '
            'perdería y sus comprobantes ya no se podrían reconstruir. Vuelva atrás sólo con el código, tras '
            '`python manage.py check_custom_line_rollback` con salida 0 (docs/adr-pos-custom-lines.md §7).')


def refuse_reverse_with_unit_inspection(apps, schema_editor):
    """This node: the reverse drops what somebody read of each part of a used device."""
    from django.db.models import Q

    StockUnit = apps.get_model('store', 'StockUnit')
    held = StockUnit.objects.filter(
        ~Q(screen_state='') | ~Q(biometrics_state='') | ~Q(cameras_state='') | ~Q(repairs='')
        | ~Q(repairs_detail='')).count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} equipo(s) con la inspección por partes registrada (pantalla, Face ID / Touch ID, '
            'cámaras o reparaciones); la reversa la perdería. Vuelva atrás sólo con el código (la versión anterior '
            'ignora las columnas).')


def refuse_reverse_with_decision_channels(apps, schema_editor):
    """This node: the reverse drops the channel of each answer and the colour and legend frozen on each paper."""
    from django.db.models import Q

    TradeInQuote = apps.get_model('store', 'TradeInQuote')
    held = TradeInQuote.objects.filter(~Q(decision_channel='') | ~Q(device_colour='') | ~Q(legend_text='')).count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} cotización(es) de recepción con el canal de la respuesta, el color o la leyenda '
            'congelados; la reversa los perdería y cambiaría sus reimpresiones. Vuelva atrás sólo con el código (la '
            'versión anterior ignora las columnas).')


def refuse_reverse_with_unit_holds(apps, schema_editor):
    """This node: an active hold, or a photo already compacted or removed, is a record the reverse would lose."""
    Hold = apps.get_model('store', 'UnitEvidenceHold')
    Event = apps.get_model('store', 'MediaRetentionEvent')
    holds, events = Hold.objects.filter(released_at__isnull=True).count(), Event.objects.count()
    if holds or events:
        raise RuntimeError(
            f'0218: hay {holds} retención(es) activas de fotos de equipos y {events} registro(s) de la política de '
            'fotos de seminuevos vendidos; la reversa los perdería. Vuelva atrás sólo con el código (la versión '
            'anterior ignora columnas y tablas) y no programe `retain_used_unit_photos` con ella.')


def refuse_reverse_with_evidence_holds(apps, schema_editor):
    """This node: an active hold is the only record that a device was received or a case is in dispute."""
    TradeInAssessment = apps.get_model('store', 'TradeInAssessment')
    held = TradeInAssessment.objects.filter(evidence_hold=True).count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} evaluación(es) de parte de pago con retención de evidencia activa; la reversa la '
            'perdería y la purga podría borrar sus fotos. Vuelva atrás sólo con el código (la versión anterior ignora '
            'las columnas, pero su purga NO respeta la retención: no la programe) o libere antes cada retención '
            '(`hold_trade_in_evidence --release`).')


def refuse_reverse_with_photos(apps, schema_editor):
    """Reverse guard of the chain (0212), asked here before this node drops anything: see 0212_trade_in_photos."""
    TradeInAssessmentPhoto = apps.get_model('store', 'TradeInAssessmentPhoto')
    held = TradeInAssessmentPhoto.objects.count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} foto(s) de evaluaciones de parte de pago. Vuelva atrás sólo con el código (la versión '
            'anterior ignora la tabla) o purgue antes sus objetos (`purge_trade_in_photos`).')


def refuse_reverse_with_void_lines(apps, schema_editor):
    """Reverse guard: the old single index cannot hold a boleta that is both informed and voided."""
    Line = apps.get_model('store', 'FiscalDailySummaryDocument')
    held = Line.objects.filter(superseded=False, condition_code='3').count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} línea(s) vivas de baja de boletas (estado 3) en resúmenes diarios; el índice anterior '
            'no las admite. Vuelva atrás sólo con el código (la versión anterior ignora la columna y no escribe el '
            'estado 3).')


def refuse_reverse_with_annulments(apps, schema_editor):
    """Reverse guard: dropping the tables loses who asked to annul what, the decision and its steps."""
    Request = apps.get_model('store', 'FiscalAnnulmentRequest')
    held = Request.objects.count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} solicitud(es) de anulación o ajuste registradas; la reversa perdería quién las pidió, '
            'la decisión y su historial. Vuelva atrás sólo con el código (la versión anterior ignora las tablas).')


def refuse_reverse_with_copies(apps, schema_editor):
    """Reverse guard: dropping the table loses the record of which documents were copied, and when."""
    Delivery = apps.get_model('store', 'FiscalDocumentMailDelivery')
    held = Delivery.objects.count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} copia(s) de comprobantes por correo registradas; la reversa las perdería y '
            'borraría el correo de copia configurado. Vuelva atrás sólo con el código (la versión anterior ignora '
            'la columna y la tabla).')


def refuse_reverse_with_reviews(apps, schema_editor):
    """Reverse guard of the chain (0202), asked here before this node drops anything: see 0202."""
    FiscalAdministrativeReview = apps.get_model('store', 'FiscalAdministrativeReview')
    held = FiscalAdministrativeReview.objects.count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} revisión(es) administrativa(s) de comprobantes con código 1033. Son registro '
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
            f'0218: hay {kept} CDR descartado(s) guardado(s) como evidencia en store_fiscalsubmissionattempt; la '
            'reversa de 0200 los perdería. Vuelva atrás sólo con el código (la versión anterior ignora las columnas) o '
            'expórtelos antes (docs/despliegue-produccion.md §6.1.3h).')


def refuse_reverse_with_fiscal_credentials(apps, schema_editor):
    """Reverse guard of the chain (0201), asked here before this node drops anything: see 0201_fiscal_credential."""
    FiscalCredential = apps.get_model('store', 'FiscalCredential')
    held = FiscalCredential.objects.exclude(sealed_secrets='').count()
    if held:
        raise RuntimeError(
            f'0218: hay {held} credencial(es) SUNAT de empresa con secretos guardados (borradores o activas); la '
            'reversa de 0201 las destruiría. Antes, revócalas o descarta los borradores en Configuración › '
            'Credenciales SUNAT (docs/adr-g6-fiscal-credentials-per-company.md §8).')


def refuse_reverse_with_trade_in_tickets(apps, schema_editor):
    """Reverse guard of the chain (0199): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='trade_in_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0218: hay {tickets} trabajo(s) de impresión de cotizaciones de recepción (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='trade_in_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')


def refuse_reverse_with_quote_tickets(apps, schema_editor):
    """Reverse guard of the chain (0189): see 0199_trade_in_quote_print."""
    PrintJob = apps.get_model('store', 'PrintJob')
    tickets = PrintJob.objects.filter(kind='sales_quote_ticket').count()
    if tickets:
        raise RuntimeError(
            f'0218: hay {tickets} trabajo(s) de impresión de cotizaciones (incluidos los cancelados). '
            f"Antes de volver atrás: DELETE FROM store_printjob WHERE kind='sales_quote_ticket'; "
            f'(docs/despliegue-produccion.md §7).')



class Migration(migrations.Migration):

    dependencies = [
        ('store', '0217_used_unit_inspection'),
    ]

    operations = [
        migrations.AddField(
            model_name='orderitem',
            name='custom_availability',
            field=models.CharField(blank=True, choices=[('', '—'), ('to_deliver', 'En tienda, entrega por registrar'), ('on_order', 'Bajo pedido')], db_default='', default='', max_length=10),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='custom_note',
            field=models.CharField(blank=True, db_default='', default='', max_length=300),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='custom_reference',
            field=models.CharField(blank=True, db_default='', default='', max_length=100),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='line_kind',
            field=models.CharField(choices=[('catalog', 'Producto del catálogo'), ('custom_good', 'Producto personalizado'), ('custom_service', 'Servicio personalizado')], db_default='catalog', default='catalog', max_length=16),
        ),
        migrations.AddField(
            model_name='orderitem',
            name='unit_code',
            field=models.CharField(blank=True, db_default='', default='', max_length=3),
        ),
        migrations.AddField(
            model_name='product',
            name='system_role',
            field=models.CharField(blank=True, choices=[('', 'Producto de catálogo'), ('custom_good', 'Producto personalizado'), ('custom_service', 'Servicio personalizado')], db_default='', default='', editable=False, max_length=16),
        ),
        migrations.RemoveConstraint(
            model_name='orderitem',
            name='unique_order_line_per_product',
        ),
        migrations.AddConstraint(
            model_name='orderitem',
            constraint=models.UniqueConstraint(condition=models.Q(('line_kind', 'catalog'), ('stock_unit__isnull', True)), fields=('order', 'product'), name='unique_order_line_per_product'),
        ),
        migrations.AddConstraint(
            model_name='orderitem',
            constraint=models.CheckConstraint(condition=models.Q(('line_kind', 'catalog'), models.Q(('stock_unit__isnull', True), ('supplier_offer__isnull', True), ('supply_origin', 'own')), _connector='OR'), name='custom_line_is_never_stock'),
        ),
        migrations.AddConstraint(
            model_name='orderitem',
            constraint=models.CheckConstraint(condition=models.Q(models.Q(('custom_availability', ''), ('line_kind', 'catalog')), models.Q(('custom_availability', ''), ('line_kind', 'custom_service')), models.Q(('custom_availability__in', ['to_deliver', 'on_order']), ('line_kind', 'custom_good')), _connector='OR'), name='custom_line_availability_by_kind'),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.UniqueConstraint(condition=models.Q(('system_role', ''), _negated=True), fields=('company', 'system_role'), name='unique_system_product_per_company'),
        ),
        migrations.AddConstraint(
            model_name='product',
            constraint=models.CheckConstraint(condition=models.Q(('system_role', ''), models.Q(('is_active', False), ('is_published_online', False), ('is_serialized', False)), _connector='OR'), name='system_product_never_sold_from_catalogue'),
        ),
        migrations.RunPython(strip, migrations.RunPython.noop),
        migrations.RunPython(migrations.RunPython.noop, refuse_reverse_with_custom_lines),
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
