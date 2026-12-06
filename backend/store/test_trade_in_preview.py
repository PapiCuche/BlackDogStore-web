"""
TRADE-IN V2 · PR B — the live preview of an assessment and its derived stage (docs/adr-trade-in-v2-cotizador.md §3.8,
§5.1, §8 «PR B»).

What these tests hold:
  * the preview is the calculation, not a second one: with every answer present it returns EXACTLY what «calcular»
    freezes (same amounts, same lines in the same order, same tariff and rule versions), across several rule sets;
  * with some answers missing it still shows the provisional value and names the questions still open;
  * a block (security or a rule) is NO APTA with no value at all, never zero;
  * it writes nothing: no row, no audit, no lock, no state change — not even the answers it was sent;
  * it opens with the same capability and the same company/branch reach as «calcular»;
  * every assessment and quote payload carries the owner's stage (BORRADOR … CANCELADO), derived, never stored.
"""
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from store import trade_in_assessment as assessments
from store import trade_in_eligibility as eligibility
from store import trade_in_quote as quotes
from store import trade_in_rules as rules
from store import trade_in_stage as stage
from store import trade_in_tariff as tariff
from store.models import (
    AdminAuditLog,
    Order,
    StockMovement,
    StockUnit,
    TradeInAssessment,
    TradeInAssessmentAnswer,
    TradeInQuote,
)
from store import test_trade_in_assessment as base

D = Decimal
URL = base.URL


class PreviewBase(base.AssessmentBase):
    def preview(self, assessment_id, data=None, user=None, expect=200):
        res = self.api(user or self.valuer).post(f'{URL}assessments/{assessment_id}/preview/', data or {},
                                                 format='json')
        self.assertEqual(res.status_code, expect, res.content)
        return res.json()

    def install(self, groups, factors, rule_rows):
        """A new approved rule set (the latest one wins today), built through the services like the fixture's."""
        made_groups = {}
        for key, data in groups.items():
            made_groups[key] = rules.create_group(actor=self.admin, company=self.company, data=data)
        made_factors = {'pantalla': self.screen, 'bateria': self.battery}
        for code, data in factors.items():
            made_factors[code] = rules.create_factor(actor=self.admin, company=self.company, data={
                **data, 'code': code, 'group': made_groups[data['group']].pk if data['group'] in made_groups
                else data['group']})
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        for code, data in rule_rows:
            rules.add_rule(actor=self.admin, company=self.company, version=draft,
                           data={**data, 'factor': made_factors[code].pk})
        rules.propose(actor=self.admin, company=self.company, version=draft, data={})
        rules.approve(actor=self.boss, company=self.company, version=draft)
        return made_factors


# ---------------------------------------------------------------------------------------------------------------
# Preview = calcular
# ---------------------------------------------------------------------------------------------------------------

#: The values both answers must agree on, beyond the frozen snapshot itself.
SAME = ('eligibility', 'eligibility_label', 'computed_value', 'offered_value', 'needs_approval', 'target_price',
        'difference')


