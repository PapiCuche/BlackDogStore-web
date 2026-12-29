"""
SEC-MONEY-01 — money and fiscal-text integrity at the edges.

1. The web and native checkouts do not sell a line whose price is zero or less (the till already refuses it,
   INV-FAST-B): such a line is «no longer available», and no order is created.
2. A text the buyer typed that a SUNAT XML cannot hold is refused when it is typed, and — defence in depth — the
   fiscal rules refuse every text the XML builder writes before a number is spent.
3. The amounts of a debit note are finite, positive, at most two decimals and consistent with the original's IGV
   rate; otherwise a 400 and no number is reserved.
4. A manual discount that is not a finite number is the till's ordinary validation error, never a 500.
5. A coupon code is matched case-insensitively at the till, and a code that is not a string does not crash.
"""
from dataclasses import replace
from datetime import date, time
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from store.fiscal import rules
from store.fiscal.data import InvoiceData, Line, NoteData, Party
from store.models import (
    CartItem, Coupon, FiscalDocument, FiscalDocumentType, FiscalSeries, Order, Product,
)
from store import tests as store_tests
from store.tests import (
    IZIPAY_TEST_SETTINGS, SESSION_TOKEN_PATH, Fiscal5aNoteBase, Ip1PosBase, M5CheckoutBase,
    _m5_checkout_url, _m5_session_token, _pilot_company, _seeded,
)

WEB_CHECKOUT = '/api/payments/create-checkout-session/'
QUOTE = '/api/checkout/quote/'
UNAVAILABLE = 'ya no está disponible'


# ---------------------------------------------------------------------------
# 1. A line priced at zero is not sold on the web or in the app
# ---------------------------------------------------------------------------


