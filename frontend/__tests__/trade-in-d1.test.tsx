import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN V2 · slice D1 and the owner's decisions of 2026-12-05 in the panel:
 *  - operations in bulk on the devices chosen in the tariff (a % change on an explicit basis with its rounding, a
 *    duplicate with a new validity, a deactivation with one reason), each reviewed before it is applied, and offered
 *    only to whoever may manage the tariff;
 *  - the devices nobody assessed lately are one filter away; a device is duplicated into another configuration;
 *  - the full breakdown travels with the value: each deduction with its amount and its share of the base, the rounding
 *    and the tariff and rule versions, exactly as the server froze them.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { TariffWorkspace } = require('@/app/admin/components/trade-in/TariffWorkspace');
const { TariffBulkPanel } = require('@/app/admin/components/trade-in/TariffBulkPanel');
const { TariffEntryPanel } = require('@/app/admin/components/trade-in/TariffEntryPanel');
const { CalculationSummary } = require('@/app/admin/components/trade-in/assessment/SummaryStep');
const { ImpactPanel } = require('@/app/admin/components/trade-in/assessment/ImpactPanel');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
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

function version(over: Record<string, unknown> = {}) {
  return {
    id: 21, number: 1, status: 'approved', status_label: 'Aprobada', currency: 'PEN', base_reception_value: '1000.00',
    refurbishment_cost: null, resale_value: null, target_margin: null, max_reception_value: '1200.00',
    valid_from: '2026-11-20', valid_until: null, reason: '', source: 'manual', import_id: null, previous_number: null,
    compared_with: { rise_reference: null, latest_approved: null }, approval_reasons: [], approval_kind: 'approver',
    proposed_by: 'Editora', proposed_at: '2026-11-20T10:00:00Z', decided_by: 'Jefe', decided_at: '2026-11-20T11:00:00Z',
    decision_note: '', warnings: [], ...over,
  };
}

function row(over: Record<string, unknown> = {}) {
  return { id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '',
    is_active: true, product_model: null, product_model_name: '', current: version(), pending: null,
    updated_at: '2026-11-20T11:00:00Z', ...over };
}

function list(can = { manage: true, approve: false }) {
  return { results: [row(), row({ id: 6, model_name: 'Modelo Y' })], count: 2, page: 1, page_size: 50,
    pending_count: 0, brands: ['Marca Uno'], today: '2026-12-05', can };
}

function batch(over: Record<string, unknown> = {}) {
  return {
    id: 31, status: 'previewed', original_filename: '', file_sha256: 'x', kind: 'bulk', params: {},
    summary: { create: 0, update: 2, unchanged: 0, error: 0, needs_approval: 2 },
    rows: [
      { row: 1, entry: 5, device: 'Marca Uno Modelo X 12 128 GB eSIM', action: 'update', reasons: ['base_increase'],
        terms: { base_reception_value: '1100.00', max_reception_value: '1320.00', valid_from: '' } },
      { row: 2, entry: 6, device: 'Marca Uno Modelo Y 128 GB eSIM', action: 'update', reasons: ['base_increase'],
        terms: { base_reception_value: '1100.00', max_reception_value: '1320.00', valid_from: '' } },
    ],
    created_at: '2026-12-05T10:00:00Z', created_by: 'Editora', applied_at: null, applied_by: null, ...over,
  };
}

beforeEach(() => send.mockReset());