class PreviewEqualsCalculationTest(PreviewBase):
    def assert_same(self, answers, data=None, **over):
        created = self.answered(answers, **over)
        seen = self.preview(created['id'], data)
        self.assertEqual((seen['complete'], seen['provisional'], seen['unanswered']), (True, False, []))
        self.assertFalse(seen['unsaved_changes'])
        done = self.post(f'assessments/{created["id"]}/calculate/', data or {}, expect=200)
        self.assertEqual(seen['calculation'], done['calculation'])
        for key in SAME:
            self.assertEqual(seen[key], done[key], key)
        frozen = TradeInAssessment.objects.get(pk=created['id'])
        self.assertEqual(seen['calculation']['tariff']['version'], frozen.tariff_version_id)
        self.assertEqual(seen['calculation']['rules']['version'], frozen.rule_set_version_id)
        return seen

    def test_the_fixtures_rule_set(self):
        for answers in ({'pantalla': 'detail', 'bateria': '75'}, {'pantalla': 'works', 'bateria': '95'},
                        {'pantalla': 'not_working', 'bateria': '79.99'}):
            with self.subTest(answers=answers):
                self.assert_same(answers)

    def test_a_manual_adjustment_is_previewed_like_it_is_calculated(self):
        seen = self.assert_same({'pantalla': 'detail', 'bateria': '75'},
                                data={'offered_value': '900.00', 'adjustment_reason': 'Cliente frecuente'})
        self.assertEqual((seen['offered_value'], seen['needs_approval']), ('900.00', True))

    def test_sum_groups_caps_shared_components_and_ties(self):
        self.install(
            groups={'rep': {'kind': 'repairs', 'name': 'Reparaciones', 'combine': 'sum', 'group_cap_percent': '15'},
                    'acc': {'kind': 'accessories', 'name': 'Accesorios', 'combine': 'sum'}},
            factors={'pantalla_cambiada': {'group': 'rep', 'label': 'Pantalla reemplazada', 'input': 'check',
                                           'component': 'pantalla'},
                     'camara_cambiada': {'group': 'rep', 'label': 'Cámara reemplazada', 'input': 'check',
                                         'component': 'camara'},
                     'caja': {'group': 'acc', 'label': 'Caja original', 'input': 'boolean'}},
            rule_rows=[
                ('pantalla', {'when_outcome': 'detail', 'effect': 'fixed', 'amount': '150.00'}),
                ('pantalla_cambiada', {'when_outcome': 'replaced', 'effect': 'fixed', 'amount': '120.00'}),
                ('camara_cambiada', {'when_outcome': 'replaced', 'effect': 'percent', 'percent': '8'}),
                # Two money rules of one factor with the same priority: the larger deduction wins.
                ('bateria', {'when_percent_lt': '85', 'effect': 'percent', 'percent': '5', 'priority': 1}),
                ('bateria', {'when_percent_lt': '85', 'effect': 'fixed', 'amount': '60.00', 'priority': 1}),
                ('caja', {'when_outcome': 'false', 'effect': 'fixed', 'amount': '30.00'}),
            ])
        for answers in (
            {'pantalla': 'detail', 'pantalla_cambiada': 'replaced', 'camara_cambiada': 'replaced', 'bateria': '80',
             'caja': False},
            {'pantalla': 'works', 'pantalla_cambiada': 'replaced', 'camara_cambiada': 'works', 'bateria': '84.5',
             'caja': True},
            {'pantalla': 'detail', 'pantalla_cambiada': 'works', 'camara_cambiada': 'replaced', 'bateria': '99',
             'caja': 'false'},
        ):
            with self.subTest(answers=answers):
                seen = self.assert_same(answers)
                suppressed = [line for line in seen['calculation']['lines'] if line['suppressed_by']]
                if answers['pantalla'] == 'detail' and answers['pantalla_cambiada'] == 'replaced':
                    self.assertEqual(len(suppressed), 1)       # one screen, one deduction

    def test_status_rules_and_a_rule_that_blocks(self):
        self.install(groups={}, factors={}, rule_rows=[
            ('pantalla', {'when_outcome': 'not_working', 'effect': 'not_eligible'}),
            ('pantalla', {'when_outcome': 'detail', 'effect': 'percent', 'percent': '12.5'}),
            ('bateria', {'when_percent_lt': '50', 'effect': 'pending_verification'}),
            ('bateria', {'when_percent_gte': '50', 'when_percent_lt': '80', 'effect': 'requires_approval'}),
            ('bateria', {'when_percent_gte': '50', 'when_percent_lt': '80', 'effect': 'repair_cost',
                         'amount': '99.99'}),
        ])
        for answers, expected in (({'pantalla': 'not_working', 'bateria': '90'}, 'not_eligible'),
                                  ({'pantalla': 'detail', 'bateria': '40'}, 'pending_verification'),
                                  ({'pantalla': 'detail', 'bateria': '60'}, 'requires_approval'),
                                  ({'pantalla': 'works', 'bateria': '100'}, 'eligible')):
            with self.subTest(answers=answers):
                self.assertEqual(self.assert_same(answers)['eligibility'], expected)

    def test_trading_towards_a_device_shows_the_same_price_and_difference(self):
        from store.models import Product

        product = Product.objects.create(company=self.company, name='Equipo nuevo', slug='nuevo', price='3500.00',
                                         inventory=0)
        seen = self.assert_same({'pantalla': 'detail', 'bateria': '75'}, purpose='trade_towards',
                                target_product=product.pk)
        self.assertEqual((seen['target_price'], seen['difference']), ('3500.00', '2650.00'))

    def test_answers_in_the_body_are_previewed_over_the_stored_ones(self):
        created = self.answered({'pantalla': 'works', 'bateria': '90'})
        seen = self.preview(created['id'], {'answers': {'bateria': '70'}})
        self.assertEqual((seen['computed_value'], seen['complete']), ('950.00', True))
        # Complete, but not what is saved: still provisional, and said so.
        self.assertEqual((seen['unsaved_changes'], seen['provisional']), (True, True))
        # And the same answers, saved and calculated, give the same thing.
        self.post(f'assessments/{created["id"]}/answers/', {'answers': {'bateria': '70'}}, method='put', expect=200)
        done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertEqual(seen['calculation'], done['calculation'])


