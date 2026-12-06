"""
TRADE-IN V2 · owner's decision (2026-12-05): «NO ELEGIBLE» is shown as «NO APTO PARA RECEPCIÓN», and wherever it is
shown it names the concrete cause and what can be done about it. The internal code `not_eligible` does not change.

What these tests hold:
  * every label the server sends says «NO APTO PARA RECEPCIÓN», never «NO ELEGIBLE»;
  * every platform blocker has an action text, written in the backend, generic (no maker, no shop); a company's own
    blocker carries the action the company wrote, or a generic one;
  * the device check, the preview and the assessment name each blocking cause with its action; a block by a rule
    of the company says so;
  * no printed paper or public page ever shows the verdict (a NO APTO device is never quoted).
"""
import pathlib

from django.test import TestCase

from store import test_trade_in_assessment as base
from store import trade_in_assessment as assessments
from store import trade_in_eligibility as eligibility
from store import trade_in_rules as rules
from store import trade_in_tariff as tariff
from store import trade_in_valuation as valuation
from store.models import TradeInRule

URL = base.URL
NO_APTO = 'NO APTO PARA RECEPCIÓN'


class LabelsTest(TestCase):
    def test_every_label_says_no_apto_para_recepcion(self):
        self.assertEqual(valuation.ELIGIBILITY_LABELS[valuation.NOT_ELIGIBLE], NO_APTO)
        self.assertEqual(eligibility.LABELS[eligibility.NOT_ELIGIBLE], NO_APTO)
        self.assertEqual(assessments.LABELS[assessments.NOT_ELIGIBLE], NO_APTO)
        self.assertEqual(dict(TradeInRule.EFFECT_CHOICES)['not_eligible'], 'No apto para recepción')
        self.assertEqual(valuation.NOT_ELIGIBLE, 'not_eligible')          # the code does not change

    def test_no_server_text_says_no_elegible_any_more(self):
        root = pathlib.Path(eligibility.__file__).parent
        for path in sorted(root.glob('trade_in_*.py')):
            with self.subTest(file=path.name):
                self.assertNotIn('elegible', path.read_text(encoding='utf-8').lower())

    def test_every_platform_blocker_has_a_generic_action(self):
        self.assertEqual(set(eligibility.BLOCKER_ACTIONS), set(eligibility.BLOCKERS))
        for code, text in eligibility.BLOCKER_ACTIONS.items():
            with self.subTest(code=code):
                self.assertGreater(len(text), 20)
                for word in ('icloud', 'apple', 'iphone', 'samsung', 'osiptel'):
                    self.assertNotIn(word, text.lower())
        self.assertIn('cerrar sesión', eligibility.BLOCKER_ACTIONS['activation_lock'])
        self.assertIn('volver a comprobar', eligibility.BLOCKER_ACTIONS['activation_lock'])


