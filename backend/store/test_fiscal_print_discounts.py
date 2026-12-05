"""
FISCAL-PDF-01 — every discount a boleta or factura declares is visible on its printed papers.

ERP-FISCAL-6 declares a discount where it was born (Catálogo N.º 53):

  * a coupon or a manual discount is GLOBAL: one `/Invoice/cac:AllowanceCharge` with code `02`. The lines
    go out undiscounted and the allowance lowers the base: Op. gravada = Σ V. venta − Dscto. global
    (regla 3277). `cbc:AllowanceTotalAmount` is intentionally absent.
  * a promotion lowers the lines it touched: `cac:InvoiceLine/cac:AllowanceCharge` with code `00`.

The A4 printed the lines and «Op. gravada» but not the global discount, so a factura of one item at
S/ 169.00 with S/ 159.00 off showed the line at 143.22 and Op. gravada 8.47 with nothing in between. The
80 mm roll and the ESC/POS ticket did not print any discount at all.

What is fixed here:

  * the parser reads the document-level allowances of the SIGNED XML (no recomputation from the sale);
  * the context exposes the global discount, the line discounts, «valor de venta antes de descuentos»
    (Σ of the lines' values before their own discounts) and the total of discounts, all sums of XML
    amounts, without IGV, as the XML states them;
  * A4, 80 mm and ESC/POS print «Valor sin dsctos.», «Dsctos. ítems s/IGV» / «Dscto. global s/IGV»,
    «Op. gravada», «IGV» and the total when a discount exists; the rolls also print, under each line, the
    discount its V. venta already includes («Incl. dscto. s/IGV»). The totals row is never called «V. venta»
    or «Valor de venta»: on the lines that name is the value AFTER the line's discount;
  * the printed rows reconcile: valor de venta − descuentos = op. gravada; op. gravada + IGV = total;
  * a document without discounts prints exactly what it printed before (its goldens do not move);
  * a note (07/08) prints only what its own XML contains.

Nothing of this lives in the frontend: it only downloads the PDF and the ESC/POS bytes the backend draws.
"""
import re
from decimal import Decimal

from django.test import SimpleTestCase

from store.fiscal.representation import RepAllowance, parse_signed_invoice_for_representation
from store.fiscal_pdf_services import (
    build_fiscal_context, generate_fiscal_pdf, generate_fiscal_ticket_pdf, render_fiscal_a4,
    render_fiscal_ticket,
)
from store.fiscal.testing import self_signed_pem
from store.fiscal_services import get_or_create_fiscal_document, sign_fiscal_document
from store.models import Coupon, DiscountSource, Order, PaymentMethod
from store.printing import escpos, escpos_reader
from store.test_document_design import page_texts
from store.test_fiscal_print import ISSUER_RUC
from store.test_fiscal_promo_lines import PromotedFiscalFixtures
from store.test_thermal_widths import assert_fits
from store.tests import _c1_product, _c1_sale, _c1_stock

ZERO = Decimal('0.00')


def _money(text: str) -> Decimal:
    return Decimal(text)


