"""
POS-CUSTOM-01 — selling at the till what the catalogue does not have.

A custom line is a product or a service typed at the counter: its description, quantity and unit price
(with IGV) are the cashier's, frozen on the line. It is never stock: no movement, no device, no restock. A
physical good sold this way is never handed over automatically — the sale waits for somebody to record the
delivery. The receipt is the existing one (same generator, same numbering, same signature), and the
authority is its own explicit capability. See docs/adr-pos-custom-lines.md.
"""
import json
from decimal import Decimal
from unittest import mock

from django.core.cache import cache
from django.test import override_settings

from store import pos_services
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import (
    FiscalError, get_or_create_fiscal_document, sign_fiscal_document, submit_fiscal_document,
)
from store.models import (
    AdminAuditLog, BranchStock, Customer, FiscalDocument, FiscalDocumentStatus, FiscalDocumentType, FiscalSeries, Order, OrderItem,
    Product, ProductBarcode, StockMovement, StockUnit,
)
from store.test_pos_reconcile import _web_login
from store.tests import Ip1PosBase, _accepted, _answering, _beta_issuing_settings

RUC = '20900095001'   # Ip1PosBase's company
BASE = ('sales.pos.use', 'sales.notes.manage', 'sales.fiscal.issue')
CUSTOM = 'sales.pos.custom_lines'


def good(description='Adaptador especial de importación', quantity=1, unit_price='59.00', **over):
    line = {'kind': 'good', 'description': description, 'quantity': quantity, 'unit_price': unit_price,
            'availability': 'to_deliver'}
    line.update(over)
    return line


def service(description='Configuración y migración de datos', quantity=1, unit_price='80.00', **over):
    line = {'kind': 'service', 'description': description, 'quantity': quantity, 'unit_price': unit_price}
    line.update(over)
    return line


class CustomLineBase(Ip1PosBase):
    def setUp(self):
        super().setUp()
        self.client = self.caps(*BASE, CUSTOM)

    def caps(self, *capabilities, slug='ip1-exacto'):
        self.only_caps(*capabilities, slug=slug)
        return _web_login('ip1_caja')

    def sell(self, client=None, **over):
        body = self.sale_body(**over)
        return (client or self.client).post('/api/admin/pos/sales/', body, format='json')

    def preview(self, client=None, **over):
        body = {'branch': self.branch_a.pk, 'items': [], **over}
        return (client or self.client).post('/api/admin/pos/preview/', body, format='json')

    def custom_items(self, order):
        return list(order.items.exclude(line_kind=OrderItem.LINE_CATALOG).order_by('pk'))