# ---------------------------------------------------------------------------------------------------------------
# Partial answers, blocks, refusals
# ---------------------------------------------------------------------------------------------------------------

class PartialPreviewTest(PreviewBase):
    def test_a_partial_preview_counts_what_is_answered_and_names_the_rest(self):
        created = self.opened()
        empty = self.preview(created['id'])
        self.assertEqual((empty['complete'], empty['provisional'], empty['unanswered']),
                         (False, True, ['bateria', 'pantalla']))
        self.assertEqual((empty['computed_value'], empty['calculation']['totals']['deductions']), ('1000.00', '0.00'))
        half = self.preview(created['id'], {'answers': {'pantalla': 'detail'}})
        self.assertEqual((half['unanswered'], half['computed_value'], half['eligibility']),
                         (['bateria'], '900.00', 'eligible_with_deductions'))
        self.assertEqual([line['factor'] for line in half['calculation']['lines']], ['pantalla'])

    def test_body_answers_equal_to_the_stored_ones_are_not_unsaved_changes(self):
        created = self.answered({'pantalla': 'detail', 'bateria': '75'})
        for body in ({}, {'answers': {'bateria': '75'}}, {'answers': {'pantalla': 'detail', 'bateria': 75}}):
            with self.subTest(body=body):
                seen = self.preview(created['id'], body)
                self.assertEqual((seen['unsaved_changes'], seen['provisional'], seen['complete']),
                                 (False, False, True))

    def test_any_difference_from_what_is_saved_is_an_unsaved_change(self):
        created = self.answered({'pantalla': 'detail', 'bateria': '75'})
        # «75.0» is stored as written: saving it would change the answer's text, so it is a change too.
        for body in ({'answers': {'pantalla': 'works'}}, {'answers': {'bateria': ''}},
                     {'answers': {'bateria': '75.0'}}):
            with self.subTest(body=body):
                seen = self.preview(created['id'], body)
                self.assertEqual((seen['unsaved_changes'], seen['provisional']), (True, True))

    def test_an_empty_answer_in_the_body_takes_a_stored_one_out_of_the_preview(self):
        created = self.answered({'pantalla': 'detail', 'bateria': '75'})
        seen = self.preview(created['id'], {'answers': {'bateria': ''}})
        self.assertEqual((seen['unanswered'], seen['computed_value']), (['bateria'], '900.00'))

    def test_a_missing_customer_is_said_not_refused(self):
        created = self.answered(customer='')
        seen = self.preview(created['id'])
        self.assertEqual((seen['customer_missing'], seen['complete'], seen['computed_value']), (True, False, '850.00'))

    def test_unreadable_or_unknown_answers_are_refused_with_their_field(self):
        created = self.opened()
        res = self.preview(created['id'], {'answers': {'bateria': '150'}}, expect=400)
        self.assertEqual((res['code'], res['field']), ('invalid_answer', 'bateria'))
        res = self.preview(created['id'], {'answers': {'no_existe': 'works'}}, expect=400)
        self.assertEqual((res['code'], res['field']), ('unknown_question', 'answers'))
        res = self.preview(created['id'], {'answers': ['pantalla']}, expect=400)
        self.assertEqual(res['field'], 'answers')

    def test_missing_tariff_or_rules_is_the_calculations_409(self):
        created = self.opened()
        tariff.deactivate_entry(actor=self.admin, company=self.company, entry=self.entry, reason='Ya no')
        self.assertEqual(self.preview(created['id'], expect=409)['code'], 'tariff_missing')