class DiscountedFiscalFixtures(PromotedFiscalFixtures):
    """The promoted fixtures, plus counter sales with a manual discount and with a coupon."""

    def setUp(self):
        super().setUp()
        branch = self.company.default_inventory_branch
        self.watch = _c1_product(self.company, 'Correa deportiva', '169.00')
        self.earbuds = _c1_product(self.company, 'Audífonos con cable', '50.00')
        for product in (self.watch, self.earbuds):
            _c1_stock(branch, product, 50)

    def sell(self, items, receipt_type=Order.ReceiptType.FACTURA, **kw):
        if receipt_type == Order.ReceiptType.FACTURA:
            kw.setdefault('customer', self.ruc_customer.pk)
        order, _ = _c1_sale(
            actor=self.seller, company=self.company, branch=self.company.default_inventory_branch,
            items=[{'product': product.pk, 'quantity': quantity} for product, quantity in items],
            payment_method=PaymentMethod.CARD, receipt_type=receipt_type, **kw)
        document, _ = get_or_create_fiscal_document(order, expected_environment='beta')
        key, cert = self_signed_pem(ISSUER_RUC)
        return order, sign_fiscal_document(document, key_pem=key, cert_pem=cert)

    def manual_169_to_10(self):
        """The production case: one item at S/ 169.00 with S/ 159.00 off, paid S/ 10.00, on a factura."""
        order, document = self.sell(
            [(self.watch, 1)], may_apply_manual_discount=True, manual_discount_type='amount',
            manual_discount_value='159.00', discount_reason='Cortesía')
        self.assertEqual((order.discount_source, order.total), (DiscountSource.MANUAL, Decimal('10.00')))
        return document

    def coupon_percent(self):
        Coupon.objects.create(company=self.company, code='DIEZ', discount_percent=10)
        order, document = self.sell([(self.charger, 1), (self.earbuds, 1)], coupon_code='DIEZ')
        self.assertEqual(order.discount_source, DiscountSource.COUPON)
        return document

    @staticmethod
    def rep(document):
        return parse_signed_invoice_for_representation(document.signed_xml)


# ---------------------------------------------------------------------------
# The parser
# ---------------------------------------------------------------------------

_NS = ('xmlns="urn:oasis:names:specification:ubl:schema:xsd:{root}-2" '
       'xmlns:cac="urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2" '
       'xmlns:cbc="urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"')


def _allowance(charge='false', code='02', amount='10.00', base='50.00', currency='PEN'):
    base_node = f'<cbc:BaseAmount currencyID="{currency}">{base}</cbc:BaseAmount>' if base is not None else ''
    return ('<cac:AllowanceCharge>'
            f'<cbc:ChargeIndicator>{charge}</cbc:ChargeIndicator>'
            f'<cbc:AllowanceChargeReasonCode>{code}</cbc:AllowanceChargeReasonCode>'
            f'<cbc:Amount currencyID="{currency}">{amount}</cbc:Amount>{base_node}'
            '</cac:AllowanceCharge>')


def _xml(*allowances, line_allowances=(), root='Invoice') -> bytes:
    line, quantity = {'Invoice': ('InvoiceLine', 'InvoicedQuantity'),
                      'CreditNote': ('CreditNoteLine', 'CreditedQuantity')}[root]
    return (
        f'<{root} {_NS.format(root=root)}>'
        '<cbc:ID>F001-1</cbc:ID><cbc:IssueDate>2026-03-09</cbc:IssueDate>'
        '<cbc:DocumentCurrencyCode>PEN</cbc:DocumentCurrencyCode>'
        + ''.join(allowances) +
        f'<cac:{line}><cbc:ID>1</cbc:ID><cbc:{quantity} unitCode="NIU">1.00</cbc:{quantity}>'
        '<cbc:LineExtensionAmount currencyID="PEN">50.00</cbc:LineExtensionAmount>'
        + ''.join(line_allowances) +
        '<cac:Item><cbc:Description>Artículo</cbc:Description></cac:Item>'
        '<cac:Price><cbc:PriceAmount currencyID="PEN">50.00</cbc:PriceAmount></cac:Price>'
        f'</cac:{line}></{root}>'
    ).encode('utf-8')


