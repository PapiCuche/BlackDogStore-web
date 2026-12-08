"""
USED-INTAKE-01 — each used device enters as ITSELF, with what was read of it, part by part.

The owner's rule: «iPhone 15 Pro 256 GB, 3 unidades» does not mean the three share an IMEI, a state or a battery. Each
used device is an individual unit, pending inspection and unpublished until its requirements are approved. What these
tests hold:

  * the reception («Recibir mercadería») takes, per used device, its functional state, defects, accessories, own
    warranty and the inspection part by part (screen, Face ID / Touch ID, cameras, repairs + detail), and stores each
    on THAT device — three devices of one line keep three readings, none copied onto another;
  * the vocabularies are closed (the trade-in check's words for the parts) and checked by the server; words on the
    screen («Funciona») are read as their code; anything else is a 400 naming the device's field, writing nothing;
  * a NEW device refuses every one of them (the preview names the device; the confirmation writes nothing);
  * the warranty needs the price's authority (403 `prices_forbidden`), the rest only `inventory.adjust`;
  * the idempotency fingerprint covers them: the same key and the same reading replays, another reading is a 409, the
    same reading in other words is still a replay;
  * another company's product and a branch outside the caller's grants stay 404;
  * the device's sheet (PATCH) and «Registrar equipo por escaneo» read and write the same fields;
  * none of this inspects or publishes: a device enters pending and unpublished, and the web rule is unchanged;
  * migration 0217 refuses its reverse while any device carries a reading, and carries the chain of 0216.
"""
from importlib import import_module

from django.apps import apps as live
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from store import stock_unit_services as units
from store import used_unit_services as used_units
from store.models import StockUnit, TradeInFactor
from store.test_device_commerce import _client
from store.test_inventory_receipts import unit
from store.test_receipt_commercial import CommercialBase
from store.test_registration import IMEIS
from store.test_scan_intake import ScanShop
from store.test_used_ready import UNITS, UsedShop, make_ready
from store.tests import _p2d_member, _p3_company

INSPECTION = {'screen_state': 'works', 'biometrics_state': 'not_working', 'cameras_state': 'detail',
              'repairs': 'repaired', 'repairs_detail': 'Batería cambiada en servicio técnico'}
FICHA = {'functional_state': 'with_faults', 'defects': 'Face ID no responde', 'accessories': 'Caja y cable'}
PARTS = ('screen_state', 'biometrics_state', 'cameras_state', 'repairs', 'repairs_detail')
ALL = (*PARTS, 'functional_state', 'defects', 'accessories', 'warranty_days')


def reading(device):
    return {name: getattr(device, name) for name in ALL}


class VocabularyTest(SimpleTestCase):
    def test_the_parts_speak_the_trade_in_checks_words(self):
        self.assertEqual(tuple(StockUnit.InspectionCheck.values), TradeInFactor.CHECK_OUTCOMES)
        self.assertEqual(dict(StockUnit.InspectionCheck.choices)['not_working'], 'No funciona')

    def test_every_inspection_field_is_used_only(self):
        self.assertTrue(set(PARTS) <= set(units.USED_ONLY_FIELDS))

    def test_words_on_the_screen_are_read_as_their_code(self):
        self.assertEqual(units.clean_screen_state('  NO   funciona '), 'not_working')
        self.assertEqual(units.clean_cameras_state('Reemplazado'), 'replaced')
        self.assertEqual(units.clean_repairs('sin reparaciones'), 'none')
        self.assertEqual(units.clean_biometrics_state(None), '')
        for bad in ('roto', 1, True, ['works']):
            with self.subTest(bad=bad), self.assertRaises(units.StockUnitError) as caught:
                units.clean_biometrics_state(bad)
            self.assertEqual(caught.exception.field, 'biometrics_state')


# ---------------------------------------------------------------------------
# «Recibir mercadería»
# ---------------------------------------------------------------------------

