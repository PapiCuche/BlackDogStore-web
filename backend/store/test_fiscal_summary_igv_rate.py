"""
RC-IGV-RATE-01 — every line of the Resumen Diario declares the IGV rate (`cbc:Percent`).

Found by the R18 BETA evidence (2026-12-04 18:03, SUNAT BETA, real answer): the summary RC-20261204-1 was refused with
2992 «El XML no contiene el tag de la tasa del tributo de la línea … Tasa del tributo faltante para código 1000».
The line's `cac:TaxCategory` had the scheme (1000 IGV VAT) but no `cbc:Percent`. Without an accepted summary a boleta
is never reported to SUNAT.
"""
from datetime import date
from decimal import Decimal

from django.test import SimpleTestCase
from lxml import etree

from store.fiscal.summary import (
    SummaryData, SummaryLine, SummaryStructureError, build_summary_xml, validate_summary_structure,
)

SAC = 'urn:sunat:names:specification:ubl:peru:schema:xsd:SunatAggregateComponents-1'
CBC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2'
CAC = 'urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2'


def _line(**kw):
    base = dict(line_id=1, document_type='03', document_id='B001-193', customer_doc_type='-',
                customer_doc_number='-', condition_code='1', total=Decimal('118.00'),
                taxable_amount=Decimal('100.00'), exempt_amount=Decimal('0.00'),
                unaffected_amount=Decimal('0.00'), tax_amount=Decimal('18.00'), tax_percent=Decimal('18.00'))
    base.update(kw)
    return SummaryLine(**base)


def _data(*lines):
    return SummaryData(identifier='RC-20261204-1', issue_date=date(2026, 12, 4), reference_date=date(2026, 12, 4),
                       supplier_ruc='20100066603', supplier_name='EMPRESA SAC', lines=lines or (_line(),))


def _category(xml, index=0):
    line = etree.fromstring(xml).findall(f'{{{SAC}}}SummaryDocumentsLine')[index]
    return line.find(f'{{{CAC}}}TaxTotal/{{{CAC}}}TaxSubtotal/{{{CAC}}}TaxCategory')


class SummaryLineDeclaresTheIgvRateTest(SimpleTestCase):
    def test_the_line_declares_the_rate_before_the_scheme(self):
        category = _category(build_summary_xml(_data()))
        children = [etree.QName(child).localname for child in category]
        self.assertEqual(children, ['Percent', 'TaxScheme'])
        self.assertEqual(category.findtext(f'{{{CBC}}}Percent'), '18.00')
        self.assertEqual(category.findtext(f'{{{CAC}}}TaxScheme/{{{CBC}}}ID'), '1000')

    def test_each_line_declares_its_own_rate(self):
        xml = build_summary_xml(_data(_line(), _line(line_id=2, document_id='B001-194', tax_percent=Decimal('10.00'),
                                                     total=Decimal('110.00'), tax_amount=Decimal('10.00'))))
        self.assertEqual(_category(xml, 0).findtext(f'{{{CBC}}}Percent'), '18.00')
        self.assertEqual(_category(xml, 1).findtext(f'{{{CBC}}}Percent'), '10.00')

    def test_a_line_without_the_rate_cannot_be_built(self):
        with self.assertRaises(TypeError):
            SummaryLine(line_id=1, document_type='03', document_id='B001-193', customer_doc_type='-',
                        customer_doc_number='-', condition_code='1', total=Decimal('118.00'),
                        taxable_amount=Decimal('100.00'), exempt_amount=Decimal('0.00'),
                        unaffected_amount=Decimal('0.00'), tax_amount=Decimal('18.00'))

    def test_the_structure_check_refuses_a_line_without_the_rate(self):
        root = etree.fromstring(build_summary_xml(_data()))
        category = root.find(f'{{{SAC}}}SummaryDocumentsLine/{{{CAC}}}TaxTotal/{{{CAC}}}TaxSubtotal/{{{CAC}}}TaxCategory')
        category.remove(category.find(f'{{{CBC}}}Percent'))
        with self.assertRaises(SummaryStructureError):
            validate_summary_structure(etree.tostring(root))

    def test_a_valid_summary_still_passes(self):
        validate_summary_structure(build_summary_xml(_data()))


class SummaryServiceTakesTheRateFromTheBoletaTest(SimpleTestCase):
    def test_the_rate_is_the_boletas_own(self):
        from store.fiscal_summary_services import _line_percent

        class Doc:
            tax_rate = Decimal('0.1800')
        self.assertEqual(_line_percent(Doc()), Decimal('18.00'))
        Doc.tax_rate = Decimal('0.1000')
        self.assertEqual(_line_percent(Doc()), Decimal('10.00'))
