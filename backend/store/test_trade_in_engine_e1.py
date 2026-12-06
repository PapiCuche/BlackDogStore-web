"""
TRADE-IN V2 · slice E1 (docs/adr-trade-in-v2-cotizador.md §3.2, §4.2) — the engine and the negotiation.

What these tests hold:
  * a NUMBER question (battery cycles…) with its unit and its own maximum; rules on ranges of any size; an answer out
    of range is refused by the server;
  * a percentage rule may carry a CAP: the deduction is min(base × %, cap), the snapshot says the cap bit and the
    share it really took; only a percentage rule has one (the database refuses it on another);
  * «carrier lock» is a platform security blocker with its cause and its action: blocked = NO APTO PARA RECEPCIÓN, never a
    discount; a company may switch it off (it is not in the mandatory floor); a check opened before keeps its frozen set;
  * the customer's asking price is internal: stored on the assessment, copied to the quote, shown to the valuer next
    to the calculated value, the maximum and the final offer (the snapshot's `negotiation`), never printed, never in
    the audit, never above anything: the existing maximum still caps the final offer;
  * the device's colour and options chosen in «Configuración» are stored (`device_options`), checked against the
    model's palette, its exclusions and the tariff's own words; they never change the value.
Everything is Decimal, computed by the server and frozen in the snapshot. Nothing is bought, paid or received.
"""
import json
from decimal import Decimal

from django.db import IntegrityError, transaction

from store import test_trade_in_assessment as base
from store import trade_in_eligibility as eligibility
from store import trade_in_quote as quotes
from store import trade_in_quote_documents as documents
from store import trade_in_rules as rules
from store import trade_in_tariff as tariff
from store import trade_in_valuation as valuation
from store.models import (
    AdminAuditLog,
    ModelOption,
    ModelOptionExclusion,
    Order,
    StockMovement,
    StockUnit,
    TradeInAssessment,
    TradeInDeviceCheck,
    TradeInFactor,
    TradeInQuote,
    TradeInRule,
    VariantAttribute,
    VariantOption,
)

D = Decimal
URL = base.URL


class E1Base(base.AssessmentBase):
    def install(self, rows, factors=()):
        """A new approved rule set with these rules (the latest wins today)."""
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        for factor, data in rows:
            rules.add_rule(actor=self.admin, company=self.company, version=draft, data={**data, 'factor': factor.pk})
        rules.propose(actor=self.admin, company=self.company, version=draft, data={})
        rules.approve(actor=self.boss, company=self.company, version=draft)
        return draft

    def cycles_factor(self, **over):
        group = rules.create_group(actor=self.admin, company=self.company,
                                   data={'kind': 'battery', 'name': 'Ciclos', 'combine': 'sum'})
        return rules.create_factor(actor=self.admin, company=self.company, data={
            'group': group.pk, 'label': 'Ciclos de batería', 'code': 'ciclos', 'input': 'number', 'unit': 'ciclos',
            'number_max': '3000', **over})


# ---------------------------------------------------------------------------------------------------------------
# 1. Numeric answers
# ---------------------------------------------------------------------------------------------------------------

