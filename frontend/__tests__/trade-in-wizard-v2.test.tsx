import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN V2 · PR C — the ten-step guided assessment (docs/adr-trade-in-v2-cotizador.md §6).
 *
 * What is held here:
 *  * navigation: ten steps, a progress bar, each question in the step of its group's KIND, the till's chips;
 *  * drafts: leaving a step saves its answers through the existing endpoint; going back loses nothing; nothing is
 *    saved twice;
 *  * live value: the preview is asked once per pause (~400 ms), with the answers not saved yet, and only the server's
 *    numbers are shown; «Provisional» and «Sin guardar» when the server says so; NO APTO PARA RECEPCIÓN shows its reasons, what can be done, and no
 *    amount;
 *  * permissions: without the server's `edit`, nothing is offered to change and no preview is asked.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/admin/lib/internal-api', () => ({
  ...jest.requireActual('@/app/admin/lib/internal-api'),
  fetchCustomers: jest.fn(),
  fetchAdminCatalogModelPage: jest.fn(),
  fetchModelPalette: jest.fn(),
}));
jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn() }), useParams: () => ({}) }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { AssessmentWizard, PREVIEW_DELAY_MS } = require('@/app/admin/components/trade-in/assessment/AssessmentWizard');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
}

type Handler = (init: RequestInit | undefined, url: string) => Response;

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

const CONTEXT = {
  branches: [{ id: 1, name: 'Centro' }], default_branch: 1, require_identified_customer: true, quote_validity_hours: 96,
  can: { view: true, value: true, approve: false, search_customers: true, use_catalog: false, manage_tariff: false,
    choose_target: false },
};

const CHECK = {
  id: 7, branch: 1, branch_name: 'Centro', status: 'open', description: '', has_imei: true, imei: '•••• 3001', imei2: '',
  serial: '', created_by: 'Ana', created_at: '2026-12-05T10:00:00Z', closed_at: null, close_reason: '', records: [],
  answers: [], eligibility: 'eligible', label: 'APTO', blocked: [], unverified: [], unchecked_identifiers: [],
  blockers: [], identifiers: [], known_to_company: false, actions: { answer: true, record: true, close: true },
};

const EDIT = { edit: true, calculate: true, approve: false, cancel: true, quote: false };

function assessment(over: Record<string, unknown> = {}) {
  return {
    id: 11, number: 'EVA-000011', status: 'draft', status_label: 'Borrador', purpose: 'valuation_only', branch: 1,
    branch_name: 'Centro', device_check: 7, device: 'Marca Uno Modelo X 12 128 GB', imei: '•••• 3001', serial: '',
    tariff_entry: 5, customer: 3, eligibility: '', eligibility_label: '', computed_value: null, offered_value: null,
    needs_approval: false, created_at: '2026-12-05T10:00:00Z', target_product: null, target_sales_quote: null,
    target_price: null, difference: null, adjustment_reason: '', answers: {}, calculation: null, calculated_by: null,
    calculated_at: null, approved_by: null, approved_at: null, approval_note: '', created_by: 'Ana', cancel_reason: '',
    quote: null, actions: EDIT, stage: 'draft', stage_label: 'BORRADOR', stage_detail: '',
    progress: { answered: 0, total: 3 }, ...over,
  };
}

const QUESTIONS = [
  { code: 'pantalla', label: 'Pantalla', input: 'check', options: [], group: 'Estética', group_kind: 'cosmetic', requires_photo: false, sort_order: 1 },
  { code: 'tapa', label: 'Tapa trasera', input: 'check', options: [], group: 'Estética', group_kind: 'cosmetic', requires_photo: false, sort_order: 2 },
  { code: 'bateria', label: 'Salud de batería', input: 'percent', options: [], group: 'Batería', group_kind: 'battery', requires_photo: false, sort_order: 3 },
  { code: 'caja', label: 'Caja original', input: 'boolean', options: [], group: 'Accesorios y caja', group_kind: 'accessories', requires_photo: true, sort_order: 4 },
];