class CustomLineSaleTest(CustomLineBase):
    def test_a_custom_good_is_sold_frozen_without_stock_and_waits_for_delivery(self):
        res = self.sell(items=[], custom_lines=[good(quantity=2)], amount_received='200.00')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        self.assertEqual(order.total, Decimal('118.00'))
        [line] = self.custom_items(order)
        self.assertEqual(line.line_kind, OrderItem.LINE_CUSTOM_GOOD)
        self.assertEqual(line.description_snapshot, 'Adaptador especial de importación')
        self.assertEqual((line.quantity, line.price, line.unit_code), (2, Decimal('59.00'), 'NIU'))
        self.assertEqual(line.custom_availability, OrderItem.CUSTOM_TO_DELIVER)
        self.assertEqual(line.product.system_role, Product.SYSTEM_CUSTOM_GOOD)
        self.assertEqual(line.product.company, self.company)
        self.assertFalse(line.product.is_active)
        self.assertFalse(line.product.is_published_online)
        self.assertEqual(line.cost_source, OrderItem.COST_UNKNOWN)
        # Never stock: no movement, no shelf row for the system product.
        self.assertFalse(StockMovement.objects.filter(order=order).exists())
        self.assertFalse(BranchStock.objects.filter(product=line.product).exists())
        # A physical good nobody has handed over is not delivered.
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.PENDING)

    def test_a_custom_service_uses_the_service_unit_and_does_not_hold_the_delivery(self):
        res = self.sell(items=[], custom_lines=[service()], amount_received='80.00')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        [line] = self.custom_items(order)
        self.assertEqual((line.line_kind, line.unit_code), (OrderItem.LINE_CUSTOM_SERVICE, 'ZZ'))
        self.assertEqual(line.custom_availability, '')
        self.assertEqual(line.product.system_role, Product.SYSTEM_CUSTOM_SERVICE)
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.DELIVERED)
        self.assertFalse(StockMovement.objects.filter(order=order).exists())

    def test_several_custom_lines_mix_with_the_catalogue_and_only_the_catalogue_leaves_the_shelf(self):
        before = BranchStock.objects.get(branch=self.branch_a, product=self.cable).quantity
        res = self.sell(
            items=[{'product': self.cable.pk, 'quantity': 2}],
            custom_lines=[good(), good(description='Protector de cámara importado', unit_price='25.50'),
                          service()],
            amount_received='400.00')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        self.assertEqual(order.total, Decimal('100.00') + Decimal('59.00') + Decimal('25.50') + Decimal('80.00'))
        self.assertEqual(len(self.custom_items(order)), 3)
        # Two goods share ONE system product: several lines of it are allowed.
        self.assertEqual(order.items.filter(line_kind=OrderItem.LINE_CUSTOM_GOOD).values('product').distinct()
                         .count(), 1)
        self.assertEqual(BranchStock.objects.get(branch=self.branch_a, product=self.cable).quantity, before - 2)
        movements = StockMovement.objects.filter(order=order)
        self.assertEqual(list(movements.values_list('product_id', flat=True)), [self.cable.pk])
        self.assertEqual(Product.objects.filter(company=self.company).exclude(system_role='').count(), 2)

    def test_a_good_on_order_is_kept_apart_from_the_one_to_hand_over(self):
        res = self.sell(items=[], custom_lines=[good(availability='on_order', reference='Pedido proveedor 77')],
                        amount_received='59.00')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        [line] = self.custom_items(order)
        self.assertEqual(line.custom_availability, OrderItem.CUSTOM_ON_ORDER)
        self.assertEqual(line.custom_reference, 'Pedido proveedor 77')
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.PENDING)

    def test_the_internal_note_and_reference_are_kept_on_the_line(self):
        res = self.sell(items=[], custom_lines=[good(note='Cliente recoge el viernes', reference='OC-12')],
                        amount_received='59.00')
        self.assertEqual(res.status_code, 201, res.content)
        [line] = self.custom_items(Order.objects.get(pk=res.json()['order_id']))
        self.assertEqual((line.custom_note, line.custom_reference), ('Cliente recoge el viernes', 'OC-12'))

    def test_the_description_is_history_the_system_product_never_changes_it(self):
        res = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        order = Order.objects.get(pk=res.json()['order_id'])
        [line] = self.custom_items(order)
        Product.objects.filter(pk=line.product_id).update(name='Otro nombre', price='1.00')
        line.refresh_from_db()
        self.assertEqual((line.description_snapshot, line.price), ('Adaptador especial de importación',
                                                                    Decimal('59.00')))

    def test_the_sale_is_audited_without_the_typed_text(self):
        res = self.sell(items=[], custom_lines=[good(description='Equipo de cliente 356938035643809')],
                        amount_received='59.00')
        self.assertEqual(res.status_code, 201, res.content)
        entry = AdminAuditLog.objects.get(action='pos_custom_lines_sold')
        self.assertEqual(entry.company, self.company)
        self.assertEqual(entry.actor, self.staff)
        self.assertEqual(entry.metadata['branch_id'], self.branch_a.pk)
        self.assertEqual(entry.metadata['lines'], 1)
        self.assertEqual(entry.metadata['kinds'], {'custom_good': 1})
        self.assertEqual(entry.metadata['amount'], '59.00')
        self.assertNotIn('356938035643809', json.dumps(entry.metadata))
        self.assertNotIn('Equipo de cliente', json.dumps(entry.metadata))

    def test_the_preview_prices_the_same_and_writes_nothing(self):
        lines = [good(quantity=3, unit_price='33.33'), service(unit_price='0.01')]
        preview = self.preview(items=[{'product': self.case.pk, 'quantity': 1}], custom_lines=lines)
        self.assertEqual(preview.status_code, 200, preview.content)
        self.assertEqual(Product.objects.exclude(system_role='').count(), 0)
        self.assertEqual(Decimal(preview.json()['total']), Decimal('30.00') + Decimal('99.99') + Decimal('0.01'))
        sale = self.sell(items=[{'product': self.case.pk, 'quantity': 1}], custom_lines=lines,
                         expected_total=preview.json()['total'], amount_received='200.00')
        self.assertEqual(sale.status_code, 201, sale.content)
        order = Order.objects.get(pk=sale.json()['order_id'])
        self.assertEqual(order.total, Decimal(preview.json()['total']))
        self.assertEqual(order.taxable_amount + order.tax_amount, order.total)

    def test_the_preview_and_the_sale_list_the_custom_lines(self):
        preview = self.preview(custom_lines=[good()])
        self.assertEqual(preview.status_code, 200, preview.content)
        rows = preview.json()['custom_lines']
        self.assertEqual(rows, [{'kind': 'good', 'category': '', 'description': 'Adaptador especial de importación',
                                 'quantity': 1, 'unit_price': '59.00', 'unit_code': 'NIU',
                                 'availability': 'to_deliver', 'line_total': '59.00'}])


