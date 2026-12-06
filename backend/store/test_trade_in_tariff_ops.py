"""
TRADE-IN V2 · slice D1 — operations on the reception tariff (docs/adr-trade-in-v2-cotizador.md §3.1, §5.1).

Base prices are per COMPANY (owner's decision, 2026-12-05): no branch price. What these tests hold:
  * a bulk % change names its basis (the version in force today, or the latest approved) and its fields, rounds as
    told, and only PROPOSES versions through the tariff's own approval (a rise above the tolerance waits for an
    approver); it is a preview first and an all-or-nothing apply after, stale if the tariff moved meanwhile;
  * duplicating the tariff stages the same amounts with a new validity, as a new draft batch, through the same flow;
  * one device duplicated into another configuration starts as a new entry, pending approval;
  * devices the company no longer buys are deactivated together, with a reason, audited; the list finds the ones
    nobody assessed lately;
  * the company's rounding step rounds the offered value DOWN (never up), and the snapshot says so;
  * the maximum per configuration (`max_reception_value`) still caps any manual offer;
  * nothing here moves money, stock or a payable.
"""
from datetime import timedelta
from decimal import Decimal

from store import test_trade_in_assessment as base
from store import trade_in_tariff as tariff
from store.models import (
    AdminAuditLog,
    Order,
    StockMovement,
    StockUnit,
    TradeInAssessment,
    TradeInTariffEntry,
    TradeInTariffImport,
    TradeInTariffVersion,
)

D = Decimal
TARIFF = f'{base.URL}tariff/'