class NumberQuestionTest(E1Base):
    def test_a_number_question_has_its_unit_and_maximum_and_rules_on_any_range(self):
        cycles = self.cycles_factor()
        self.assertEqual((cycles.input, cycles.unit, cycles.number_max), ('number', 'ciclos', D('3000.00')))
        self.install([(cycles, {'when_percent_gte': '500', 'when_percent_lt': '1000', 'effect': 'fixed',
                                'amount': '40.00'}),
                      (cycles, {'when_percent_gte': '1000', 'effect': 'fixed', 'amount': '90.00'}),
                      (self.screen, {'when_outcome': 'detail', 'effect': 'percent', 'percent': '10'})])
        created = self.opened()
        questions = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/questions/').json()['results']
        asked = {q['code']: q for q in questions}
        self.assertEqual((asked['ciclos']['input'], asked['ciclos']['unit'], asked['ciclos']['number_max']),
                         ('number', 'ciclos', '3000.00'))
        for answer, deduction in (('499', None), ('500', '40.00'), ('999.5', '40.00'), ('1000', '90.00'),
                                  ('3000', '90.00')):
            with self.subTest(answer=answer):
                self.post(f'assessments/{created["id"]}/answers/',
                          {'answers': {'pantalla': 'works', 'bateria': '90', 'ciclos': answer}}, method='put', expect=200)
                done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
                lines = {line['factor']: line for line in done['calculation']['lines']}
                self.assertEqual(lines.get('ciclos', {}).get('amount'), deduction)

    def test_an_answer_out_of_range_or_unreadable_is_refused(self):
        cycles = self.cycles_factor()
        self.install([(cycles, {'when_percent_gte': '500', 'effect': 'fixed', 'amount': '40.00'})])
        created = self.opened()
        for answer in ('3000.01', '-1', 'muchos', 'NaN', 'Infinity'):
            with self.subTest(answer=answer):
                res = self.post(f'assessments/{created["id"]}/answers/', {'answers': {'ciclos': answer}},
                                method='put', expect=400)
                self.assertEqual(res['code'], 'invalid_answer')
        res = self.api(self.valuer).post(f'{URL}assessments/{created["id"]}/preview/',
                                         {'answers': {'ciclos': '5000'}}, format='json')
        self.assertEqual((res.status_code, res.json()['field']), (400, 'ciclos'))

    def test_a_number_question_is_conditioned_by_a_range_and_its_maximum_is_sane(self):
        cycles = self.cycles_factor()
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        with self.assertRaises(tariff.TariffError):
            rules.add_rule(actor=self.admin, company=self.company, version=draft,
                           data={'factor': cycles.pk, 'when_outcome': 'works', 'effect': 'fixed', 'amount': '1'})
        with self.assertRaises(tariff.TariffError):
            rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
                'factor': cycles.pk, 'when_percent_gte': '2000', 'when_percent_lt': '1000', 'effect': 'none'})
        # A percentage question still lives between 0 and 100.
        with self.assertRaises(tariff.TariffError):
            rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
                'factor': self.battery.pk, 'when_percent_lt': '150', 'effect': 'none'})
        for number_max in ('0', '-5', '10000000', 'x'):
            with self.subTest(number_max=number_max):
                with self.assertRaises(tariff.TariffError):
                    self.cycles_factor(code=f'c{abs(hash(number_max)) % 1000}', number_max=number_max)
        with self.assertRaises(tariff.TariffError):
            rules.create_factor(actor=self.admin, company=self.company, data={
                'group': self.screen.group_id, 'label': 'Con unidad', 'code': 'con_unidad', 'input': 'check',
                'unit': 'ciclos'})

    def test_the_rules_screen_reads_the_unit_and_maximum(self):
        self.cycles_factor()
        rows = self.api(self.admin).get(f'{URL}rules/factors/').json()['results']
        row = next(r for r in rows if r['code'] == 'ciclos')
        self.assertEqual((row['unit'], row['number_max']), ('ciclos', '3000.00'))


# ---------------------------------------------------------------------------------------------------------------
# 2. A cap per rule
# ---------------------------------------------------------------------------------------------------------------

