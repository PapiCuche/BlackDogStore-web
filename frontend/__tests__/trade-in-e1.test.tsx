import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN V2 · slice E1 in the panel:
 *  - «Configuración» chooses the colour (and what the tariff does not fix) on the model's palette with the till's chips,
 *    SAVES it, keeps what the tariff fixes locked, never offers a combination that does not exist, and shows the
 *    licence-verified picture of THAT colour or «Imagen pendiente» — never another colour's photo;
 *  - a number question (battery cycles) says its unit and its maximum;
 *  - the negotiation: asked vs calculated vs maximum vs final, the asking price saved by the server;
 *  - a rule's cap is said in the breakdown.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { ConfigurationStep } = require('@/app/admin/components/trade-in/assessment/ConfigurationStep');
const { QuestionStep } = require('@/app/admin/components/trade-in/assessment/QuestionStep');
const { NegotiationPanel } = require('@/app/admin/components/trade-in/assessment/NegotiationPanel');
const { CalculationSummary } = require('@/app/admin/components/trade-in/assessment/SummaryStep');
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

const EDIT = { edit: true, calculate: true, approve: false, cancel: true, quote: false };

function assessment(over: Record<string, unknown> = {}) {
  return {
    id: 11, number: 'EVA-000011', status: 'draft', status_label: 'Borrador', purpose: 'valuation_only', branch: 1,
    branch_name: 'Centro', device_check: 7, device: 'Marca Uno Modelo X 12 128 GB eSIM', imei: '•••• 3001', serial: '',
    tariff_entry: 5, customer: 3, eligibility: '', eligibility_label: '', computed_value: null, offered_value: null,
    needs_approval: false, created_at: '2026-12-06T10:00:00Z', target_product: null, target_sales_quote: null,
    target_price: null, difference: null, adjustment_reason: '', answers: {}, calculation: null, calculated_by: null,
    calculated_at: null, approved_by: null, approved_at: null, approval_note: '', created_by: 'Ana', cancel_reason: '',
    quote: null, actions: EDIT, product_model: 4, device_options: [], customer_asking_price: null,
    negotiation: { customer_asking: null, computed: null, maximum: null, offered: null }, ...over,
  };
}

// Capacity 21/22, colour 31 (black, verified picture) / 32 (blue, no verified picture), SIM 41. Blue + eSIM excluded.
const CONFIGURATION = {
  product_model: 4,
  attributes: [
    { id: 2, name: 'Capacidad', role: 'capacity', kind: 'text', options: [
      { id: 21, label: '128 GB', swatch_hex: '', thumbnail: null }, { id: 22, label: '256 GB', swatch_hex: '', thumbnail: null }] },
    { id: 3, name: 'Color', role: 'color', kind: 'color', options: [
      { id: 31, label: 'Negro', swatch_hex: '#111111', thumbnail: '/api/storefront/images/9' },
      { id: 32, label: 'Azul', swatch_hex: '#0033aa', thumbnail: null },
      { id: 33, label: 'Rojo', swatch_hex: '#aa0000', thumbnail: null }] },
    { id: 4, name: 'SIM', role: 'sim', kind: 'text', options: [{ id: 41, label: 'eSIM', swatch_hex: '', thumbnail: null }] },
  ],
  combinations: [
    { key: 'a', option_ids: [21, 31, 41] }, { key: 'b', option_ids: [22, 31, 41] }, { key: 'c', option_ids: [21, 33, 41] },
  ],
  fixed: { '2': 21, '4': 41 },
  chosen: [21, 41],
};

beforeEach(() => send.mockReset());