class BlockedPreviewTest(PreviewBase):
    def test_a_security_block_is_no_apta_with_no_value_never_zero(self):
        check = self.clear_check()
        eligibility.answer_blocker(actor=self.valuer, company=self.company, check=check,
                                   data={'code': 'activation_lock', 'answer': 'blocked'})
        created = self.opened(check=check)
        for body in ({}, {'answers': {'pantalla': 'works', 'bateria': '100'}}):
            with self.subTest(body=body):
                seen = self.preview(created['id'], body)
                self.assertEqual((seen['eligibility'], seen['computed_value'], seen['offered_value']),
                                 ('not_eligible', None, None))
                self.assertIsNone(seen['calculation']['totals']['computed_value'])
                self.assertIsNone(seen['calculation']['totals']['offered_value'])
                self.assertIn({'source': 'security', 'code': 'activation_lock',
                               'label': eligibility.BLOCKERS['activation_lock'],
                               'action': eligibility.BLOCKER_ACTIONS['activation_lock']}, seen['blocking'])

    def test_a_blocking_rule_is_no_apta_with_no_value(self):
        self.install(groups={}, factors={}, rule_rows=[
            ('pantalla', {'when_outcome': 'not_working', 'effect': 'not_eligible'}),
            ('bateria', {'when_percent_lt': '80', 'effect': 'fixed', 'amount': '50.00'})])
        created = self.opened()
        seen = self.preview(created['id'], {'answers': {'pantalla': 'not_working'}})
        self.assertEqual((seen['eligibility'], seen['computed_value'], seen['unanswered']),
                         ('not_eligible', None, ['bateria']))
        self.assertIn({'source': 'rule', 'code': 'pantalla', 'label': 'Pantalla',
                       'action': eligibility.RULE_BLOCK_ACTION}, seen['blocking'])

    def test_what_is_still_unverified_is_said_apart(self):
        created = self.opened(check=self.clear_check(clean=False))
        seen = self.preview(created['id'], {'answers': {'pantalla': 'works', 'bateria': '90'}})
        self.assertEqual((seen['eligibility'], seen['computed_value'], seen['blocking']),
                         ('pending_verification', '1000.00', []))
        sources = {item['source'] for item in seen['pending']}
        self.assertEqual(sources, {'security', 'identifier'})


# ---------------------------------------------------------------------------------------------------------------
# Nothing is written
# ---------------------------------------------------------------------------------------------------------------

class QuestionKindTest(PreviewBase):
    def test_each_question_names_its_groups_closed_kind(self):
        """The guided assessment puts each question in its step by the group's KIND (closed vocabulary), never by the
        company's words for the group."""
        created = self.opened()
        rows = self.api(self.valuer).get(f'{URL}assessments/{created["id"]}/questions/').json()['results']
        self.assertEqual({row['code']: (row['group'], row['group_kind']) for row in rows},
                         {'pantalla': ('Estética', 'cosmetic'), 'bateria': ('Batería', 'battery')})


