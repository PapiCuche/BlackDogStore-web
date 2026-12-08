import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN VALUATION PRO · fase 7 — la evaluación guiada y las cotizaciones de recepción en el panel
 * (docs/adr-trade-in-valuation.md §5, §6, §7 y §8 puntos 4–5).
 *
 * Lo que se fija, paso por paso:
 *  1. Identificación: el IMEI se valida y se enmascara al salir del campo; un dígito verificador que no cuadra se
 *     confirma (es el hallazgo, NO APTO PARA RECEPCIÓN), «sin IMEI» pide la serie; el selector sólo con `use_catalog`;
 *     `tariff_ambiguous` lista las candidatas y `tariff_missing` dice a quién pedir el precio; al registrar, lo escrito
 *     se olvida.
 *  2. Seguridad: los bloqueos uno por uno; los del sistema no se responden; un bloqueo termina en NO APTO PARA RECEPCIÓN sin
 *     importes; la verificación abre la fuente en pestaña nueva (noopener, noreferrer) y registra resultado, fecha y
 *     hora; IMEI 2 si existe; la declaración sólo para una serie sin fuente.
 *  3. Checklist: agrupado; una pregunta sin responder no se calcula.
 *  4. Resumen: aplicadas, suprimidas («no se cuenta dos veces»), topes, ajuste con motivo, diferencia que no es un
 *     descuento; NO APTO PARA RECEPCIÓN sin importes.
 *  5. Revisión y cotizaciones: cada botón sale de `actions`; los códigos de error se explican; la impresión usa
 *     `Idempotency-Key` (la misma al reintentar, otra al reimprimir); el enlace público de una revisión emitida.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/admin/lib/internal-api', () => ({
  ...jest.requireActual('@/app/admin/lib/internal-api'),
  fetchCustomers: jest.fn(),
  fetchAdminCatalogModelPage: jest.fn(),
  fetchModelPalette: jest.fn(),
}));
const push = jest.fn();
jest.mock('next/navigation', () => ({ useRouter: () => ({ push }), useParams: () => ({ id: '41' }) }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const internalApi = require('@/app/admin/lib/internal-api');
const { luhnCheckDigit } = require('@/app/admin/lib/trade-in-identifiers');
const { IdentifyStep } = require('@/app/admin/components/trade-in/assessment/IdentifyStep');
const { SecurityStep } = require('@/app/admin/components/trade-in/assessment/SecurityStep');
const { ChecklistStep } = require('@/app/admin/components/trade-in/assessment/ChecklistStep');
const { SummaryStep } = require('@/app/admin/components/trade-in/assessment/SummaryStep');
const { ReviewStep } = require('@/app/admin/components/trade-in/assessment/ReviewStep');
const { AssessmentWizard } = require('@/app/admin/components/trade-in/assessment/AssessmentWizard');
const { TradeInQuotesList } = require('@/app/admin/components/trade-in/quotes/TradeInQuotesList');
const { TradeInQuoteDetail } = require('@/app/admin/components/trade-in/quotes/TradeInQuoteDetail');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

// Synthetic, Luhn-valid test IMEIs only (never a real device).
const BODY = '35693803564300';
const IMEI = BODY + luhnCheckDigit(BODY);
const BODY2 = '35693803564301';
const IMEI2 = BODY2 + luhnCheckDigit(BODY2);
const BAD = BODY + String((Number(luhnCheckDigit(BODY)) + 1) % 10);

function reply(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name: string) => headers[name] ?? null },
    json: async () => body,
    blob: async () => new Blob(['pdf']),
  } as unknown as Response;
}

type Handler = (init: RequestInit | undefined, url: string) => Response;

/** Answers by «METHOD path» (the path after `/admin/`, without the query). */
function route(handlers: Record<string, Handler>) {
  send.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.split('/admin/')[1].split('?')[0];
    const handler = handlers[`${method} ${path}`];
    if (!handler) throw new Error(`petición inesperada: ${method} ${path}`);
    return handler(init, url);
  });
}

function calls(method: string, path: string): [string, RequestInit | undefined][] {
  return send.mock.calls.filter(([url, init]: [string, RequestInit | undefined]) =>
    (init?.method ?? 'GET').toUpperCase() === method && url.split('/admin/')[1].split('?')[0] === path);
}

const bodyOf = (init: RequestInit | undefined) => JSON.parse(String(init?.body ?? '{}'));

function context(over: Record<string, unknown> = {}, can: Record<string, boolean> = {}) {
  return {
    branches: [{ id: 1, name: 'Centro' }], default_branch: 1, require_identified_customer: true,
    quote_validity_hours: 96,
    can: { view: true, value: true, approve: false, search_customers: true, use_catalog: false, manage_tariff: false,
      choose_target: false, ...can },
    ...over,
  };
}

const BLOCKERS = [
  { code: 'imei_invalid', label: 'IMEI o serie inválidos', mandatory: true, state: 'clear', source: 'computed' },
  { code: 'imei_duplicate', label: 'IMEI duplicado', mandatory: true, state: 'clear', source: 'computed' },
  { code: 'activation_lock', label: 'Bloqueo de activación', mandatory: true, state: 'unanswered', source: null },
  { code: 'ownership_unproven', label: 'Propiedad no acreditada', mandatory: true, state: 'unanswered', source: null },
];

function check(over: Record<string, unknown> = {}) {
  return {
    id: 7, branch: 1, branch_name: 'Centro', status: 'open', description: '', has_imei: true,
    imei: `•••• ${IMEI.slice(-4)}`, imei2: '', serial: '', created_by: 'Ana', created_at: '2026-11-29T10:00:00Z',
    closed_at: null, close_reason: '', records: [], answers: [], eligibility: 'pending_verification',
    label: 'PENDIENTE DE VERIFICACIÓN', blocked: [], unverified: ['activation_lock', 'ownership_unproven'],
    unchecked_identifiers: ['imei'], blockers: BLOCKERS,
    identifiers: [{ slot: 'imei', state: 'missing', record: null, valid_until: null }], known_to_company: false,
    actions: { answer: true, record: true, close: true }, ...over,
  };
}

const NO_ACTIONS = { edit: false, calculate: false, approve: false, cancel: false, quote: false };

const CALCULATION = {
  lines: [
    { factor: 'tapa', group: 'g1', component: '', outcome: 'detail', rule_id: 2, effect: 'fixed', amount: '200.00', suppressed_by: null },
    { factor: 'pantalla', group: 'g1', component: 'pantalla', outcome: 'detail', rule_id: 1, effect: 'fixed', amount: '150.00', suppressed_by: 'tapa' },
  ],
  status_rules: [], groups: { g1: '200.00' },
  totals: { base: '1000.00', maximum: '1200.00', deductions: '200.00', computed_value: '800.00', offered_value: '800.00' },
  flags: [], needs_approval: false, eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
  security: { eligibility: 'eligible', blocked: [], unverified: [], unchecked_identifiers: [] },
  tariff: { version: 3, number: 1, base: '1000.00', maximum: '1200.00', currency: 'PEN' },
};

