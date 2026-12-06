/**
 * TRADE-IN VALUATION PRO · fase 7 — la lógica pura de la evaluación guiada (docs/adr-trade-in-valuation.md §5, §6,
 * §8 punto 4): identificadores validados y enmascarados, pasos que se abren según lo que el servidor ya tiene, el
 * resumen del cálculo (aplicadas, suprimidas, topes) y lo que cada código de error le dice a quien evalúa.
 */
import {
  IMEI_PROBLEM_TEXT,
  cleanImei,
  cleanSerial,
  imeiProblem,
  luhnCheckDigit,
  maskIdentifier,
  serialProblem,
} from '@/app/admin/lib/trade-in-identifiers';
import {
  differenceText,
  eligibilityExplanation,
  explainError,
  groupQuestions,
  questionsOfStep,
  reachableSteps,
  resolveStep,
  STEPS,
  stepIndex,
  stepOfQuestion,
  summaryOf,
} from '@/app/admin/lib/trade-in-assessment-flow';
import { TradeInApiError } from '@/app/admin/lib/trade-in-api';

// Synthetic, Luhn-valid test IMEIs (never a real device).
const BODY = '35693803564300';
const IMEI = BODY + luhnCheckDigit(BODY);
const WRONG = BODY + String((Number(luhnCheckDigit(BODY)) + 1) % 10);

describe('identificadores', () => {
  it('el IMEI se lee sin separadores y se valida por largo y dígito verificador', () => {
    expect(cleanImei(`${IMEI.slice(0, 4)} ${IMEI.slice(4, 8)}-${IMEI.slice(8, 12)}.${IMEI.slice(12, 14)}/${IMEI.slice(14)}`)).toBe(IMEI);
    expect(imeiProblem('')).toBe('');
    expect(imeiProblem(IMEI)).toBe('');
    expect(imeiProblem(`${IMEI.slice(0, 7)} ${IMEI.slice(7)}`)).toBe('');
    expect(imeiProblem('12345')).toBe('length');
    expect(imeiProblem('35693803564300A')).toBe('digits');
    expect(imeiProblem(WRONG)).toBe('check_digit');
    expect(IMEI_PROBLEM_TEXT.check_digit).toMatch(/NO APTO PARA RECEPCIÓN/);
  });

  it('el dígito verificador es el de Luhn', () => {
    expect(luhnCheckDigit('49015420323751')).toBe('8');
  });

  it('fuera del campo sólo se ven los últimos 4, como los enmascara el servidor', () => {
    expect(maskIdentifier(IMEI)).toBe(`•••• ${IMEI.slice(-4)}`);
    expect(maskIdentifier('c02-xg0 fdh7jy')).toBe('•••• h7jy');
    expect(maskIdentifier('')).toBe('');
  });

  it('la serie va en mayúsculas y sin espacios; un EID o un largo imposible se dicen', () => {
    expect(cleanSerial(' c02 xg0fdh7jy ')).toBe('C02XG0FDH7JY');
    expect(serialProblem('C02XG0FDH7JY')).toBe('');
    expect(serialProblem('AB')).toMatch(/entre 4 y 40/);
    expect(serialProblem('#ABC123')).toMatch(/letras, números/);
    expect(serialProblem('8904 9032 0000 0000 0000 0000 0000 0000')).toMatch(/EID/);
  });
});

describe('pasos', () => {
  it('sin comprobación ni evaluación sólo se identifica', () => {
    expect(reachableSteps({ check: null, assessment: null })).toEqual(['identify']);
  });

  it('con la evaluación abierta: los diez pasos salvo la confirmación, que espera al cálculo', () => {
    const check = { eligibility: 'pending_verification' } as never;
    const open = ['identify', 'configuration', 'exterior', 'screen_battery', 'functional', 'security', 'accessories',
      'photos', 'summary'];
    expect(reachableSteps({ check, assessment: { status: 'draft' } as never })).toEqual(open);
    expect(reachableSteps({ check, assessment: { status: 'calculated' } as never })).toEqual([...open, 'review']);
    expect(STEPS.map((step) => step.label)).toEqual(['Equipo', 'Configuración', 'Estado exterior', 'Pantalla y batería',
      'Pruebas funcionales', 'Seguridad y procedencia', 'Accesorios', 'Fotografías', 'Valorización', 'Confirmación']);
  });

  it('anulada, sólo queda ver lo que fue y la confirmación (para cerrar la comprobación)', () => {
    const check = { eligibility: 'eligible' } as never;
    expect(reachableSteps({ check, assessment: { status: 'cancelled' } as never }))
      .toEqual(['identify', 'configuration', 'security', 'review']);
  });

  it('un bloqueo termina el flujo: no hay preguntas ni importes', () => {
    const check = { eligibility: 'not_eligible' } as never;
    expect(reachableSteps({ check, assessment: { status: 'calculated' } as never }))
      .toEqual(['identify', 'configuration', 'security']);
  });

  it('cada pregunta va al paso del TIPO de su grupo, nunca por el nombre que le dio la empresa', () => {
    const q = (code: string, kind: string) => ({ code, group_kind: kind, group: 'Cualquier nombre' }) as never;
    const questions = [q('a', 'cosmetic'), q('b', 'battery'), q('c', 'functional'), q('d', 'repairs'),
      q('e', 'accessories'), q('f', 'custom'), q('g', '')];
    expect(['exterior', 'screen_battery', 'functional', 'accessories'].map((step) =>
      questionsOfStep(questions, step as never).map((question: { code: string }) => question.code)))
      .toEqual([['a'], ['b'], ['c', 'd'], ['e', 'f', 'g']]);
    expect(stepOfQuestion({ group_kind: 'battery' } as never)).toBe('screen_battery');
  });

  it('el viejo «checklist» lleva al primer paso de preguntas', () => {
    expect(resolveStep('checklist')).toBe('exterior');
    expect(stepIndex('checklist')).toBe(2);
    expect(stepIndex('review')).toBe(9);
  });
});