class PreviewWritesNothingTest(PreviewBase):
    def test_the_service_issues_no_write_and_takes_no_lock(self):
        created = self.answered({'pantalla': 'detail'})
        found = TradeInAssessment.objects.get(pk=created['id'])
        with CaptureQueriesContext(connection) as captured:
            assessments.preview(actor=self.valuer, company=self.company, assessment=found,
                                data={'answers': {'bateria': '60'}, 'offered_value': '800.00',
                                      'adjustment_reason': 'Revisión'})
        for query in captured.captured_queries:
            sql = query['sql'].lstrip().upper()
            self.assertFalse(sql.startswith(('INSERT', 'UPDATE', 'DELETE')), sql)
            self.assertNotIn('FOR UPDATE', sql)

    def test_the_endpoint_leaves_every_row_as_it_was(self):
        created = self.calculated()
        before = TradeInAssessment.objects.get(pk=created['id'])
        rows = lambda: (AdminAuditLog.objects.count(), TradeInAssessmentAnswer.objects.count(),  # noqa: E731
                        TradeInQuote.objects.count(), Order.objects.count(), StockMovement.objects.count(),
                        StockUnit.objects.count())
        counted = rows()
        stored = dict(TradeInAssessmentAnswer.objects.filter(assessment=before)
                      .values_list('factor__code', 'value'))
        self.preview(created['id'], {'answers': {'pantalla': 'not_working', 'bateria': '10'}})
        after = TradeInAssessment.objects.get(pk=created['id'])
        self.assertEqual(rows(), counted)
        self.assertEqual((after.status, after.updated_at, after.calculation, after.computed_value,
                          after.calculated_at, after.contributor_ids),
                         (before.status, before.updated_at, before.calculation, before.computed_value,
                          before.calculated_at, before.contributor_ids))
        self.assertEqual(dict(TradeInAssessmentAnswer.objects.filter(assessment=after)
                              .values_list('factor__code', 'value')), stored)


# ---------------------------------------------------------------------------------------------------------------
# Authority, reach, state
# ---------------------------------------------------------------------------------------------------------------

class PreviewAuthorityTest(PreviewBase):
    def test_it_asks_what_calculating_asks(self):
        created = self.answered()
        for user in (self.reader, self.admin, self.approver):
            with self.subTest(user=user.username):
                self.preview(created['id'], user=user, expect=403)

    def test_another_company_or_an_unreached_branch_answers_404(self):
        created = self.answered(check=self.clear_check(branch=self.far))
        for user in (self.stranger, self.near_only):
            with self.subTest(user=user.username):
                self.preview(created['id'], user=user, expect=404)
        self.preview(999999, expect=404)

    def test_only_an_editable_assessment_is_previewed(self):
        done = self.calculated()
        quotes.generate(actor=self.valuer, company=self.company, assessment=TradeInAssessment.objects.get(
            pk=done['id']))
        self.assertEqual(self.preview(done['id'], expect=409)['code'], 'not_editable')
        cancelled = self.opened()
        self.post(f'assessments/{cancelled["id"]}/cancel/', {'reason': 'Error'}, expect=200)
        self.assertEqual(self.preview(cancelled['id'], expect=409)['code'], 'not_editable')

    def test_it_has_its_own_rate(self):
        from store.throttles import AdminTradeInPreviewThrottle
        from store.trade_in_assessment_views import AdminTradeInAssessmentPreviewView

        view = AdminTradeInAssessmentPreviewView()
        view.request = type('R', (), {'method': 'POST'})()
        self.assertEqual([type(t) for t in view.get_throttles()], [AdminTradeInPreviewThrottle])
        self.assertIn(AdminTradeInPreviewThrottle.scope, settings.REST_FRAMEWORK['DEFAULT_THROTTLE_RATES'])

    def test_the_internal_estimates_never_appear(self):
        created = self.answered()
        text = str(self.preview(created['id']))
        for internal in ('1777.77', '111.11', '222.22'):
            self.assertNotIn(internal, text)


# ---------------------------------------------------------------------------------------------------------------
# The owner's stages, derived
# ---------------------------------------------------------------------------------------------------------------