@override_settings(**IZIPAY_TEST_SETTINGS)
class WebCheckoutZeroPriceTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.product = _seeded(Product.objects.create(
            company=_pilot_company(), name='Equipo sin precio', slug='sec-money-sin-precio',
            price=Decimal('0.00'), inventory=5,
        ))
        self.session_key = 'sec-money-zero-price-0001'
        CartItem.objects.create(session_key=self.session_key, product=self.product, quantity=1)

    def body(self, **over):
        body = {
            'session_key': self.session_key, 'customer_name': 'Ana Torres', 'customer_email': 'ana@example.com',
            'customer_phone': '936449536', 'document_type': 'dni', 'document_number': '12345678',
            'delivery_method': 'pickup_store', 'receipt_type': 'boleta',
            'accepted_terms': True, 'accepted_warranty_policy': True,
        }
        body.update(over)
        return body

    @patch(SESSION_TOKEN_PATH)
    def test_checkout_refuses_a_zero_price_line_and_creates_no_order(self, mock_token):
        mock_token.return_value = _m5_session_token()
        before = Order.objects.count()
        res = self.client.post(WEB_CHECKOUT, self.body(), format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn(UNAVAILABLE, ' '.join(res.json().get('errors', [])))
        self.assertEqual(Order.objects.count(), before)

    @patch(SESSION_TOKEN_PATH)
    def test_a_negative_price_is_refused_too(self, mock_token):
        mock_token.return_value = _m5_session_token()
        Product.objects.filter(pk=self.product.pk).update(price=Decimal('-5.00'))
        before = Order.objects.count()
        res = self.client.post(WEB_CHECKOUT, self.body(), format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(Order.objects.count(), before)

    def test_the_quote_refuses_it(self):
        res = self.client.post(QUOTE, {'session_key': self.session_key}, format='json')
        self.assertEqual(res.status_code, 400, res.content)

    def test_a_priced_product_is_still_quoted(self):
        Product.objects.filter(pk=self.product.pk).update(price=Decimal('118.00'))
        res = self.client.post(QUOTE, {'session_key': self.session_key}, format='json')
        self.assertEqual(res.status_code, 200, res.content)


@override_settings(**IZIPAY_TEST_SETTINGS)
class NativeCheckoutZeroPriceTest(M5CheckoutBase):
    @patch(SESSION_TOKEN_PATH)
    def test_the_app_refuses_a_zero_price_line_and_creates_no_order(self, mock_token):
        mock_token.return_value = _m5_session_token()
        Product.objects.filter(pk=self.product.pk).update(price=Decimal('0.00'))
        before = Order.objects.count()
        res = self.client.post(_m5_checkout_url('m5-shop'), self.body(), format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn(UNAVAILABLE, ' '.join(res.json().get('errors', [])))
        self.assertEqual(Order.objects.count(), before)


class NewDeviceWebPriceTest(SimpleTestCase):
    def test_a_new_device_of_an_unpriced_variant_is_not_for_sale(self):
        from store.unit_hold_services import price_for

        for price in (Decimal('0.00'), Decimal('-1.00'), None):
            with self.subTest(price=price):
                product = SimpleNamespace(condition_line='new', price=price)
                self.assertIsNone(price_for(SimpleNamespace(sale_price=None), product))

    def test_a_priced_new_device_keeps_its_variant_price(self):
        from store.unit_hold_services import price_for

        product = SimpleNamespace(condition_line='new', price=Decimal('3999.00'))
        self.assertEqual(price_for(SimpleNamespace(sale_price=None), product), Decimal('3999.00'))


# ---------------------------------------------------------------------------
# 2. Control characters in text that reaches the SUNAT XML
# ---------------------------------------------------------------------------


@override_settings(**IZIPAY_TEST_SETTINGS)
class WebCheckoutControlCharactersTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()
        self.product = _seeded(Product.objects.create(
            company=_pilot_company(), name='Producto con nombre', slug='sec-money-texto',
            price=Decimal('118.00'), inventory=5,
        ))
        self.session_key = 'sec-money-control-0001'
        CartItem.objects.create(session_key=self.session_key, product=self.product, quantity=1)

    def body(self, **over):
        return WebCheckoutZeroPriceTest.body(self, **over)

    @patch(SESSION_TOKEN_PATH)
    def test_a_control_character_in_any_buyer_text_is_a_400_on_that_field(self, mock_token):
        mock_token.return_value = _m5_session_token()
        cases = {
            'customer_name': 'Juan\x0bPerez',
            'address_line': 'Calle\x1b 1',
            'city': 'Are\x07quipa',
            'district': 'Cerca\x0cdo',
            'reference': 'Frente\x0b al parque',
            'notes': 'Llamar\x1b antes',
            'document_number': '1234567\x0b',
            'customer_phone': '936\x0b449536',
        }
        for field, value in cases.items():
            with self.subTest(field=field):
                before = Order.objects.count()
                res = self.client.post(WEB_CHECKOUT, self.body(**{field: value}), format='json')
                self.assertEqual(res.status_code, 400, res.content)
                self.assertIn(field, res.json())
                self.assertEqual(Order.objects.count(), before)

    @patch(SESSION_TOKEN_PATH)
    def test_line_breaks_in_the_notes_are_still_accepted(self, mock_token):
        mock_token.return_value = _m5_session_token()
        res = self.client.post(WEB_CHECKOUT, self.body(notes='Primera línea\nSegunda línea'), format='json')
        self.assertEqual(res.status_code, 200, res.content)


@override_settings(**IZIPAY_TEST_SETTINGS)
class NativeCheckoutControlCharactersTest(M5CheckoutBase):
    def test_a_control_character_in_the_name_is_a_400(self):
        before = Order.objects.count()
        res = self.client.post(_m5_checkout_url('m5-shop'), self.body(customer_name='Juan\x0bPerez'), format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('customer_name', res.json())
        self.assertEqual(Order.objects.count(), before)

    def test_a_control_character_in_the_address_is_a_400(self):
        res = self.client.post(_m5_checkout_url('m5-shop'), self.body(
            delivery_method='delivery_arequipa', address_line='Calle\x1b 1', city='Arequipa', district='Cercado',
        ), format='json')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertIn('address_line', res.json())


class CustomerWriteControlCharactersTest(SimpleTestCase):
    def test_staff_cannot_store_a_control_character_in_a_customer_name_or_address(self):
        from store.serializers import CustomerWriteSerializer

        for field in ('first_name', 'last_name', 'business_name', 'address_line', 'district', 'city'):
            with self.subTest(field=field):
                serializer = CustomerWriteSerializer(data={field: 'Ana\x0bTorres'}, partial=True)
                self.assertFalse(serializer.is_valid())
                self.assertIn(field, serializer.errors)

    def test_a_clean_name_is_accepted(self):
        from store.serializers import CustomerWriteSerializer

        serializer = CustomerWriteSerializer(data={'first_name': 'Ana María'}, partial=True)
        self.assertTrue(serializer.is_valid(), serializer.errors)


def _line(description='Producto'):
    return Line(description=description, quantity=Decimal('1'), unit_code='NIU', unit_price=Decimal('100.00'),
                unit_price_with_tax=Decimal('118.00'), line_amount=Decimal('100.00'), tax_amount=Decimal('18.00'),
                tax_percent=Decimal('18.00'))


def _invoice(customer=None, supplier=None, **over):
    data = dict(
        document_type='01', serie='F001', correlativo=1, issue_date=date(2026, 12, 1), issue_time=time(10, 0),
        currency='PEN', supplier=supplier or Party('6', '20123456789', 'EMISOR SAC', address_line='Av. 1'),
        customer=customer or Party('6', '20111111111', 'CLIENTE SAC'), lines=(_line(),),
        taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), total=Decimal('118.00'),
        amount_in_words='CIENTO DIECIOCHO CON 00/100 SOLES',
    )
    data.update(over)
    return InvoiceData(**data)


def _note(reason='ANULACION DE LA OPERACION', customer=None, supplier=None, **over):
    data = dict(
        document_type='07', serie='F001', correlativo=1, issue_date=date(2026, 12, 1), issue_time=time(10, 0),
        currency='PEN', supplier=supplier or Party('6', '20123456789', 'EMISOR SAC'),
        customer=customer or Party('6', '20111111111', 'CLIENTE SAC'), lines=(_line(),),
        taxable_amount=Decimal('100.00'), tax_amount=Decimal('18.00'), total=Decimal('118.00'),
        amount_in_words='CIENTO DIECIOCHO CON 00/100 SOLES', original_id='F001-9', original_type='01',
        reason_code='01', reason_description=reason,
    )
    data.update(over)
    return NoteData(**data)


class FiscalRulesXmlTextTest(SimpleTestCase):
    def test_the_clean_documents_pass(self):
        rules.validate(_invoice())
        rules.validate_note(_note())

    def test_every_party_text_the_xml_carries_is_checked(self):
        bad = 'CLIENTE\x0bSAC'
        cases = {
            'customer legal name': _invoice(customer=Party('6', '20111111111', bad)),
            'boleta customer name': _invoice(document_type='03', serie='B001',
                                             customer=Party('1', '12345678', bad)),
            'customer document': _invoice(document_type='03', serie='B001',
                                          customer=Party('1', '1234567\x0b', 'ANA')),
            'supplier legal name': _invoice(supplier=Party('6', '20123456789', bad)),
            'supplier trade name': _invoice(supplier=Party('6', '20123456789', 'EMISOR SAC', trade_name=bad)),
            'supplier address': _invoice(supplier=Party('6', '20123456789', 'EMISOR SAC', address_line=bad)),
            'extra note': _invoice(notes=(bad,)),
            'item code': _invoice(lines=(replace(_line(), item_code='A\x0b1'),)),
        }
        for label, data in cases.items():
            with self.subTest(label):
                with self.assertRaises(rules.FiscalRuleError):
                    rules.validate(data)

    def test_a_note_reason_or_party_with_a_control_character_is_refused(self):
        cases = {
            'reason': _note(reason='ANULACION\x0b'),
            'customer': _note(customer=Party('6', '20111111111', 'CLIENTE\x1bSAC')),
            'supplier address': _note(supplier=Party('6', '20123456789', 'EMISOR SAC', address_line='Av\x0b 1')),
        }
        for label, data in cases.items():
            with self.subTest(label):
                with self.assertRaises(rules.FiscalRuleError):
                    rules.validate_note(data)


class FiscalIssueControlCharacterTest(Fiscal5aNoteBase):
    def test_an_invoice_for_a_name_the_xml_cannot_hold_spends_no_number(self):
        from store.fiscal_services import FiscalError, get_or_create_fiscal_document

        order = self._paid_invoice_order()
        Order.objects.filter(pk=order.pk).update(customer_name='CLIENTE\x0bSAC')
        order.refresh_from_db()
        with self.assertRaises(FiscalError):
            get_or_create_fiscal_document(order, expected_environment='beta')
        self.series_fac.refresh_from_db()
        self.assertEqual(self.series_fac.next_number, 1)
        self.assertFalse(FiscalDocument.objects.filter(order=order).exists())

    def test_a_credit_note_reason_with_a_control_character_spends_no_number(self):
        from store.fiscal_note_services import create_fiscal_note
        from store.fiscal_services import FiscalError

        original = self._accepted_invoice()
        with self.assertRaises(FiscalError):
            create_fiscal_note(original, note_type=FiscalDocumentType.CREDIT_NOTE, reason_code='01',
                               reason_description='ANULACION\x0bDE LA OPERACION', request_key='sec-nc-1')
        self.series_nc.refresh_from_db()
        self.assertEqual(self.series_nc.next_number, 1)
        self.assertFalse(FiscalDocument.objects.filter(original_document=original).exists())


# ---------------------------------------------------------------------------
# 3. Debit-note amounts
# ---------------------------------------------------------------------------


@override_settings(
    FISCAL_ENABLED=True, FISCAL_SOL_RUC='20100066603',
    FISCAL_SOL_USER='MODDATOS', FISCAL_SOL_PASSWORD='moddatos',
)
class DebitNoteAmountApiTest(TestCase):
    # The fixture of `Fiscal5aNoteApiTest` (an accepted original and an issuer), without re-running its tests.
    # Read through the module, not imported by name: a test class imported here would run its tests again.
    setUp = store_tests.Fiscal5aNoteApiTest.setUp
    _order = store_tests.Fiscal5aNoteApiTest._order
    _accepted_original = store_tests.Fiscal5aNoteApiTest._accepted_original
    _as = store_tests.Fiscal5aNoteApiTest._as
    _post_note = store_tests.Fiscal5aNoteApiTest._post_note
    _with_key = staticmethod(store_tests.Fiscal5aNoteApiTest._with_key)

    def debit(self, taxable, tax):
        return self._post_note(kind='debit-notes', body={
            'reason_code': '02', 'reason_description': 'INTERES POR MORA',
            'taxable_amount': taxable, 'tax_amount': tax})

    def next_number(self):
        return FiscalSeries.objects.get(company=self.company, document_type=FiscalDocumentType.DEBIT_NOTE).next_number

    def test_amounts_that_are_not_finite_positive_cents_are_refused_before_any_number(self):
        start = self.next_number()
        for taxable, tax in [('NaN', '1.80'), ('10.00', 'NaN'), ('Infinity', '1.80'), ('10.00', '-Infinity'),
                             ('-10.00', '-1.80'), ('0', '0'), ('0.00', '1.80'), ('10.00', '0'),
                             ('10.001', '1.80'), ('10.00', '1.801'), ('abc', '1.80'), (True, '1.80'), (['10.00'], '1.80')]:
            with self.subTest(taxable=taxable, tax=tax):
                res = self.debit(taxable, tax)
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(self.next_number(), start)
        self.assertFalse(FiscalDocument.objects.filter(document_type=FiscalDocumentType.DEBIT_NOTE).exists())

    def test_a_tax_that_is_not_the_original_rate_is_refused(self):
        start = self.next_number()
        res = self.debit('10.00', '5.00')
        self.assertEqual(res.status_code, 400, res.content)
        self.assertEqual(self.next_number(), start)

    def test_a_consistent_debit_note_is_still_issued(self):
        res = self.debit('10.00', '1.80')
        self.assertEqual(res.status_code, 201, res.content)
        self.assertEqual(res.data['total'], '11.80')


class DebitNoteAmountServiceTest(Fiscal5aNoteBase):
    def test_the_service_refuses_the_same_amounts_before_any_number(self):
        from store.fiscal_note_services import create_fiscal_note
        from store.fiscal_services import FiscalError

        original = self._accepted_invoice()
        for taxable, tax in [(Decimal('NaN'), Decimal('1.80')), (Decimal('Infinity'), Decimal('1.80')),
                             (Decimal('-10.00'), Decimal('-1.80')), (Decimal('10.005'), Decimal('1.80')),
                             (Decimal('10.00'), Decimal('9.00'))]:
            with self.subTest(taxable=taxable, tax=tax):
                with self.assertRaises(FiscalError):
                    create_fiscal_note(original, note_type=FiscalDocumentType.DEBIT_NOTE, reason_code='02',
                                       reason_description='INTERES', request_key='',
                                       taxable_amount=taxable, tax_amount=tax)
                self.series_nd.refresh_from_db()
                self.assertEqual(self.series_nd.next_number, 1)


# ---------------------------------------------------------------------------
# 4 + 5. POS manual discount and coupon code
# ---------------------------------------------------------------------------


class PosDiscountInputTest(TestCase):
    def setUp(self):
        from store.tests import _saas_company

        self.company = _saas_company('Tienda SEC', 'sec-money-pos', tax_id='20781000077')
        self.coupon = Coupon.objects.create(company=self.company, code='VERANO10', discount_percent=10)

    def resolve(self, **kwargs):
        from store.pos_services import resolve_discount

        return resolve_discount(self.company, Decimal('100.00'), **kwargs)

    def test_a_manual_discount_that_is_not_finite_is_a_validation_error(self):
        from store.pos_services import DiscountError

        for kind in ('percent', 'amount'):
            for value in ('NaN', 'Infinity', '-Infinity', 'sNaN', Decimal('NaN'), Decimal('Infinity')):
                with self.subTest(kind=kind, value=value):
                    with self.assertRaises(DiscountError):
                        self.resolve(manual_type=kind, manual_value=value, reason='Cliente frecuente',
                                     may_apply_manual=True)

    def test_a_lowercase_coupon_code_finds_the_coupon(self):
        result = self.resolve(coupon_code='  verano10 ')
        self.assertEqual(result['coupon'], self.coupon)
        self.assertEqual(result['amount'], Decimal('10.00'))

    def test_a_coupon_code_that_is_not_a_string_does_not_crash(self):
        from store.pos_services import DiscountError, request_fingerprint

        for code in (['VERANO10'], {'code': 'VERANO10'}, 12345):
            with self.subTest(code=code):
                with self.assertRaises(DiscountError):
                    self.resolve(coupon_code=code)
                request_fingerprint(company=self.company.pk, branch=1, customer_id=None, seller_id=None,
                                    payment_method='cash', items=[], coupon_code=code)


class PosDiscountApiTest(Ip1PosBase):
    def test_a_non_string_coupon_is_a_400_not_a_500(self):
        from store.test_pos_reconcile import _web_login

        client = _web_login('ip1_caja')
        for code in (['VERANO10'], 12345):
            with self.subTest(code=code):
                res = client.post('/api/admin/pos/preview/', {
                    'branch': self.branch_a.pk, 'items': [{'product': self.cable.pk, 'quantity': 1}],
                    'coupon_code': code}, format='json')
                self.assertEqual(res.status_code, 400, res.content)
                sale = client.post('/api/admin/pos/sales/', self.sale_body(coupon_code=code), format='json')
                self.assertEqual(sale.status_code, 400, sale.content)
        self.assertEqual(Order.objects.count(), 0)

    def test_a_manual_discount_that_is_not_finite_is_a_400_not_a_500(self):
        from store.test_pos_reconcile import _web_login

        self.only_caps('sales.pos.use', 'sales.notes.manage', 'sales.discounts.apply', slug='sec-dto')
        client = _web_login('ip1_caja')
        for kind, value in (('amount', 'NaN'), ('amount', 'Infinity'), ('percent', 'NaN'), ('percent', 'Infinity')):
            with self.subTest(kind=kind, value=value):
                over = {'manual_discount_type': kind, 'manual_discount_value': value, 'discount_reason': 'Cliente'}
                res = client.post('/api/admin/pos/preview/', {
                    'branch': self.branch_a.pk, 'items': [{'product': self.cable.pk, 'quantity': 1}], **over,
                }, format='json')
                self.assertEqual(res.status_code, 400, res.content)
                sale = client.post('/api/admin/pos/sales/', self.sale_body(**over), format='json')
                self.assertEqual(sale.status_code, 400, sale.content)
        self.assertEqual(Order.objects.count(), 0)