function preview(over: Record<string, unknown> = {}) {
  return {
    assessment: 11, complete: false, provisional: true, unsaved_changes: false, unanswered: ['bateria', 'caja', 'tapa'],
    customer_missing: false, blocking: [], pending: [], eligibility: 'eligible_with_deductions',
    eligibility_label: 'APTO CON DESCUENTOS', computed_value: '900.00', offered_value: '900.00', needs_approval: false,
    target_price: null, difference: null,
    calculation: {
      lines: [], status_rules: [], groups: {}, flags: [], needs_approval: false, eligibility: 'eligible_with_deductions',
      eligibility_label: 'APTO CON DESCUENTOS',
      totals: { base: '1000.00', maximum: '1200.00', deductions: '100.00', computed_value: '900.00', offered_value: '900.00' },
      tariff: { version: 3, number: 1, base: '1000.00', maximum: '1200.00', currency: 'PEN' },
    },
    ...over,
  };
}

function handlers(over: Record<string, Handler> = {}, current = assessment()): Record<string, Handler> {
  return {
    'GET trade-in/assessments/context/': () => reply(200, CONTEXT),
    'GET trade-in/assessments/11/': () => reply(200, current),
    'GET trade-in/checks/7/': () => reply(200, CHECK),
    'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
    'POST trade-in/assessments/11/preview/': () => reply(200, preview()),
    'PUT trade-in/assessments/11/answers/': (init) => reply(200, assessment({ answers: bodyOf(init).answers })),
    'GET trade-in/tariff/choices/': () => reply(200, { results: [{ id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '' }] }),
    // An entry without a catalogue model: «Configuración» shows the tariff's words (trade-in-e1 covers the palette).
    'GET trade-in/assessments/11/configuration/': () => reply(200, { product_model: null, attributes: [], combinations: [], fixed: {}, chosen: [] }),
    ...over,
  };
}

async function openResumed(over: Record<string, Handler> = {}, current = assessment()) {
  window.history.replaceState(null, '', '/admin/trade-in/assessments/new?assessment=11');
  route(handlers(over, current));
  await act(async () => { render(<AssessmentWizard />); });
}

const stepButtons = () => within(screen.getByRole('navigation', { name: 'Pasos de la evaluación' })).getAllByRole('button');
const progress = () => screen.getByRole('progressbar', { name: 'Avance de la evaluación' });

beforeEach(() => {
  send.mockReset();
  window.history.replaceState(null, '', '/admin/trade-in/assessments/new');
});

afterEach(() => {
  jest.useRealTimers();
});