class CustomLineValidationTest(CustomLineBase):
    def assert_refused(self, lines, status=400, contains=None, **over):
        res = self.sell(items=over.pop('items', []), custom_lines=lines, amount_received='999.00', **over)
        self.assertEqual(res.status_code, status, res.content)
        if contains:
            self.assertIn(contains, res.json()['detail'])
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(Product.objects.exclude(system_role='').count(), 0)
        return res

    def test_invalid_quantities_are_refused(self):
        for quantity in (0, -1, 1.5, '2.5', 'dos', None, True, pos_services.MAX_QUANTITY_PER_LINE + 1):
            with self.subTest(quantity=quantity):
                self.assert_refused([good(quantity=quantity)])

    def test_invalid_prices_are_refused(self):
        for price in ('0', '0.00', '-5.00', '10.001', 'abc', '', None, 'NaN', 'Infinity', True, '1000000.00'):
            with self.subTest(price=price):
                self.assert_refused([good(unit_price=price)])

    def test_the_description_is_required_bounded_and_never_cut(self):
        self.assert_refused([good(description='')], contains='descripción')
        self.assert_refused([good(description='  ab ')], contains='descripción')
        self.assert_refused([good(description='x' * 251)], contains='250')
        self.assert_refused([good(description=['lista'])])

    def test_unknown_kinds_units_availability_and_tax_treatments_are_refused(self):
        self.assert_refused([good(kind='gift')])
        self.assert_refused([good(unit_code='KGM')], contains='unidad')
        self.assert_refused([service(unit_code='NIU')], contains='unidad')
        self.assert_refused([good(availability='')], contains='entrega')
        self.assert_refused([good(availability='delivered')], contains='entrega')
        self.assert_refused([service(availability='to_deliver')])
        self.assert_refused([good(tax_treatment='exonerated')], contains='gravad')
        self.assert_refused([good(note='n' * 301)])
        self.assert_refused([good(reference='r' * 101)])

    def test_malformed_payloads_are_refused(self):
        for raw in ('texto', {'kind': 'good'}, ['texto'], [None]):
            with self.subTest(raw=raw):
                self.assert_refused(raw)
        self.assert_refused([good()] * (pos_services.MAX_CUSTOM_LINES + 1))

    def test_an_empty_basket_is_still_refused(self):
        self.assert_refused([], contains='no tiene productos')

    def test_without_the_capability_neither_the_preview_nor_the_sale_accepts_them(self):
        client = self.caps(*BASE, 'sales.discounts.apply', slug='sin-personalizada')
        res = self.sell(client=client, items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(res.status_code, 403, res.content)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(self.preview(client=client, custom_lines=[good()]).status_code, 403)
        # The ordinary sale is untouched.
        self.assertEqual(self.sell(client=client).status_code, 201)

    def test_a_manual_discount_still_needs_its_own_capability(self):
        res = self.sell(items=[], custom_lines=[good()], amount_received='59.00',
                        manual_discount_type='amount', manual_discount_value='9.00', discount_reason='Cliente')
        self.assertEqual(res.status_code, 403, res.content)
        client = self.caps(*BASE, CUSTOM, 'sales.discounts.apply', slug='con-descuento')
        res = self.sell(client=client, items=[], custom_lines=[good()], amount_received='59.00',
                        manual_discount_type='amount', manual_discount_value='9.00', discount_reason='Cliente')
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        self.assertEqual((order.total, order.discount_amount), (Decimal('50.00'), Decimal('9.00')))

    def test_a_catalogue_product_cannot_be_typed_as_a_custom_line(self):
        self.assert_refused([good(description='  cable   usb-c ')], contains='catálogo')
        ProductBarcode.objects.create(company=self.company, product=self.case, code='7750000000017')
        self.assert_refused([good(description='Funda 7750000000017')], contains='catálogo')

    def test_a_registered_device_cannot_be_typed_as_a_custom_line(self):
        phone = Product.objects.create(company=self.company, name='Teléfono serie', slug='tel-serie',
                                       price='900.00', is_serialized=True)
        StockUnit.objects.create(company=self.company, product=phone, branch=self.branch_a,
                                 imei='356938035643809', serial_number='SNCUSTOM01')
        res = self.assert_refused([good(description='Equipo 356938035643809')], contains='inventario')
        self.assertNotIn('356938035643809', res.json()['detail'])
        self.assert_refused([good(description='Equipo sncustom01')], contains='inventario')

    def test_the_system_product_cannot_be_sold_from_the_catalogue(self):
        res = self.sell(items=[], custom_lines=[service()], amount_received='80.00')
        system = Product.objects.get(company=self.company, system_role=Product.SYSTEM_CUSTOM_SERVICE)
        res = self.sell(idempotency_key='ip1-sale-000002', items=[{'product': system.pk, 'quantity': 1}])
        self.assertEqual(res.status_code, 400, res.content)


class CustomLineIdempotencyTest(CustomLineBase):
    def test_a_retry_returns_the_same_sale(self):
        first = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        again = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(again.status_code, 200, again.content)
        self.assertEqual(again.json()['order_id'], first.json()['order_id'])
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(OrderItem.objects.count(), 1)

    def test_the_same_key_with_another_custom_line_is_a_conflict(self):
        self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        for other in (good(unit_price='60.00'), good(description='Otra cosa distinta'), good(quantity=2),
                      good(availability='on_order'), good(note='otra nota')):
            with self.subTest(other=other):
                res = self.sell(items=[], custom_lines=[other], amount_received='200.00')
                self.assertEqual(res.status_code, 409, res.content)
        self.assertEqual(Order.objects.count(), 1)

    def test_a_basket_without_custom_lines_hashes_as_before(self):
        common = dict(company=self.company, branch=self.branch_a, customer_id=None, seller_id=None,
                      payment_method='cash', items=[{'product': 1, 'quantity': 1, 'units': []}])
        self.assertEqual(pos_services.request_fingerprint(**common),
                         pos_services.request_fingerprint(**common, custom_lines=[]))
        self.assertNotEqual(pos_services.request_fingerprint(**common),
                            pos_services.request_fingerprint(
                                **common, custom_lines=pos_services.normalize_custom_lines([good()])))

    def test_the_mobile_till_refuses_custom_lines_instead_of_dropping_them(self):
        from rest_framework.test import APIClient
        v1 = APIClient()
        v1.force_authenticate(self.staff)
        base = f'/api/v1/internal/{self.company.slug}/sales/pos/'
        body = self.sale_body(custom_lines=[good()])
        self.assertEqual(v1.post(base + 'sales/', body, format='json').status_code, 400)
        self.assertEqual(v1.post(base + 'preview/', {'branch': self.branch_a.pk, 'items': body['items'],
                                                     'custom_lines': [good()]}, format='json').status_code, 400)
        self.assertEqual(Order.objects.count(), 0)


class CustomLineTenancyTest(CustomLineBase):
    def test_another_company_gets_its_own_system_product_and_never_reaches_this_one(self):
        self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        mine = Product.objects.get(company=self.company, system_role=Product.SYSTEM_CUSTOM_GOOD)
        from store.models import CompanyRole, Membership
        from store.tests import _assign, _m7_user, _role
        outsider = _m7_user('ip1_ajeno')
        membership = Membership.objects.create(user=outsider, company=self.other, role='sales', is_active=True)
        _assign(membership, _role(self.other, 'Caja ajena', capabilities=[*BASE, CUSTOM], slug='caja-ajena'))
        client = _web_login('ip1_ajeno')
        res = client.post('/api/admin/pos/sales/', {
            **self.sale_body(branch=self.foreign_branch.pk, items=[], custom_lines=[good()],
                             amount_received='59.00', idempotency_key='ip1-ajena-0001')}, format='json')
        self.assertEqual(res.status_code, 201, res.content)
        theirs = Order.objects.get(pk=res.json()['order_id'])
        self.assertEqual(theirs.company, self.other)
        self.assertNotEqual(theirs.items.get().product_id, mine.pk)
        self.assertEqual(theirs.items.get().product.company, self.other)

    def test_a_branch_of_another_company_is_refused(self):
        res = self.sell(branch=self.foreign_branch.pk, items=[], custom_lines=[good()], amount_received='59.00')
        self.assertIn(res.status_code, (400, 403, 404), res.content)
        self.assertEqual(Order.objects.count(), 0)

    def test_a_branch_the_cashier_cannot_operate_is_refused(self):
        from store.models import Membership, MembershipBranchAccess
        self.membership.branch_access_mode = Membership.ACCESS_MODE_SELECTED
        self.membership.save(update_fields=['branch_access_mode'])
        MembershipBranchAccess.objects.create(membership=self.membership, branch=self.branch_b)
        cache.clear()
        res = self.sell(items=[], custom_lines=[good()], amount_received='59.00')   # branch_a: not granted
        self.assertIn(res.status_code, (400, 403, 404), res.content)
        self.assertEqual(Order.objects.count(), 0)
        ok = self.sell(branch=self.branch_b.pk, items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(ok.status_code, 201, ok.content)


@override_settings(**_beta_issuing_settings(RUC))
class CustomLineReceiptTest(CustomLineBase):
    def setUp(self):
        super().setUp()
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        self.ruc = Customer.objects.create(
            company=self.company, customer_type=Customer.TYPE_BUSINESS, business_name='CLIENTE SAC',
            document_type=Order.DocumentType.RUC, document_number='20000000001')
        self.key, self.cert = self_signed_pem(RUC)

    def fiscal_sale(self, receipt_type, **over):
        body = dict(receipt_type=receipt_type, expected_environment='beta', payment_method='card',
                    amount_received=None)
        if receipt_type == 'factura':
            body['customer'] = self.ruc.pk
        body.update(over)
        res = self.sell(**body)
        self.assertEqual(res.status_code, 201, res.content)
        order = Order.objects.get(pk=res.json()['order_id'])
        return order, FiscalDocument.objects.get(order=order)

    def signed_xml(self, document):
        signed = sign_fiscal_document(document, key_pem=self.key, cert_pem=self.cert)
        return signed, signed.signed_xml if isinstance(signed.signed_xml, str) else signed.signed_xml.decode()

    def test_a_boleta_declares_each_custom_line_with_its_description_and_unit(self):
        order, document = self.fiscal_sale('boleta', items=[{'product': self.cable.pk, 'quantity': 1}],
                                           custom_lines=[good(), service()])
        self.assertEqual(document.status, FiscalDocumentStatus.GENERATED)
        self.assertFalse(document.signed_xml)    # numbered at the till, never signed there
        _signed, xml = self.signed_xml(document)
        self.assertIn('Adaptador especial de importación', xml)
        self.assertIn('Configuración y migración de datos', xml)
        self.assertIn('Cable USB-C', xml)
        self.assertIn('unitCode="ZZ"', xml)
        self.assertEqual(xml.count('unitCode="NIU"'), 2)
        self.assertIn('<cbc:PayableAmount currencyID="PEN">189.00</cbc:PayableAmount>', xml)

    def test_a_factura_with_custom_lines_is_numbered_signed_and_schema_valid(self):
        order, document = self.fiscal_sale('factura', items=[], custom_lines=[good(quantity=3, unit_price='33.33')])
        self.assertEqual(document.series_ref.series, 'F001')
        signed, xml = self.signed_xml(document)
        self.assertEqual(signed.status, FiscalDocumentStatus.SIGNED)
        self.assertIn('<cbc:PayableAmount currencyID="PEN">99.99</cbc:PayableAmount>', xml)
        self.assertIn(f'<cbc:TaxAmount currencyID="PEN">{order.tax_amount}</cbc:TaxAmount>', xml)

    def test_a_manual_discount_on_a_custom_basket_is_declared_as_today(self):
        client = self.caps(*BASE, CUSTOM, 'sales.discounts.apply', slug='fiscal-desc')
        _order, document = self.fiscal_sale('boleta', client=client, items=[], custom_lines=[service()],
                                            manual_discount_type='amount', manual_discount_value='10.00',
                                            discount_reason='Cliente frecuente')
        _signed, xml = self.signed_xml(document)
        self.assertIn('<cbc:AllowanceChargeReasonCode>02</cbc:AllowanceChargeReasonCode>', xml)
        self.assertIn('<cbc:PayableAmount currencyID="PEN">70.00</cbc:PayableAmount>', xml)

    def test_a_catalogue_only_receipt_is_built_exactly_as_before(self):
        _order, document = self.fiscal_sale('boleta')
        _signed, xml = self.signed_xml(document)
        self.assertIn('Cable USB-C', xml)
        self.assertNotIn('unitCode="ZZ"', xml)

    def test_the_pdf_prints_the_custom_description(self):
        from store.fiscal.representation import parse_signed_invoice_for_representation
        _order, document = self.fiscal_sale('boleta', items=[], custom_lines=[service()])
        signed, xml = self.signed_xml(document)
        lines = parse_signed_invoice_for_representation(xml.encode()).lines
        self.assertEqual([(line.description, line.unit_code) for line in lines],
                         [('Configuración y migración de datos', 'ZZ')])

    def test_a_signing_failure_keeps_the_sale_and_the_number_and_can_be_retried(self):
        _order, document = self.fiscal_sale('boleta', items=[], custom_lines=[good()])
        with mock.patch('store.fiscal.signing.sign_invoice', side_effect=RuntimeError('firma rota')):
            with self.assertRaises(Exception):
                sign_fiscal_document(document, key_pem=self.key, cert_pem=self.cert)
        document.refresh_from_db()
        self.assertEqual((document.status, bool(document.signed_xml)), (FiscalDocumentStatus.GENERATED, False))
        signed, _xml = self.signed_xml(document)
        self.assertEqual(signed.number, document.number)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_a_failed_send_is_not_acceptance_and_a_retry_does_not_duplicate(self):
        from store.fiscal.provider import ProviderOutcome, ProviderResult
        _order, document = self.fiscal_sale('factura', items=[], custom_lines=[good()])
        signed, _xml = self.signed_xml(document)

        class Down:
            def submit_invoice(self, *, filename, zip_bytes):
                return ProviderResult(outcome=ProviderOutcome.TRANSPORT_ERROR, safe_message='sin conexión')

        class Up:
            calls = 0

            def submit_invoice(self, *, filename, zip_bytes):
                Up.calls += 1
                return _answering(_accepted(), filename)

        after = submit_fiscal_document(signed, Down())
        self.assertFalse(after.is_accepted)
        accepted = submit_fiscal_document(FiscalDocument.objects.get(pk=signed.pk), Up())
        self.assertTrue(accepted.is_accepted)
        again = submit_fiscal_document(FiscalDocument.objects.get(pk=signed.pk), Up())
        self.assertTrue(again.is_accepted)
        self.assertEqual(Up.calls, 1)
        self.assertEqual(FiscalDocument.objects.count(), 1)

    def test_consecutive_custom_sales_get_consecutive_numbers_and_retries_spend_none(self):
        _o1, first = self.fiscal_sale('boleta', items=[], custom_lines=[good()], idempotency_key='ip1-cus-000001')
        _o2, second = self.fiscal_sale('boleta', items=[], custom_lines=[service()],
                                       idempotency_key='ip1-cus-000002')
        res = self.sell(receipt_type='boleta', expected_environment='beta', payment_method='card',
                        amount_received=None, items=[], custom_lines=[service()], idempotency_key='ip1-cus-000002')
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(second.number, first.number + 1)
        self.assertEqual(FiscalSeries.objects.get(company=self.company, series='B001').next_number,
                         second.number + 1)

    def test_a_factura_still_needs_a_ruc_customer(self):
        res = self.sell(receipt_type='factura', expected_environment='beta', payment_method='card',
                        amount_received=None, items=[], custom_lines=[good()])
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(Order.objects.count(), 0)


class CustomLineBuilderTest(CustomLineBase):
    def test_the_builder_refuses_a_custom_line_without_description(self):
        res = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        order = Order.objects.get(pk=res.json()['order_id'])
        order.items.update(description_snapshot='')
        from store.fiscal_services import _order_to_invoice_data
        series = FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT,
                                             series='B001')
        with self.assertRaises(FiscalError):
            _order_to_invoice_data(order, series, 1)


class CustomLineLifecycleTest(CustomLineBase):
    """What happens to a sale with custom lines afterwards: delivery, cancellation, return, stock, catalogue."""

    def custom_sale(self, **over):
        body = dict(items=[{'product': self.cable.pk, 'quantity': 1}], custom_lines=[good(), service()],
                    amount_received='300.00')
        body.update(over)
        res = self.sell(**body)
        self.assertEqual(res.status_code, 201, res.content)
        return Order.objects.get(pk=res.json()['order_id'])

    def test_the_delivery_is_recorded_later_by_the_existing_flow_with_no_shortfall(self):
        from store import fulfillment_flow
        from store.inventory_services import order_ids_with_stock_shortfall, order_stock_shortfall
        from store.order_fulfillment_services import change_fulfillment_status
        self.client = self.caps(*BASE, CUSTOM, 'sales.orders.manage', slug='despacho')
        order = self.custom_sale()
        self.assertEqual(order_stock_shortfall(order), [])
        self.assertEqual(order_ids_with_stock_shortfall([order.pk]), set())
        for _step in range(8):
            order.refresh_from_db()
            if order.fulfillment_status == Order.FulfillmentStatus.DELIVERED:
                break
            forward = fulfillment_flow.moves(order, current=order.fulfillment_status,
                                             record=fulfillment_flow.delivery_record(order))['forward']
            self.assertTrue(forward, order.fulfillment_status)
            change_fulfillment_status(order=order, new_status=forward, actor=self.staff, company=self.company)
        order.refresh_from_db()
        self.assertEqual(order.fulfillment_status, Order.FulfillmentStatus.DELIVERED)
        self.assertEqual(list(StockMovement.objects.filter(order=order).values_list('product_id', flat=True)),
                         [self.cable.pk])

    def test_cancelling_restores_only_the_catalogue_stock(self):
        from store import order_cancellation
        before = BranchStock.objects.get(branch=self.branch_a, product=self.cable).quantity
        order = self.custom_sale()
        order_cancellation.cancel_order(order, self.staff, 'Error al registrar la venta', goods_returned=True)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.Status.CANCELLED)
        self.assertEqual(BranchStock.objects.get(branch=self.branch_a, product=self.cable).quantity, before)
        system = Product.objects.filter(company=self.company).exclude(system_role='')
        self.assertFalse(StockMovement.objects.filter(product__in=system).exists())
        self.assertFalse(BranchStock.objects.filter(product__in=system).exists())

    def test_a_return_is_refused_with_its_reason_until_the_owner_decides(self):
        from store import order_returns
        order = self.custom_sale(items=[], custom_lines=[service()], amount_received='80.00')
        blockers = order_returns.order_blockers(order)
        self.assertEqual([b['code'] for b in blockers], ['custom_lines'])
        catalogue_only = self.sell(idempotency_key='ip1-sale-000009')
        self.assertEqual(order_returns.order_blockers(Order.objects.get(pk=catalogue_only.json()['order_id'])), [])

    def test_no_door_can_put_stock_on_a_system_product(self):
        from store import inventory_services
        from store.models import StockMovement as SM
        self.custom_sale()
        system = Product.objects.get(company=self.company, system_role=Product.SYSTEM_CUSTOM_GOOD)
        with self.assertRaises(inventory_services.InvalidMovementError):
            inventory_services.create_stock_movement(
                product_id=system.pk, branch=self.branch_a, movement_type=SM.MANUAL_ENTRY, quantity=5,
                actor=self.staff)
        self.assertFalse(BranchStock.objects.filter(product=system).exists())

    def test_the_system_products_are_not_catalogue_rows(self):
        self.custom_sale()
        client = self.caps(*BASE, CUSTOM, 'products.view', 'products.manage', slug='catalogo')
        listed = client.get('/api/admin/products/?page_size=100')
        self.assertEqual(listed.status_code, 200, listed.content)
        rows = listed.json()['results'] if isinstance(listed.json(), dict) else listed.json()
        names = {row['name'] for row in rows}
        self.assertIn('Cable USB-C', names)
        self.assertNotIn('Producto personalizado', names)
        self.assertNotIn('Servicio personalizado', names)
        system = Product.objects.get(company=self.company, system_role=Product.SYSTEM_CUSTOM_GOOD)
        self.assertEqual(client.get(f'/api/admin/products/{system.pk}/').status_code, 404)
        self.assertEqual(client.patch(f'/api/admin/products/{system.pk}/', {'is_active': True},
                                      format='json').status_code, 404)
        self.assertEqual(client.post(f'/api/admin/products/{system.pk}/unarchive/', {'reason': 'Volver a vender'},
                                     format='json').status_code, 404)
        system.refresh_from_db()
        self.assertFalse(system.is_active)

    def test_the_database_refuses_a_system_product_that_could_be_sold(self):
        from django.db import IntegrityError, transaction
        self.custom_sale()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Product.objects.filter(company=self.company, system_role=Product.SYSTEM_CUSTOM_GOOD).update(
                is_active=True, archived_at=None)

    def test_the_database_refuses_a_custom_line_that_is_stock(self):
        from django.db import IntegrityError, transaction
        order = self.custom_sale()
        line = order.items.get(line_kind=OrderItem.LINE_CUSTOM_GOOD)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.objects.filter(pk=line.pk).update(supply_origin=OrderItem.SUPPLY_SUPPLIER)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrderItem.objects.filter(pk=line.pk).update(custom_availability='')

    def test_best_sellers_never_list_a_system_product(self):
        from store.inventory_services import get_best_selling_products
        self.custom_sale()
        ids = {row['product_id'] for row in get_best_selling_products(company=self.company)}
        self.assertEqual(ids, {self.cable.pk})

    def test_every_reader_names_the_line_by_what_was_typed(self):
        from store.serializers import AdminOrderItemSerializer, OrderItemSerializer
        from store.v1_customer_serializers import V1CustomerOrderItemSerializer
        from store.v1_internal_serializers import V1InternalOrderItemSerializer
        order = self.custom_sale()
        line = order.items.get(line_kind=OrderItem.LINE_CUSTOM_SERVICE)
        admin = AdminOrderItemSerializer(line).data
        self.assertEqual((admin['product_name'], admin['line_kind'], admin['unit_code']),
                         ('Configuración y migración de datos', 'custom_service', 'ZZ'))
        web = OrderItemSerializer(line, context={}).data
        self.assertEqual(web['product']['name'], 'Configuración y migración de datos')
        self.assertEqual(web['product']['image_url'], '')
        app = V1CustomerOrderItemSerializer(line, context={}).data
        self.assertEqual((app['product_name'], app['product_slug'], app['image_url']),
                         ('Configuración y migración de datos', '', ''))
        internal = V1InternalOrderItemSerializer(line).data
        self.assertEqual((internal['product_name'], internal['product_slug']),
                         ('Configuración y migración de datos', ''))
        catalogue = AdminOrderItemSerializer(order.items.get(line_kind=OrderItem.LINE_CATALOG)).data
        self.assertEqual(catalogue['product_name'], 'Cable USB-C')

    def test_the_sale_answer_names_the_typed_lines(self):
        res = self.sell(items=[{'product': self.cable.pk, 'quantity': 1}], custom_lines=[service()],
                        amount_received='200.00')
        items = res.json()['items']
        self.assertEqual([(i['name'], i['line_kind'], i['product']) for i in items],
                         [('Cable USB-C', 'catalog', self.cable.pk),
                          ('Configuración y migración de datos', 'custom_service', None)])

    def test_a_service_may_name_the_customers_device(self):
        phone = Product.objects.create(company=self.company, name='Teléfono serie', slug='tel-serie-2',
                                       price='900.00', is_serialized=True)
        StockUnit.objects.create(company=self.company, product=phone, branch=self.branch_a,
                                 imei='356938035643809', serial_number='SNCUSTOM02')
        res = self.sell(items=[], custom_lines=[service(description='Cambio de batería IMEI 356938035643809')],
                        amount_received='80.00')
        self.assertEqual(res.status_code, 201, res.content)

    def test_the_context_says_whether_the_till_may_type_lines(self):
        self.assertTrue(self.client.get('/api/admin/pos/context/').json()['can_sell_custom_lines'])
        without = self.caps(*BASE, slug='sin-tipear')
        self.assertFalse(without.get('/api/admin/pos/context/').json()['can_sell_custom_lines'])

    def test_no_preset_grants_the_capability(self):
        from store.capabilities import DEFAULT_ADMIN_CAPABILITY_CODES, EXPLICIT_GRANT_CODES
        from store.models import CompanyRole
        from store.tenancy import LEGACY_ROLE_CAPABILITIES
        self.assertIn(CUSTOM, EXPLICIT_GRANT_CODES)
        self.assertNotIn(CUSTOM, DEFAULT_ADMIN_CAPABILITY_CODES)
        for caps in LEGACY_ROLE_CAPABILITIES.values():
            self.assertNotIn(CUSTOM, caps)
        for role in CompanyRole.objects.filter(company=self.company).exclude(slug__startswith='ip1-'):
            self.assertNotIn(CUSTOM, role.capabilities, role.slug)


