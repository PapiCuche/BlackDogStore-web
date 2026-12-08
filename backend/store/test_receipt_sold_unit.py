"""
INV-TEXT-REVIEW-01 — a device that the company already SOLD (or wrote off) is not received again: the reception says so
with its own code and points to the return flow, instead of the generic «IMEI ya registrado».

    «Equipo vendido: registrar como devolución»

The classification is SCAN-TO-STOCK-01's (`scan_intake.receipt_standing` → `_standing`), the same words the scan door
uses. Isolation is the scan door's too:

  * a device of ANOTHER company is never read — its IMEI does not even conflict (the IMEI is unique per company);
  * a device in a branch the caller does not reach is only «already registered» (generic), never «sold», never a link;
  * an available (or reserved…) device keeps the generic duplicate message.

All identifiers are fakes generated here (Luhn-valid, prefix 35 + zeros), never real devices.
"""
from decimal import Decimal

from django.utils import timezone

from store import test_inventory_receipts as base
from store.models import Order, OrderUnit, StockMovement, StockUnit

unit = base.unit


def fake_imei(seed: int) -> str:
    """A Luhn-valid 15-digit number that no real device carries in these tests: «35» + zeros + the seed + check."""
    body = f'35{seed:012d}'
    total = 0
    for position, char in enumerate(reversed(body)):
        digit = int(char)
        if position % 2 == 0:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return body + str((10 - total % 10) % 10)


SOLD = 'unit_sold'
WRITTEN_OFF = 'unit_written_off'


class SoldUnitTest(base.ReceiptBase):
    def setUp(self):
        super().setUp()
        self.imei = fake_imei(4101)
        self.sold = StockUnit.objects.create(company=self.company, product=self.phone, branch=self.norte,
                                             serial_number='VENDIDO0001', imei=self.imei)
        StockUnit.objects.filter(pk=self.sold.pk).update(status=StockUnit.Status.SOLD)

    def issues(self, data):
        return [issue for line in data['lines'] for issue in line.get('unit_issues', [])]

    def test_a_sold_imei_of_the_company_is_a_conflict_with_its_own_code_and_the_return_link(self):
        data = self.preview(self.clerk, self.body(self.dev(self.phone, unit('NUEVA00001', self.imei))),
                            expect=200).json()
        self.assertFalse(data['ok'])
        [issue] = self.issues(data)
        self.assertEqual(issue['code'], SOLD)
        self.assertEqual(issue['field'], 'imei')
        self.assertIn('Equipo vendido: registrar como devolución', issue['message'])
        self.assertEqual(issue['return_url'], '/admin/orders')
        self.assertIn(SOLD, data['lines'][0]['codes'])
        # Never the identifier itself in the answer.
        self.assertNotIn(self.imei, str(data))

    def test_the_link_names_the_order_that_sold_it_when_there_is_one(self):
        order = Order.objects.create(
            company=self.company, fulfillment_branch=self.norte, customer_email='cliente@example.test',
            total=Decimal('10.00'), status=Order.Status.PAID, paid=True, paid_at=timezone.now())
        OrderUnit.objects.create(company=self.company, order=order, product=self.phone, unit=self.sold,
                                 method='legacy')
        data = self.preview(self.clerk, self.body(self.dev(self.phone, unit('NUEVA00002', self.imei))),
                            expect=200).json()
        [issue] = self.issues(data)
        self.assertEqual(issue['return_url'], f'/admin/orders/{order.pk}')
        self.assertNotIn('cliente@example.test', str(data))

    def test_a_sold_serial_of_the_same_variant_is_also_the_return(self):
        laptop = StockUnit.objects.create(company=self.company, product=self.laptop, branch=self.centro,
                                          serial_number='C02VENDIDO1')
        StockUnit.objects.filter(pk=laptop.pk).update(status=StockUnit.Status.SOLD)
        data = self.preview(self.clerk, self.body(self.dev(self.laptop, unit('C02VENDIDO1'))), expect=200).json()
        [issue] = self.issues(data)
        self.assertEqual((issue['code'], issue['field']), (SOLD, 'serial_number'))
        self.assertNotIn('C02VENDIDO1', str(data))

    def test_a_written_off_device_has_its_own_code_and_no_return_link(self):
        StockUnit.objects.filter(pk=self.sold.pk).update(status=StockUnit.Status.WRITTEN_OFF)
        data = self.preview(self.clerk, self.body(self.dev(self.phone, unit('NUEVA00003', self.imei))),
                            expect=200).json()
        [issue] = self.issues(data)
        self.assertEqual(issue['code'], WRITTEN_OFF)
        self.assertNotIn('return_url', issue)

    def test_an_available_duplicate_keeps_the_generic_message(self):
        StockUnit.objects.filter(pk=self.sold.pk).update(status=StockUnit.Status.AVAILABLE)
        data = self.preview(self.clerk, self.body(self.dev(self.phone, unit('NUEVA00004', self.imei))),
                            expect=200).json()
        self.assertFalse(data['ok'])
        [issue] = self.issues(data)
        self.assertNotIn('code', issue)
        self.assertNotIn('return_url', issue)
        self.assertIn('ya está registrado', issue['message'])
        self.assertNotIn('vendido', issue['message'].lower())

    def test_a_sold_device_in_a_branch_the_caller_does_not_reach_stays_generic(self):
        # `centro_only` reaches Centro only; the sold device is in Norte.
        data = self.preview(self.centro_only, self.body(self.dev(self.phone, unit('NUEVA00005', self.imei))),
                            expect=200).json()
        self.assertFalse(data['ok'])
        [issue] = self.issues(data)
        self.assertNotIn('code', issue)
        self.assertNotIn('return_url', issue)
        self.assertNotIn('vendido', str(data).lower())

    def test_another_companys_sold_device_is_never_read(self):
        foreign_imei = fake_imei(4102)
        foreign = StockUnit.objects.create(company=self.other, product=self.foreign_phone,
                                           branch=self.foreign_branch, serial_number='AJENO00001', imei=foreign_imei)
        StockUnit.objects.filter(pk=foreign.pk).update(status=StockUnit.Status.SOLD)
        data = self.preview(self.clerk, self.body(self.dev(self.phone, unit('NUEVA00006', foreign_imei))),
                            expect=200).json()
        self.assertTrue(data['ok'], data)
        self.assertEqual(self.issues(data), [])
        self.assertNotIn('vendido', str(data).lower())

    def test_the_confirmation_refuses_the_whole_receipt_and_writes_nothing(self):
        before = self.snapshot()
        free = fake_imei(4103)
        body = self.body(self.dev(self.phone, unit('NUEVA00007', free), unit('NUEVA00008', self.imei)))
        res = self.confirm(self.clerk, body, expect=400)
        self.assertEqual(res.json()['code'], 'invalid_lines')
        self.assertIn(SOLD, str(res.json()['lines']))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(StockMovement.objects.filter(product=self.phone).exists())

    def test_a_branch_without_permission_is_refused_before_anything_is_read(self):
        res = self.preview(self.centro_only, self.body(self.dev(self.phone, unit('NUEVA00009', self.imei)),
                                                        branch=self.norte.pk))
        self.assertIn(res.status_code, (403, 404))
        self.assertNotIn('vendido', res.content.decode().lower())

    def test_a_foreign_company_member_cannot_reach_the_product(self):
        res = self.preview(self.outsider, self.body(self.dev(self.phone, unit('NUEVA00010', self.imei)),
                                                     branch=self.foreign_branch.pk))
        self.assertEqual(res.status_code, 404)
        self.assertNotIn('vendido', res.content.decode().lower())
