import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN VALUATION PRO · fase 6 — las reglas de valorización en el panel (docs/adr-trade-in-valuation.md §8.2).
 *
 * Lo que se fija:
 *  - grupos y preguntas se listan; crearlos sólo se ofrece si el servidor dice `can.manage`;
 *  - el borrador muestra sus reglas; editar, proponer, aprobar, rechazar y retirar salen de los `actions` de cada
 *    versión, nunca de una deducción del navegador;
 *  - una regla nueva manda la condición que corresponde al tipo de pregunta y el importe o el porcentaje de su efecto;
 *  - «Probar un caso» calcula en el servidor sin guardar, y explica lo que no se cuenta dos veces.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { RulesWorkspace } = require('@/app/admin/components/trade-in/RulesWorkspace');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body,
  } as unknown as Response;
}

type Handler = (init: RequestInit | undefined, url: string) => Response;

function route(handlers: Record<string, Handler>) {
  send.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.split('/admin/trade-in/')[1].split('?')[0];
    const handler = handlers[`${method} ${path}`];
    if (!handler) throw new Error(`petición inesperada: ${method} ${path}`);
    return handler(init, url);
  });
}

function calls(method: string, path: string): [string, RequestInit | undefined][] {
  return send.mock.calls.filter(([url, init]: [string, RequestInit | undefined]) =>
    (init?.method ?? 'GET').toUpperCase() === method && url.split('/admin/trade-in/')[1].split('?')[0] === path);
}

const bodyOf = (init: RequestInit | undefined) => JSON.parse(String(init?.body ?? '{}'));

const KINDS = [{ value: 'cosmetic', label: 'Estética' }, { value: 'repairs', label: 'Reparaciones y reemplazos' }];
const GROUPS = [
  { id: 1, kind: 'cosmetic', kind_label: 'Estética', name: 'Estética', combine: 'max', group_cap_percent: null, sort_order: 0, is_active: true },
  { id: 2, kind: 'repairs', kind_label: 'Reparaciones y reemplazos', name: 'Reparaciones', combine: 'sum', group_cap_percent: '30.00', sort_order: 1, is_active: true },
];
function factor(over: Record<string, unknown>) {
  return {
    id: 11, code: 'pantalla', group: 1, label: 'Pantalla', input: 'check', options: [], component: 'pantalla',
    applies_brand: '', applies_model_name: '', applies_product_model: null, requires_photo: false, sort_order: 0,
    is_active: true, ...over,
  };
}
const FACTORS = [
  factor({}),
  factor({ id: 12, code: 'pantalla-cambiada', group: 2, label: 'Pantalla reemplazada', input: 'boolean' }),
  factor({ id: 13, code: 'bateria', group: 2, label: 'Salud de batería', input: 'percent', component: 'bateria' }),
];
const OUTCOMES = ['works', 'detail', 'not_working', 'replaced', 'not_verified', 'not_applicable'];

const NONE = { edit: false, propose: false, approve: false, reject: false, withdraw: false };
function ruleSet(over: Record<string, unknown> = {}) {
  return {
    id: 31, number: 2, status: 'draft', status_label: 'Borrador', valid_from: null, valid_until: null, reason: '',
    source_version: 30, created_by: 'Editora', created_at: '2026-11-28T10:00:00Z', proposed_by: null, proposed_at: null,
    approval_kind: '', decided_by: null, decided_at: null, decision_note: '',
    actions: { ...NONE, edit: true, propose: true, withdraw: true }, ...over,
  };
}
const APPROVED = ruleSet({ id: 30, number: 1, status: 'approved', status_label: 'Aprobada', valid_from: '2026-11-20', actions: NONE });
const RULES = [{
  id: 41, factor: 11, factor_code: 'pantalla', when_outcome: 'not_working', when_percent_gte: null, when_percent_lt: null,
  effect: 'percent', amount: null, percent: '20.00', priority: 0, owner: null, owner_name: null, notes: '',
}];

function handlers(over: Record<string, Handler> = {}, opts: { manage?: boolean; sets?: unknown[]; draft?: Record<string, unknown> } = {}) {
  const manage = opts.manage ?? true;
  return {
    'GET rules/groups/': () => reply(200, { results: GROUPS, kinds: KINDS, can: { manage } }),
    'GET rules/factors/': () => reply(200, { results: FACTORS, check_outcomes: OUTCOMES, can: { manage } }),
    'GET rules/versions/': () => reply(200, {
      results: opts.sets ?? [ruleSet(opts.draft), APPROVED], in_force: 30, can: { manage, approve: false },
    }),
    'GET rules/versions/31/': () => reply(200, { ...ruleSet(opts.draft), rules: RULES, snapshot: null }),
    'GET rules/versions/30/': () => reply(200, { ...APPROVED, rules: RULES, snapshot: {} }),
    ...over,
  };
}