describe('navegación en diez pasos', () => {
  it('una evaluación en borrador abre en «Estado exterior», con su avance y sus preguntas por tipo', async () => {
    await openResumed();
    expect(await screen.findByRole('heading', { name: 'Estado exterior', level: 2 })).toBeInTheDocument();
    expect(stepButtons().map((b) => b.textContent?.replace(/^\d+/, ''))).toEqual(['Equipo', 'Configuración',
      'Estado exterior', 'Pantalla y batería', 'Pruebas funcionales', 'Seguridad y procedencia', 'Accesorios',
      'Fotografías', 'Valorización', 'Confirmación']);
    expect(stepButtons().map((b) => (b as HTMLButtonElement).disabled)).toEqual([...Array(9).fill(false), true]);
    expect(progress()).toHaveAttribute('aria-valuenow', '3');
    expect(screen.getByText('0 de 4 preguntas respondidas')).toBeInTheDocument();
    // The cosmetic questions are here; the battery is not.
    expect(await screen.findByRole('radiogroup', { name: 'Pantalla' })).toBeInTheDocument();
    expect(screen.getByRole('radiogroup', { name: 'Tapa trasera' })).toBeInTheDocument();
    expect(screen.queryByLabelText('Salud de batería (%)')).not.toBeInTheDocument();
    expect(screen.getByText('BORRADOR')).toBeInTheDocument();
  });

  it('los resultados son los chips de la caja: un grupo de radio con sus seis resultados', async () => {
    await openResumed();
    const group = await screen.findByRole('radiogroup', { name: 'Pantalla' });
    expect(within(group).getAllByRole('radio').map((radio) => radio.closest('label')?.textContent)).toEqual([
      'Funciona', 'Con detalle', 'No funciona', 'Reemplazado', 'Sin verificar', 'No aplica']);
    expect(within(group).getAllByRole('radio')[0]).toHaveAttribute('name', 'tradein-answer-pantalla');
  });

  it('avanzar guarda las respuestas del paso; volver atrás no pierde nada y no guarda dos veces', async () => {
    await openResumed();
    fireEvent.click(within(await screen.findByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' }));
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y continuar' }));
    expect(await screen.findByRole('heading', { name: 'Pantalla y batería', level: 2 })).toBeInTheDocument();
    expect(calls('PUT', 'trade-in/assessments/11/answers/').map(([, init]) => bodyOf(init))).toEqual([
      { answers: { pantalla: 'detail' } }]);
    expect(progress()).toHaveAttribute('aria-valuenow', '4');

    fireEvent.change(screen.getByLabelText('Salud de batería (%)'), { target: { value: '81' } });
    fireEvent.click(stepButtons()[2]);
    expect(await screen.findByRole('heading', { name: 'Estado exterior', level: 2 })).toBeInTheDocument();
    expect(within(screen.getByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' })).toBeChecked();
    expect(calls('PUT', 'trade-in/assessments/11/answers/').map(([, init]) => bodyOf(init))).toEqual([
      { answers: { pantalla: 'detail' } }, { answers: { bateria: '81' } }]);

    fireEvent.click(stepButtons()[3]);
    expect(await screen.findByLabelText('Salud de batería (%)')).toHaveValue(81);
    expect(calls('PUT', 'trade-in/assessments/11/answers/')).toHaveLength(2);
  });

  it('una respuesta que el servidor rechaza al guardar deja a la persona en su paso, con el motivo', async () => {
    await openResumed({
      'PUT trade-in/assessments/11/answers/': () => reply(400, { code: 'invalid_answer', field: 'answers', detail: '«Salud de batería» es un porcentaje de 0 a 100.' }),
    });
    fireEvent.click(stepButtons()[3]);
    fireEvent.change(await screen.findByLabelText('Salud de batería (%)'), { target: { value: '150' } });
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y continuar' }));
    expect(await screen.findByText('«Salud de batería» es un porcentaje de 0 a 100.')).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Pantalla y batería', level: 2 })).toBeInTheDocument();
  });

  it('«Configuración» muestra la configuración que se valoriza con los chips de la caja', async () => {
    await openResumed();
    fireEvent.click(stepButtons()[1]);
    expect(await screen.findByRole('radiogroup', { name: 'Capacidad' })).toHaveTextContent('128 GB');
    expect(screen.getByRole('radiogroup', { name: 'SIM' })).toHaveTextContent('eSIM');
    expect(screen.queryByRole('radiogroup', { name: 'Región' })).not.toBeInTheDocument();
    expect(screen.getByText(/El color no cambia el valor de recepción/)).toBeInTheDocument();
  });

  it('«Fotografías» pide las tomas que dice el servidor (trade-in-photos cubre el resto)', async () => {
    await openResumed({ 'GET trade-in/assessments/11/photos/': () => reply(200, { results: [],
      required: { required: ['front', 'back', 'edges', 'screen_on'], missing: ['front', 'back', 'edges', 'screen_on'] },
      max_upload_bytes: 983040, max_photos: 12 }) });
    fireEvent.click(stepButtons()[7]);
    expect(await screen.findByText('Faltan 4 fotos: Frente, Posterior, Bordes, Pantalla encendida.')).toBeInTheDocument();
    expect(screen.getByLabelText('Tomar foto: Frente')).toHaveAttribute('capture', 'environment');
  });

  it('«Valorización» dice qué falta, lleva a su paso y calcula sólo con todo respondido', async () => {
    await openResumed({}, assessment({ answers: { pantalla: 'detail', tapa: 'works', bateria: '90' } }));
    fireEvent.click(stepButtons()[8]);
    expect(await screen.findByText('Faltan 1 de 4 preguntas por responder.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Guardar y calcular' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Ir a «Accesorios»' }));
    expect(await screen.findByRole('heading', { name: 'Accesorios', level: 2 })).toBeInTheDocument();
    expect(screen.getByText(/se tomará en «Fotografías» cuando esté disponible/)).toBeInTheDocument();
  });

  it('«Guardar y calcular» guarda lo pendiente y pide al servidor el cálculo', async () => {
    const calculated = assessment({ status: 'calculated', status_label: 'Calculada', eligibility: 'eligible_with_deductions',
      eligibility_label: 'APTO CON DESCUENTOS', computed_value: '900.00', offered_value: '900.00',
      answers: { pantalla: 'detail', tapa: 'works', bateria: '90', caja: 'true' }, calculation: preview().calculation,
      stage: 'valued', stage_label: 'VALORADO' });
    await openResumed({
      'POST trade-in/assessments/11/calculate/': () => reply(200, calculated),
      'GET trade-in/assessments/11/questions/': () => reply(200, { results: QUESTIONS }),
    }, assessment({ answers: { pantalla: 'detail', tapa: 'works', bateria: '90' } }));
    fireEvent.click(stepButtons()[6]);
    fireEvent.click(within(await screen.findByRole('radiogroup', { name: 'Caja original' })).getByRole('radio', { name: 'Sí' }));
    fireEvent.click(stepButtons()[8]);
    fireEvent.click(await screen.findByRole('button', { name: 'Guardar y calcular' }));
    await waitFor(() => expect(calls('POST', 'trade-in/assessments/11/calculate/')).toHaveLength(1));
    expect(calls('PUT', 'trade-in/assessments/11/answers/').map(([, init]) => bodyOf(init))).toEqual([
      { answers: { caja: 'true' } }]);
    expect(await screen.findByText('VALORADO')).toBeInTheDocument();
    expect(await screen.findByRole('button', { name: 'Continuar a la revisión' })).toBeInTheDocument();
  });
});

describe('valor en vivo', () => {
  it('una pausa de ~400 ms pide UNA vista previa con lo que aún no se guardó', async () => {
    jest.useFakeTimers();
    await openResumed();
    await screen.findByRole('radiogroup', { name: 'Pantalla' });
    const first = calls('POST', 'trade-in/assessments/11/preview/').length;
    expect(first).toBe(1);                           // the first look, with nothing unsaved
    expect(bodyOf(calls('POST', 'trade-in/assessments/11/preview/')[0][1])).toEqual({});

    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' }));
    await act(async () => { jest.advanceTimersByTime(PREVIEW_DELAY_MS - 100); });
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Tapa trasera' })).getByRole('radio', { name: 'No funciona' }));
    await act(async () => { jest.advanceTimersByTime(PREVIEW_DELAY_MS - 100); });
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Funciona' }));
    expect(calls('POST', 'trade-in/assessments/11/preview/')).toHaveLength(first);
    await act(async () => { jest.advanceTimersByTime(PREVIEW_DELAY_MS); });
    const previews = calls('POST', 'trade-in/assessments/11/preview/');
    expect(previews).toHaveLength(first + 1);
    expect(bodyOf(previews[first][1])).toEqual({ answers: { pantalla: 'works', tapa: 'not_working' } });
    expect(PREVIEW_DELAY_MS).toBe(400);
    expect(calls('PUT', 'trade-in/assessments/11/answers/')).toHaveLength(0);   // a preview never saves
  });

  it('muestra el valor del servidor, «Provisional» y «Sin guardar» cuando el servidor lo dice', async () => {
    await openResumed({
      'POST trade-in/assessments/11/preview/': () => reply(200, preview({ unsaved_changes: true, offered_value: '875.50' })),
    });
    const panel = await screen.findByRole('complementary', { name: 'Valor del equipo' });
    expect(await within(panel).findByText('S/ 875.50')).toBeInTheDocument();
    expect(within(panel).getByText('Provisional')).toBeInTheDocument();
    expect(within(panel).getByText('Sin guardar')).toBeInTheDocument();
    expect(within(panel).getByText('Faltan 3 preguntas por responder.')).toBeInTheDocument();
  });

  it('completo y guardado: sin «Provisional»', async () => {
    await openResumed({
      'POST trade-in/assessments/11/preview/': () => reply(200, preview({ provisional: false, complete: true, unanswered: [] })),
    });
    const panel = await screen.findByRole('complementary', { name: 'Valor del equipo' });
    expect(await within(panel).findByTestId('impact-value')).toHaveTextContent('S/ 900.00');
    expect(within(panel).queryByText('Provisional')).not.toBeInTheDocument();
  });

  it('NO APTO PARA RECEPCIÓN muestra cada motivo con lo que se puede hacer, y ningún importe', async () => {
    await openResumed({
      'POST trade-in/assessments/11/preview/': () => reply(200, preview({
        eligibility: 'not_eligible', eligibility_label: 'NO APTO PARA RECEPCIÓN', computed_value: null, offered_value: null,
        blocking: [{ source: 'security', code: 'activation_lock', label: 'Bloqueo de activación', action: 'El cliente debe cerrar sesión y volver a comprobar.' },
          { source: 'rule', code: 'pantalla', label: 'Pantalla', action: 'Una regla de la empresa lo deja fuera.' }],
        calculation: { ...preview().calculation, totals: { base: '1000.00', maximum: '1200.00', deductions: '0.00', computed_value: null, offered_value: null } },
      })),
    });
    const panel = await screen.findByRole('complementary', { name: 'Valor del equipo' });
    expect(await within(panel).findByText('NO APTO PARA RECEPCIÓN')).toBeInTheDocument();
    expect(within(panel).getByText('El cliente debe cerrar sesión y volver a comprobar.')).toBeInTheDocument();
    expect(within(panel).getByRole('list', { name: 'Motivos' })).toHaveTextContent('Bloqueo de activación');
    expect(within(panel).getByRole('list', { name: 'Motivos' })).toHaveTextContent('Pantalla');
    expect(panel.textContent).not.toMatch(/S\/|0\.00/);
    expect(within(panel).queryByText('Provisional')).not.toBeInTheDocument();
  });

  it('lo pendiente de verificar se nombra aparte', async () => {
    await openResumed({
      'POST trade-in/assessments/11/preview/': () => reply(200, preview({
        eligibility: 'pending_verification', eligibility_label: 'PENDIENTE DE VERIFICACIÓN',
        pending: [{ source: 'identifier', code: 'imei', label: 'IMEI 1' }] })),
    });
    const panel = await screen.findByRole('complementary', { name: 'Valor del equipo' });
    expect(await within(panel).findByText('Pendiente de verificar')).toBeInTheDocument();
    expect(within(panel).getByText('IMEI 1')).toBeInTheDocument();
  });
});

describe('permisos', () => {
  it('sin «edit» del servidor nada se cambia, nada se guarda y no se pide vista previa', async () => {
    await openResumed({}, assessment({ status: 'approved', status_label: 'Aprobada', actions: { ...EDIT, edit: false, calculate: false },
      answers: { pantalla: 'detail' }, stage: 'approved', stage_label: 'APROBADO' }));
    fireEvent.click(stepButtons()[2]);
    const group = await screen.findByRole('radiogroup', { name: 'Pantalla' });
    for (const radio of within(group).getAllByRole('radio')) expect(radio).toBeDisabled();
    expect(screen.getByText('Sólo lectura')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Guardar y continuar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('complementary', { name: 'Valor del equipo' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Continuar' }));
    await screen.findByRole('heading', { name: 'Pantalla y batería', level: 2 });
    expect(calls('POST', 'trade-in/assessments/11/preview/')).toHaveLength(0);
    expect(calls('PUT', 'trade-in/assessments/11/answers/')).toHaveLength(0);
  });

  it('sin la capacidad de valorizar no se abre el asistente ni se ofrece ningún control', async () => {
    route({ 'GET trade-in/assessments/context/': () => reply(200, { ...CONTEXT, can: { ...CONTEXT.can, value: false } }) });
    await act(async () => { render(<AssessmentWizard />); });
    expect(await screen.findByText(/«Comprobar y valorizar equipos usados»/)).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Pasos de la evaluación' })).not.toBeInTheDocument();
    expect(screen.queryAllByRole('button')).toHaveLength(0);
  });
});


describe('revisión independiente (PR C)', () => {
  it('una respuesta dada mientras se guarda no se pierde: sigue sin guardar y va en el siguiente guardado', async () => {
    let release: (() => void) | null = null;
    const puts: Record<string, string>[] = [];
    await openResumed({
      'PUT trade-in/assessments/11/answers/': (init) => {
        puts.push(bodyOf(init).answers);
        return reply(200, assessment({ answers: bodyOf(init).answers }));
      },
    });
    // The first PUT waits until the test releases it.
    const base = send.getMockImplementation()!;
    send.mockImplementation(async (url: string, init?: RequestInit) => {
      if ((init?.method ?? 'GET') === 'PUT' && puts.length === 0) {
        await new Promise<void>((resolve) => { release = resolve; });
      }
      return base(url, init);
    });
    fireEvent.click(within(await screen.findByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' }));
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y continuar' }));
    await waitFor(() => expect(release).not.toBeNull());
    // While the save is in flight nothing navigates.
    expect(screen.getByRole('button', { name: 'Guardar y continuar' })).toBeDisabled();
    for (const button of stepButtons()) expect(button).toBeDisabled();
    // A chip tapped meanwhile.
    fireEvent.click(within(screen.getByRole('radiogroup', { name: 'Tapa trasera' })).getByRole('radio', { name: 'No funciona' }));
    await act(async () => { release!(); });
    expect(await screen.findByRole('heading', { name: 'Pantalla y batería', level: 2 })).toBeInTheDocument();
    expect(puts).toEqual([{ pantalla: 'detail' }]);
    // The next save sends it: it was never marked saved.
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y continuar' }));
    await screen.findByRole('heading', { name: 'Pruebas funcionales', level: 2 });
    expect(puts).toEqual([{ pantalla: 'detail' }, { tapa: 'not_working' }]);
  });

  it('cambiar de evaluación dentro de la espera no pide la vista previa de la anterior', async () => {
    jest.useFakeTimers();
    await openResumed();
    fireEvent.click(within(await screen.findByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' }));
    // Within the 400 ms, back to «Equipo» (leaving saves) and «Nueva evaluación»: the timer must not fire for 11.
    await act(async () => { fireEvent.click(stepButtons()[0]); });
    await act(async () => { await Promise.resolve(); });
    fireEvent.click(await screen.findByRole('button', { name: 'Nueva evaluación' }));
    const before = calls('POST', 'trade-in/assessments/11/preview/').length;
    await act(async () => { jest.advanceTimersByTime(PREVIEW_DELAY_MS * 2); });
    expect(calls('POST', 'trade-in/assessments/11/preview/')).toHaveLength(before);
  });

  it('cerrar o recargar la pestaña con respuestas sin guardar avisa; guardadas, no', async () => {
    await openResumed();
    const leave = () => window.dispatchEvent(new Event('beforeunload', { cancelable: true }));
    expect(leave()).toBe(true);                              // nothing unsaved: not prevented
    fireEvent.click(within(await screen.findByRole('radiogroup', { name: 'Pantalla' })).getByRole('radio', { name: 'Con detalle' }));
    expect(leave()).toBe(false);                             // unsaved: the browser asks
    fireEvent.click(screen.getByRole('button', { name: 'Guardar y continuar' }));
    await screen.findByRole('heading', { name: 'Pantalla y batería', level: 2 });
    expect(leave()).toBe(true);
  });

  it('«Configuración» es de sólo lectura: sus opciones no se pueden tocar', async () => {
    await openResumed();
    fireEvent.click(stepButtons()[1]);
    const capacity = await screen.findByRole('radiogroup', { name: 'Capacidad' });
    for (const radio of within(capacity).getAllByRole('radio')) expect(radio).toBeDisabled();
  });
});