class ReceiptInspectionTest(CommercialBase):
    def used_row(self, serial, imei, **extra):
        return self.used_unit(serial, imei, **extra)

    def test_a_used_device_keeps_its_ficha_and_its_inspection_part_by_part(self):
        res = self.confirm(self.pricer, self.body(self.dev(self.used, self.used_row(
            'INSP00001', IMEIS[0], warranty_days=90, **FICHA, **INSPECTION))), expect=201)
        [device] = StockUnit.objects.filter(product=self.used)
        self.assertEqual(reading(device), {**FICHA, **INSPECTION, 'warranty_days': 90})
        # Nothing of it inspects or publishes: it enters pending and unpublished, like every device.
        self.assertEqual((device.inspection_status, device.published_online), ('pending', False))
        self.assertNotIn('Face ID', res.content.decode())           # the answer echoes nothing of the device

    def test_three_devices_of_one_line_keep_three_readings_never_copied(self):
        self.confirm(self.clerk, self.body(self.dev(
            self.used,
            self.used_row('INSP00011', IMEIS[1], screen_state='works', repairs='none'),
            self.used_row('INSP00012', IMEIS[2], screen_state='replaced', accessories='Sólo el equipo'),
            self.used_row('INSP00013', IMEIS[3]))), expect=201)
        rows = {u.serial_number: (u.screen_state, u.repairs, u.accessories, u.biometrics_state)
                for u in StockUnit.objects.filter(product=self.used)}
        self.assertEqual(rows, {'INSP00011': ('works', 'none', '', ''),
                                'INSP00012': ('replaced', '', 'Sólo el equipo', ''),
                                'INSP00013': ('', '', '', '')})

    def test_an_unknown_value_is_a_400_naming_the_devices_field_and_nothing_is_written(self):
        for field, bad in (('screen_state', 'rota'), ('biometrics_state', 7), ('cameras_state', ['works']),
                           ('repairs', 'tal vez'), ('functional_state', 'regular'), ('repairs_detail', 'x' * 301),
                           ('defects', 'x' * 501), ('accessories', 'x' * 301), ('repairs_detail', 'a\x00b')):
            with self.subTest(field=field, bad=bad):
                before = self.snapshot()
                res = self.confirm(self.clerk, self.body(self.dev(self.used, self.used_row(
                    'INSP00021', IMEIS[4], **{field: bad}))))
                self.assertEqual(res.status_code, 400, res.content)
                self.assertEqual(res.json()['field'], f'lines[0].units[0].{field}')
                self.assertEqual(self.preview(self.clerk, self.body(self.dev(self.used, self.used_row(
                    'INSP00021', IMEIS[4], **{field: bad})))).status_code, 400)
                self.assertEqual(self.snapshot(), before)

    def test_faults_without_defects_are_refused_by_the_check(self):
        body = self.body(self.dev(self.used, self.used_row('INSP00031', IMEIS[5], functional_state='with_faults')))
        [line] = self.preview(self.clerk, body, expect=200).json()['lines']
        self.assertEqual(line['status'], 'error')
        self.assertEqual(line['unit_issues'][0]['field'], 'defects')
        self.assertEqual(self.confirm(self.clerk, body, expect=400).json()['code'], 'invalid_lines')
        self.assertFalse(StockUnit.objects.filter(product=self.used).exists())

    def test_the_warranty_needs_the_price_authority_and_the_parts_only_inventory_adjust(self):
        before = self.snapshot()
        res = self.confirm(self.clerk, self.body(self.dev(self.used, self.used_row(
            'INSP00041', IMEIS[6], warranty_days=30))))
        self.assertEqual((res.status_code, res.json()['code'], res.json()['field']),
                         (403, 'prices_forbidden', 'lines[0].units[0].warranty_days'))
        self.assertEqual(self.snapshot(), before)
        # «0» is a warranty too (sold without one); blank is none.
        res = self.confirm(self.clerk, self.body(self.dev(self.used, self.used_row(
            'INSP00041', IMEIS[6], warranty_days=0))))
        self.assertEqual(res.status_code, 403)
        self.confirm(self.clerk, self.body(self.dev(self.used, self.used_row(
            'INSP00041', IMEIS[6], warranty_days='', **INSPECTION))), expect=201)
        device = StockUnit.objects.get(product=self.used)
        self.assertEqual((device.warranty_days, device.screen_state), (None, 'works'))

    def test_a_new_device_refuses_every_used_only_field(self):
        for field, value in (*INSPECTION.items(), ('functional_state', 'full'), ('accessories', 'Caja'),
                             ('defects', 'Rayón'), ('warranty_days', 30)):
            with self.subTest(field=field):
                before = self.snapshot()
                body = self.body(self.dev(self.phone, unit('NUEVO20001', IMEIS[7], **{field: value})))
                pre = self.preview(self.pricer, body, expect=200).json()
                self.assertFalse(pre['ok'])
                [issue] = pre['lines'][0]['unit_issues']
                self.assertEqual((issue['field'], issue['kind']), (field, 'error'))
                self.assertEqual(self.confirm(self.pricer, body, expect=400).json()['code'], 'invalid_lines')
                self.assertEqual(self.snapshot(), before)
        # A blank one is no value: the new device is received as before.
        self.confirm(self.pricer, self.body(self.dev(self.phone, unit('NUEVO20002', IMEIS[8], screen_state='',
                                                                      repairs=None))), expect=201)

    def test_a_foreign_product_or_a_branch_outside_the_grants_stays_404(self):
        foreign = self.serialized('iPhone ajeno inspección', 'iphone-ajeno-insp', imei=True, company=self.other)
        res = self.confirm(self.pricer, self.body(self.dev(foreign, self.used_row('INSP00051', IMEIS[9], **INSPECTION))))
        self.assertEqual(res.status_code, 404)
        limited, _ = _p2d_member(self.company, 'ops_limited_inspector', ['inventory.view', 'inventory.adjust'],
                                 branches=[self.centro])
        body = self.body(self.dev(self.used, self.used_row('INSP00052', IMEIS[10], **INSPECTION)), branch=self.norte.pk)
        self.assertEqual(self.confirm(limited, body).status_code, 404)
        self.assertEqual(StockUnit.objects.filter(product__in=[foreign, self.used]).count(), 0)