async function mount() {
  await act(async () => { render(<RulesWorkspace />); });
  await screen.findByRole('heading', { name: 'Grupos y preguntas' });
}

beforeEach(() => send.mockReset());

describe('grupos y preguntas', () => {
  it('se listan con su tipo, su forma de combinar y su tope', async () => {
    route(handlers());
    await mount();
    const table = screen.getByRole('table', { name: 'Preguntas de la evaluación' });
    expect(within(table).getByText('Pantalla reemplazada')).toBeInTheDocument();
    expect(within(table).getByText('Sí / No')).toBeInTheDocument();
    expect(screen.getByText(/Tope 30.00 %/)).toBeInTheDocument();
  });

  it('sin gestión no se ofrece crear grupos, preguntas ni borradores', async () => {
    route(handlers({}, { manage: false, sets: [APPROVED] }));
    await mount();
    expect(screen.queryByRole('button', { name: 'Nuevo grupo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Nueva pregunta' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Abrir borrador' })).not.toBeInTheDocument();
  });

  it('crear un grupo manda lo que pide el servidor', async () => {
    route(handlers({
      'POST rules/groups/': () => reply(201, { ...GROUPS[0], id: 3, name: 'Accesorios' }),
    }));
    await mount();
    fireEvent.click(screen.getByRole('button', { name: 'Nuevo grupo' }));
    fireEvent.change(screen.getByLabelText('Nombre del grupo'), { target: { value: 'Accesorios' } });
    fireEvent.change(screen.getByLabelText('Tipo de grupo'), { target: { value: 'repairs' } });
    fireEvent.change(screen.getByLabelText('Cómo se combinan sus deducciones'), { target: { value: 'sum' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar grupo' })); });
    expect(bodyOf(calls('POST', 'rules/groups/')[0][1])).toMatchObject({ name: 'Accesorios', kind: 'repairs', combine: 'sum' });
  });

  it('una pregunta de opciones pide sus opciones', async () => {
    route(handlers({ 'POST rules/factors/': () => reply(201, factor({ id: 14, input: 'choice' })) }));
    await mount();
    fireEvent.click(screen.getByRole('button', { name: 'Nueva pregunta' }));
    fireEvent.change(screen.getByLabelText('Pregunta'), { target: { value: 'Estado de la caja' } });
    fireEvent.change(screen.getByLabelText('Grupo'), { target: { value: '1' } });
    fireEvent.change(screen.getByLabelText('Tipo de respuesta'), { target: { value: 'choice' } });
    fireEvent.change(screen.getByLabelText('Opciones (una por línea)'), { target: { value: 'Con caja\nSin caja\n' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar pregunta' })); });
    expect(bodyOf(calls('POST', 'rules/factors/')[0][1])).toMatchObject({
      label: 'Estado de la caja', group: 1, input: 'choice', options: ['Con caja', 'Sin caja'],
    });
  });
});

describe('versiones de reglas: los botones salen de `actions`', () => {
  it('el borrador enseña sus reglas y ofrece proponer, no aprobar', async () => {
    route(handlers());
    await mount();
    const rules = await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    expect(within(rules).getByText('Pantalla')).toBeInTheDocument();
    expect(within(rules).getByText('No funciona')).toBeInTheDocument();
    expect(within(rules).getByText('20.00 % del valor base')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Proponer' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Aprobar' })).not.toBeInTheDocument();
  });

  it('añadir una regla a una pregunta de prueba técnica manda el resultado y el importe', async () => {
    route(handlers({ 'POST rules/versions/31/rules/': () => reply(201, { ...RULES[0], id: 42 }) }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    fireEvent.change(screen.getByLabelText('Pregunta de la regla'), { target: { value: '11' } });
    fireEvent.change(screen.getByLabelText('Cuando el resultado es'), { target: { value: 'replaced' } });
    fireEvent.change(screen.getByLabelText('Efecto'), { target: { value: 'fixed' } });
    fireEvent.change(screen.getByLabelText('Importe a restar'), { target: { value: '100' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Añadir regla' })); });
    expect(bodyOf(calls('POST', 'rules/versions/31/rules/')[0][1])).toEqual({
      factor: 11, when_outcome: 'replaced', effect: 'fixed', amount: '100', priority: 0, notes: '',
    });
  });

  it('una pregunta de porcentaje se condiciona con un rango', async () => {
    route(handlers({ 'POST rules/versions/31/rules/': () => reply(201, { ...RULES[0], id: 43 }) }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    fireEvent.change(screen.getByLabelText('Pregunta de la regla'), { target: { value: '13' } });
    expect(screen.queryByLabelText('Cuando el resultado es')).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Desde (%)'), { target: { value: '0' } });
    fireEvent.change(screen.getByLabelText('Hasta, sin incluir (%)'), { target: { value: '80' } });
    fireEvent.change(screen.getByLabelText('Efecto'), { target: { value: 'percent' } });
    fireEvent.change(screen.getByLabelText('Porcentaje del valor base'), { target: { value: '15' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Añadir regla' })); });
    expect(bodyOf(calls('POST', 'rules/versions/31/rules/')[0][1])).toEqual({
      factor: 13, when_percent_gte: '0', when_percent_lt: '80', effect: 'percent', percent: '15', priority: 0, notes: '',
    });
  });

  it('la prioridad viaja como se escribió: el servidor rechaza lo que no es un entero', async () => {
    route(handlers({ 'POST rules/versions/31/rules/': () => reply(400, { detail: 'La prioridad no es un número entero.', field: 'priority' }) }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    fireEvent.change(screen.getByLabelText('Pregunta de la regla'), { target: { value: '11' } });
    fireEvent.change(screen.getByLabelText('Cuando el resultado es'), { target: { value: 'detail' } });
    fireEvent.change(screen.getByLabelText('Efecto'), { target: { value: 'none' } });
    fireEvent.change(screen.getByLabelText('Prioridad'), { target: { value: '1.5' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Añadir regla' })); });
    expect(bodyOf(calls('POST', 'rules/versions/31/rules/')[0][1]).priority).toBe('1.5');
    expect(await screen.findByText('La prioridad no es un número entero.')).toBeInTheDocument();
    expect(screen.getByLabelText('Prioridad')).toHaveAttribute('aria-invalid', 'true');
  });

  it('proponer manda la vigencia y el motivo', async () => {
    route(handlers({
      'POST rules/versions/31/propose/': () => reply(200, { ...ruleSet({ status: 'pending', actions: NONE }), rules: RULES }),
    }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    fireEvent.click(screen.getByRole('button', { name: 'Proponer' }));
    fireEvent.change(screen.getByLabelText('Motivo de la propuesta'), { target: { value: 'Ajuste de diciembre' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Enviar a aprobación' })); });
    expect(bodyOf(calls('POST', 'rules/versions/31/propose/')[0][1])).toEqual({ reason: 'Ajuste de diciembre' });
  });

  it('una versión pendiente que el servidor deja aprobar ofrece aprobar y rechazar', async () => {
    const pending = { status: 'pending', status_label: 'Pendiente de aprobación', actions: { ...NONE, approve: true, reject: true } };
    route(handlers({
      'POST rules/versions/31/approve/': () => reply(200, { ...ruleSet({ status: 'approved', actions: NONE }), rules: RULES }),
    }, { draft: pending }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas de la versión v2' });
    expect(screen.getByRole('button', { name: 'Rechazar' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Aprobar' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar aprobación' })); });
    expect(calls('POST', 'rules/versions/31/approve/')).toHaveLength(1);
  });

  it('sin borrador y con gestión se abre uno copiando la versión aprobada', async () => {
    route(handlers({
      'POST rules/versions/': () => reply(201, { ...ruleSet(), rules: RULES, dropped_rules: [{ rule: 9, factor: 'tapa' }] }),
    }, { sets: [APPROVED] }));
    await mount();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Abrir borrador' })); });
    expect(bodyOf(calls('POST', 'rules/versions/')[0][1])).toEqual({});
    expect(await screen.findByText(/no se copió: tapa/)).toBeInTheDocument();
  });
});

describe('«Probar un caso»', () => {
  const PREVIEW = {
    lines: [
      { factor: 'pantalla', group: '1', component: 'pantalla', outcome: 'not_working', rule_id: 41, effect: 'percent', amount: '240.00', suppressed_by: null },
      { factor: 'pantalla-cambiada', group: '2', component: 'pantalla', outcome: 'true', rule_id: 44, effect: 'repair_cost', amount: '150.00', suppressed_by: 'pantalla' },
    ],
    status_rules: [], groups: { '1': '240.00' },
    totals: { base: '1200.00', maximum: '1400.00', deductions: '240.00', computed_value: '960.00' },
    flags: [], needs_approval: false, eligibility: 'eligible_with_deductions', eligibility_label: 'Apto con descuentos',
    tariff: { entry: 5, version: 21, number: 1, currency: 'PEN' }, rules: { version: 31, number: 2, status: 'draft' },
  };

  async function chooseDevice() {
    fireEvent.change(screen.getByLabelText('Buscar equipo del tarifario'), { target: { value: 'Modelo' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Buscar equipo' })); });
    fireEvent.change(await screen.findByLabelText('Equipo'), { target: { value: '5' } });
  }

  it('manda las respuestas al servidor y explica lo que no se cuenta dos veces', async () => {
    route(handlers({
      'GET tariff/': () => reply(200, { results: [{ id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: '', region: '' }] }),
      'POST rules/preview/': () => reply(200, PREVIEW),
    }));
    await mount();
    await chooseDevice();
    fireEvent.change(screen.getByLabelText('Reglas con las que calcular'), { target: { value: '31' } });
    fireEvent.change(screen.getByLabelText('Respuesta a «Pantalla»'), { target: { value: 'not_working' } });
    fireEvent.change(screen.getByLabelText('Respuesta a «Pantalla reemplazada»'), { target: { value: 'true' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Calcular' })); });

    expect(bodyOf(calls('POST', 'rules/preview/')[0][1])).toEqual({
      tariff_entry: 5, rule_set_version: 31, answers: { pantalla: 'not_working', 'pantalla-cambiada': 'true' },
    });
    const result = await screen.findByRole('region', { name: 'Resultado de la prueba' });
    expect(within(result).getByText('S/ 960.00')).toBeInTheDocument();
    expect(within(result).getByText('Apto con descuentos')).toBeInTheDocument();
    expect(within(result).getByText(/No se cuenta dos veces: ya se descontó por «Pantalla»/)).toBeInTheDocument();
    expect(calls('GET', 'tariff/')[0][0]).toContain('active=true');
  });

  it('con una versión propuesta, las preguntas son las de su instantánea, no las de ahora', async () => {
    const snapshot = { groups: { '1': { kind: 'cosmetic', name: 'Estética', combine: 'max', cap_percent: null, is_active: true, sort_order: 0 } },
      factors: { pantalla: { id: 11, group: '1', label: 'Pantalla (al proponer)', input: 'check', options: [], component: 'pantalla',
        applies_brand: '', applies_model_name: '', applies_product_model: null, requires_photo: false, is_active: true, sort_order: 0 } } };
    const pending = { status: 'pending', status_label: 'Pendiente de aprobación', actions: NONE };
    route(handlers({
      'GET rules/versions/31/': () => reply(200, { ...ruleSet(pending), rules: RULES, snapshot }),
    }, { draft: pending }));
    await mount();
    fireEvent.change(screen.getByLabelText('Reglas con las que calcular'), { target: { value: '31' } });
    expect(await screen.findByLabelText('Respuesta a «Pantalla (al proponer)»')).toBeInTheDocument();
    expect(screen.queryByLabelText('Respuesta a «Pantalla reemplazada»')).not.toBeInTheDocument();
  });

  it('una versión elegida que deja de ser candidata vuelve a «las que están en vigor»', async () => {
    let status = 'draft';
    route(handlers({
      'GET rules/versions/': () => reply(200, { results: [ruleSet(status === 'draft' ? {} : { status: 'approved', status_label: 'Aprobada', actions: NONE }), APPROVED], in_force: 30, can: { manage: true, approve: false } }),
      'POST rules/versions/31/propose/': () => { status = 'approved'; return reply(200, { ...ruleSet({ status: 'approved', actions: NONE }), rules: RULES }); },
      'GET tariff/': () => reply(200, { results: [{ id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '', sim: '', region: '' }] }),
      'POST rules/preview/': () => reply(200, PREVIEW),
    }));
    await mount();
    await screen.findByRole('table', { name: 'Reglas del borrador v2' });
    fireEvent.change(screen.getByLabelText('Reglas con las que calcular'), { target: { value: '31' } });
    fireEvent.click(screen.getByRole('button', { name: 'Proponer' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Enviar a aprobación' })); });
    await waitFor(() => expect(screen.getByLabelText('Reglas con las que calcular')).toHaveValue(''));
    await chooseDevice();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Calcular' })); });
    expect(bodyOf(calls('POST', 'rules/preview/')[0][1])).not.toHaveProperty('rule_set_version');
  });

  it('sin reglas en vigor el servidor lo dice y se muestra', async () => {
    route(handlers({
      'GET tariff/': () => reply(200, { results: [{ id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '', sim: '', region: '' }] }),
      'POST rules/preview/': () => reply(409, { detail: 'No hay reglas de valorización en vigor hoy.', code: 'rules_missing' }),
    }, { sets: [] }));
    await mount();
    await chooseDevice();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Calcular' })); });
    await waitFor(() => expect(screen.getByText('No hay reglas de valorización en vigor hoy.')).toBeInTheDocument());
  });
});