class RuleCapTest(E1Base):
    def test_a_percentage_rule_is_capped_and_the_snapshot_says_so(self):
        self.install([(self.screen, {'when_outcome': 'detail', 'effect': 'percent', 'percent': '25',
                                     'max_amount': '120.00'}),
                      (self.battery, {'when_percent_lt': '80', 'effect': 'percent', 'percent': '5',
                                      'max_amount': '80.00'})])
        done = self.calculated({'pantalla': 'detail', 'bateria': '70'})      # 250 → 120; 50 stays 50
        lines = {line['factor']: line for line in done['calculation']['lines']}
        self.assertEqual((lines['pantalla']['amount'], lines['pantalla']['percent'], lines['pantalla']['cap']),
                         ('120.00', '12.00', '120.00'))
        self.assertEqual((lines['bateria']['amount'], lines['bateria']['percent'], lines['bateria']['cap']),
                         ('50.00', '5.00', None))
        self.assertEqual(done['computed_value'], '830.00')

    def test_only_a_percentage_rule_carries_a_cap(self):
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        for data in ({'effect': 'fixed', 'amount': '10.00', 'max_amount': '5.00'},
                     {'effect': 'requires_approval', 'max_amount': '5.00'},
                     {'effect': 'percent', 'percent': '10', 'max_amount': '-1'}):
            with self.subTest(data=data):
                with self.assertRaises(tariff.TariffError):
                    rules.add_rule(actor=self.admin, company=self.company, version=draft,
                                   data={'factor': self.screen.pk, 'when_outcome': 'detail', **data})
        with self.assertRaises(IntegrityError), transaction.atomic():
            TradeInRule.objects.create(company=self.company, version=draft, factor=self.screen, when_outcome='detail',
                                       effect='fixed', amount=D('10'), max_amount=D('5'))
        rule = rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
            'factor': self.screen.pk, 'when_outcome': 'detail', 'effect': 'percent', 'percent': '10',
            'max_amount': '30.00'})
        row = self.api(self.admin).get(f'{URL}rules/versions/{draft.pk}/').json()['rules']
        self.assertEqual(next(r for r in row if r['id'] == rule.pk)['max_amount'], '30.00')

    def test_a_partial_edit_keeps_the_cap_and_the_percent_it_does_not_name(self):
        """#511 review (IMPORTANT): a PATCH that names only one part of a percentage effect keeps the other part."""
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        rule = rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
            'factor': self.screen.pk, 'when_outcome': 'detail', 'effect': 'percent', 'percent': '10',
            'max_amount': '30.00'})
        for data, expected in (({'percent': '12'}, (D('12'), D('30.00'))),              # the cap stays
                               ({'effect': 'percent'}, (D('12'), D('30.00'))),          # both stay
                               ({'max_amount': '45.00'}, (D('12'), D('45.00'))),        # the percent stays
                               ({'max_amount': ''}, (D('12'), None))):                  # cleared on purpose
            with self.subTest(data=data):
                rules.update_rule(actor=self.admin, company=self.company, rule=rule, data=data)
                rule.refresh_from_db()
                self.assertEqual((rule.effect, rule.percent, rule.max_amount), ('percent', *expected))

    def test_a_partial_edit_to_another_effect_still_drops_the_cap(self):
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        rule = rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
            'factor': self.screen.pk, 'when_outcome': 'detail', 'effect': 'percent', 'percent': '10',
            'max_amount': '30.00'})
        with self.assertRaises(tariff.TariffError):
            rules.update_rule(actor=self.admin, company=self.company, rule=rule, data={'effect': 'fixed'})
        rules.update_rule(actor=self.admin, company=self.company, rule=rule, data={'effect': 'fixed', 'amount': '15'})
        rule.refresh_from_db()
        self.assertEqual((rule.effect, rule.amount, rule.percent, rule.max_amount), ('fixed', D('15.00'), None, None))
        rules.update_rule(actor=self.admin, company=self.company, rule=rule, data={'notes': 'x', 'amount': '16'})
        rule.refresh_from_db()
        self.assertEqual((rule.effect, rule.amount), ('fixed', D('16.00')))

    def test_the_pure_engine_caps(self):
        rule = valuation.Rule(id=1, factor='x', effect='percent', when_outcome='detail', percent=D('50'),
                              max_amount=D('100'))
        self.assertEqual(valuation.deduction(rule, D('1000')), D('100.00'))
        self.assertEqual(valuation.deduction(rule, D('100')), D('50.00'))


# ---------------------------------------------------------------------------------------------------------------
# 3. Carrier lock
# ---------------------------------------------------------------------------------------------------------------