class DocumentAllowanceParserTest(SimpleTestCase):
    def test_a_global_02_discount_is_read(self):
        rep = parse_signed_invoice_for_representation(_xml(_allowance(amount='12.71', base='127.12')))
        self.assertEqual(rep.allowances, (RepAllowance(charge=False, reason_code='02', amount=Decimal('12.71'),
                                                       base_amount=Decimal('127.12'), currency='PEN'),))
        self.assertEqual(rep.global_discount, Decimal('12.71'))

    def test_no_document_allowance_is_tolerated(self):
        rep = parse_signed_invoice_for_representation(_xml())
        self.assertEqual(rep.allowances, ())
        self.assertIsNone(rep.global_discount)

    def test_a_line_allowance_is_not_taken_for_a_global_one(self):
        rep = parse_signed_invoice_for_representation(_xml(line_allowances=[_allowance(code='00')]))
        self.assertEqual(rep.allowances, ())
        self.assertIsNone(rep.global_discount)
        self.assertEqual(rep.lines[0].line_discount, Decimal('10.00'))

    def test_charges_and_other_codes_are_read_but_not_printed_as_the_global_discount(self):
        rep = parse_signed_invoice_for_representation(_xml(
            _allowance(charge='true', code='50', amount='3.00'), _allowance(code='03', amount='2.00')))
        self.assertEqual([(a.charge, a.reason_code, a.amount) for a in rep.allowances],
                         [(True, '50', Decimal('3.00')), (False, '03', Decimal('2.00'))])
        self.assertIsNone(rep.global_discount)

    def test_two_global_discounts_are_summed_and_a_missing_base_is_none(self):
        rep = parse_signed_invoice_for_representation(_xml(
            _allowance(amount='6.00', base=None), _allowance(amount='4.00')))
        self.assertIsNone(rep.allowances[0].base_amount)
        self.assertEqual(rep.global_discount, Decimal('10.00'))

    def test_a_credit_note_reads_only_what_its_xml_has(self):
        self.assertIsNone(parse_signed_invoice_for_representation(_xml(root='CreditNote')).global_discount)
        rep = parse_signed_invoice_for_representation(_xml(_allowance(amount='5.00'), root='CreditNote'))
        self.assertEqual(rep.global_discount, Decimal('5.00'))


class SignedGlobalAllowanceTest(DiscountedFiscalFixtures):
    def test_the_signed_manual_discount_is_read_from_the_xml(self):
        rep = self.rep(self.manual_169_to_10())
        (allowance,) = rep.allowances
        self.assertEqual((allowance.charge, allowance.reason_code, allowance.amount, allowance.base_amount,
                          allowance.currency),
                         (False, '02', Decimal('134.75'), Decimal('143.22'), 'PEN'))
        self.assertEqual((rep.lines[0].line_amount, rep.taxable_amount, rep.tax_amount, rep.payable_amount),
                         (Decimal('143.22'), Decimal('8.47'), Decimal('1.53'), Decimal('10.00')))


# ---------------------------------------------------------------------------
# The context
# ---------------------------------------------------------------------------

class DiscountContextTest(DiscountedFiscalFixtures):
    def test_a_global_discount(self):
        ctx = build_fiscal_context(self.manual_169_to_10())
        self.assertEqual(ctx['global_discount'], Decimal('134.75'))
        self.assertIsNone(ctx['item_discounts'])
        self.assertEqual(ctx['value_before_discounts'], Decimal('143.22'))
        self.assertEqual(ctx['discounts_total'], Decimal('134.75'))
        self.assertEqual(ctx['lines'][0]['discount'], None)

    def test_line_discounts(self):
        document = self.promoted_invoice()
        ctx = build_fiscal_context(document)
        lines = self.rep(document).lines
        discounts = sum(line.line_discount or ZERO for line in lines)
        self.assertIsNone(ctx['global_discount'])
        self.assertEqual(ctx['item_discounts'], discounts)
        self.assertEqual(ctx['discounts_total'], discounts)
        self.assertEqual(ctx['value_before_discounts'], sum(line.line_amount for line in lines) + discounts)
        self.assertEqual(ctx['value_before_discounts'] - ctx['discounts_total'], ctx['taxable_amount'])

    def test_no_discount(self):
        ctx = build_fiscal_context(self.invoice())
        self.assertIsNone(ctx['global_discount'])
        self.assertIsNone(ctx['item_discounts'])
        self.assertIsNone(ctx['discounts_total'])
        self.assertEqual(ctx['value_before_discounts'], ctx['taxable_amount'])