function assessment(over: Record<string, unknown> = {}) {
  return {
    id: 11, number: 'EVA-000011', status: 'draft', status_label: 'Borrador', purpose: 'valuation_only', branch: 1,
    branch_name: 'Centro', device_check: 7, device: 'Marca Uno Modelo X 12 128 GB', imei: `•••• ${IMEI.slice(-4)}`,
    serial: '', tariff_entry: 5, customer: null, eligibility: '', eligibility_label: '', computed_value: null,
    offered_value: null, needs_approval: false, created_at: '2026-11-29T10:00:00Z', target_product: null,
    target_sales_quote: null, target_price: null, difference: null, adjustment_reason: '', answers: {},
    calculation: null, calculated_by: null, calculated_at: null, approved_by: null, approved_at: null,
    approval_note: '', created_by: 'Ana', cancel_reason: '', quote: null,
    actions: { edit: true, calculate: true, approve: false, cancel: true, quote: false }, ...over,
  };
}

const CALCULATED = {
  status: 'calculated', status_label: 'Calculada', eligibility: 'eligible_with_deductions',
  eligibility_label: 'APTO CON DESCUENTOS', computed_value: '800.00', offered_value: '800.00', calculation: CALCULATION,
  actions: { edit: true, calculate: true, approve: false, cancel: true, quote: true },
};

const QUESTIONS = [
  { code: 'pantalla', label: 'Pantalla', input: 'check', options: [], group: 'Estética', requires_photo: false, sort_order: 1 },
  { code: 'tapa', label: 'Tapa trasera', input: 'check', options: [], group: 'Estética', requires_photo: false, sort_order: 2 },
  { code: 'bateria', label: 'Salud de batería', input: 'percent', options: [], group: 'Batería', requires_photo: false, sort_order: 3 },
];

function quote(over: Record<string, unknown> = {}) {
  return {
    id: 41, number: 'CRE-000004', revision: 1, status: 'approved', stored_status: 'approved', status_label: 'Aprobada',
    branch: 1, assessment: 11, device: 'Marca Uno Modelo X 12 128 GB', imei: `•••• ${IMEI.slice(-4)}`, serial: '',
    eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
    printable_eligibility: 'eligible_with_deductions', needs_approval: false, offered_value: '800.00', currency: 'PEN',
    issued_at: null, valid_until: null, valid_until_display: '', created_at: '2026-11-29T10:00:00Z',
    computed_value: '800.00', adjustment_reason: '', max_reception_value: '1200.00', target_price: null,
    difference: null, conditions: 'Condiciones de la empresa.', calculation: CALCULATION, revision_reason: '',
    source_quote: null, approval_kind: 'not_needed', approved_by: null, approved_at: null, issued_by: null,
    decided_by: null, decided_at: null, decision_note: '', created_by: 'Ana',
    revisions: [{ id: 41, revision: 1, status: 'approved' }], public_url: null,
    actions: { approve: false, reject: false, issue: true, decide: false, cancel: true, revise: true }, ...over,
  };
}

const ISSUED = {
  status: 'issued', stored_status: 'issued', status_label: 'Emitida', issued_at: '2026-11-29T11:00:00Z',
  valid_until: '2026-12-03T11:00:00Z', valid_until_display: '03/12/2026 06:00', issued_by: 'Ana',
  public_url: 'http://localhost:3002/cotizacion-equipo/tok3n-sint3tico',
  actions: { approve: false, reject: false, issue: false, decide: true, cancel: false, revise: true },
};

beforeEach(() => {
  send.mockReset();
  push.mockReset();
  (internalApi.fetchCustomers as jest.Mock).mockReset();
  (internalApi.fetchAdminCatalogModelPage as jest.Mock).mockReset();
  (internalApi.fetchModelPalette as jest.Mock).mockReset();
  window.history.replaceState(null, '', '/admin/trade-in/assessments/new');
});

// ---------------------------------------------------------------------------------------------------------------
// 1 · Identificación
// ---------------------------------------------------------------------------------------------------------------

function renderIdentify(ctx = context(), props: Record<string, unknown> = {}) {
  const onOpened = jest.fn();
  const onCheck = jest.fn();
  render(<IdentifyStep context={ctx} check={null} onOpened={onOpened} onCheck={onCheck} {...props} />);
  return { onOpened, onCheck };
}

async function chooseFromSearch() {
  fireEvent.change(screen.getByLabelText('Buscar en el tarifario'), { target: { value: 'modelo x' } });
  fireEvent.click(await screen.findByRole('radio', { name: /Modelo X 12/ }));
}

const CHOICE = { id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '' };