class OpsBase(base.AssessmentBase):
    def setUp(self):
        super().setUp()
        self.second = self.priced(base='500.00', maximum='600.00', capacity='256 GB')
        self.reader = base.fx.member(self.company, 'tia_ops_lee', ['sales.tradein.tariff.view'])

    def call(self, path, data, user=None, expect=201):
        res = self.api(user or self.admin).post(f'{TARIFF}{path}', data, format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def bulk(self, **over):
        data = {'entries': [self.entry.pk, self.second.pk], 'fields': ['base', 'max'], 'percent': '10',
                'basis': 'in_force', 'rounding_step': '', 'rounding_mode': 'half_up', 'reason': 'Ajuste de mercado',
                **over}
        return self.call('bulk/preview/', data)

    def apply(self, batch_id, user=None, expect=200):
        body = self.call(f'import/{batch_id}/apply/', {}, user=user, expect=expect)
        return body.get('result', body)


class BulkPercentTest(OpsBase):
    def test_a_rise_is_proposed_on_its_explicit_basis_and_waits_for_an_approver(self):
        batch = self.bulk()
        self.assertEqual(batch['kind'], 'bulk')
        self.assertEqual(batch['params']['basis'], 'in_force')
        rows = {row['entry']: row for row in batch['rows']}
        self.assertEqual((rows[self.entry.pk]['terms']['base_reception_value'],
                          rows[self.entry.pk]['terms']['max_reception_value']), ('1100.00', '1320.00'))
        self.assertEqual(rows[self.second.pk]['terms']['base_reception_value'], '550.00')
        self.assertIn('base_increase', rows[self.entry.pk]['reasons'])
        # Nothing of the tariff is written by a preview.
        self.assertFalse(TradeInTariffVersion.objects.filter(entry=self.entry, status='pending').exists())
        result = self.apply(batch['id'])
        self.assertEqual((result['updated'], result['pending']), (2, 2))
        pending = TradeInTariffVersion.objects.get(entry=self.entry, status='pending')
        self.assertEqual((pending.base_reception_value, pending.source), (D('1100.00'), 'bulk'))
        self.assertEqual(tariff.effective_version(self.entry).base_reception_value, D('1000.00'))
        tariff.approve_version(actor=self.boss, company=self.company, version=pending)
        self.assertEqual(tariff.effective_version(self.entry).base_reception_value, D('1100.00'))
        self.assertTrue(AdminAuditLog.objects.filter(action='trade_in_tariff_import_applied',
                                                     metadata__kind='bulk').exists())

    def test_a_cut_needs_no_approver_and_only_the_fields_named_change(self):
        batch = self.bulk(percent='-10', fields=['base'])
        row = next(r for r in batch['rows'] if r['entry'] == self.entry.pk)
        self.assertEqual((row['terms']['base_reception_value'], row['terms']['max_reception_value']),
                         ('900.00', '1200.00'))
        self.assertEqual(row['reasons'], [])
        self.apply(batch['id'])
        self.assertEqual(tariff.effective_version(self.entry).base_reception_value, D('900.00'))

    def test_rounding_is_explicit(self):
        for mode, expected in (('half_up', '1150.00'), ('down', '1140.00'), ('up', '1150.00')):
            with self.subTest(mode=mode):
                batch = self.bulk(percent='14.5', fields=['base', 'max'], rounding_step='10', rounding_mode=mode,
                                  entries=[self.entry.pk])
                self.assertEqual(batch['rows'][0]['terms']['base_reception_value'], expected)
                TradeInTariffImport.objects.filter(pk=batch['id']).delete()

    def test_the_basis_is_required_and_a_future_price_is_the_latest_approved(self):
        res = self.api(self.admin).post(f'{TARIFF}bulk/preview/', {'entries': [self.entry.pk], 'fields': ['base'],
                                                                   'percent': '5', 'reason': 'x'}, format='json')
        self.assertEqual((res.status_code, res.json()['field']), (400, 'basis'))
        future = tariff.company_today(self.company) + timedelta(days=10)
        version = tariff.propose_version(actor=self.admin, company=self.company, entry=self.entry, data={
            'base_reception_value': '800.00', 'max_reception_value': '1000.00', 'valid_from': future.isoformat()})
        if version.status == 'pending':
            tariff.approve_version(actor=self.boss, company=self.company, version=version)
        in_force = self.bulk(entries=[self.entry.pk], percent='0', fields=['base'], valid_from=future.isoformat())
        latest = self.bulk(entries=[self.entry.pk], percent='0', fields=['base'], basis='latest_approved',
                           valid_from=future.isoformat())
        self.assertEqual(in_force['rows'][0]['terms']['base_reception_value'], '1000.00')
        self.assertEqual(latest['rows'][0]['terms']['base_reception_value'], '800.00')

    def test_a_row_without_a_price_or_with_a_pending_change_is_an_error_and_nothing_applies(self):
        tariff.propose_version(actor=self.admin, company=self.company, entry=self.second, data={
            'base_reception_value': '520.00', 'max_reception_value': '700.00'})
        batch = self.bulk()
        codes = {row.get('entry'): row.get('code') for row in batch['rows'] if row['action'] == 'error'}
        self.assertEqual(codes, {self.second.pk: 'pending_exists'})
        self.assertEqual(self.apply(batch['id'], expect=400)['code'], 'preview_has_errors')

    def test_the_rounding_step_is_whole_cents(self):
        for step in ('0.001', '1e-30', '0.005', '0', '1e5'):
            with self.subTest(step=step):
                res = self.api(self.admin).post(f'{TARIFF}bulk/preview/', {
                    'entries': [self.entry.pk], 'fields': ['base'], 'percent': '5', 'basis': 'in_force',
                    'rounding_step': step, 'reason': 'x'}, format='json')
                self.assertEqual((res.status_code, res.json().get('field')), (400, 'rounding_step'), res.content)
        ok = self.bulk(entries=[self.entry.pk], rounding_step='0.50', rounding_mode='up', percent='0.03',
                       fields=['base'])
        self.assertEqual(ok['rows'][0]['terms']['base_reception_value'], '1000.50')

    def test_a_result_of_zero_or_less_is_a_row_error(self):
        small = self.priced(base='5.00', maximum='6.00', capacity='32 GB')
        batch = self.bulk(entries=[small.pk], fields=['base'], percent='-10', rounding_step='10', rounding_mode='down')
        self.assertEqual((batch['rows'][0]['action'], batch['rows'][0]['code']), ('error', 'not_positive'))
        batch = self.bulk(entries=[small.pk], fields=['base', 'max'], percent='-90', rounding_step='10',
                          rounding_mode='half_up')
        self.assertEqual((batch['rows'][0]['action'], batch['rows'][0]['code']), ('error', 'not_positive'))

    def test_a_base_above_the_maximum_is_a_row_error(self):
        batch = self.bulk(fields=['base'], percent='25', entries=[self.entry.pk])
        self.assertEqual((batch['rows'][0]['action'], batch['rows'][0]['code']), ('error', 'base_above_max'))

    def test_out_of_range_percent_and_bad_fields_are_refused(self):
        for over, field in (({'percent': '-95'}, 'percent'), ({'percent': '250'}, 'percent'),
                            ({'percent': 'diez'}, 'percent'), ({'fields': ['cost']}, 'fields'),
                            ({'fields': []}, 'fields'), ({'rounding_mode': 'raro'}, 'rounding_mode'),
                            ({'rounding_step': '-1'}, 'rounding_step'), ({'entries': []}, 'entries'),
                            ({'reason': ''}, 'reason')):
            with self.subTest(over=over):
                res = self.api(self.admin).post(f'{TARIFF}bulk/preview/', {
                    'entries': [self.entry.pk], 'fields': ['base'], 'percent': '5', 'basis': 'in_force',
                    'reason': 'x', **over}, format='json')
                self.assertEqual((res.status_code, res.json().get('field')), (400, field))

    def test_a_tariff_that_moved_after_the_preview_is_stale(self):
        batch = self.bulk(entries=[self.entry.pk])
        tariff.deactivate_entry(actor=self.admin, company=self.company, entry=self.entry, reason='Ya no')
        self.assertEqual(self.apply(batch['id'], expect=409)['code'], 'preview_stale')

    def test_authority_and_isolation(self):
        res = self.api(self.reader).post(f'{TARIFF}bulk/preview/', {}, format='json')
        self.assertEqual(res.status_code, 403)
        foreign = base.fx.company('tia-ops-x', 'Otra')
        stranger = base.fx.member(foreign, 'tia_ops_x', ['sales.tradein.tariff.manage', 'sales.tradein.tariff.view'])
        res = self.api(stranger).post(f'{TARIFF}bulk/preview/', {'entries': [self.entry.pk], 'fields': ['base'],
                                                               'percent': '5', 'basis': 'in_force', 'reason': 'x'},
                                      format='json')
        self.assertEqual(res.status_code, 404)


class DuplicateTest(OpsBase):
    def test_the_tariff_is_duplicated_into_a_new_draft_with_a_new_validity(self):
        start = tariff.company_today(self.company) + timedelta(days=1)
        until = start + timedelta(days=30)
        batch = self.call('duplicate/preview/', {'entries': [self.entry.pk, self.second.pk], 'basis': 'in_force',
                                                 'valid_from': start.isoformat(), 'valid_until': until.isoformat(),
                                                 'reason': 'Tarifario de enero'})
        self.assertEqual((batch['kind'], batch['status']), ('copy', 'previewed'))
        row = next(r for r in batch['rows'] if r['entry'] == self.entry.pk)
        self.assertEqual((row['terms']['base_reception_value'], row['terms']['valid_from'],
                          row['terms']['valid_until']), ('1000.00', start.isoformat(), until.isoformat()))
        self.apply(batch['id'])
        copied = TradeInTariffVersion.objects.filter(entry=self.entry, source='copy').get()
        self.assertEqual((copied.base_reception_value, copied.valid_until), (D('1000.00'), until))

    def test_a_device_is_duplicated_into_another_configuration_pending_approval(self):
        made = self.call(f'{self.entry.pk}/copy/', {'capacity': '512 GB', 'reason': 'Nueva capacidad'})
        entry = TradeInTariffEntry.objects.get(pk=made['id'])
        self.assertEqual((entry.capacity, entry.model_name, entry.product_model_id),
                         ('512 GB', 'Modelo X 12', self.entry.product_model_id))
        version = entry.versions.get()
        self.assertEqual((version.status, version.base_reception_value, version.source),
                         ('pending', D('1000.00'), 'copy'))
        self.assertEqual(self.call(f'{self.entry.pk}/copy/', {'capacity': '128 GB', 'reason': 'x'},
                                   expect=409)['code'], 'duplicate')


class DeactivateUnboughtTest(OpsBase):
    def test_devices_not_bought_are_deactivated_together_with_a_reason(self):
        done = self.call('bulk-deactivate/', {'entries': [self.entry.pk, self.second.pk],
                                              'reason': 'Ya no se compran'}, expect=200)
        self.assertEqual(done['deactivated'], 2)
        self.assertFalse(TradeInTariffEntry.objects.filter(pk__in=[self.entry.pk, self.second.pk],
                                                           is_active=True).exists())
        self.assertEqual(AdminAuditLog.objects.filter(action='trade_in_tariff_entry_deactivated').count(), 2)
        self.assertEqual(self.call('bulk-deactivate/', {'entries': [self.entry.pk], 'reason': 'x'},
                                   expect=409)['code'], 'inactive')
        self.assertEqual(self.call('bulk-deactivate/', {'entries': [self.entry.pk], 'reason': ''},
                                   expect=400)['field'], 'reason')

    def test_the_list_finds_the_devices_nobody_assessed_lately(self):
        self.opened()                                   # an assessment of `self.entry` today
        old = self.opened(check=self.clear_check(), tariff_entry=self.second.pk)
        TradeInAssessment.objects.filter(pk=old['id']).update(created_at=base.timezone.now() - timedelta(days=200))
        res = self.api(self.admin).get(TARIFF, {'unassessed_days': '90'}).json()
        self.assertEqual([row['id'] for row in res['results']], [self.second.pk])
        self.assertEqual(self.api(self.admin).get(TARIFF, {'unassessed_days': 'x'}).status_code, 400)


class RoundingStepTest(OpsBase):
    def test_the_offer_is_rounded_down_and_the_snapshot_says_so(self):
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': '50'})
        done = self.calculated({'pantalla': 'detail', 'bateria': '79'})            # 1000 − 10 % − 50 = 850
        self.assertEqual((done['computed_value'], done['offered_value']), ('850.00', '850.00'))
        done = self.calculated({'pantalla': 'works', 'bateria': '79'}, check=self.clear_check())   # 950 → 950
        self.assertEqual(done['offered_value'], '950.00')
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': '100'})
        done = self.calculated({'pantalla': 'works', 'bateria': '79'}, check=self.clear_check())
        self.assertEqual((done['computed_value'], done['offered_value']), ('950.00', '900.00'))
        totals = done['calculation']['totals']
        self.assertEqual((totals['rounding_step'], totals['offered_default']), ('100.00', '900.00'))
        self.assertFalse(done['needs_approval'])

    def test_a_manual_offer_is_not_rounded_and_no_step_changes_nothing(self):
        done = self.calculated({'pantalla': 'works', 'bateria': '79'})
        self.assertEqual(done['offered_value'], '950.00')
        self.assertIsNone(done['calculation']['totals']['rounding_step'])
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': '100'})
        done = self.calculated({'pantalla': 'works', 'bateria': '79'}, check=self.clear_check(),
                               data={'offered_value': '930.00', 'adjustment_reason': 'Pedido del cliente'})
        self.assertEqual(done['offered_value'], '930.00')

    def test_an_offer_other_than_the_rounded_default_needs_a_reason_and_above_it_an_approver(self):
        """Review of #511: the rounded default is the reference (ADR §4.2 step 13), not the unrounded value."""
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': '100'})
        created = self.answered({'pantalla': 'works', 'bateria': '79'})                  # computed 950, default 900
        url = f'assessments/{created["id"]}/calculate/'
        res = self.post(url, {'offered_value': '950.00'}, expect=400)                    # the unrounded value
        self.assertEqual(res['code'], 'reason_required')
        done = self.post(url, {'offered_value': '950.00', 'adjustment_reason': 'Lo calculado'}, expect=200)
        self.assertEqual((done['offered_value'], done['needs_approval'], done['eligibility']),
                         ('950.00', True, 'requires_approval'))
        done = self.post(url, {'offered_value': '900.00'}, expect=200)                   # the default itself
        self.assertEqual((done['offered_value'], done['needs_approval'], done['adjustment_reason']),
                         ('900.00', False, ''))
        res = self.post(url, {'offered_value': '880.00'}, expect=400)                    # below: a reason
        self.assertEqual(res['code'], 'reason_required')
        done = self.post(url, {'offered_value': '880.00', 'adjustment_reason': 'Rayón'}, expect=200)
        self.assertFalse(done['needs_approval'])

    def test_a_step_larger_than_the_value_keeps_the_computed_value_as_the_default(self):
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': '1000'})
        done = self.calculated({'pantalla': 'works', 'bateria': '79'})                   # 950 → floor would be 0
        self.assertEqual((done['computed_value'], done['offered_value'],
                          done['calculation']['totals']['offered_default']), ('950.00', '950.00', '950.00'))
        self.assertFalse(done['needs_approval'])

    def test_the_step_is_positive_and_bounded(self):
        for raw in ('0', '-5', 'cien', '100000'):
            with self.subTest(raw=raw):
                with self.assertRaises(tariff.TariffError):
                    tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': raw})
        tariff.update_policy(actor=self.boss, company=self.company, data={'value_rounding_step': ''})
        self.assertIsNone(tariff.policy_of(self.company).value_rounding_step)
        self.assertIn('value_rounding_step', self.api(self.boss).get(f'{base.URL}policy/').json())


class MaximumPerConfigurationTest(OpsBase):
    def test_the_maximum_still_caps_any_manual_offer(self):
        res = self.post(f'assessments/{self.answered()["id"]}/calculate/',
                        {'offered_value': '1200.01', 'adjustment_reason': 'Cliente frecuente'}, expect=400)
        self.assertEqual(res['code'], 'above_maximum')


class NothingMovesTest(OpsBase):
    def test_no_order_stock_or_unit(self):
        counts = (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count())
        self.apply(self.bulk()['id'])
        self.call('bulk-deactivate/', {'entries': [self.second.pk], 'reason': 'Ya no'}, expect=200)
        self.assertEqual(counts, (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count()))