# ---------------------------------------------------------------------------
# The papers
# ---------------------------------------------------------------------------

def _a4_text(pdf: bytes) -> str:
    return ' '.join(page_texts(pdf))


def _escpos_text(data: bytes) -> str:
    return '\n'.join(escpos_reader.text(data))


#: The totals of each paper: label, then the amount. A discount is printed negative («-S/ 134.75»).
_A4 = {'before': r'Valor sin dsctos\.: S/ (\S+)', 'items': r'Dsctos\. ítems s/IGV: -S/ (\S+)',
       'global': r'Dscto\. global s/IGV: -S/ (\S+)', 'taxable': r'Op\. gravada: S/ (\S+)',
       'tax': r'IGV \(18%\): S/ (\S+)', 'total': r'IMPORTE TOTAL: S/ (\S+)'}
_ROLL = {'before': r'Valor sin dsctos\.\s+S/ (\S+)', 'items': r'Dsctos\. ítems s/IGV\s+-S/ (\S+)',
         'global': r'Dscto\. global s/IGV\s+-S/ (\S+)', 'taxable': r'Op\. gravada\s+S/ (\S+)',
         'tax': r'IGV \(18%\)\s+S/ (\S+)', 'total': r'TOTAL\s+S/ (\S+)'}


class PrintedDiscountsTest(DiscountedFiscalFixtures):
    def papers(self, document):
        ctx = build_fiscal_context(document)
        return {
            'a4': (_a4_text(generate_fiscal_pdf(document)), _A4),
            'ticket80': (_a4_text(generate_fiscal_ticket_pdf(document)), _ROLL),
            'escpos': (_escpos_text(escpos.fiscal_ticket_from_ctx(ctx)), _ROLL),
        }

    def printed_totals(self, text, patterns):
        found = {}
        for name, pattern in patterns.items():
            matches = re.findall(pattern, text)
            if name == 'total':
                matches = matches[-1:]
            self.assertLessEqual(len(matches), 1, (name, text))
            found[name] = _money(matches[0]) if matches else None
        return found

    def assert_reconciles(self, document, *, global_discount, item_discounts):
        rep = self.rep(document)
        for paper, (text, patterns) in self.papers(document).items():
            with self.subTest(paper=paper):
                got = self.printed_totals(text, patterns)
                self.assertEqual(got['global'], global_discount)
                self.assertEqual(got['items'], item_discounts)
                discounts = (got['global'] or ZERO) + (got['items'] or ZERO)
                # valor de venta − descuentos = op. gravada; op. gravada + IGV = total.
                self.assertEqual(got['before'] - discounts, got['taxable'])
                self.assertEqual(got['taxable'] + got['tax'], got['total'])
                # And every one of them is the XML's.
                self.assertEqual((got['taxable'], got['tax'], got['total']),
                                 (rep.taxable_amount, rep.tax_amount, rep.payable_amount))
        return rep

    def test_a_manual_fixed_discount_169_to_10(self):
        document = self.manual_169_to_10()
        self.assert_reconciles(document, global_discount=Decimal('134.75'), item_discounts=None)
        text = _a4_text(generate_fiscal_pdf(document))
        self.assertIn('Valor sin dsctos.: S/ 143.22', text)
        self.assertIn('Dscto. global s/IGV: -S/ 134.75', text)
        self.assertIn('Op. gravada: S/ 8.47', text)

    def test_a_coupon_percent(self):
        document = self.coupon_percent()
        (allowance,) = self.rep(document).allowances
        self.assert_reconciles(document, global_discount=allowance.amount, item_discounts=None)

    def test_a_promotion_line_discount(self):
        document = self.promoted_invoice()
        lines = self.rep(document).lines
        discounts = [line.line_discount for line in lines if line.line_discount]
        self.assert_reconciles(document, global_discount=None, item_discounts=sum(discounts))
        # Each discounted line shows, right under its V. venta, the discount that V. venta ALREADY includes:
        # labelled as included, so it never reads as a second subtraction.
        ctx = build_fiscal_context(document)
        for paper, text in (('ticket80', _a4_text(generate_fiscal_ticket_pdf(document))),
                            ('escpos', _escpos_text(escpos.fiscal_ticket_from_ctx(ctx)))):
            with self.subTest(paper=paper):
                printed = re.findall(r'x S/ \S+\s+S/ (\S+)\s+Incl\. dscto\. s/IGV\s+-S/ (\S+)', text)
                self.assertEqual([_money(found) for _value, found in printed], discounts)
                by_value = {line.line_amount: line.line_discount for line in lines if line.line_discount}
                self.assertEqual({_money(value): _money(found) for value, found in printed}, by_value)
                self.assertNotRegex(text, r'(?<!Incl\. )dscto\. s/IGV\s+-S/')

    def test_the_totals_never_reuse_the_name_of_the_line_value(self):
        """«V. venta» on a line is AFTER its discount; the totals row is the value BEFORE: another name."""
        for document in (self.promoted_invoice(), self.manual_169_to_10()):
            for paper, (text, _patterns) in self.papers(document).items():
                with self.subTest(document=document.document_id, paper=paper):
                    self.assertNotIn('Valor de venta', text)
                    self.assertIn('Valor sin dsctos.', text)

    def test_the_totals_labels_fit_32_columns_on_one_line(self):
        """On the narrowest roll each discount row keeps its label and an amount up to 99 999.99 on one line."""
        ctx = build_fiscal_context(self.promoted_invoice())
        amount = Decimal('99999.99')
        ctx.update(global_discount=amount, item_discounts=amount, discounts_total=amount,
                   value_before_discounts=amount)
        ctx['lines'] = [dict(line, discount=amount) for line in ctx['lines']]
        lines = escpos_reader.text(escpos.fiscal_ticket_from_ctx(ctx, dots=384))
        for label in ('Valor sin dsctos.', 'Dsctos. ítems s/IGV', 'Dscto. global s/IGV', ' Incl. dscto. s/IGV'):
            with self.subTest(label):
                self.assertTrue(any(line.startswith(label) and line.endswith('S/ 99999.99') for line in lines),
                                lines)

    def test_without_discounts_nothing_is_added(self):
        for paper, (text, _patterns) in self.papers(self.invoice()).items():
            with self.subTest(paper=paper):
                for word in ('Valor sin dsctos.', 'Dscto', 'Dsctos'):
                    self.assertNotIn(word, text)

    def test_a_sample_context_without_the_new_keys_still_prints(self):
        """The preview builds its own context: without the new keys it prints as before."""
        ctx = build_fiscal_context(self.invoice())
        for key in ('global_discount', 'item_discounts', 'value_before_discounts', 'discounts_total'):
            ctx.pop(key)
        self.assertNotIn('Valor sin dsctos.', _a4_text(render_fiscal_a4(ctx)))
        self.assertNotIn('Valor sin dsctos.', _a4_text(render_fiscal_ticket(ctx)))
        self.assertNotIn('Valor sin dsctos.', _escpos_text(escpos.fiscal_ticket_from_ctx(ctx)))


class DiscountRollWidthsTest(DiscountedFiscalFixtures):
    def test_big_discounts_fit_every_width(self):
        big = Decimal('9999999.99')
        ctx = build_fiscal_context(self.promoted_invoice())
        ctx.update(global_discount=big, item_discounts=big, discounts_total=big, value_before_discounts=big)
        ctx['lines'] = [dict(line, discount=big, amount=big) for line in ctx['lines']]
        for dots in (576, 512, 384):
            with self.subTest(dots=dots):
                data = escpos.fiscal_ticket_from_ctx(ctx, dots=dots)
                assert_fits(self, data, dots)
                text = _escpos_text(data)
                self.assertEqual(text.count('-S/ 9999999.99'), len(ctx['lines']) + 2)