class StageTableTest(TestCase):
    """The mapping itself, pure: every row of docs/adr-trade-in-v2-cotizador.md §3.8."""

    def test_the_table(self):
        now = timezone.now()
        past, future = now - timedelta(hours=1), now + timedelta(hours=1)
        rows = (
            # assessment status, eligibility, answered, quote status, quote valid until → stage, detail
            (('draft', '', 0, None, None), ('draft', '')),
            (('draft', '', 3, None, None), ('pending_inspection', '')),
            (('calculated', 'pending_verification', 4, None, None), ('pending_inspection', 'verification')),
            (('calculated', 'eligible', 4, None, None), ('valued', '')),
            (('calculated', 'eligible_with_deductions', 4, None, None), ('valued', '')),
            (('calculated', 'not_eligible', 4, None, None), ('valued', '')),
            (('calculated', 'requires_approval', 4, None, None), ('pending_approval', '')),
            (('approved', 'requires_approval', 4, None, None), ('approved', 'assessment')),
            (('quoted', 'eligible', 4, 'pending_approval', None), ('pending_approval', '')),
            (('quoted', 'eligible', 4, 'approved', None), ('approved', 'not_issued')),
            (('quoted', 'eligible', 4, 'issued', future), ('approved', 'issued')),
            (('quoted', 'eligible', 4, 'issued', past), ('expired', '')),
            (('quoted', 'eligible', 4, 'expired', past), ('expired', '')),
            (('quoted', 'eligible', 4, 'accepted', past), ('approved', 'accepted')),
            (('quoted', 'eligible', 4, 'rejected', None), ('rejected', 'by_shop')),
            (('quoted', 'eligible', 4, 'declined', future), ('rejected', 'by_customer')),
            (('cancelled', 'eligible', 4, 'cancelled', None), ('cancelled', '')),
            (('cancelled', '', 0, None, None), ('cancelled', '')),
        )
        for (status, verdict, answered, quote_status, valid_until), expected in rows:
            with self.subTest(status=status, verdict=verdict, quote=quote_status, until=valid_until):
                got = stage.stage_of(assessment_status=status, eligibility=verdict, answered=answered,
                                     quote_status=quote_status, quote_valid_until=valid_until, now=now)
                self.assertEqual(got, expected)

    def test_every_stage_has_the_owners_label_and_no_new_state_exists(self):
        self.assertEqual(stage.LABELS, {
            'draft': 'BORRADOR', 'pending_inspection': 'PENDIENTE DE INSPECCIÓN', 'valued': 'VALORADO',
            'pending_approval': 'PENDIENTE DE APROBACIÓN', 'approved': 'APROBADO', 'rejected': 'RECHAZADO',
            'expired': 'VENCIDO', 'cancelled': 'CANCELADO'})
        stored = {code for code, _ in TradeInAssessment.STATUS_CHOICES} | {code for code, _ in
                                                                           TradeInQuote.STATUS_CHOICES}
        self.assertEqual(stored, {'draft', 'calculated', 'approved', 'quoted', 'cancelled', 'pending_approval',
                                  'issued', 'accepted', 'declined', 'expired', 'rejected', 'superseded'})