class CarrierLockTest(E1Base):
    def test_it_is_a_platform_blocker_with_its_action_and_blocks_without_a_discount(self):
        self.assertEqual(eligibility.BLOCKERS['carrier_lock'], 'Bloqueo de operador')
        self.assertNotIn('carrier_lock', eligibility.MANDATORY)
        self.assertIn('operador', eligibility.BLOCKER_ACTIONS['carrier_lock'])
        check = self.clear_check()
        self.assertIn('carrier_lock', check.required_blockers)
        eligibility.answer_blocker(actor=self.valuer, company=self.company, check=check,
                                   data={'code': 'carrier_lock', 'answer': 'blocked'})
        done = self.calculated(check=check)
        self.assertEqual((done['eligibility'], done['computed_value']), ('not_eligible', None))
        self.assertEqual(done['blocking'][0]['code'], 'carrier_lock')
        self.assertEqual(done['blocking'][0]['action'], eligibility.BLOCKER_ACTIONS['carrier_lock'])

    def test_a_company_may_switch_it_off_and_an_open_check_keeps_its_frozen_set(self):
        # A check opened before E1: its frozen set has no carrier lock, and nobody is asked about it.
        old = self.clear_check(clean=False)
        TradeInDeviceCheck.objects.filter(pk=old.pk).update(
            required_blockers={k: v for k, v in old.required_blockers.items() if k != 'carrier_lock'})
        old.refresh_from_db()
        for code in eligibility.due_blockers(old):
            if code not in eligibility.COMPUTED:
                eligibility.answer_blocker(actor=self.valuer, company=self.company, check=old,
                                           data={'code': code, 'answer': 'clear'})
        eligibility.record_identity(actor=self.valuer, company=self.company, check=old,
                                    data={'slot': 'imei', 'result': 'no_report', 'source': self.source.pk})
        self.assertNotIn('carrier_lock', [b['code'] for b in eligibility.evaluate(old)['blockers']])
        self.assertEqual(eligibility.evaluate(old)['eligibility'], 'eligible')
        tariff.update_policy(actor=self.boss, company=self.company, data={'optional_blockers': ['carrier_lock']})
        self.assertNotIn('carrier_lock', self.clear_check().required_blockers)


# ---------------------------------------------------------------------------------------------------------------
# 4. The customer's asking price and the negotiation
# ---------------------------------------------------------------------------------------------------------------

class NegotiationTest(E1Base):
    def test_asked_calculated_maximum_and_final_travel_together_and_are_frozen(self):
        created = self.answered({'pantalla': 'detail', 'bateria': '75'})
        body = self.post(f'assessments/{created["id"]}/', {'customer_asking_price': '1150.50'}, method='patch',
                         expect=200)
        self.assertEqual(body['customer_asking_price'], '1150.50')
        done = self.post(f'assessments/{created["id"]}/calculate/',
                         {'offered_value': '900.00', 'adjustment_reason': 'Acuerdo con el cliente'}, expect=200)
        negotiation = {'customer_asking': '1150.50', 'computed': '850.00', 'maximum': '1200.00', 'offered': '900.00'}
        self.assertEqual(done['calculation']['negotiation'], negotiation)
        self.assertEqual(done['negotiation'], negotiation)
        assessment = TradeInAssessment.objects.get(pk=created['id'])
        self.assertEqual(assessment.customer_asking_price, D('1150.50'))
        self.post(f'assessments/{created["id"]}/approve/', {}, user=self.approver, expect=200)
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=TradeInAssessment.objects.get(
            pk=created['id']))
        self.assertEqual(quote.customer_asking_price, D('1150.50'))
        detail = self.api(self.valuer).get(f'{URL}quotes/{quote.pk}/').json()
        self.assertEqual(detail['negotiation'], negotiation)
        self.assertIn('customer_asking_price', TradeInQuote.SNAPSHOT_FIELDS)

    def test_the_maximum_still_caps_the_final_offer_whatever_was_asked(self):
        created = self.answered()
        self.post(f'assessments/{created["id"]}/', {'customer_asking_price': '5000.00'}, method='patch', expect=200)
        res = self.post(f'assessments/{created["id"]}/calculate/',
                        {'offered_value': '1300.00', 'adjustment_reason': 'Lo que pide'}, expect=400)
        self.assertEqual(res['code'], 'above_maximum')

    def test_it_is_internal_never_printed_never_audited_and_validated(self):
        created = self.answered()
        self.post(f'assessments/{created["id"]}/', {'customer_asking_price': '1234.56'}, method='patch', expect=200)
        done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertNotIn('1234.56', json.dumps([row.metadata for row in AdminAuditLog.objects.all()]))
        reader = self.api(self.reader).get(f'{URL}assessments/{done["id"]}/').json()
        self.assertNotIn('customer_asking_price', reader)
        self.assertNotIn('1234.56', json.dumps(reader))
        quote = quotes.generate(actor=self.valuer, company=self.company,
                                assessment=TradeInAssessment.objects.get(pk=done['id']))
        quote = quotes.issue(actor=self.valuer, company=self.company, quote=quote)
        context = documents.build_context(TradeInQuote.objects.get(pk=quote.pk), show_price=True)
        self.assertNotIn('1234', json.dumps(context, default=str))
        for raw in ('-1', 'mil', '99999999999'):
            with self.subTest(raw=raw):
                other = self.opened()
                res = self.post(f'assessments/{other["id"]}/', {'customer_asking_price': raw}, method='patch',
                                expect=400)
                self.assertEqual(res['field'], 'customer_asking_price')
        cleared = self.post(f'assessments/{self.opened()["id"]}/', {'customer_asking_price': ''}, method='patch',
                            expect=200)
        self.assertIsNone(cleared['customer_asking_price'])