describe('«Configuración» guarda el color sobre la paleta del modelo', () => {
  it('lo que fija el tarifario queda bloqueado; un color que no existe no se ofrece; elegir guarda', async () => {
    route({
      'GET assessments/11/configuration/': () => reply(200, CONFIGURATION),
      'PATCH assessments/11/': (init) => reply(200, assessment({ device_options: bodyOf(init).device_options })),
    });
    const onAssessment = jest.fn();
    await act(async () => { render(<ConfigurationStep assessment={assessment()} onAssessment={onAssessment} onContinue={jest.fn()} />); });
    const capacity = await screen.findByRole('radiogroup', { name: 'Capacidad' });
    for (const radio of within(capacity).getAllByRole('radio')) expect(radio).toBeDisabled();
    expect(within(capacity).getByRole('radio', { name: /128 GB/ })).toBeChecked();
    const colours = screen.getByRole('radiogroup', { name: 'Color' });
    expect(within(colours).getByRole('radio', { name: /Azul/ })).toBeDisabled();     // blue + eSIM does not exist
    // No colour chosen yet: the neutral marker, never a photo.
    expect(within(screen.getByTestId('tradein-config-picture')).getByTestId('image-pending')).toBeInTheDocument();
    fireEvent.click(within(colours).getByRole('radio', { name: /Negro/ }));
    await waitFor(() => expect(onAssessment).toHaveBeenCalled());
    expect(bodyOf(calls('PATCH', 'assessments/11/')[0][1])).toEqual({ device_options: [21, 31, 41] });
    expect(within(screen.getByTestId('tradein-config-picture')).getByRole('img', { name: /Negro/ })).toBeInTheDocument();
  });

  it('un color sin foto verificada muestra «Imagen pendiente», nunca la foto de otro color', async () => {
    route({ 'GET assessments/11/configuration/': () => reply(200, { ...CONFIGURATION, chosen: [21, 33, 41] }) });
    await act(async () => { render(<ConfigurationStep assessment={assessment({ device_options: [21, 33, 41] })} onContinue={jest.fn()} />); });
    expect(await screen.findByRole('radio', { name: /Rojo/ })).toBeChecked();
    const picture = screen.getByTestId('tradein-config-picture');
    expect(within(picture).getByTestId('image-pending')).toBeInTheDocument();
    expect(picture.querySelector('img')).toBeNull();
  });

  it('una evaluación que ya no se modifica no ofrece cambiar nada', async () => {
    route({ 'GET assessments/11/configuration/': () => reply(200, CONFIGURATION) });
    await act(async () => { render(<ConfigurationStep assessment={assessment({ actions: { ...EDIT, edit: false } })} onContinue={jest.fn()} />); });
    for (const radio of within(await screen.findByRole('radiogroup', { name: 'Color' })).getAllByRole('radio')) {
      expect(radio).toBeDisabled();
    }
  });

  it('un rechazo del servidor deja la elección como estaba y lo dice', async () => {
    route({
      'GET assessments/11/configuration/': () => reply(200, CONFIGURATION),
      'PATCH assessments/11/': () => reply(400, { detail: 'Esa opción no es de este modelo.', code: 'option_not_in_palette', field: 'device_options' }),
    });
    await act(async () => { render(<ConfigurationStep assessment={assessment()} onContinue={jest.fn()} />); });
    fireEvent.click(await screen.findByRole('radio', { name: /Rojo/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Esa opción no es de este modelo.');
    expect(screen.getByRole('radio', { name: /Rojo/ })).not.toBeChecked();
  });

  it('un equipo sin modelo de catálogo muestra sus palabras', async () => {
    route({
      'GET assessments/11/configuration/': () => reply(200, { product_model: null, attributes: [], combinations: [], fixed: {}, chosen: [] }),
      'GET tariff/choices/': () => reply(200, { results: [{ id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '' }] }),
    });
    await act(async () => { render(<ConfigurationStep assessment={assessment({ product_model: null })} onContinue={jest.fn()} />); });
    expect(await screen.findByRole('radiogroup', { name: 'Modelo' })).toHaveTextContent('Modelo X 12');
  });
});

describe('una pregunta numérica', () => {
  it('dice su unidad y su máximo', () => {
    render(<QuestionStep editable missing={new Set()} problems={{}} answers={{ ciclos: '' }} onAnswer={jest.fn()} questions={[
      { code: 'ciclos', label: 'Ciclos de batería', input: 'number', options: [], group: 'Batería', group_kind: 'battery',
        requires_photo: false, sort_order: 1, unit: 'ciclos', number_max: '3000.00' }]} />);
    const field = screen.getByLabelText('Ciclos de batería (ciclos)');
    expect(field).toHaveAttribute('max', '3000');
    expect(field).toHaveAttribute('min', '0');
  });
});

describe('la negociación', () => {
  it('lo que pide el cliente, el calculado, el máximo y la oferta final; guardar lo pide el servidor', async () => {
    route({ 'PATCH assessments/11/': () => reply(200, assessment({ customer_asking_price: '1150.50' })) });
    const onAssessment = jest.fn();
    render(<NegotiationPanel onAssessment={onAssessment} assessment={assessment({
      customer_asking_price: '1000.00',
      negotiation: { customer_asking: '1000.00', computed: '850.00', maximum: '1200.00', offered: '900.00' } })} />);
    const facts = screen.getByLabelText('Negociación');
    expect(facts).toHaveTextContent('Pide el clienteS/ 1000.00');
    expect(facts).toHaveTextContent('Valor calculadoS/ 850.00');
    expect(facts).toHaveTextContent('Máximo autorizadoS/ 1200.00');
    expect(facts).toHaveTextContent('Oferta finalS/ 900.00');
    fireEvent.change(screen.getByLabelText('Lo que pide el cliente'), { target: { value: '1150.50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar lo que pide' }));
    await waitFor(() => expect(onAssessment).toHaveBeenCalled());
    expect(bodyOf(calls('PATCH', 'assessments/11/')[0][1])).toEqual({ customer_asking_price: '1150.50' });
  });

  it('quien no valoriza no la recibe y no se dibuja', () => {
    const { container } = render(<NegotiationPanel onAssessment={jest.fn()} assessment={assessment({
      customer_asking_price: undefined, negotiation: undefined })} />);
    expect(container).toBeEmptyDOMElement();
  });
});

describe('el tope de una regla en el desglose', () => {
  it('se dice junto al importe', () => {
    render(<CalculationSummary questions={[]} assessment={{ eligibility: 'eligible_with_deductions',
      eligibility_label: 'APTO CON DESCUENTOS', computed_value: '880.00', offered_value: '880.00', adjustment_reason: '',
      purpose: 'valuation_only', target_price: null, difference: null, calculation: {
        lines: [{ factor: 'pantalla', group: 'g', component: '', outcome: 'detail', rule_id: 1, effect: 'percent',
          amount: '120.00', percent: '12.00', cap: '120.00', suppressed_by: null }],
        status_rules: [], groups: { g: '120.00' }, flags: [], needs_approval: false,
        eligibility: 'eligible_with_deductions', eligibility_label: 'APTO CON DESCUENTOS',
        totals: { base: '1000.00', maximum: '1200.00', deductions: '120.00', computed_value: '880.00', offered_value: '880.00' },
      } }} />);
    expect(screen.getByRole('region', { name: 'Deducciones aplicadas' })).toHaveTextContent('− S/ 120.00 (12 %) · tope de la regla');
  });
});