class CustomLineReviewFixesTest(CustomLineBase):
    """Independent review of POS-CUSTOM-01: what a typo, a collision or a revoked grant must never do."""

    def test_a_character_no_xml_holds_is_refused_when_typed(self):
        for text in ('Funda \ufffe rara', 'Funda \uffff rara', 'Cable \x9f especial', 'Equipo \u0378 raro'):
            with self.subTest(text=repr(text)):
                res = self.sell(items=[], custom_lines=[good(description=text)], amount_received='59.00')
                self.assertEqual(res.status_code, 400, res.content)
        raw = ('{"branch": %d, "items": [], "payment_method": "cash", "amount_received": "59.00", '
               '"idempotency_key": "ip1-sale-surrogate", "terms_confirmed": true, "custom_lines": '
               '[{"kind": "good", "description": "Funda \\ud800 rota", "quantity": 1, "unit_price": "59.00", '
               '"availability": "to_deliver"}]}') % self.branch_a.pk
        res = self.client.post('/api/admin/pos/sales/', raw, content_type='application/json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(Order.objects.count(), 0)

    def test_ordinary_unicode_is_welcome(self):
        res = self.sell(items=[], custom_lines=[good(description='Funda ñandú «edición» — 100% ✓ 😀')],
                        amount_received='59.00')
        self.assertEqual(res.status_code, 201, res.content)

    def test_a_catalogue_slug_does_not_block_the_system_product(self):
        Product.objects.create(company=self.company, name='Otra cosa', slug='sistema-producto-personalizado',
                               price='10.00')
        res = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(res.status_code, 201, res.content)
        system = Product.objects.get(company=self.company, system_role=Product.SYSTEM_CUSTOM_GOOD)
        self.assertEqual(system.slug, 'sistema-producto-personalizado-2')

    def test_a_sale_of_absurd_custom_money_is_a_message_not_a_database_error(self):
        lines = [good(description=f'Línea enorme {n}', quantity=1000, unit_price='999999.99') for n in range(20)]
        res = self.sell(items=[], custom_lines=lines, amount_received='1.00')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('sumar', res.json()['detail'])
        self.assertEqual(self.preview(custom_lines=lines).status_code, 400)

    def test_a_replay_does_not_outlive_the_capability(self):
        first = self.sell(items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(first.status_code, 201, first.content)
        client = self.caps(*BASE, slug='revocado')
        again = self.sell(client=client, items=[], custom_lines=[good()], amount_received='59.00')
        self.assertEqual(again.status_code, 403, again.content)
        self.assertEqual(Order.objects.count(), 1)

    def test_the_sales_note_prints_a_service_unit_and_no_code(self):
        from store.pdf_services import order_lines
        res = self.sell(items=[{'product': self.cable.pk, 'quantity': 1}], custom_lines=[service(), good()],
                        amount_received='300.00')
        rows = order_lines(Order.objects.get(pk=res.json()['order_id']))
        self.assertEqual([(r['name'], r['unit']) for r in rows],
                         [('Cable USB-C', 'UND'), ('Configuración y migración de datos', 'SERV'),
                          ('Adaptador especial de importación', 'UND')])
        self.assertEqual([r['code'] for r in rows[1:]], ['', ''])

    def test_no_catalogue_path_reaches_a_system_product(self):
        from store.import_services import CatalogueIndex
        self.sell(items=[], custom_lines=[good(), service()], amount_received='200.00')
        system = Product.objects.filter(company=self.company).exclude(system_role='')
        index = CatalogueIndex(self.company)
        for product in system:
            self.assertNotIn(product.pk, index.product_ids)
            self.assertNotIn(product.name.lower(), index.by_name)
        client = self.caps(*BASE, CUSTOM, 'products.view', 'products.manage', 'inventory.view', 'inventory.adjust',
                           slug='catalogo-total')
        for product in system:
            for url in (f'/api/admin/products/{product.pk}/images/', f'/api/admin/products/{product.pk}/barcodes/'):
                with self.subTest(url=url):
                    self.assertEqual(client.get(url).status_code, 404)
            self.assertEqual(client.patch(f'/api/admin/products/{product.pk}/sale-mode/',
                                         {'sale_mode': 'stock'}, format='json').status_code, 404)


@override_settings(**_beta_issuing_settings(RUC))
class CustomLineFiscalReviewTest(CustomLineBase):
    def setUp(self):
        super().setUp()
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.INVOICE, series='F001')
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        self.ruc = Customer.objects.create(
            company=self.company, customer_type=Customer.TYPE_BUSINESS, business_name='CLIENTE SAC',
            document_type=Order.DocumentType.RUC, document_number='20000000001')
        self.key, self.cert = self_signed_pem(RUC)

    def test_a_catalogue_name_no_xml_holds_unwinds_the_sale_and_its_number(self):
        Product.objects.filter(pk=self.cable.pk).update(name='Cable \ufffe USB')
        res = self.sell(receipt_type='boleta', expected_environment='beta', payment_method='card',
                        amount_received=None)
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(Order.objects.count(), 0)
        self.assertEqual(FiscalDocument.objects.count(), 0)
        self.assertEqual(FiscalSeries.objects.get(company=self.company, series='B001').next_number, 1)

    def test_a_credit_note_keeps_the_service_unit_of_the_original(self):
        from store.fiscal_note_services import _note_lines, create_fiscal_note
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.CREDIT_NOTE,
                                    series='FC01')

        class Up:
            def submit_invoice(self, *, filename, zip_bytes):
                return _answering(_accepted(), filename)

        res = self.sell(receipt_type='factura', expected_environment='beta', payment_method='card',
                        amount_received=None, customer=self.ruc.pk, items=[{'product': self.cable.pk, 'quantity': 1}],
                        custom_lines=[service()])
        self.assertEqual(res.status_code, 201, res.content)
        document = FiscalDocument.objects.get(order_id=res.json()['order_id'])
        signed = sign_fiscal_document(document, key_pem=self.key, cert_pem=self.cert)
        accepted = submit_fiscal_document(signed, Up())
        self.assertTrue(accepted.is_accepted)
        note, _ = create_fiscal_note(accepted, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                                     reason_description='ANULACION DE LA OPERACION', request_key='cn-custom')
        self.assertEqual([(line.description, line.unit_code) for line in _note_lines(note)],
                         [('Cable USB-C', 'NIU'), ('Configuración y migración de datos', 'ZZ')])