# ---------------------------------------------------------------------------------------------------------------
# 5. The device's colour and options
# ---------------------------------------------------------------------------------------------------------------

class PaletteBase(E1Base):
    def setUp(self):
        super().setUp()
        role = VariantAttribute.objects.create
        self.colour = role(company=self.company, name='Color', kind='color', role='color')
        self.capacity = role(company=self.company, name='Capacidad', role='capacity')
        self.sim = role(company=self.company, name='SIM', role='sim')
        option = VariantOption.objects.create
        self.black = option(company=self.company, attribute=self.colour, label='Negro')
        self.blue = option(company=self.company, attribute=self.colour, label='Azul')
        self.red = option(company=self.company, attribute=self.colour, label='Rojo')        # not in the palette
        self.c128 = option(company=self.company, attribute=self.capacity, label='128 GB')
        self.c256 = option(company=self.company, attribute=self.capacity, label='256 GB')
        self.esim = option(company=self.company, attribute=self.sim, label='eSIM')
        for item in (self.black, self.blue, self.c128, self.c256, self.esim):
            ModelOption.objects.create(company=self.company, model=self.model, option=item)
        first, second = sorted((self.blue.pk, self.esim.pk))
        ModelOptionExclusion.objects.create(company=self.company, model=self.model, option_a_id=first,
                                            option_b_id=second)

    def patch(self, created, options, expect=200):
        return self.post(f'assessments/{created["id"]}/', {'device_options': options}, method='patch', expect=expect)


class DeviceOptionsTest(PaletteBase):
    def test_the_colour_and_options_are_stored_and_never_change_the_value(self):
        done = self.calculated()
        self.assertEqual(done['product_model'], self.model.pk)
        body = self.patch(done, [self.black.pk, self.c128.pk, self.esim.pk])
        self.assertEqual(body['device_options'], sorted([self.black.pk, self.c128.pk, self.esim.pk]))
        self.assertEqual((body['status'], body['computed_value']), ('calculated', '850.00'))   # still calculated
        self.assertEqual(self.patch(done, [])['device_options'], [])

    def test_only_this_models_palette_one_per_attribute_no_excluded_pair_and_the_tariffs_words(self):
        created = self.opened()
        for options, code in (([self.red.pk], 'option_not_in_palette'),
                              ([self.black.pk, self.blue.pk], 'one_per_attribute'),
                              ([self.blue.pk, self.esim.pk], 'combination_excluded'),
                              ([self.black.pk, self.c256.pk], 'option_mismatch'),
                              (['x'], 'invalid'), ([999999], 'option_not_in_palette')):
            with self.subTest(code=code):
                res = self.patch(created, options, expect=400)
                self.assertEqual((res['field'], res.get('code', 'invalid')), ('device_options', code))

    def test_an_entry_without_a_catalogue_model_has_no_options(self):
        entry = self.priced(model_name='Equipo sin catálogo', capacity='64 GB', sim='')
        created = self.opened(tariff_entry=entry.pk)
        self.assertIsNone(created['product_model'])
        res = self.patch(created, [self.black.pk], expect=409)
        self.assertEqual(res['code'], 'no_catalog_model')

    def test_a_quoted_assessment_is_no_longer_edited(self):
        done = self.calculated()
        quotes.generate(actor=self.valuer, company=self.company, assessment=TradeInAssessment.objects.get(pk=done['id']))
        self.assertEqual(self.patch(done, [self.black.pk], expect=409)['code'], 'not_editable')