describe('1 · Identificación', () => {
  it('el IMEI se ve entero al escribir y enmascarado al salir del campo', () => {
    route({});
    renderIdentify();
    const field = screen.getByLabelText(/IMEI 1/) as HTMLInputElement;
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: `${IMEI.slice(0, 7)} ${IMEI.slice(7)}` } });
    expect(field.value).toBe(IMEI);
    fireEvent.blur(field);
    expect(field.value).toBe(`•••• ${IMEI.slice(-4)}`);
    expect(screen.queryByText(IMEI)).not.toBeInTheDocument();
    fireEvent.focus(field);
    expect(field.value).toBe(IMEI);
  });

  it('el Enter del lector sale del campo y no envía el formulario', () => {
    route({});
    renderIdentify();
    const field = screen.getByLabelText(/IMEI 1/) as HTMLInputElement;
    act(() => field.focus());
    fireEvent.change(field, { target: { value: IMEI } });
    fireEvent.keyDown(field, { key: 'Enter' });
    expect(send).not.toHaveBeenCalled();
  });

  it('un largo imposible se dice al salir; un dígito verificador que no cuadra se confirma, no se corrige', async () => {
    route({
      'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE] }),
      'POST trade-in/checks/': () => reply(201, check({ eligibility: 'not_eligible', blocked: ['imei_invalid'] })),
      'POST trade-in/assessments/': () => reply(201, assessment()),
    });
    const { onOpened } = renderIdentify();
    await chooseFromSearch();
    const field = screen.getByLabelText(/IMEI 1/);
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: '12345' } });
    fireEvent.blur(field);
    expect(screen.getByText('El IMEI son 15 dígitos.')).toBeInTheDocument();

    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: BAD } });
    fireEvent.blur(field);
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    expect(await screen.findByText('Confirma que el IMEI está bien escrito o corrígelo.')).toBeInTheDocument();
    expect(calls('POST', 'trade-in/checks/')).toHaveLength(0);

    fireEvent.click(screen.getByRole('checkbox', { name: /Lo revisé/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(bodyOf(calls('POST', 'trade-in/checks/')[0][1])).toEqual({ branch: 1, has_imei: true, imei: BAD });
  });

  it('registra la comprobación y abre la evaluación; después lo escrito se olvida', async () => {
    route({
      'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE] }),
      'POST trade-in/checks/': () => reply(201, check({ imei2: `•••• ${IMEI2.slice(-4)}` })),
      'POST trade-in/assessments/': () => reply(201, assessment()),
    });
    const { onOpened, onCheck } = renderIdentify();
    await chooseFromSearch();
    for (const [label, value] of [[/IMEI 1/, IMEI], [/IMEI 2/, IMEI2]] as const) {
      const field = screen.getByLabelText(label);
      fireEvent.focus(field);
      fireEvent.change(field, { target: { value } });
      fireEvent.blur(field);
    }
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    await waitFor(() => expect(onOpened).toHaveBeenCalledWith(expect.objectContaining({ id: 11 })));
    expect(onCheck).toHaveBeenCalledWith(expect.objectContaining({ id: 7 }));
    expect(bodyOf(calls('POST', 'trade-in/checks/')[0][1])).toEqual({ branch: 1, has_imei: true, imei: IMEI, imei2: IMEI2 });
    expect(bodyOf(calls('POST', 'trade-in/assessments/')[0][1])).toEqual({ device_check: 7, tariff_entry: 5, purpose: 'valuation_only' });
    expect((screen.getByLabelText(/IMEI 1/) as HTMLInputElement).value).toBe('');
    expect((screen.getByLabelText(/IMEI 2/) as HTMLInputElement).value).toBe('');
  });

  it('«no tiene IMEI» pide la serie y no manda IMEI', async () => {
    route({
      'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE] }),
      'POST trade-in/checks/': () => reply(201, check({ has_imei: false, imei: '', serial: '•••• H7JY' })),
      'POST trade-in/assessments/': () => reply(201, assessment()),
    });
    const { onOpened } = renderIdentify();
    await chooseFromSearch();
    fireEvent.click(screen.getByRole('checkbox', { name: /no tiene IMEI/ }));
    expect(screen.queryByLabelText(/IMEI 1/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    expect(await screen.findByText('Un equipo sin IMEI se identifica por su número de serie.')).toBeInTheDocument();
    const serial = screen.getByLabelText(/Número de serie/);
    fireEvent.focus(serial);
    fireEvent.change(serial, { target: { value: 'c02 xg0fdh7jy' } });
    fireEvent.blur(serial);
    expect((serial as HTMLInputElement).value).toBe('•••• H7JY');
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(bodyOf(calls('POST', 'trade-in/checks/')[0][1])).toEqual({ branch: 1, has_imei: false, serial: 'C02XG0FDH7JY' });
  });

  it('la búsqueda del tarifario no trae precios; el selector sólo se ofrece a quien puede leer el catálogo', async () => {
    route({ 'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE] }) });
    renderIdentify();
    expect(screen.queryByRole('radio', { name: 'Selector de equipos' })).not.toBeInTheDocument();
    await chooseFromSearch();
    expect(screen.queryByText(/S\//)).not.toBeInTheDocument();
    expect(calls('GET', 'trade-in/tariff/choices/')[0][0]).toContain('q=modelo+x');
  });

  it('la parte de pago pide el permiso de cotizaciones de venta', () => {
    route({});
    renderIdentify();
    expect(screen.getByRole('radio', { name: /Parte de pago/ })).toBeDisabled();
  });

  it('la parte de pago elige un producto con precio propio y lo manda con la evaluación', async () => {
    route({
      'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE] }),
      'GET sales/quotes/products/': () => reply(200, { results: [
        { id: 90, name: 'Equipo nuevo', price: '1500.00', available: 2, barcode: '', is_serialized: true, priced_by: 'product', on_order: null },
        { id: 91, name: 'Seminuevo', price: '900.00', available: 1, barcode: '', is_serialized: true, priced_by: 'unit', on_order: null },
      ] }),
      'POST trade-in/checks/': () => reply(201, check()),
      'POST trade-in/assessments/': () => reply(201, assessment({ purpose: 'trade_towards' })),
    });
    const { onOpened } = renderIdentify(context({}, { choose_target: true }));
    await chooseFromSearch();
    const field = screen.getByLabelText(/IMEI 1/);
    fireEvent.focus(field);
    fireEvent.change(field, { target: { value: IMEI } });
    fireEvent.blur(field);
    fireEvent.click(screen.getByRole('radio', { name: /Parte de pago/ }));
    fireEvent.change(screen.getByLabelText('Producto que compra el cliente'), { target: { value: 'equipo' } });
    expect(await screen.findByRole('button', { name: /Seminuevo/ })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: /Equipo nuevo/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    await waitFor(() => expect(onOpened).toHaveBeenCalled());
    expect(bodyOf(calls('POST', 'trade-in/assessments/')[0][1])).toEqual({
      device_check: 7, tariff_entry: 5, purpose: 'trade_towards', target_product: 90 });
  });
});

describe('1 · Identificación con el selector de equipos (§8.1)', () => {
  const PALETTE = {
    model_id: 3, model_name: 'Modelo X 12', has_palette: true,
    attributes: [
      { id: 1, name: 'Capacidad', role: 'capacity', kind: 'text', options: [
        { id: 11, label: '128 GB', swatch_hex: '', in_palette: true }, { id: 12, label: '256 GB', swatch_hex: '', in_palette: true }] },
      { id: 2, name: 'Color', role: 'color', kind: 'color', options: [
        { id: 21, label: 'Negro', swatch_hex: '#000000', in_palette: true }, { id: 22, label: 'Blanco', swatch_hex: '#ffffff', in_palette: true }] },
      { id: 3, name: 'SIM', role: 'sim', kind: 'text', options: [
        { id: 31, label: 'eSIM', swatch_hex: '', in_palette: true }, { id: 32, label: 'Física', swatch_hex: '', in_palette: true }] },
    ],
    // 256 GB does not exist with eSIM: changing the capacity can leave the choice incomplete.
    combinations: [11, 12].flatMap((cap) => [21, 22].flatMap((col) => [31, 32].map((sim) => ({
      key: `${cap}-${col}-${sim}`, option_ids: [cap, col, sim], products: [] })))).filter((c) => !(c.option_ids.includes(12) && c.option_ids.includes(31))),
    variants: [], summary: { combinations: 8, existing: 0, valid_without_variant: 8, outside: 0, incomplete: 0 },
  };

  async function pickDevice() {
    (internalApi.fetchAdminCatalogModelPage as jest.Mock).mockResolvedValue({ results: [{ id: 3, name: 'Modelo X 12' }], count: 1 });
    (internalApi.fetchModelPalette as jest.Mock).mockResolvedValue(PALETTE);
    renderIdentify(context({}, { use_catalog: true, manage_tariff: true }));
    fireEvent.change(screen.getByLabelText('Modelo del equipo'), { target: { value: 'modelo' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Modelo X 12' }));
    await screen.findByRole('radiogroup', { name: 'Capacidad' });
    expect(screen.queryByRole('radiogroup', { name: 'Color' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: '128 GB' }));
    fireEvent.click(screen.getByRole('radio', { name: 'eSIM' }));
  }

  it('el color no se pregunta; capacidad y SIM van a tariff/match/', async () => {
    route({ 'GET trade-in/tariff/match/': () => reply(200, CHOICE) });
    await pickDevice();
    expect(await screen.findByText('En el tarifario: Marca Uno · Modelo X 12 · 128 GB · eSIM')).toBeInTheDocument();
    const url = calls('GET', 'trade-in/tariff/match/')[0][0];
    expect(url).toContain('product_model=3');
    expect(url).toContain('capacity=128+GB');
    expect(url).toContain('sim=eSIM');
  });

  it('cambiar la configuración tras una coincidencia la olvida: nunca se abre sobre la entrada vieja', async () => {
    route({ 'GET trade-in/tariff/match/': () => reply(200, CHOICE) });
    await pickDevice();
    expect(await screen.findByText(/En el tarifario:/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('radio', { name: '256 GB' }));
    await waitFor(() => expect(screen.queryByText(/En el tarifario:/)).not.toBeInTheDocument());
    expect((screen.getByRole('radio', { name: /^eSIM/ }) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Registrar el equipo y continuar' }));
    expect(await screen.findByText('Elige el equipo del tarifario.')).toBeInTheDocument();
  });

  it('tariff_ambiguous lista las candidatas y la persona elige; nunca en silencio', async () => {
    const twin = { ...CHOICE, id: 6, brand: 'Marca Dos' };
    route({
      'GET trade-in/tariff/match/': () => reply(409, { code: 'tariff_ambiguous', detail: 'Hay varios equipos del tarifario que podrían ser éste.', entries: [5, 6] }),
      'GET trade-in/tariff/choices/': () => reply(200, { results: [CHOICE, twin] }),
    });
    await pickDevice();
    expect(await screen.findByText('Hay varios equipos del tarifario que podrían ser éste.')).toBeInTheDocument();
    expect(calls('GET', 'trade-in/tariff/choices/')[0][0]).toContain('ids=5%2C6');
    const options = within(screen.getByRole('group', { name: 'Elige el equipo exacto' })).getAllByRole('radio');
    expect(options).toHaveLength(2);
    expect(options.every((o) => !(o as HTMLInputElement).checked)).toBe(true);
  });

  it('tariff_missing lleva al tarifario sólo a quien puede añadir el precio', async () => {
    route({ 'GET trade-in/tariff/match/': () => reply(409, { code: 'tariff_missing', detail: 'Ese equipo no está en el tarifario.' }) });
    await pickDevice();
    expect(await screen.findByText('Ese equipo no está en el tarifario.')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Añadir su precio en el tarifario' })).toHaveAttribute('href', '/admin/trade-in/tariff');
  });
});

// ---------------------------------------------------------------------------------------------------------------
// 2 · Procedencia y seguridad
// ---------------------------------------------------------------------------------------------------------------

const SOURCES = { results: [
  { id: 4, name: 'Fuente oficial', url: 'https://consulta.example.org', identifier: 'imei', checks: ['theft_report'], instructions: 'Escribe el IMEI.', is_active: true },
], checks: [], can: { manage: false } };

function renderSecurity(chk = check(), a = assessment(), ctx = context()) {
  const onCheck = jest.fn();
  const onAssessment = jest.fn();
  const onContinue = jest.fn();
  render(<SecurityStep context={ctx} check={chk} assessment={a} onCheck={onCheck} onAssessment={onAssessment} onContinue={onContinue} />);
  return { onCheck, onAssessment, onContinue };
}

describe('2 · Procedencia y seguridad', () => {
  it('los bloqueos van uno por uno; los del sistema se muestran sin responderse', async () => {
    const after = check({ blockers: BLOCKERS.map((b) => b.code === 'activation_lock' ? { ...b, state: 'clear', source: 'answer' } : b) });
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES), 'POST trade-in/checks/7/blockers/': () => reply(200, after) });
    const { onCheck } = renderSecurity();
    expect(screen.getByText('IMEI duplicado')).toBeInTheDocument();
    expect(screen.getAllByText(/lo decide el sistema/)).toHaveLength(2);
    expect(screen.getByText('Bloqueo 1 de 2')).toBeInTheDocument();
    fireEvent.click(within(screen.getByRole('group', { name: 'Respuesta: Bloqueo de activación' })).getByRole('button', { name: 'Sin problema' }));
    await waitFor(() => expect(onCheck).toHaveBeenCalledWith(after));
    expect(bodyOf(calls('POST', 'trade-in/checks/7/blockers/')[0][1])).toEqual({ code: 'activation_lock', answer: 'clear' });
    expect(await screen.findByText('Bloqueo 2 de 2')).toBeInTheDocument();
  });

  it('un bloqueo termina el flujo en NO APTO PARA RECEPCIÓN, sin importes ni checklist', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES) });
    let onContinue: jest.Mock = jest.fn();
    await act(async () => { ({ onContinue } = renderSecurity(check({ eligibility: 'not_eligible', label: 'NO APTO PARA RECEPCIÓN', blocked: ['activation_lock'],
      blockers: BLOCKERS.map((b) => b.code === 'activation_lock' ? { ...b, state: 'blocked', source: 'answer' } : b),
      blocking: [{ source: 'security', code: 'activation_lock', label: 'Bloqueo de activación',
        action: 'El cliente debe cerrar sesión en la cuenta del fabricante; después, volver a comprobar.' }] }))); });
    const panel = screen.getByRole('alert');
    expect(within(panel).getByText('NO APTO PARA RECEPCIÓN')).toBeInTheDocument();
    expect(within(panel).getByText(/Bloqueado por: Bloqueo de activación/)).toBeInTheDocument();
    // Each cause with what can be done about it, in the server's words.
    expect(within(panel).getByRole('list', { name: 'Qué se puede hacer' }))
      .toHaveTextContent('Bloqueo de activación — El cliente debe cerrar sesión en la cuenta del fabricante; después, volver a comprobar.');
    expect(screen.queryByText(/S\//)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Continuar' })).not.toBeInTheDocument();
    expect(onContinue).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Cerrar la comprobación' })).toBeInTheDocument();
    // A marked blocker is not undone from here: the way out is closing the check (audited) and starting again.
    expect(screen.queryByRole('button', { name: 'Sin problema' })).not.toBeInTheDocument();
  });

  it('la verificación abre la fuente en pestaña nueva y registra resultado, fecha y hora', async () => {
    const recorded = check({ identifiers: [{ slot: 'imei', state: 'no_report', record: 1, valid_until: '2026-11-30T10:00:00Z' }] });
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES), 'POST trade-in/checks/7/identity-records/': () => reply(200, recorded) });
    const { onCheck } = renderSecurity();
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar verificación' }));
    fireEvent.change(await screen.findByLabelText('Fuente oficial consultada'), { target: { value: '4' } });
    const link = screen.getByRole('link', { name: 'Abrir Fuente oficial en una pestaña nueva' });
    expect(link).toHaveAttribute('href', 'https://consulta.example.org');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
    expect(link.getAttribute('rel')).toContain('noreferrer');
    expect(screen.queryByRole('option', { name: /Declaro/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Resultado/), { target: { value: 'no_report' } });
    fireEvent.change(screen.getByLabelText('Fecha de la consulta'), { target: { value: '2026-11-29' } });
    fireEvent.change(screen.getByLabelText('Hora'), { target: { value: '10:30' } });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar' }));
    await waitFor(() => expect(onCheck).toHaveBeenCalledWith(recorded));
    expect(bodyOf(calls('POST', 'trade-in/checks/7/identity-records/')[0][1])).toEqual({
      slot: 'imei', result: 'no_report', source: 4, checked_at: '2026-11-29T10:30' });
  });

  it('fecha y hora van juntas: una sola no se manda', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES) });
    renderSecurity();
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar verificación' }));
    fireEvent.change(await screen.findByLabelText('Fuente oficial consultada'), { target: { value: '4' } });
    fireEvent.change(screen.getByLabelText(/Resultado/), { target: { value: 'no_report' } });
    fireEvent.change(screen.getByLabelText('Fecha de la consulta'), { target: { value: '2026-11-29' } });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar' }));
    expect(await screen.findByText('Indica la fecha y la hora de la consulta, o deja las dos vacías para registrar la de ahora.')).toBeInTheDocument();
    expect(calls('POST', 'trade-in/checks/7/identity-records/')).toHaveLength(0);
  });

  it('el IMEI 2 también se verifica; la declaración sólo vale para una serie sin fuente de series', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES) });
    renderSecurity(check({ imei2: '•••• 0012', identifiers: [
      { slot: 'imei', state: 'missing', record: null, valid_until: null },
      { slot: 'imei2', state: 'expired', record: 3, valid_until: '2026-11-28T10:00:00Z' }] }));
    expect(await screen.findByText(/IMEI 2 •••• 0012/)).toBeInTheDocument();
    expect(screen.getByText('Verificación vencida: vuelve a consultar')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: 'Registrar verificación' })).toHaveLength(2);
  });

  it('un equipo sin IMEI y sin fuente de series se declara, sin fuente', async () => {
    route({
      'GET trade-in/verification-sources/': () => reply(200, SOURCES),
      'POST trade-in/checks/7/identity-records/': () => reply(200, check()),
    });
    renderSecurity(check({ has_imei: false, imei: '', serial: '•••• H7JY', identifiers: [{ slot: 'serial', state: 'missing', record: null, valid_until: null }] }));
    fireEvent.click(await screen.findByRole('button', { name: 'Registrar verificación' }));
    fireEvent.change(screen.getByLabelText(/Resultado/), { target: { value: 'declared_clear' } });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar' }));
    await waitFor(() => expect(calls('POST', 'trade-in/checks/7/identity-records/')).toHaveLength(1));
    expect(bodyOf(calls('POST', 'trade-in/checks/7/identity-records/')[0][1])).toEqual({ slot: 'serial', result: 'declared_clear' });
  });

  it('el cliente se busca sólo con permiso; sin él, la política exigida se explica', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES), 'PATCH trade-in/assessments/11/': () => reply(200, assessment({ customer: 3 })) });
    (internalApi.fetchCustomers as jest.Mock).mockResolvedValue({ results: [{ id: 3, display_name: 'Cliente Uno' }] });
    const { onAssessment } = renderSecurity();
    fireEvent.change(screen.getByLabelText('Buscar cliente'), { target: { value: 'clie' } });
    fireEvent.click(await screen.findByRole('button', { name: 'Cliente Uno' }));
    await waitFor(() => expect(onAssessment).toHaveBeenCalledWith(expect.objectContaining({ customer: 3 })));
    expect(bodyOf(calls('PATCH', 'trade-in/assessments/11/')[0][1])).toEqual({ customer: 3 });
  });

  it('cambiar el cliente de una evaluación calculada avisa que vuelve a borrador', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES) });
    await act(async () => { renderSecurity(check(), assessment(CALCULATED)); });
    expect(screen.getByText(/vuelve a borrador/)).toBeInTheDocument();
  });

  it('sin permiso para buscar clientes no se ofrece la búsqueda', async () => {
    route({ 'GET trade-in/verification-sources/': () => reply(200, SOURCES) });
    await act(async () => { renderSecurity(check(), assessment(), context({}, { search_customers: false })); });
    expect(screen.queryByLabelText('Buscar cliente')).not.toBeInTheDocument();
    expect(screen.getByText(/pide el permiso «Ver clientes»/)).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------
// 3 · Checklist
// ---------------------------------------------------------------------------------------------------------------

describe('3 · Checklist técnico', () => {
  it('agrupa por grupo, no calcula con preguntas sin responder y luego guarda y calcula', async () => {
    route({
      'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
      'PUT trade-in/assessments/11/answers/': () => reply(200, assessment({ answers: { pantalla: 'detail', tapa: 'works', bateria: '75' } })),
      'POST trade-in/assessments/11/calculate/': () => reply(200, assessment(CALCULATED)),
    });
    const onCalculated = jest.fn();
    render(<ChecklistStep assessment={assessment()} onAssessment={jest.fn()} onCalculated={onCalculated} onGoTo={jest.fn()} />);
    expect(await screen.findByRole('region', { name: 'Estética' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Batería' })).toBeInTheDocument();
    const screenGroup = screen.getByRole('radiogroup', { name: 'Pantalla' });
    expect(within(screenGroup).getAllByRole('radio')).toHaveLength(6);

    fireEvent.click(within(screenGroup).getByRole('radio', { name: 'Con detalle' }));
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y calcular' }));
    expect(await screen.findByText('Faltan 2 de 3 preguntas por responder.')).toBeInTheDocument();
    expect(calls('PUT', 'trade-in/assessments/11/answers/')).toHaveLength(0);

    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Tapa trasera' })).getByRole('radio', { name: 'Funciona' }));
    fireEvent.change(screen.getByLabelText('Salud de batería (%)'), { target: { value: '75' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y calcular' }));
    await waitFor(() => expect(onCalculated).toHaveBeenCalled());
    expect(bodyOf(calls('PUT', 'trade-in/assessments/11/answers/')[0][1])).toEqual({ answers: { pantalla: 'detail', tapa: 'works', bateria: '75' } });
  });

  it('si las reglas no preguntan nada, se calcula sin mandar respuestas vacías', async () => {
    route({
      'GET trade-in/assessments/11/questions/': () => reply(200, { results: [] }),
      'POST trade-in/assessments/11/calculate/': () => reply(200, assessment(CALCULATED)),
    });
    const onCalculated = jest.fn();
    render(<ChecklistStep assessment={assessment()} onAssessment={jest.fn()} onCalculated={onCalculated} onGoTo={jest.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Guardar y calcular' }));
    await waitFor(() => expect(onCalculated).toHaveBeenCalled());
    expect(calls('PUT', 'trade-in/assessments/11/answers/')).toHaveLength(0);
  });

  it('una pregunta sin responder lo dice en pantalla y al lector, también un porcentaje', async () => {
    route({ 'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }) });
    render(<ChecklistStep assessment={assessment()} onAssessment={jest.fn()} onCalculated={jest.fn()} onGoTo={jest.fn()} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Guardar y calcular' }));
    expect(await screen.findAllByText('Sin responder.')).toHaveLength(3);
    const percent = screen.getByLabelText('Salud de batería (%)');
    expect(percent).toHaveAttribute('aria-invalid', 'true');
    expect(document.getElementById(percent.getAttribute('aria-describedby')!)).toHaveTextContent('Sin responder.');
    const group = screen.getByRole('radiogroup', { name: 'Pantalla' });
    expect(group).toHaveAttribute('aria-invalid', 'true');
    expect(document.getElementById(group.getAttribute('aria-describedby')!)).toHaveTextContent('Sin responder.');
  });

  it('rules_missing se explica', async () => {
    route({ 'GET trade-in/assessments/11/questions/': () => reply(409, { code: 'rules_missing', detail: 'No hay reglas de valorización en vigor hoy.' }) });
    render(<ChecklistStep assessment={assessment()} onAssessment={jest.fn()} onCalculated={jest.fn()} onGoTo={jest.fn()} />);
    expect(await screen.findByText('No hay reglas de valorización en vigor hoy.')).toBeInTheDocument();
    expect(screen.getByText(/pide a quien las administra/)).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------
// 4 · Resumen
// ---------------------------------------------------------------------------------------------------------------

function renderSummary(a = assessment(CALCULATED)) {
  route({
    'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
    'POST trade-in/assessments/11/calculate/': () => reply(200, assessment({ ...CALCULATED, offered_value: '750.00', adjustment_reason: 'Rayones' })),
  });
  const onCalculated = jest.fn();
  render(<SummaryStep assessment={a} blockerLabels={{ activation_lock: 'Bloqueo de activación' }} onCalculated={onCalculated}
    onContinue={jest.fn()} onGoTo={jest.fn()} />);
  return { onCalculated };
}

describe('4 · Resumen del cálculo', () => {
  it('base, aplicadas, suprimidas con su porqué, calculado y ofrecido', async () => {
    renderSummary();
    expect(await screen.findByText('No se cuenta dos veces: ya se descontó por «Tapa trasera».')).toBeInTheDocument();
    expect(screen.getByText('S/ 1000.00')).toBeInTheDocument();
    expect(screen.getByText('− S/ 200.00')).toBeInTheDocument();
    expect(screen.getByText('APTO CON DESCUENTOS')).toBeInTheDocument();
  });

  it('el ajuste manual pide motivo antes de recalcular', async () => {
    const { onCalculated } = renderSummary();
    fireEvent.change(screen.getByLabelText('Valor ofrecido'), { target: { value: '750' } });
    fireEvent.click(screen.getByRole('button', { name: 'Recalcular con el ajuste' }));
    expect(await screen.findByText('Indica por qué se ajusta el valor calculado.')).toBeInTheDocument();
    expect(calls('POST', 'trade-in/assessments/11/calculate/')).toHaveLength(0);
    fireEvent.change(screen.getByLabelText('Motivo del ajuste'), { target: { value: 'Rayones' } });
    fireEvent.click(screen.getByRole('button', { name: 'Recalcular con el ajuste' }));
    await waitFor(() => expect(onCalculated).toHaveBeenCalled());
    expect(bodyOf(calls('POST', 'trade-in/assessments/11/calculate/')[0][1])).toEqual({ offered_value: '750', adjustment_reason: 'Rayones' });
  });

  it('above_maximum se explica con su salida', async () => {
    renderSummary();
    send.mockReset();
    route({
      'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
      'POST trade-in/assessments/11/calculate/': () => reply(400, { code: 'above_maximum', field: 'offered_value', detail: 'El valor ofrecido no puede superar el máximo autorizado del tarifario.', maximum: '1200.00' }),
    });
    fireEvent.change(screen.getByLabelText('Valor ofrecido'), { target: { value: '5000' } });
    fireEvent.change(screen.getByLabelText('Motivo del ajuste'), { target: { value: 'Cliente frecuente' } });
    fireEvent.click(screen.getByRole('button', { name: 'Recalcular con el ajuste' }));
    expect(await screen.findByText('El valor ofrecido no puede superar el máximo autorizado del tarifario.')).toBeInTheDocument();
    expect(screen.getByText('El máximo autorizado para este equipo es S/ 1200.00.')).toBeInTheDocument();
  });

  it('NO APTO PARA RECEPCIÓN no muestra importes ni ajuste', async () => {
    renderSummary(assessment({ ...CALCULATED, eligibility: 'not_eligible', eligibility_label: 'NO APTO PARA RECEPCIÓN', computed_value: null, offered_value: null,
      calculation: { ...CALCULATION, security: { eligibility: 'not_eligible', blocked: ['activation_lock'], unverified: [], unchecked_identifiers: [] } } }));
    expect(await screen.findByText(/NO APTO PARA RECEPCIÓN por: Bloqueo de activación/)).toBeInTheDocument();
    expect(screen.queryByText(/S\//)).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Valor ofrecido')).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Continuar a la revisión' })).not.toBeInTheDocument();
  });

  it('parte de pago: precio de destino y diferencia, que no es un descuento', async () => {
    renderSummary(assessment({ ...CALCULATED, purpose: 'trade_towards', target_price: '1500.00', difference: '700.00' }));
    expect(await screen.findByText('S/ 700.00 — no es un descuento')).toBeInTheDocument();
    expect(screen.getByText(/no cambia el IGV y no crea crédito ni saldo/)).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------
// 5 · Revisión y cotizaciones
// ---------------------------------------------------------------------------------------------------------------

describe('5 · Revisión', () => {
  function renderReview(a = assessment(CALCULATED), q: unknown = null) {
    const onQuote = jest.fn();
    const onAssessment = jest.fn();
    const onGoTo = jest.fn();
    render(<ReviewStep assessment={a} check={check()} onCheck={jest.fn()} quote={q} onAssessment={onAssessment} onQuote={onQuote}
      onGoTo={onGoTo} onExit={jest.fn()} />);
    return { onQuote, onAssessment, onGoTo };
  }

  it('cada botón sale de las acciones del servidor', () => {
    route({});
    renderReview(assessment({ ...CALCULATED, actions: NO_ACTIONS }));
    expect(screen.queryByRole('button', { name: /Generar la cotización/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Aprobar la valorización' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Anular la evaluación' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeInTheDocument();
  });

  it('lo que requiere aprobación se envía a aprobar al generar la cotización', async () => {
    route({ 'POST trade-in/quotes/': () => reply(201, quote({ status: 'pending_approval', status_label: 'Pendiente de aprobación' })) });
    const { onQuote } = renderReview(assessment({ ...CALCULATED, eligibility: 'requires_approval', eligibility_label: 'REQUIERE APROBACIÓN' }));
    fireEvent.click(screen.getByRole('button', { name: 'Solicitar aprobación (generar la cotización)' }));
    await waitFor(() => expect(onQuote).toHaveBeenCalledWith(expect.objectContaining({ status: 'pending_approval' })));
    expect(bodyOf(calls('POST', 'trade-in/quotes/')[0][1])).toEqual({ assessment: 11 });
  });

  it('calculation_stale dice qué cambió y lleva a recalcular', async () => {
    route({ 'POST trade-in/quotes/': () => reply(409, { code: 'calculation_stale', detail: 'La evaluación ya no está al día: vuelve a calcularla.', reasons: ['tariff'] }) });
    const { onGoTo } = renderReview();
    fireEvent.click(screen.getByRole('button', { name: 'Generar la cotización' }));
    expect(await screen.findByText(/Cambió desde el cálculo: la tarifa/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Ir a «Valorización»' }));
    expect(onGoTo).toHaveBeenCalledWith('summary');
  });

  it('anulada la evaluación, ofrece cerrar la comprobación para que el equipo no quede como duplicado', async () => {
    route({ 'POST trade-in/checks/7/close/': () => reply(200, check({ status: 'closed', actions: { answer: false, record: false, close: false } })) });
    const onCheck = jest.fn();
    render(<ReviewStep assessment={assessment({ ...CALCULATED, status: 'cancelled', status_label: 'Anulada', actions: NO_ACTIONS })}
      check={check()} onCheck={onCheck} quote={null} onAssessment={jest.fn()} onQuote={jest.fn()} onGoTo={jest.fn()} onExit={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar la comprobación del equipo' }));
    fireEvent.change(screen.getByLabelText(/Motivo del cierre/), { target: { value: 'El cliente se fue' } });
    fireEvent.click(screen.getByRole('button', { name: 'Cerrar la comprobación' }));
    await waitFor(() => expect(onCheck).toHaveBeenCalledWith(expect.objectContaining({ status: 'closed' })));
    expect(bodyOf(calls('POST', 'trade-in/checks/7/close/')[0][1])).toEqual({ reason: 'El cliente se fue' });
  });

  it('own_change: quien participó no aprueba sin approve_own', async () => {
    route({ 'POST trade-in/assessments/11/approve/': () => reply(403, { code: 'own_change', detail: 'Otra persona con permiso de aprobación tiene que aprobar esta valorización.' }) });
    renderReview(assessment({ ...CALCULATED, eligibility: 'requires_approval', actions: { ...CALCULATED.actions, approve: true, quote: true } }));
    fireEvent.click(screen.getByRole('button', { name: 'Aprobar la valorización' }));
    fireEvent.click(screen.getByRole('button', { name: 'Aprobar' }));
    expect(await screen.findByText(/Participaste en esta valorización/)).toBeInTheDocument();
  });
});

describe('Cotizaciones de recepción', () => {
  it('la lista filtra por estado en el servidor, «Vencida» incluida, y la tabla vive en su contenedor', async () => {
    route({ 'GET trade-in/quotes/': (_init, url) => reply(200, { results: url.includes('status=expired')
      ? [quote({ ...ISSUED, status: 'expired', status_label: 'Vencida' })] : [quote()] }) });
    await act(async () => { render(<TradeInQuotesList canValue />); });
    expect(await screen.findByText('CRE-000004')).toBeInTheDocument();
    expect(calls('GET', 'trade-in/quotes/')[0][0]).toContain('status=current');
    fireEvent.change(screen.getByLabelText('Estado'), { target: { value: 'expired' } });
    expect(await screen.findByText('Vencida')).toBeInTheDocument();
    expect(screen.getByRole('table', { name: 'Cotizaciones de recepción' }).parentElement?.className).toMatch(/overflow-x-auto/);
    expect(screen.getByRole('link', { name: 'Evaluar un equipo' })).toHaveAttribute('href', '/admin/trade-in/assessments/new');
  });

  it('un borrador aprobado se emite; sin emitir no se imprime ni hay enlace público', async () => {
    route({ 'POST trade-in/quotes/41/issue/': () => reply(200, quote(ISSUED)) });
    const onChange = jest.fn();
    render(<TradeInQuoteDetail quote={quote()} onChange={onChange} />);
    expect(screen.queryByRole('button', { name: 'Imprimir ticket' })).not.toBeInTheDocument();
    expect(screen.queryByText('Enlace público de esta revisión')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' }));
    await waitFor(() => expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ status: 'issued' })));
  });

  it('una emitida: imprime con Idempotency-Key (la misma al reintentar, otra al reimprimir) y muestra su enlace', async () => {
    let fail = true;
    route({ 'POST trade-in/quotes/41/print/': () => {
      if (fail) { fail = false; return reply(400, { detail: 'Este local no tiene una impresora de tickets disponible.' }); }
      return reply(201, { id: 9, status: 'pending', printer_name: 'Caja 1' });
    } });
    render(<TradeInQuoteDetail quote={quote(ISSUED)} onChange={jest.fn()} />);
    const link = screen.getByRole('link', { name: ISSUED.public_url });
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');

    fireEvent.click(screen.getByRole('button', { name: 'Imprimir ticket' }));
    expect(await screen.findByText('Este local no tiene una impresora de tickets disponible.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir ticket' }));
    expect(await screen.findByText('Ticket enviado a Caja 1.')).toBeInTheDocument();
    // TRADE-IN-TICKET-01: that ticket is still in the queue, so another one is confirmed first.
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir ticket' }));
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir otro' }));
    await waitFor(() => expect(calls('POST', 'trade-in/quotes/41/print/')).toHaveLength(3));
    const keys = calls('POST', 'trade-in/quotes/41/print/').map(([, init]) => (init?.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[1]);
  });

  it('una clave rechazada por conflicto (409) no se reintenta: la siguiente es otra', async () => {
    route({ 'POST trade-in/quotes/41/print/': () => reply(409, { detail: 'Esa clave ya se usó para otra cotización o impresora.' }) });
    render(<TradeInQuoteDetail quote={quote(ISSUED)} onChange={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir ticket' }));
    expect(await screen.findByText('Esa clave ya se usó para otra cotización o impresora.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Imprimir ticket' }));
    await waitFor(() => expect(calls('POST', 'trade-in/quotes/41/print/')).toHaveLength(2));
    const keys = calls('POST', 'trade-in/quotes/41/print/').map(([, init]) => (init?.headers as Record<string, string>)['Idempotency-Key']);
    expect(keys[1]).not.toBe(keys[0]);
  });

  it('expired al registrar la respuesta del cliente se explica con su salida', async () => {
    route({ 'POST trade-in/quotes/41/accept/': () => reply(409, { code: 'expired', detail: 'La cotización venció: revísala para ofrecer otra.' }) });
    render(<TradeInQuoteDetail quote={quote(ISSUED)} onChange={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'El cliente acepta' }));
    fireEvent.change(screen.getByLabelText('Canal de la respuesta'), { target: { value: 'presencial' } });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar que acepta' }));
    expect(await screen.findByText(/revísala para ofrecer otra con lo que está en vigor hoy/)).toBeInTheDocument();
  });

  it('revisar una aceptada pide motivo; la revisión vieja se reimprime tal cual', async () => {
    route({ 'POST trade-in/quotes/41/revise/': () => reply(200, quote({ id: 42, revision: 2, number: 'CRE-000004-R2' })) });
    const onChange = jest.fn();
    render(<TradeInQuoteDetail quote={quote({ ...ISSUED, status: 'accepted', status_label: 'Aceptada',
      actions: { ...ISSUED.actions, decide: false } })} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Revisar' }));
    fireEvent.click(screen.getByRole('button', { name: 'Crear la revisión' }));
    expect(await screen.findByText('Indica el motivo.')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Motivo de la revisión'), { target: { value: 'Nueva tarifa' } });
    fireEvent.click(screen.getByRole('button', { name: 'Crear la revisión' }));
    await waitFor(() => expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ id: 42 })));
    expect(bodyOf(calls('POST', 'trade-in/quotes/41/revise/')[0][1])).toEqual({ revision_reason: 'Nueva tarifa' });
  });

  it('una revisión reemplazada se reimprime y enlaza a sus hermanas', () => {
    route({});
    render(<TradeInQuoteDetail quote={quote({ ...ISSUED, status: 'superseded', status_label: 'Reemplazada',
      actions: { approve: false, reject: false, issue: false, decide: false, cancel: false, revise: false },
      revisions: [{ id: 41, revision: 1, status: 'superseded' }, { id: 42, revision: 2, status: 'approved' }] })} onChange={jest.fn()} />);
    expect(screen.getByRole('button', { name: 'Reimprimir esta revisión (ticket)' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Revisión 2 · Aprobada' })).toHaveAttribute('href', '/admin/trade-in/quotes/42');
  });

  it('los estimados internos sólo aparecen si el servidor los manda', () => {
    route({});
    const { unmount } = render(<TradeInQuoteDetail quote={quote()} onChange={jest.fn()} />);
    expect(screen.queryByText('Reventa (interno)')).not.toBeInTheDocument();
    unmount();
    render(<TradeInQuoteDetail quote={quote({ internal: { refurbishment_cost: '111.11', resale_value: '1777.77', target_margin: '222.22' } })} onChange={jest.fn()} />);
    expect(screen.getByText('Reventa (interno)')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------
// The wizard
// ---------------------------------------------------------------------------------------------------------------

describe('la evaluación guiada', () => {
  it('sin poder leer lo que escribe no se abre (lo dice el servidor)', async () => {
    route({ 'GET trade-in/assessments/context/': () => reply(200, context({}, { view: false })) });
    await act(async () => { render(<AssessmentWizard />); });
    expect(await screen.findByText(/«Ver comprobaciones de parte de pago»/)).toBeInTheDocument();
  });

  it('empieza en «Equipo» con los otros nueve pasos cerrados, y lista lo que está en curso', async () => {
    route({
      'GET trade-in/assessments/context/': () => reply(200, context()),
      'GET trade-in/assessments/': () => reply(200, { results: [assessment({ number: 'EVA-000009', id: 9 })] }),
      'GET trade-in/checks/': () => reply(200, { results: [] }),
    });
    await act(async () => { render(<AssessmentWizard />); });
    const steps = within(await screen.findByRole('navigation', { name: 'Pasos de la evaluación' })).getAllByRole('button');
    expect(steps.map((s) => (s as HTMLButtonElement).disabled)).toEqual([false, ...Array(9).fill(true)]);
    expect(steps[0]).toHaveAttribute('aria-current', 'step');
    expect(await screen.findAllByText(/EVA-000009/)).not.toHaveLength(0);
  });

  it('una comprobación abierta sin evaluación viva se lista para retomarla o cerrarla', async () => {
    route({
      'GET trade-in/assessments/context/': () => reply(200, context()),
      'GET trade-in/assessments/': (_init, url) => reply(200, { results: url.includes('status=draft') ? [assessment({ id: 9, device_check: 8, number: 'EVA-000009' })] : [] }),
      'GET trade-in/checks/': () => reply(200, { results: [
        { id: 7, branch: 1, branch_name: 'Centro', status: 'open', description: '', imei: '•••• 3001', serial: '', created_at: '2026-11-29T10:00:00Z', eligibility: 'pending_verification' },
        { id: 8, branch: 1, branch_name: 'Centro', status: 'open', description: '', imei: '•••• 4002', serial: '', created_at: '2026-11-29T10:00:00Z', eligibility: 'eligible' },
      ] }),
      'GET trade-in/checks/7/': () => reply(200, check()),
    });
    await act(async () => { render(<AssessmentWizard />); });
    const orphans = await screen.findByRole('region', { name: 'Equipos registrados sin evaluación' });
    expect(within(orphans).getByText('•••• 3001 · Centro')).toBeInTheDocument();
    expect(within(orphans).queryByText(/•••• 4002/)).not.toBeInTheDocument();
    fireEvent.click(within(orphans).getByRole('button', { name: /Retomar/ }));
    expect(await screen.findByRole('button', { name: 'Abrir la evaluación' })).toBeInTheDocument();
  });

  it('?assessment= de una cotizada retoma su cotización; uno que no abre deja empezar de nuevo', async () => {
    window.history.replaceState(null, '', '/admin/trade-in/assessments/new?assessment=11');
    route({
      'GET trade-in/assessments/context/': () => reply(200, context()),
      'GET trade-in/assessments/11/': () => reply(200, assessment({ ...CALCULATED, status: 'quoted', status_label: 'Cotizada', quote: 41, actions: NO_ACTIONS })),
      'GET trade-in/checks/7/': () => reply(200, check({ eligibility: 'eligible', label: 'APTO' })),
      'GET trade-in/quotes/41/': () => reply(200, quote()),
    });
    await act(async () => { render(<AssessmentWizard />); });
    expect(await screen.findByRole('heading', { name: 'Confirmación' })).toBeInTheDocument();
    expect(await screen.findByText('Cotización CRE-000004')).toBeInTheDocument();
  });

  it('un ?assessment= que no se puede abrir lo dice y ofrece empezar de nuevo', async () => {
    window.history.replaceState(null, '', '/admin/trade-in/assessments/new?assessment=99');
    route({
      'GET trade-in/assessments/context/': () => reply(200, context()),
      'GET trade-in/assessments/99/': () => reply(404, { detail: 'No encontrado.' }),
      'GET trade-in/assessments/': () => reply(200, { results: [] }),
      'GET trade-in/checks/': () => reply(200, { results: [] }),
    });
    await act(async () => { render(<AssessmentWizard />); });
    expect(await screen.findByText('No encontrado.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Empezar una evaluación nueva' }));
    expect(await screen.findByRole('heading', { name: 'Equipo', level: 2 })).toBeInTheDocument();
  });

  it('?assessment= retoma una evaluación calculada en su valorización', async () => {
    window.history.replaceState(null, '', '/admin/trade-in/assessments/new?assessment=11');
    route({
      'GET trade-in/assessments/context/': () => reply(200, context()),
      'GET trade-in/assessments/11/': () => reply(200, assessment(CALCULATED)),
      'GET trade-in/checks/7/': () => reply(200, check({ eligibility: 'eligible', label: 'APTO' })),
      'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
    });
    await act(async () => { render(<AssessmentWizard />); });
    expect(await screen.findByRole('heading', { name: 'Valorización' })).toBeInTheDocument();
    const steps = within(screen.getByRole('navigation', { name: 'Pasos de la evaluación' })).getAllByRole('button');
    expect(steps.map((s) => (s as HTMLButtonElement).disabled)).toEqual(Array(10).fill(false));
  });
});