class StageInPayloadsTest(PreviewBase):
    def detail(self, assessment_id):
        return self.api(self.valuer).get(f'{URL}assessments/{assessment_id}/').json()

    def listed(self, assessment_id):
        rows = self.api(self.valuer).get(f'{URL}assessments/').json()['results']
        return next(row for row in rows if row['id'] == assessment_id)

    def quote(self, quote_id):
        return self.api(self.valuer).get(f'{URL}quotes/{quote_id}/').json()

    def assert_stage(self, assessment_id, expected, label):
        for body in (self.detail(assessment_id), self.listed(assessment_id)):
            self.assertEqual((body['stage'], body['stage_label']), (expected, label))

    def test_an_assessment_walks_the_stages(self):
        created = self.opened()
        self.assert_stage(created['id'], 'draft', 'BORRADOR')
        self.assertEqual(self.detail(created['id'])['progress'], {'answered': 0, 'total': 2})
        self.post(f'assessments/{created["id"]}/answers/', {'answers': {'pantalla': 'not_working'}}, method='put',
                  expect=200)
        self.assert_stage(created['id'], 'pending_inspection', 'PENDIENTE DE INSPECCIÓN')
        self.assertEqual(self.detail(created['id'])['progress'], {'answered': 1, 'total': 2})
        self.post(f'assessments/{created["id"]}/answers/', {'answers': {'bateria': '90'}}, method='put', expect=200)
        self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assert_stage(created['id'], 'pending_approval', 'PENDIENTE DE APROBACIÓN')
        self.post(f'assessments/{created["id"]}/approve/', {}, user=self.approver, expect=200)
        self.assert_stage(created['id'], 'approved', 'APROBADO')
        valued = self.calculated()
        self.assert_stage(valued['id'], 'valued', 'VALORADO')
        cancelled = self.opened()
        self.post(f'assessments/{cancelled["id"]}/cancel/', {'reason': 'Error'}, expect=200)
        self.assert_stage(cancelled['id'], 'cancelled', 'CANCELADO')

    def test_a_quote_and_its_assessment_say_the_same_stage(self):
        done = self.calculated()
        assessment = TradeInAssessment.objects.get(pk=done['id'])
        quote = quotes.generate(actor=self.valuer, company=self.company, assessment=assessment)
        self.assertEqual(self.quote(quote.pk)['stage'], 'approved')
        self.assertEqual(self.quote(quote.pk)['progress'], {'answered': 2, 'total': 2})
        quotes.issue(actor=self.valuer, company=self.company, quote=quote,
                     now=timezone.now() - timedelta(days=10))
        for body in (self.quote(quote.pk), self.detail(done['id']), self.listed(done['id'])):
            self.assertEqual((body['stage'], body['stage_label']), ('expired', 'VENCIDO'))
        revision = quotes.revise(actor=self.valuer, company=self.company, quote=TradeInQuote.objects.get(pk=quote.pk))
        # The superseded revision reads its number's current one: «reemplazada» is never a stage.
        self.assertEqual(self.quote(quote.pk)['stage'], 'approved')
        self.assertEqual(self.quote(revision.pk)['stage_detail'], 'Sin emitir')
        self.assertEqual(self.detail(done['id'])['stage'], 'approved')

    def test_a_declined_quote_is_rejected_by_the_customer(self):
        done = self.calculated()
        quote = quotes.generate(actor=self.valuer, company=self.company,
                                assessment=TradeInAssessment.objects.get(pk=done['id']))
        quotes.issue(actor=self.valuer, company=self.company, quote=quote)
        quotes.decide(actor=self.valuer, company=self.company, quote=TradeInQuote.objects.get(pk=quote.pk),
                      accepted=False)
        body = self.quote(quote.pk)
        self.assertEqual((body['stage'], body['stage_label'], body['stage_detail']),
                         ('rejected', 'RECHAZADO', 'No aceptada por el cliente'))
        self.assertEqual(self.listed(done['id'])['stage'], 'rejected')


class QuoteListQueriesTest(PreviewBase):
    """The list says each row's stage without a query per row, superseded revisions included."""

    def revised_quotes(self, revisions):
        done = self.calculated()
        quote = quotes.generate(actor=self.valuer, company=self.company,
                                assessment=TradeInAssessment.objects.get(pk=done['id']))
        for _ in range(revisions):
            quote = quotes.revise(actor=self.valuer, company=self.company, quote=TradeInQuote.objects.get(pk=quote.pk))
        return quote

    def count_list(self):
        from django.test.utils import CaptureQueriesContext

        api = self.api(self.valuer)
        with CaptureQueriesContext(connection) as captured:
            res = api.get(f'{URL}quotes/', {'status': 'all'})
        self.assertEqual(res.status_code, 200)
        return len(captured.captured_queries), res.json()['results']

    def test_superseded_rows_cost_no_extra_query(self):
        self.revised_quotes(1)
        few, rows = self.count_list()
        self.revised_quotes(3)
        self.revised_quotes(2)
        many, rows = self.count_list()
        self.assertEqual(len(rows), 2 + 4 + 3)
        self.assertEqual(many, few)
        superseded = [row for row in rows if row['status'] == 'superseded']
        self.assertEqual(len(superseded), 6)
        self.assertTrue(all(row['stage'] == 'approved' and row['stage_detail'] == 'Sin emitir' for row in superseded))