class NoPaletteTest(E1Base):
    """#511 review (LOW): a model without a palette offers no options; it does not accept any option of the company."""

    def test_any_option_is_refused_and_an_empty_choice_is_kept(self):
        colour = VariantAttribute.objects.create(company=self.company, name='Color', kind='color', role='color')
        black = VariantOption.objects.create(company=self.company, attribute=colour, label='Negro')
        done = self.calculated()
        path = f'assessments/{done["id"]}/'
        res = self.post(path, {'device_options': [black.pk]}, method='patch', expect=400)
        self.assertEqual((res['field'], res['code']), ('device_options', 'no_palette'))
        self.assertEqual(self.post(path, {'device_options': []}, method='patch', expect=200)['device_options'], [])


class ConfigurationEndpointTest(PaletteBase):
    """`GET assessments/<id>/configuration/`: what «Configuración» draws — the palette of the entry's model, the options the
    tariff fixes, the choice so far, and ONLY licence-verified pictures (the counter may face a customer)."""

    def test_it_draws_the_palette_with_verified_pictures_only(self):
        from unittest import mock

        created = self.opened()
        self.patch(created, [self.black.pk, self.c128.pk])
        def pictures(model, *, verified_only=False):
            # Unverified pictures exist for both colours; only black's is licence-verified.
            if verified_only:
                return {self.black.pk: '/api/storefront/images/1'}
            return {self.black.pk: '/api/storefront/images/9', self.blue.pk: '/api/storefront/images/8'}

        with mock.patch('store.finish_media.chip_pictures', side_effect=pictures):
            body = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/configuration/').json()
        attributes = {a['role']: a for a in body['attributes']}
        colours = {o['id']: o for o in attributes['color']['options']}
        self.assertEqual(set(colours), {self.black.pk, self.blue.pk})               # only the palette's
        self.assertEqual((colours[self.black.pk]['thumbnail'], colours[self.blue.pk]['thumbnail']),
                         ('/api/storefront/images/1', None))
        self.assertEqual(body['fixed'], {str(self.capacity.pk): self.c128.pk, str(self.sim.pk): self.esim.pk})
        self.assertEqual(body['chosen'], sorted([self.black.pk, self.c128.pk]))
        self.assertEqual(sorted(map(sorted, (c['option_ids'] for c in body['combinations'])))[0:1] != [], True)
        self.assertNotIn('products', json.dumps(body))
        self.assertEqual(body['product_model'], self.model.pk)

    def test_without_a_catalogue_model_or_reach_it_says_so(self):
        entry = self.priced(model_name='Equipo sin catálogo', capacity='64 GB', sim='')
        created = self.opened(tariff_entry=entry.pk)
        body = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/configuration/').json()
        self.assertEqual((body['product_model'], body['attributes']), (None, []))
        self.assertEqual(self.api(self.stranger).get(f'{URL}assessments/{created["id"]}/configuration/').status_code, 404)
        self.assertEqual(self.api(self.admin).get(f'{URL}assessments/{created["id"]}/configuration/').status_code, 403)


class NothingMovesTest(E1Base):
    def test_no_order_stock_or_unit(self):
        counts = (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count())
        created = self.answered()
        self.post(f'assessments/{created["id"]}/', {'customer_asking_price': '900.00'}, method='patch', expect=200)
        self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertEqual(counts, (Order.objects.count(), StockMovement.objects.count(), StockUnit.objects.count()))
        self.assertTrue(TradeInFactor.INPUT_NUMBER == 'number')