class ReceiptInspectionIdempotencyTest(CommercialBase):
    def body_with(self, **parts):
        return self.body(self.dev(self.used, self.used_unit('IDEM00001', IMEIS[11], **parts)))

    def test_the_same_key_and_reading_replays_and_adds_nothing(self):
        key = self.key()
        first = self.confirm(self.clerk, self.body_with(**INSPECTION), key=key, expect=201)
        before = self.snapshot()
        again = self.confirm(self.clerk, self.body_with(**INSPECTION), key=key, expect=200)
        self.assertTrue(again.json()['replayed'])
        self.assertEqual({k: v for k, v in again.json().items() if k != 'replayed'}, first.json())
        self.assertEqual(self.snapshot(), before)

    def test_the_same_reading_in_other_words_is_still_a_replay(self):
        key = self.key()
        self.confirm(self.clerk, self.body_with(screen_state='not_working', repairs='none'), key=key, expect=201)
        self.confirm(self.clerk, self.body_with(screen_state='No funciona', repairs=' Sin  reparaciones '),
                     key=key, expect=200)

    def test_another_reading_under_the_same_key_is_a_conflict(self):
        key = self.key()
        self.confirm(self.clerk, self.body_with(**INSPECTION), key=key, expect=201)
        before = self.snapshot()
        for change in ({'screen_state': 'detail'}, {'repairs_detail': 'Pantalla cambiada'}, {'accessories': 'Caja'}):
            with self.subTest(change=change):
                res = self.confirm(self.clerk, self.body_with(**{**INSPECTION, **change}), key=key, expect=409)
                self.assertEqual(res.json()['code'], 'idempotency_conflict')
        self.assertEqual(self.snapshot(), before)

    def test_a_body_without_the_new_fields_keeps_the_fingerprint_it_had(self):
        from store import receipt_services as receipts

        plain = self.body(self.dev(self.used, self.used_unit('IDEM00002', IMEIS[12])))
        blank = self.body(self.dev(self.used, self.used_unit('IDEM00002', IMEIS[12], screen_state='', repairs=None,
                                                             repairs_detail='  ', accessories='')))
        stamp = lambda body: receipts.fingerprint(receipts.normalise(body, may_view_costs=False))  # noqa: E731
        self.assertEqual(stamp(plain), stamp(blank))
        self.assertNotIn('screen_state', str(receipts.normalise(plain, may_view_costs=False)))


# ---------------------------------------------------------------------------
# The device's sheet
# ---------------------------------------------------------------------------

