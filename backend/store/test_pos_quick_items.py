"""
POS-QUICK-ITEM-01 — «+ Agregar artículo rápido»: any accessory, device, spare part, service or other article the
catalogue does not have yet, on the custom lines of POS-CUSTOM-01 (docs/adr-pos-custom-lines.md §9).

The article's TYPE (`category`) travels with the line, decides its kind (a service is a service; the rest are
goods) and is audited. A device sold this way carries one more control: the reason it is not received into
inventory. Nothing here writes stock, a product or a picture.
"""
import json
from decimal import Decimal

from django.test import override_settings

from store import pos_services
from store.models import (
    AdminAuditLog, Customer, FiscalDocument, FiscalDocumentType, FiscalSeries, Order, OrderItem, Product,
    StockMovement,
)
from store.test_pos_custom_lines import BASE, CUSTOM, RUC, CustomLineBase
from store.tests import _beta_issuing_settings


def item(category, description, quantity=1, unit_price='10.00', **over):
    line = {'category': category, 'description': description, 'quantity': quantity, 'unit_price': unit_price}
    if category != 'service':
        line['availability'] = 'to_deliver'
    line.update(over)
    return line


ARTICLES = [
    ('accessory', 'Cargador 20 W genérico', 'custom_good', 'NIU'),
    ('accessory', 'Funda silicona transparente', 'custom_good', 'NIU'),
    ('accessory', 'Mica de vidrio templado', 'custom_good', 'NIU'),
    ('accessory', 'Cable USB-C a Lightning 2 m', 'custom_good', 'NIU'),
    ('spare_part', 'Batería de reemplazo compatible', 'custom_good', 'NIU'),
    ('service', 'Instalación de mica', 'custom_service', 'ZZ'),
    ('other', 'Lector de tarjetas SD', 'custom_good', 'NIU'),
]


class QuickItemTypesTest(CustomLineBase):
    def test_every_type_of_article_is_sold_with_its_kind_and_unit_and_no_stock(self):
        for index, (category, description, line_kind, unit) in enumerate(ARTICLES):
            with self.subTest(category=category, description=description):
                res = self.sell(idempotency_key=f'ip1-quick-{index:06d}', items=[],
                                custom_lines=[item(category, description, quantity=3, unit_price='15.90')],
                                amount_received='100.00')
                self.assertEqual(res.status_code, 201, res.content)
                order = Order.objects.get(pk=res.json()['order_id'])
                line = order.items.get()
                self.assertEqual((line.line_kind, line.unit_code, line.quantity, line.description_snapshot),
                                 (line_kind, unit, 3, description))
                self.assertEqual(order.total, Decimal('47.70'))
                self.assertFalse(StockMovement.objects.filter(order=order).exists())
        self.assertEqual(Product.objects.filter(company=self.company).exclude(system_role='').count(), 2)

    def test_quick_items_mix_with_the_catalogue(self):
        res = self.sell(items=[{'product': self.cable.pk, 'quantity': 1}],
                        custom_lines=[item('accessory', 'Funda rígida especial', unit_price='25.00'),
                                      item('service', 'Instalación de mica', unit_price='10.00')],
                        amount_received='100.00')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        self.assertEqual(order.total, Decimal('85.00'))
        self.assertEqual(list(StockMovement.objects.filter(order=order).values_list('product_id', flat=True)),
                         [self.cable.pk])

    def test_the_type_decides_the_kind_and_a_contradiction_is_refused(self):
        res = self.preview(custom_lines=[item('service', 'Configuración', kind='good')])
        self.assertEqual(res.status_code, 400, res.content)
        res = self.preview(custom_lines=[item('accessory', 'Funda', kind='service')])
        self.assertEqual(res.status_code, 400, res.content)
        res = self.preview(custom_lines=[item('gift', 'Regalo')])
        self.assertEqual(res.status_code, 400, res.content)
        ok = self.preview(custom_lines=[item('spare_part', 'Pantalla OLED compatible', unit_price='250.00')])
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertEqual(ok.json()['custom_lines'][0]['category'], 'spare_part')
        self.assertEqual(ok.json()['custom_lines'][0]['kind'], 'good')

    def test_a_line_without_type_still_works_as_before(self):
        res = self.preview(custom_lines=[{'kind': 'good', 'description': 'Adaptador', 'quantity': 1,
                                          'unit_price': '5.00', 'availability': 'to_deliver'}])
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()['custom_lines'][0]['category'], '')

    def test_the_type_is_part_of_the_sale_a_retry_must_repeat(self):
        first = self.sell(items=[], custom_lines=[item('accessory', 'Funda especial')], amount_received='10.00')
        self.assertEqual(first.status_code, 201, first.content)
        other = self.sell(items=[], custom_lines=[item('other', 'Funda especial')], amount_received='10.00')
        self.assertEqual(other.status_code, 409, other.content)

    def test_the_audit_counts_the_types_without_the_text(self):
        res = self.sell(items=[], custom_lines=[item('accessory', 'Cargador rápido 356938035643809'),
                                               item('service', 'Instalación de mica')], amount_received='20.00')
        self.assertEqual(res.status_code, 201, res.content)
        entry = AdminAuditLog.objects.get(action='pos_custom_lines_sold')
        self.assertEqual(entry.metadata['categories'], {'accessory': 1, 'service': 1})
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.metadata['branch_id'], self.branch_a.pk)
        self.assertNotIn('356938035643809', json.dumps(entry.metadata))