@override_settings(**_beta_issuing_settings(RUC))
class CustomLineRollbackGateTest(CustomLineBase):
    def run_gate(self):
        from io import StringIO

        from django.core.management import call_command
        from django.core.management.base import CommandError
        out = StringIO()
        try:
            call_command('check_custom_line_rollback', stdout=out)
            return 0, out.getvalue()
        except CommandError as exc:
            return exc.returncode, out.getvalue()

    def test_the_gate_holds_while_a_custom_document_is_unsigned_or_the_grant_lives(self):
        FiscalSeries.objects.create(company=self.company, document_type=FiscalDocumentType.RECEIPT, series='B001')
        res = self.sell(receipt_type='boleta', expected_environment='beta', payment_method='card',
                        amount_received=None, items=[], custom_lines=[service(description='Servicio 356938035643809')])
        self.assertEqual(res.status_code, 201, res.content)
        code, out = self.run_gate()
        self.assertEqual(code, 2)
        self.assertIn('unsigned_documents=1', out)
        self.assertIn('roles_with_capability=1', out)
        self.assertNotIn('356938035643809', out)
        key, cert = self_signed_pem(RUC)
        sign_fiscal_document(FiscalDocument.objects.get(order_id=res.json()['order_id']), key_pem=key, cert_pem=cert)
        from store.models import CompanyRole
        for role in CompanyRole.objects.filter(company=self.company):
            role.capabilities = [c for c in role.capabilities if c != CUSTOM]
            role.save(update_fields=['capabilities'])
        code, out = self.run_gate()
        self.assertEqual(code, 0, out)
        self.assertIn('CUSTOM_LINE_ROLLBACK_OK', out)
