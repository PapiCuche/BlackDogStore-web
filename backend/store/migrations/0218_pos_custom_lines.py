"""
POS-CUSTOM-01 (docs/adr-pos-custom-lines.md) — custom lines at the till.

Columns with `db_default`: the previous release keeps inserting lines while this migrates and every line it
writes is a catalogue line. The partial unique index of a catalogue line is rebuilt with one more condition, so
several custom lines can share their company's system product. Rolling back after a custom sale would meet two
lines of one product: the way back is code only, keeping 0218.
"""

from django.db import migrations, models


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
    ]
