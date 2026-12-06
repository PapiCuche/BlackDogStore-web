import { act, fireEvent, render, screen, within } from '@testing-library/react';

import { buildInternalAccess } from '@/app/admin/lib/internal-access';

/**
 * TRADE-IN VALUATION PRO · fase 6 — la configuración de parte de pago (docs/adr-trade-in-valuation.md §8.3).
 *
 * Lo que se fija:
 *  - la pantalla pide sólo lo que el servidor le contestará: la política a quien ve el tarifario o aprueba, las fuentes
 *    a quien ve el tarifario o las comprobaciones; a quien no le contesta nada, se lo explica;
 *  - la política se edita sólo con `can.edit` del servidor; los bloqueos obligatorios no se pueden apagar;
 *  - las fuentes se crean y se desactivan sólo con `can.manage`, y se abren en una pestaña nueva sin referer.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/admin/components/AdminShell', () => ({
  AdminShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

let capabilities: string[] = [];
jest.mock('@/app/admin/components/AccessGuard', () => ({
  AccessGuard: ({ children }: { children: (access: unknown) => React.ReactNode }) => (
    <>{children(buildInternalAccess(
      { id: 12, username: 'ana', role: 'customer' } as never,
      { company: { id: 7, name: 'Tienda' }, access: { capabilities, is_platform_admin: false } } as never,
    ))}</>
  ),
}));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const SettingsPage = require('@/app/admin/trade-in/settings/page').default;
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
}

type Handler = (init: RequestInit | undefined) => Response;
function route(handlers: Record<string, Handler>) {
  send.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const path = url.split('/admin/trade-in/')[1].split('?')[0];
    const handler = handlers[`${method} ${path}`];
    if (!handler) throw new Error(`petición inesperada: ${method} ${path}`);
    return handler(init);
  });
}
function calls(method: string, path: string): [string, RequestInit | undefined][] {
  return send.mock.calls.filter(([url, init]: [string, RequestInit | undefined]) =>
    (init?.method ?? 'GET').toUpperCase() === method && url.split('/admin/trade-in/')[1].split('?')[0] === path);
}
const bodyOf = (init: RequestInit | undefined) => JSON.parse(String(init?.body ?? '{}'));

function policy(over: Record<string, unknown> = {}) {
  return {
    tariff_approval_mode: 'relevant', tariff_increase_tolerance_percent: '10.00', updated_at: null, updated_by: null,
    modes: [{ value: 'relevant', label: 'Sólo cambios relevantes' }, { value: 'all', label: 'Todo cambio' }],
    identity_check_validity_hours: 24, optional_blockers: [], extra_blockers: [{ code: 'sin_factura', label: 'Sin comprobante de compra' }],
    require_identified_customer: true, quote_validity_hours: 96, quote_conditions: '',
    blockers: [
      { code: 'theft_or_loss_report', label: 'Reporte de robo o pérdida', mandatory: true, computed: false },
      { code: 'imei_duplicate', label: 'IMEI duplicado', mandatory: true, computed: true },
      { code: 'mdm_enrolled', label: 'Administración remota (MDM)', mandatory: false, computed: false },
    ],
    can: { edit: true }, ...over,
  };
}

const SOURCE = {
  id: 3, name: 'Fuente oficial', url: 'https://fuente.example/consulta', identifier: 'imei',
  checks: ['theft_report'], instructions: 'Consulta y anota el resultado.', is_active: true,
};
function sources(over: Record<string, unknown> = {}) {
  return {
    results: [SOURCE], checks: ['theft_report', 'activation_lock', 'previous_account', 'mdm'], can: { manage: true }, ...over,
  };
}

async function mount(caps: string[]) {
  capabilities = caps;
  await act(async () => { render(<SettingsPage />); });
}

beforeEach(() => send.mockReset());

describe('qué partes se piden según los permisos', () => {
  it('quien sólo aprueba el tarifario ve la política y no pide las fuentes', async () => {
    route({ 'GET policy/': () => reply(200, policy()) });
    await mount(['sales.tradein.tariff.approve']);
    expect(await screen.findByRole('heading', { name: 'Política' })).toBeInTheDocument();
    expect(calls('GET', 'verification-sources/')).toHaveLength(0);
  });

  it('quien sólo ve comprobaciones ve las fuentes y no pide la política', async () => {
    route({ 'GET verification-sources/': () => reply(200, sources({ can: { manage: false } })) });
    await mount(['sales.tradein.view']);
    expect(await screen.findByRole('link', { name: /Fuente oficial/ })).toBeInTheDocument();
    expect(calls('GET', 'policy/')).toHaveLength(0);
  });

  it('a quien el servidor no le contestaría nada se le explica, sin peticiones', async () => {
    route({});
    await mount(['sales.tradein.approve']);
    expect(screen.getByText(/Tu cuenta no puede consultar la política ni las fuentes de verificación/)).toBeInTheDocument();
    expect(send).not.toHaveBeenCalled();
  });
});

describe('la política', () => {
  it('sin `can.edit` se lee y no se guarda', async () => {
    route({ 'GET policy/': () => reply(200, policy({ can: { edit: false } })), 'GET verification-sources/': () => reply(200, sources()) });
    await mount(['sales.tradein.tariff.view']);
    await screen.findByRole('heading', { name: 'Política' });
    expect(screen.getByLabelText('Vigencia de una cotización (horas)')).toBeDisabled();
    expect(screen.queryByRole('button', { name: 'Guardar política' })).not.toBeInTheDocument();
  });

  it('los bloqueos obligatorios no se pueden marcar como no aplicables', async () => {
    route({ 'GET policy/': () => reply(200, policy()), 'GET verification-sources/': () => reply(200, sources()) });
    await mount(['sales.tradein.tariff.view', 'sales.tradein.tariff.approve']);
    await screen.findByRole('heading', { name: 'Política' });
    expect(screen.getByLabelText(/Reporte de robo o pérdida/)).toBeDisabled();
    expect(screen.getByLabelText(/IMEI duplicado/)).toBeDisabled();
    expect(screen.getByLabelText(/Administración remota \(MDM\)/)).toBeEnabled();
  });

  it('guardar manda la política completa y lee lo que el servidor devuelve', async () => {
    route({
      'GET policy/': () => reply(200, policy()),
      'GET verification-sources/': () => reply(200, sources()),
      'PUT policy/': () => reply(200, policy({ quote_validity_hours: 48, optional_blockers: ['mdm_enrolled'] })),
    });
    await mount(['sales.tradein.tariff.view', 'sales.tradein.tariff.approve']);
    await screen.findByRole('heading', { name: 'Política' });
    fireEvent.change(screen.getByLabelText('Vigencia de una cotización (horas)'), { target: { value: '48' } });
    fireEvent.click(screen.getByLabelText(/Administración remota \(MDM\)/));
    fireEvent.click(screen.getByRole('button', { name: 'Añadir bloqueo propio' }));
    const extras = screen.getAllByLabelText(/Código del bloqueo/);
    fireEvent.change(extras[1], { target: { value: 'equipo_mojado' } });
    fireEvent.change(screen.getAllByLabelText(/Texto del bloqueo/)[1], { target: { value: 'Equipo con humedad' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar política' })); });

    expect(bodyOf(calls('PUT', 'policy/')[0][1])).toEqual({
      tariff_approval_mode: 'relevant', tariff_increase_tolerance_percent: '10.00', identity_check_validity_hours: 24,
      quote_validity_hours: 48, require_identified_customer: true, quote_conditions: '',
      optional_blockers: ['mdm_enrolled'],
      extra_blockers: [{ code: 'sin_factura', label: 'Sin comprobante de compra' }, { code: 'equipo_mojado', label: 'Equipo con humedad' }],
      value_rounding_step: null,
      require_condition_photos: false,
    });
    expect(await screen.findByText('Política guardada.')).toBeInTheDocument();
  });

  it('un error del servidor con campo marca el campo', async () => {
    route({
      'GET policy/': () => reply(200, policy()),
      'GET verification-sources/': () => reply(200, sources()),
      'PUT policy/': () => reply(400, { detail: 'La vigencia de una cotización son horas (1 a 720).', code: 'invalid', field: 'quote_validity_hours' }),
    });
    await mount(['sales.tradein.tariff.view', 'sales.tradein.tariff.approve']);
    await screen.findByRole('heading', { name: 'Política' });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar política' })); });
    expect(await screen.findByText('La vigencia de una cotización son horas (1 a 720).')).toBeInTheDocument();
    expect(screen.getByLabelText('Vigencia de una cotización (horas)')).toHaveAttribute('aria-invalid', 'true');
  });
});

describe('las fuentes de verificación', () => {
  it('se abren en pestaña nueva sin referer; sin `can.manage` no se editan', async () => {
    route({ 'GET policy/': () => reply(200, policy()), 'GET verification-sources/': () => reply(200, sources({ can: { manage: false } })) });
    await mount(['sales.tradein.tariff.view']);
    const link = await screen.findByRole('link', { name: /Fuente oficial/ });
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noreferrer');
    expect(screen.queryByRole('button', { name: 'Nueva fuente' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Desactivar/ })).not.toBeInTheDocument();
  });

  it('crear manda nombre, dirección, identificador y comprobaciones', async () => {
    route({
      'GET policy/': () => reply(200, policy()),
      'GET verification-sources/': () => reply(200, sources()),
      'POST verification-sources/': () => reply(201, { ...SOURCE, id: 4, name: 'Bloqueo por serie', identifier: 'serial' }),
    });
    await mount(['sales.tradein.tariff.view', 'sales.tradein.tariff.manage']);
    await screen.findByRole('link', { name: /Fuente oficial/ });
    fireEvent.click(screen.getByRole('button', { name: 'Nueva fuente' }));
    const form = screen.getByRole('form', { name: 'Fuente de verificación' });
    fireEvent.change(within(form).getByLabelText('Nombre'), { target: { value: 'Bloqueo por serie' } });
    fireEvent.change(within(form).getByLabelText('Dirección (https://…)'), { target: { value: 'https://serie.example' } });
    fireEvent.change(within(form).getByLabelText('Se consulta con'), { target: { value: 'serial' } });
    fireEvent.click(within(form).getByLabelText('Bloqueo de activación'));
    await act(async () => { fireEvent.click(within(form).getByRole('button', { name: 'Guardar fuente' })); });
    expect(bodyOf(calls('POST', 'verification-sources/')[0][1])).toEqual({
      name: 'Bloqueo por serie', url: 'https://serie.example', identifier: 'serial', checks: ['activation_lock'], instructions: '',
    });
    expect(await screen.findByRole('link', { name: /Bloqueo por serie/ })).toBeInTheDocument();
  });

  it('desactivar es un PATCH de `is_active`', async () => {
    route({
      'GET policy/': () => reply(200, policy()),
      'GET verification-sources/': () => reply(200, sources()),
      'PATCH verification-sources/3/': () => reply(200, { ...SOURCE, is_active: false }),
    });
    await mount(['sales.tradein.tariff.view', 'sales.tradein.tariff.manage']);
    await screen.findByRole('link', { name: /Fuente oficial/ });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: /^Desactivar/ })); });
    expect(bodyOf(calls('PATCH', 'verification-sources/3/')[0][1])).toEqual({ is_active: false });
    expect(await screen.findByRole('button', { name: /^Reactivar/ })).toBeInTheDocument();
  });
});
