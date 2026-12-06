"""
TRADE-IN V2 — the full breakdown travels with every value (owner's request, 2026-12-05): base, each deduction with
its amount AND its percentage of the base, the caps, the final value, and the tariff and rule versions used. The
percentage is the server's: a `percent` rule says its own; a fixed amount says what share of the base it is.
"""
from decimal import Decimal

from store import test_trade_in_assessment as base
from store import trade_in_valuation as valuation

URL = base.URL


class LinePercentTest(base.AssessmentBase):
    def test_each_line_says_its_share_of_the_base(self):
        done = self.calculated({'pantalla': 'detail', 'bateria': '75'})          # −10 % and −S/ 50 on 1000
        lines = {line['factor']: line for line in done['calculation']['lines']}
        self.assertEqual((lines['pantalla']['amount'], lines['pantalla']['percent']), ('100.00', '10.00'))
        self.assertEqual((lines['bateria']['amount'], lines['bateria']['percent']), ('50.00', '5.00'))
        self.assertEqual(done['calculation']['tariff']['number'], 1)
        self.assertEqual(done['calculation']['rules']['number'], 1)
        seen = self.api(self.valuer).post(f'{URL}assessments/{done["id"]}/preview/', {}, format='json').json()
        self.assertEqual(seen['calculation']['lines'], done['calculation']['lines'])

    def test_a_zero_base_has_no_share(self):
        result = valuation.calculate(
            base=Decimal('0'), maximum=Decimal('0'), answers={'x': 'detail'},
            groups={'g': valuation.Group(key='g', kind='cosmetic', name='G')},
            factors={'x': valuation.Factor(code='x', group='g', label='X', input='check')},
            rules=[valuation.Rule(id=1, factor='x', effect='fixed', when_outcome='detail', amount=Decimal('5'))],
            device=valuation.Device())
        self.assertIsNone(result['lines'][0]['percent'])