describe('resumen del cálculo', () => {
  const questions = [
    { code: 'pantalla', label: 'Pantalla', input: 'check', options: [], group: 'Estética', requires_photo: false, sort_order: 1 },
    { code: 'tapa', label: 'Tapa trasera', input: 'check', options: [], group: 'Estética', requires_photo: false, sort_order: 2 },
    { code: 'cambio', label: 'Pantalla reemplazada', input: 'boolean', options: [], group: 'Reparaciones', requires_photo: false, sort_order: 3 },
  ] as never;

  const calculation = {
    lines: [
      { factor: 'tapa', group: 'g1', component: '', outcome: 'detail', rule_id: 2, effect: 'fixed', amount: '200.00', suppressed_by: null },
      { factor: 'pantalla', group: 'g1', component: 'pantalla', outcome: 'detail', rule_id: 1, effect: 'fixed', amount: '150.00', suppressed_by: 'tapa' },
      { factor: 'cambio', group: 'g2', component: 'pantalla', outcome: 'true', rule_id: 3, effect: 'fixed', amount: '120.00', suppressed_by: '@cap' },
    ],
    status_rules: [], groups: { g1: '200.00', g2: '0.00' },
    totals: { base: '1000.00', maximum: '1200.00', deductions: '200.00', computed_value: '800.00', offered_value: '800.00' },
    flags: [], needs_approval: false, eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
  } as never;

  it('separa lo que se descuenta de lo que no se cuenta dos veces, y dice por qué', () => {
    const summary = summaryOf(calculation, questions);
    expect(summary.applied.map((l) => [l.label, l.amount])).toEqual([['Tapa trasera', '200.00']]);
    expect(summary.suppressed.map((l) => [l.label, l.reason])).toEqual([
      ['Pantalla', 'No se cuenta dos veces: ya se descontó por «Tapa trasera».'],
      ['Pantalla reemplazada', 'No suma: el grupo ya alcanzó su tope.'],
    ]);
  });

  it('agrupa las preguntas por su grupo, en el orden del servidor', () => {
    expect(groupQuestions(questions).map((g) => [g.group, g.questions.map((q) => q.code)])).toEqual([
      ['Estética', ['pantalla', 'tapa']], ['Reparaciones', ['cambio']],
    ]);
  });

  it('la elegibilidad se explica; NO APTO PARA RECEPCIÓN nombra los bloqueos sin importes', () => {
    const text = eligibilityExplanation({
      eligibility: 'not_eligible', calculation: { security: { blocked: ['activation_lock'] }, flags: [] },
    } as never, { activation_lock: 'Bloqueo de activación' });
    expect(text).toMatch(/Bloqueo de activación/);
    expect(text).not.toMatch(/S\//);
    expect(eligibilityExplanation({ eligibility: 'requires_approval', calculation: { flags: ['requires_approval'] } } as never))
      .toMatch(/aprobación/i);
  });

  it('la diferencia de una parte de pago no es un descuento, y nunca es saldo a favor', () => {
    expect(differenceText('1500.00', '700.00', '800.00', 'PEN')).toBe('S/ 700.00 — no es un descuento');
    expect(differenceText('500.00', '0.00', '800.00', 'PEN')).toBe('Sin diferencia a pagar (no hay saldo a favor)');
    expect(differenceText(null, null, '800.00', 'PEN')).toBe('');
  });
});

describe('códigos de error', () => {
  const error = (code: string, status = 409, extra: Record<string, unknown> = {}) =>
    new TradeInApiError('Detalle del servidor.', status, { code, detail: 'Detalle del servidor.', ...extra });

  it.each([
    ['tariff_ambiguous', 'identify'],
    ['customer_required', 'security'],
    ['unanswered', 'exterior'],
    ['calculation_stale', 'summary'],
    ['not_eligible', 'security'],
    ['pending_verification', 'security'],
  ])('%s lleva al paso %s', (code, step) => {
    expect(explainError(error(code)).step).toBe(step);
  });

  it('siempre dice el texto del servidor y añade la salida', () => {
    const explained = explainError(error('calculation_stale', 409, { reasons: ['tariff', 'rules'] }));
    expect(explained.message).toBe('Detalle del servidor.');
    expect(explained.hint).toMatch(/tarifa/);
    expect(explained.hint).toMatch(/reglas/);
    expect(explainError(error('expired')).hint).toMatch(/revísala/i);
    // tariff_missing has no step to go to: with an assessment open, the entry is fixed; the way out is a price.
    expect(explainError(error('tariff_missing')).step).toBeUndefined();
    expect(explainError(error('tariff_missing')).hint).toMatch(/administra el tarifario/);
    expect(explainError(error('own_change', 403)).hint).toMatch(/otra persona/i);
    expect(explainError(new Error('red caída')).message).toBe('red caída');
  });
});