class QuickDeviceTest(CustomLineBase):
    def test_an_unregistered_device_needs_the_reason_it_is_not_in_inventory(self):
        res = self.sell(items=[], custom_lines=[item('device', 'Tablet 10 pulgadas usada', unit_price='300.00')],
                        amount_received='300.00')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('inventario', res.json()['detail'])
        res = self.sell(items=[], custom_lines=[item('device', 'Tablet 10 pulgadas usada', unit_price='300.00',
                                                     note='corto')], amount_received='300.00')
        self.assertEqual(res.status_code, 400, res.content)
        ok = self.sell(items=[], custom_lines=[item('device', 'Tablet 10 pulgadas usada', unit_price='300.00',
                                                    note='Equipo en consignación de un cliente, sin ingreso a stock')],
                       amount_received='300.00')
        self.assertEqual(ok.status_code, 201, ok.content)
        order = Order.objects.get(pk=ok.json()['order_id'])
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.PENDING)
        self.assertFalse(StockMovement.objects.filter(order=order).exists())

    def test_a_device_registered_in_inventory_is_still_refused(self):
        from store.models import StockUnit
        phone = Product.objects.create(company=self.company, name='Teléfono serie', slug='tel-quick',
                                       price='900.00', is_serialized=True)
        StockUnit.objects.create(company=self.company, product=phone, branch=self.branch_a,
                                 imei='356938035643809', serial_number='SNQUICK01')
        res = self.sell(items=[], custom_lines=[item('device', 'Celular 356938035643809', unit_price='900.00',
                                                     note='Equipo de un tercero en consignación')],
                        amount_received='900.00')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertNotIn('356938035643809', res.json()['detail'])


class QuickItemPermissionTest(CustomLineBase):
    def test_without_the_capability_no_quick_item_is_sold(self):
        client = self.caps(*BASE, slug='sin-rapido')
        res = self.sell(client=client, items=[], custom_lines=[item('accessory', 'Funda')], amount_received='10.00')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertEqual(Order.objects.count(), 0)

    def test_a_catalogue_article_cannot_be_typed_to_change_its_price(self):
        res = self.sell(items=[], custom_lines=[item('accessory', 'Cable USB-C', unit_price='1.00')],
                        amount_received='10.00')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('catálogo', res.json()['detail'])


@override_settings(**_beta_issuing_settings(RUC))
class QuickItemReceiptTest(CustomLineBase):
    def setUp(self):
        super().setUp()
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        self.ruc = Customer.objects.create(
            company=self.company, customer_type=Customer.TYPE_BUSINESS, business_name='CLIENTE SAC',
            document_type=Order.DocumentType.RUC, document_number='20000000001')

    def test_boleta_and_factura_carry_the_quick_items_and_their_igv(self):
        from store.fiscal.testing import self_signed_pem
        from store.fiscal_services import sign_fiscal_document
        key, cert = self_signed_pem(RUC)
        for receipt, extra, idem in (('boleta', {}, 'ip1-quick-bol-01'),
                                     ('factura', {'customer': self.ruc.pk}, 'ip1-quick-fac-01')):
            with self.subTest(receipt=receipt):
                res = self.sell(receipt_type=receipt, expected_environment='beta', payment_method='card',
                                amount_received=None, idempotency_key=idem, items=[],
                                custom_lines=[item('accessory', 'Cargador 20 W genérico', quantity=2,
                                                   unit_price='35.40'),
                                              item('service', 'Instalación de mica', unit_price='11.80')],
                                **extra)
                self.assertEqual(res.status_code, 201, res.content)
                order = Order.objects.get(pk=res.json()['order_id'])
                self.assertEqual((order.total, order.taxable_amount, order.tax_amount),
                                 (Decimal('82.60'), Decimal('70.00'), Decimal('12.60')))
                document = FiscalDocument.objects.get(order=order)
                signed = sign_fiscal_document(document, key_pem=key, cert_pem=cert)
                xml = signed.signed_xml if isinstance(signed.signed_xml, str) else signed.signed_xml.decode()
                self.assertIn('Cargador 20 W genérico', xml)
                self.assertIn('Instalación de mica', xml)
                self.assertIn('unitCode="ZZ"', xml)
                self.assertIn('<cbc:TaxAmount currencyID="PEN">12.60</cbc:TaxAmount>', xml)


class QuickItemReviewFixesTest(CustomLineBase):
    """Review of #557: malformed types are a message, and a line without type hashes exactly as in #556."""

    def test_a_type_or_kind_that_is_not_text_is_refused_not_a_server_error(self):
        for bad in (['device'], {'a': 1}, 7):
            for field in ('category', 'kind'):
                with self.subTest(field=field, bad=bad):
                    line = item('accessory', 'Funda especial')
                    line[field] = bad
                    res = self.preview(custom_lines=[line])
                    self.assertEqual(res.status_code, 400, res.content)

    def test_a_line_without_type_keeps_the_fingerprint_of_556(self):
        from store.pos_custom_lines import fingerprint_part, normalize_custom_lines
        line = normalize_custom_lines([{'kind': 'good', 'description': 'Adaptador', 'quantity': 1,
                                        'unit_price': '5.00', 'availability': 'to_deliver'}])
        self.assertEqual(fingerprint_part(line),
                         [['good', 'Adaptador', 1, '5.00', 'NIU', 'to_deliver', '', '']])