class CausesAndActionsTest(base.AssessmentBase):
    def blocked_check(self, code='activation_lock'):
        check = self.clear_check()
        eligibility.answer_blocker(actor=self.valuer, company=self.company, check=check,
                                   data={'code': code, 'answer': 'blocked'})
        return check

    def test_the_device_check_names_each_cause_and_its_action(self):
        check = self.blocked_check()
        body = self.api(self.valuer).get(f'{URL}checks/{check.pk}/').json()
        self.assertEqual((body['eligibility'], body['label']), ('not_eligible', NO_APTO))
        self.assertEqual(body['blocking'], [{
            'source': 'security', 'code': 'activation_lock', 'label': 'Bloqueo de activación',
            'action': eligibility.BLOCKER_ACTIONS['activation_lock']}])
        by_code = {row['code']: row for row in body['blockers']}
        self.assertEqual(by_code['ownership_unproven']['action'], eligibility.BLOCKER_ACTIONS['ownership_unproven'])

    def test_the_preview_and_the_assessment_say_it_too(self):
        created = self.answered(check=self.blocked_check())
        seen = self.api(self.valuer).post(f'{URL}assessments/{created["id"]}/preview/', {}, format='json').json()
        self.assertEqual((seen['eligibility_label'], seen['computed_value']), (NO_APTO, None))
        self.assertEqual(seen['blocking'][0]['action'], eligibility.BLOCKER_ACTIONS['activation_lock'])
        done = self.post(f'assessments/{created["id"]}/calculate/', {}, expect=200)
        self.assertEqual((done['eligibility_label'], done['computed_value']), (NO_APTO, None))
        self.assertEqual(done['calculation']['eligibility_label'], NO_APTO)
        self.assertEqual(done['blocking'], [{
            'source': 'security', 'code': 'activation_lock', 'label': 'Bloqueo de activación',
            'action': eligibility.BLOCKER_ACTIONS['activation_lock']}])

    def test_a_computed_duplicate_names_its_cause(self):
        first = self.clear_check()
        second = eligibility.create_check(actor=self.valuer, company=self.company, data={
            'branch': self.branch.pk, 'imei': base.imei(f'{35693803564300 + self.counter}')})
        self.assertNotEqual(first.pk, second.pk)
        body = self.api(self.valuer).get(f'{URL}checks/{second.pk}/').json()
        self.assertEqual([row['code'] for row in body['blocking']], ['imei_duplicate'])
        self.assertEqual(body['blocking'][0]['action'], eligibility.BLOCKER_ACTIONS['imei_duplicate'])

    def test_a_block_by_a_company_rule_says_so(self):
        draft = rules.create_draft(actor=self.admin, company=self.company, data={'empty': True})
        rules.add_rule(actor=self.admin, company=self.company, version=draft, data={
            'factor': self.screen.pk, 'when_outcome': 'not_working', 'effect': 'not_eligible'})
        rules.propose(actor=self.admin, company=self.company, version=draft, data={})
        rules.approve(actor=self.boss, company=self.company, version=draft)
        created = self.answered({'pantalla': 'not_working', 'bateria': '90'})
        seen = self.api(self.valuer).post(f'{URL}assessments/{created["id"]}/preview/', {}, format='json').json()
        self.assertEqual(seen['blocking'], [{'source': 'rule', 'code': 'pantalla', 'label': 'Pantalla',
                                             'action': eligibility.RULE_BLOCK_ACTION}])

    def test_a_companys_own_blocker_carries_its_own_action(self):
        tariff.update_policy(actor=self.boss, company=self.company, data={'extra_blockers': [
            {'code': 'garantia_activa', 'label': 'Garantía de otra tienda activa',
             'action': 'Pide al cliente el comprobante de la otra tienda y vuelve a comprobar.'},
            {'code': 'sin_cargador', 'label': 'Sin cargador de prueba'}]})
        check = self.clear_check()
        for code in ('garantia_activa', 'sin_cargador'):
            eligibility.answer_blocker(actor=self.valuer, company=self.company, check=check,
                                       data={'code': code, 'answer': 'blocked'})
        body = self.api(self.valuer).get(f'{URL}checks/{check.pk}/').json()
        actions = {row['code']: row['action'] for row in body['blocking']}
        self.assertEqual(actions['garantia_activa'], 'Pide al cliente el comprobante de la otra tienda y vuelve a comprobar.')
        self.assertEqual(actions['sin_cargador'], eligibility.EXTRA_BLOCKER_ACTION)
        policy = self.api(self.boss).get(f'{URL}policy/').json()
        self.assertEqual(policy['extra_blockers'][0]['action'],
                         'Pide al cliente el comprobante de la otra tienda y vuelve a comprobar.')

    def test_a_companys_action_text_is_bounded_and_carries_no_identifier(self):
        for action in ('x' * 301, 'Llama al 356938035643809 y vuelve'):
            with self.subTest(action=action[:20]):
                with self.assertRaises(tariff.TariffError):
                    tariff.update_policy(actor=self.boss, company=self.company, data={'extra_blockers': [
                        {'code': 'propio', 'label': 'Propio', 'action': action}]})