describe('operaciones en bloque', () => {
  it('se eligen equipos en la tabla y sólo quien gestiona el tarifario puede', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });
    const button = await screen.findByRole('button', { name: 'Operaciones en bloque (0)' });
    expect(button).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /Elegir Marca Uno Modelo X 12/ }));
    fireEvent.click(screen.getByRole('checkbox', { name: /Elegir Marca Uno Modelo Y/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Operaciones en bloque (2)' }));
    expect(await screen.findByRole('heading', { name: 'Operaciones en bloque · 2 equipos' })).toBeInTheDocument();
  });

  it('sin gestionar no hay casillas ni operaciones en bloque', async () => {
    route({ 'GET tariff/': () => reply(200, list({ manage: false, approve: true })) });
    await act(async () => { render(<TariffWorkspace />); });
    await screen.findByText('Modelo Y');
    expect(screen.queryByRole('checkbox', { name: /Elegir/ })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Operaciones en bloque/ })).not.toBeInTheDocument();
  });

  it('los equipos sin evaluaciones recientes son un filtro del servidor', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });
    fireEvent.change(await screen.findByLabelText('Sin evaluaciones en'), { target: { value: '90' } });
    await waitFor(() => expect(send.mock.calls.some(([url]: [string]) => url.includes('unassessed_days=90'))).toBe(true));
  });

  it('un cambio por % dice su base, sus campos y su redondeo; se revisa y luego se aplica', async () => {
    route({
      'POST tariff/bulk/preview/': () => reply(201, batch()),
      'POST tariff/import/31/apply/': () => reply(200, { import: batch({ status: 'applied' }), result: { created: 0, updated: 2, approved_by_policy: 0, pending: 2 } }),
    });
    const onApplied = jest.fn();
    render(<TariffBulkPanel entries={[5, 6]} onApplied={onApplied} onClose={jest.fn()} />);
    fireEvent.change(screen.getByLabelText('Sobre qué precio'), { target: { value: 'latest_approved' } });
    fireEvent.change(screen.getByLabelText('Porcentaje (negativo para bajar)'), { target: { value: '10' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Máximo autorizado' }));
    fireEvent.change(screen.getByLabelText('Redondear a múltiplos de'), { target: { value: '10' } });
    fireEvent.change(screen.getByLabelText('Cómo redondear'), { target: { value: 'down' } });
    fireEvent.change(screen.getByLabelText('Motivo *'), { target: { value: 'Ajuste de mercado' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar el cambio' }));
    const table = await screen.findByRole('table', { name: 'Vista previa de la operación' });
    expect(bodyOf(calls('POST', 'tariff/bulk/preview/')[0][1])).toEqual({
      entries: [5, 6], basis: 'latest_approved', fields: ['base'], percent: '10', rounding_step: '10',
      rounding_mode: 'down', valid_from: '', valid_until: '', reason: 'Ajuste de mercado' });
    expect(within(table).getAllByText('Sube el valor base de recepción')).toHaveLength(2);
    expect(screen.getByText(/2 necesitan aprobación/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Aplicar' }));
    await waitFor(() => expect(onApplied).toHaveBeenCalled());
    expect(calls('POST', 'tariff/import/31/apply/')).toHaveLength(1);
  });

  it('con filas con error no se aplica nada', async () => {
    route({ 'POST tariff/bulk/preview/': () => reply(201, batch({
      summary: { create: 0, update: 1, unchanged: 0, error: 1, needs_approval: 1 },
      rows: [batch().rows[0], { row: 2, entry: 6, device: 'Modelo Y', action: 'error', error: 'Este equipo tiene un cambio pendiente de aprobación.', code: 'pending_exists' }] })) });
    render(<TariffBulkPanel entries={[5, 6]} onApplied={jest.fn()} onClose={jest.fn()} />);
    fireEvent.change(screen.getByLabelText('Porcentaje (negativo para bajar)'), { target: { value: '5' } });
    fireEvent.change(screen.getByLabelText('Motivo *'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar el cambio' }));
    expect(await screen.findByText('Este equipo tiene un cambio pendiente de aprobación.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Aplicar' })).toBeDisabled();
  });

  it('duplicar pide la nueva vigencia y desactivar pide un motivo', async () => {
    route({
      'POST tariff/duplicate/preview/': () => reply(201, batch({ kind: 'copy' })),
      'POST tariff/bulk-deactivate/': () => reply(200, { deactivated: 2 }),
    });
    const onApplied = jest.fn();
    render(<TariffBulkPanel entries={[5, 6]} onApplied={onApplied} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('radio', { name: 'Duplicar con nueva vigencia' }));
    fireEvent.change(screen.getByLabelText('Vigente desde *'), { target: { value: '2027-01-01' } });
    fireEvent.change(screen.getByLabelText('Motivo *'), { target: { value: 'Tarifario de enero' } });
    fireEvent.click(screen.getByRole('button', { name: 'Revisar el cambio' }));
    await screen.findByRole('table', { name: 'Vista previa de la operación' });
    expect(bodyOf(calls('POST', 'tariff/duplicate/preview/')[0][1])).toEqual({
      entries: [5, 6], basis: 'in_force', valid_from: '2027-01-01', valid_until: '', reason: 'Tarifario de enero' });

    fireEvent.click(screen.getByRole('radio', { name: 'Desactivar (ya no se compran)' }));
    fireEvent.change(screen.getByLabelText('Motivo *'), { target: { value: 'Ya no se compran' } });
    fireEvent.click(screen.getByRole('button', { name: 'Desactivar los equipos elegidos' }));
    expect(await screen.findByText('2 equipos desactivados.')).toBeInTheDocument();
    expect(bodyOf(calls('POST', 'tariff/bulk-deactivate/')[0][1])).toEqual({ entries: [5, 6], reason: 'Ya no se compran' });
    expect(onApplied).toHaveBeenCalled();
  });

  it('un equipo se duplica en otra configuración desde su ficha', async () => {
    const detail = { ...row(), deactivated_at: null, deactivated_by: null, deactivation_reason: '', created_by: 'Editora',
      created_at: '2026-11-20T10:00:00Z', versions: [version()], today: '2026-12-05',
      actions: { propose: true, deactivate: true, reactivate: false, link_model: false, approve: false, reject: false, withdraw: false } };
    route({
      'GET tariff/5/': () => reply(200, detail),
      'POST tariff/5/copy/': () => reply(201, { ...detail, id: 9, capacity: '256 GB' }),
    });
    await act(async () => { render(<TariffEntryPanel entryId={5} onChanged={jest.fn()} onClose={jest.fn()} />); });
    fireEvent.click(await screen.findByRole('button', { name: 'Duplicar en otra configuración' }));
    fireEvent.change(screen.getByLabelText('Capacidad'), { target: { value: '256 GB' } });
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'Nueva capacidad' } });
    fireEvent.click(screen.getByRole('button', { name: 'Duplicar' }));
    expect(await screen.findByText(/su primer precio queda pendiente de aprobación/)).toBeInTheDocument();
    expect(bodyOf(calls('POST', 'tariff/5/copy/')[0][1])).toEqual({ capacity: '256 GB', sim: 'eSIM', region: '', reason: 'Nueva capacidad' });
  });
});

const CALCULATION = {
  lines: [
    { factor: 'pantalla', group: 'g1', component: 'pantalla', outcome: 'detail', rule_id: 1, effect: 'percent', amount: '100.00', percent: '10.00', suppressed_by: null },
    { factor: 'bateria', group: 'g2', component: '', outcome: '75', rule_id: 2, effect: 'fixed', amount: '50.00', percent: '5.00', suppressed_by: null },
  ],
  status_rules: [], groups: { g1: '100.00', g2: '50.00' }, flags: [], needs_approval: false,
  eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
  totals: { base: '1000.00', maximum: '1200.00', deductions: '150.00', computed_value: '850.00', offered_value: '800.00',
    rounding_step: '100.00', offered_default: '800.00' },
  tariff: { version: 3, number: 4, base: '1000.00', maximum: '1200.00', currency: 'PEN' },
  rules: { version: 8, number: 7 },
};

const QUESTIONS = [
  { code: 'pantalla', label: 'Pantalla', input: 'check', options: [], group: 'Estética', group_kind: 'cosmetic', requires_photo: false, sort_order: 1 },
  { code: 'bateria', label: 'Salud de batería', input: 'percent', options: [], group: 'Batería', group_kind: 'battery', requires_photo: false, sort_order: 2 },
];

describe('el desglose completo acompaña al valor', () => {
  it('el resumen dice cada descuento con su importe y su %, el redondeo y las versiones', () => {
    render(<CalculationSummary questions={QUESTIONS} assessment={{ eligibility: 'eligible_with_deductions',
      eligibility_label: 'APTO CON DESCUENTOS', calculation: CALCULATION, computed_value: '850.00', offered_value: '800.00',
      adjustment_reason: '', purpose: 'valuation_only', target_price: null, difference: null }} />);
    const applied = screen.getByRole('region', { name: 'Deducciones aplicadas' });
    expect(applied).toHaveTextContent('Pantalla: Con detalle');
    expect(applied).toHaveTextContent('− S/ 100.00 (10 %)');
    expect(applied).toHaveTextContent('− S/ 50.00 (5 %)');
    expect(screen.getByText('Calculado con Tarifa v4 · Reglas v7.')).toBeInTheDocument();
    expect(screen.getByText('Hacia abajo, múltiplo de S/ 100.00')).toBeInTheDocument();
  });

  it('el valor en vivo trae el mismo desglose', () => {
    render(<ImpactPanel busy={false} error={null} questions={QUESTIONS} preview={{
      assessment: 11, complete: true, provisional: false, unsaved_changes: false, unanswered: [], customer_missing: false,
      blocking: [], pending: [], eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
      computed_value: '850.00', offered_value: '800.00', needs_approval: false, target_price: null, difference: null,
      calculation: CALCULATION }} />);
    const breakdown = screen.getByLabelText('Desglose');
    expect(breakdown).toHaveTextContent('Valor baseS/ 1000.00');
    expect(breakdown).toHaveTextContent('Pantalla: Con detalle− S/ 100.00 (10 %)');
    expect(breakdown).toHaveTextContent('Salud de batería: 75− S/ 50.00 (5 %)');
    expect(breakdown).toHaveTextContent('Valor calculadoS/ 850.00');
    expect(breakdown).toHaveTextContent('Redondeo (múltiplo de S/ 100.00)S/ 800.00');
    expect(screen.getByText('Tarifa v4 · Reglas v7')).toBeInTheDocument();
    expect(screen.getByTestId('impact-value')).toHaveTextContent('S/ 800.00');
  });

  it('una instantánea vieja sin porcentaje se lee igual, sin inventarlo', () => {
    const old = { ...CALCULATION, lines: CALCULATION.lines.map((line) => ({ ...line, percent: undefined })) };
    render(<CalculationSummary questions={QUESTIONS} assessment={{ eligibility: 'eligible_with_deductions',
      eligibility_label: 'APTO CON DESCUENTOS', calculation: old, computed_value: '850.00', offered_value: '800.00',
      adjustment_reason: '', purpose: 'valuation_only', target_price: null, difference: null }} />);
    const applied = screen.getByRole('region', { name: 'Deducciones aplicadas' });
    expect(applied).toHaveTextContent('− S/ 100.00');
    expect(applied).not.toHaveTextContent('%)');
  });
});