@override_settings(ALLOWED_HOSTS=['.tienda.pe', 'testserver'])
class UnitSheetInspectionTest(UsedShop, TestCase):
    def setUp(self):
        self.build('used-intake')
        [self.unit] = self.receive(self.used128)

    def patch(self, user, body, device=None):
        return _client(user).patch(f'{UNITS}{(device or self.unit).pk}/', body, format='json')

    def test_the_stockroom_writes_the_parts_and_reads_them_back(self):
        res = self.patch(self.stocker, INSPECTION)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual({k: res.json()[k] for k in PARTS}, INSPECTION)
        listed = _client(self.stocker).get(UNITS, {'line': 'used'}).json()
        [row] = [r for r in listed['results'] if r['id'] == self.unit.pk]
        self.assertEqual(row['screen_state'], 'works')
        self.assertEqual([c['value'] for c in listed['inspection_checks']], list(TradeInFactor.CHECK_OUTCOMES))
        self.assertEqual([c['value'] for c in listed['repair_states']], ['none', 'repaired', 'not_verified'])
        # Back to «por inspeccionar».
        self.assertEqual(self.patch(self.stocker, {'screen_state': ''}).json()['screen_state'], '')

    def test_an_unknown_value_is_refused_naming_the_field(self):
        res = self.patch(self.stocker, {'cameras_state': 'borrosa'})
        self.assertEqual((res.status_code, res.json().get('field')), (400, 'cameras_state'))
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.cameras_state, '')

    def test_a_new_device_refuses_them(self):
        [new] = self.receive(self.new128)
        res = self.patch(self.stocker, {'screen_state': 'works'}, device=new)
        self.assertEqual((res.status_code, res.json().get('code')), (400, 'not_used_line'))

    def test_without_inventory_adjust_or_from_another_company_nothing_changes(self):
        res = self.patch(self.inspector, {'screen_state': 'works'})
        self.assertIn(res.status_code, (403, 404))
        other = _p3_company('used-intake-otra', 'Otra Inspección')
        outsider, _ = _p2d_member(other, 'used_intake_outsider', ['company.view', 'inventory.view',
                                                                   'inventory.adjust'])
        self.assertEqual(self.patch(outsider, {'screen_state': 'works'}).status_code, 404)
        self.unit.refresh_from_db()
        self.assertEqual(self.unit.screen_state, '')

    def test_the_public_card_never_carries_them(self):
        units.update_unit(self.unit, **INSPECTION)
        make_ready(self.unit, self.staff)
        from store.test_device_commerce import _client as public_client

        [card] = public_client(host=self.host).get(f'/api/catalog/models/{self.model.slug}/').json()['used_units']
        for key in PARTS:
            self.assertNotIn(key, card)
        self.assertNotIn('Batería cambiada', str(card))

    def test_they_never_decide_the_publication(self):
        """The ready-to-publish rule is unchanged: a device with no part read publishes; a part read publishes
        nothing by itself."""
        units.update_unit(self.unit, screen_state='works', biometrics_state='works', cameras_state='works',
                          repairs='none')
        self.unit.refresh_from_db()
        self.assertEqual((self.unit.inspection_status, self.unit.published_online), ('pending', False))
        [other] = self.receive(self.used128)
        make_ready(other, self.staff)
        self.assertTrue(other.published_online)
        self.assertEqual(used_units.web_problems(other), [])
        self.assertEqual(other.screen_state, '')

    def test_the_database_holds_the_vocabularies(self):
        for field in PARTS[:4]:
            with self.subTest(field=field), self.assertRaises(IntegrityError), transaction.atomic():
                StockUnit.objects.filter(pk=self.unit.pk).update(**{field: 'quizas'})


# ---------------------------------------------------------------------------
# «Registrar equipo por escaneo»
# ---------------------------------------------------------------------------

class ScanIntakeInspectionTest(ScanShop, TestCase):
    def setUp(self):
        self.build('scan-insp')

    def test_a_scanned_used_device_keeps_its_parts(self):
        res = self.scan_receive(self.clerk, self.used_body(**INSPECTION))
        self.assertEqual(res.status_code, 201, res.content)
        device = StockUnit.objects.get(pk=res.json()['unit']['id'])
        self.assertEqual({k: getattr(device, k) for k in PARTS}, INSPECTION)
        self.assertEqual((device.inspection_status, device.published_online), ('pending', False))

    def test_an_unknown_value_is_refused(self):
        res = self.scan_receive(self.clerk, self.used_body(screen_state='trizada'))
        self.assertEqual((res.status_code, res.json().get('field')), (400, 'screen_state'))
        self.assertFalse(StockUnit.objects.filter(product=self.used).exists())


# ---------------------------------------------------------------------------
# Migration 0217
# ---------------------------------------------------------------------------

class MigrationGuardTest(UsedShop, TestCase):
    def setUp(self):
        self.build('used-intake-mig')
        [self.unit] = self.receive(self.used128)

    def test_0217_refuses_its_reverse_while_a_device_carries_a_reading(self):
        module = import_module('store.migrations.0217_used_unit_inspection')
        self.assertIsNone(module.refuse_reverse_with_unit_inspection(live, None))
        for field, value in INSPECTION.items():
            with self.subTest(field=field), transaction.atomic():
                StockUnit.objects.filter(pk=self.unit.pk).update(**{field: value})
                with self.assertRaises(RuntimeError) as caught:
                    module.refuse_reverse_with_unit_inspection(live, None)
                self.assertIn('0217:', str(caught.exception))
                transaction.set_rollback(True)

    def test_0217_carries_the_chain_of_0216_after_its_own_guard(self):
        mine = import_module('store.migrations.0217_used_unit_inspection').Migration.operations
        before = import_module('store.migrations.0216_trade_in_ticket').Migration.operations
        names = lambda ops: [getattr(op, 'reverse_code', None).__name__ for op in ops  # noqa: E731
                             if getattr(op, 'reverse_code', None) is not None]
        self.assertEqual(names(mine), ['refuse_reverse_with_unit_inspection', *names(before)])
