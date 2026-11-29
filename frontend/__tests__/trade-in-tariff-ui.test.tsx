import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN VALUATION PRO · fase 6 — el tarifario de parte de pago en el panel (docs/adr-trade-in-valuation.md §8.1).
 *
 * Lo que se fija:
 *  - la tabla muestra «Pendiente de aprobación» y «Desactivado», y los filtros viajan al servidor;
 *  - gestionar (añadir, importar) sólo se ofrece si el servidor lo dice (`can`), y cada botón de la ficha sale de
 *    sus `actions`: la interfaz no vuelve a decidir los permisos por su cuenta;
 *  - rechazar, desactivar y reactivar piden motivo; el error del servidor (`reason_required`, `own_change`) se lee;
 *  - la carga de Excel: vista previa por filas, no se aplica con errores, y `file_too_large`, `preview_stale` y
 *    `preview_expired` se explican con la salida que tienen (subir el archivo otra vez).
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { TariffWorkspace } = require('@/app/admin/components/trade-in/TariffWorkspace');
const { TariffEntryPanel } = require('@/app/admin/components/trade-in/TariffEntryPanel');
const { TariffImportPanel } = require('@/app/admin/components/trade-in/TariffImportPanel');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: (name: string) => headers[name] ?? null },
    json: async () => body,
    blob: async () => new Blob(['xlsx']),
  } as unknown as Response;
}

type Handler = (init: RequestInit | undefined, url: string) => Response;

/** Answers by «METHOD path» (the path after `/admin/trade-in/`, without the query). */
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

function bodyOf(init: RequestInit | undefined) {
  return JSON.parse(String(init?.body ?? '{}'));
}

function version(over: Record<string, unknown> = {}) {
  return {
    id: 21, number: 1, status: 'approved', status_label: 'Aprobada', currency: 'PEN',
    base_reception_value: '1200.00', refurbishment_cost: '150.00', resale_value: '1900.00', target_margin: '300.00',
    max_reception_value: '1400.00', valid_from: '2026-11-20', valid_until: null, reason: 'Lista inicial',
    source: 'manual', import_id: null, previous_number: null,
    compared_with: { rise_reference: null, latest_approved: null }, approval_reasons: [], approval_kind: 'approver',
    proposed_by: 'Editora', proposed_at: '2026-11-20T10:00:00Z', decided_by: 'Jefe', decided_at: '2026-11-20T11:00:00Z',
    decision_note: '', warnings: [], ...over,
  };
}

const PENDING = version({
  id: 22, number: 2, status: 'pending', status_label: 'Pendiente de aprobación', base_reception_value: '1300.00',
  max_reception_value: '1500.00', decided_by: null, decided_at: null, approval_kind: '',
  approval_reasons: [{ code: 'base_increase', label: 'Sube el valor base de recepción' }],
});

function row(over: Record<string, unknown> = {}) {
  return {
    id: 5, brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '',
    is_active: true, product_model: null, product_model_name: '', current: version(), pending: null,
    updated_at: '2026-11-20T11:00:00Z', ...over,
  };
}

function list(over: Record<string, unknown> = {}) {
  return {
    results: [
      row(),
      row({ id: 6, model_name: 'Modelo Y', pending: PENDING }),
      row({ id: 7, model_name: 'Modelo Z', is_active: false, current: null }),
    ],
    count: 3, page: 1, page_size: 50, pending_count: 1, brands: ['Marca Uno', 'Marca Dos'], today: '2026-11-29',
    can: { manage: true, approve: false }, ...over,
  };
}

const NO_ACTIONS = { propose: false, deactivate: false, reactivate: false, link_model: false, approve: false,
  reject: false, withdraw: false };

function detail(over: Record<string, unknown> = {}) {
  return {
    ...row({ id: 6, model_name: 'Modelo Y', pending: PENDING }),
    deactivated_at: null, deactivated_by: null, deactivation_reason: '', created_by: 'Editora',
    created_at: '2026-11-20T10:00:00Z', versions: [PENDING, version()], today: '2026-11-29',
    actions: { ...NO_ACTIONS, deactivate: true, withdraw: true }, ...over,
  };
}

beforeEach(() => send.mockReset());

describe('la tabla del tarifario', () => {
  it('muestra las insignias de pendiente, desactivado y sin precio', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });

    const pending = (await screen.findByText('Modelo Y')).closest('tr')!;
    expect(within(pending).getByText('Pendiente de aprobación')).toBeInTheDocument();
    const off = screen.getByText('Modelo Z').closest('tr')!;
    expect(within(off).getByText('Desactivado')).toBeInTheDocument();
    expect(within(off).getByText('Sin precio en vigor')).toBeInTheDocument();
    const ok = screen.getByText('Modelo X 12').closest('tr')!;
    expect(within(ok).queryByText('Pendiente de aprobación')).not.toBeInTheDocument();
    expect(within(ok).getByText('S/ 1200.00')).toBeInTheDocument();
    expect(screen.getByText(/1 cambio pendiente de aprobación/)).toBeInTheDocument();
  });

  it('la tabla ancha se desplaza en su propio contenedor', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });
    const table = await screen.findByRole('table', { name: 'Tarifario de parte de pago' });
    expect(table.parentElement?.className).toMatch(/overflow-x-auto/);
  });

  it('añadir e importar sólo se ofrecen si el servidor dice que se puede gestionar', async () => {
    route({ 'GET tariff/': () => reply(200, list({ can: { manage: false, approve: true } })) });
    await act(async () => { render(<TariffWorkspace />); });
    await screen.findByText('Modelo Y');
    expect(screen.queryByRole('button', { name: 'Añadir equipo' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Importar Excel' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Exportar a Excel' })).toBeInTheDocument();
  });

  it('con gestión, aparecen añadir e importar', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });
    await screen.findByText('Modelo Y');
    expect(screen.getByRole('button', { name: 'Añadir equipo' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Importar Excel' })).toBeInTheDocument();
  });

  it('los filtros los aplica el servidor: estado, pendientes, marca y búsqueda', async () => {
    route({ 'GET tariff/': () => reply(200, list()) });
    await act(async () => { render(<TariffWorkspace />); });
    await screen.findByText('Modelo Y');

    fireEvent.change(screen.getByLabelText('Estado'), { target: { value: 'all' } });
    fireEvent.click(screen.getByLabelText('Sólo con cambios pendientes'));
    fireEvent.change(screen.getByLabelText('Marca'), { target: { value: 'Marca Dos' } });
    fireEvent.change(screen.getByLabelText('Buscar'), { target: { value: 'Modelo' } });

    await waitFor(() => {
      const last = calls('GET', 'tariff/').at(-1)![0];
      expect(last).toContain('active=all');
      expect(last).toContain('pending=true');
      expect(last).toContain('brand=Marca+Dos');
      expect(last).toContain('q=Modelo');
    });
  });

  it('exportar descarga el .xlsx con los mismos filtros', async () => {
    const created = jest.fn(() => 'blob:x');
    Object.assign(URL, { createObjectURL: created, revokeObjectURL: jest.fn() });
    route({
      'GET tariff/': () => reply(200, list()),
      'GET tariff/export/': () => reply(200, {}, { 'Content-Disposition': 'attachment; filename="tarifario.xlsx"' }),
    });
    await act(async () => { render(<TariffWorkspace />); });
    await screen.findByText('Modelo Y');
    fireEvent.change(screen.getByLabelText('Estado'), { target: { value: 'false' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Exportar a Excel' })); });

    await waitFor(() => expect(calls('GET', 'tariff/export/')).toHaveLength(1));
    expect(calls('GET', 'tariff/export/')[0][0]).toContain('active=false');
    expect(created).toHaveBeenCalled();
  });

  it('«Ver ficha» abre la ficha del equipo con su historial', async () => {
    route({ 'GET tariff/': () => reply(200, list()), 'GET tariff/6/': () => reply(200, detail()) });
    await act(async () => { render(<TariffWorkspace />); });
    const target = (await screen.findByText('Modelo Y')).closest('tr')!;
    await act(async () => { fireEvent.click(within(target).getByRole('button', { name: /Ver ficha/ })); });

    const history = await screen.findByRole('table', { name: 'Historial de versiones' });
    expect(within(history).getAllByRole('row')).toHaveLength(3);
    expect(within(history).getByText('v2')).toBeInTheDocument();
  });
});

describe('la ficha ofrece sólo lo que el servidor permite', () => {
  async function open(over: Record<string, unknown> = {}, extra: Record<string, Handler> = {}) {
    const onChanged = jest.fn();
    route({ 'GET tariff/6/': () => reply(200, detail(over)), ...extra });
    await act(async () => { render(<TariffEntryPanel entryId={6} onChanged={onChanged} onClose={() => {}} />); });
    await screen.findByRole('heading', { name: /Modelo Y/ });
    return onChanged;
  }

  it('sin approve ni reject: no hay botones de decisión, aunque haya un pendiente', async () => {
    await open();
    expect(screen.getByText('Sube el valor base de recepción')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Aprobar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Rechazar' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retirar' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Proponer precio' })).not.toBeInTheDocument();
  });

  it('con approve y reject: aparecen; rechazar pide un motivo antes de llamar al servidor', async () => {
    const onChanged = await open({ actions: { ...NO_ACTIONS, approve: true, reject: true } }, {
      'POST tariff/versions/22/reject/': () => reply(200, { version: { ...PENDING, status: 'rejected' }, entry: detail({ pending: null }) }),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Rechazar' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar rechazo' })); });
    expect(screen.getByText('Indica por qué se rechaza el cambio.')).toBeInTheDocument();
    expect(calls('POST', 'tariff/versions/22/reject/')).toHaveLength(0);

    fireEvent.change(screen.getByLabelText('Motivo del rechazo'), { target: { value: 'Precio fuera de mercado' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar rechazo' })); });
    expect(bodyOf(calls('POST', 'tariff/versions/22/reject/')[0][1])).toEqual({ note: 'Precio fuera de mercado' });
    expect(onChanged).toHaveBeenCalled();
  });

  it('aprobar un cambio propio sin motivo: se lee el motivo del servidor', async () => {
    await open({ actions: { ...NO_ACTIONS, approve: true } }, {
      'POST tariff/versions/22/approve/': () => reply(400, {
        detail: 'Indica el motivo para aprobar un cambio propio.', code: 'reason_required', field: 'note',
      }),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Aprobar' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar aprobación' })); });
    expect(await screen.findByText('Indica el motivo para aprobar un cambio propio.')).toBeInTheDocument();
    expect(screen.getByLabelText('Nota de la aprobación')).toHaveAttribute('aria-invalid', 'true');
  });

  it('proponer precio manda los importes como texto y avisa si queda pendiente', async () => {
    const onChanged = await open({ pending: null, versions: [version()], actions: { ...NO_ACTIONS, propose: true } }, {
      'POST tariff/6/versions/': () => reply(201, { version: PENDING, entry: detail() }),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Proponer precio' }));
    fireEvent.change(screen.getByLabelText('Valor base de recepción'), { target: { value: '1300' } });
    fireEvent.change(screen.getByLabelText('Valor máximo autorizado'), { target: { value: '1500' } });
    fireEvent.change(screen.getByLabelText('Motivo del cambio'), { target: { value: 'Subió el mercado' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Enviar propuesta' })); });

    const sent = bodyOf(calls('POST', 'tariff/6/versions/')[0][1]);
    expect(sent).toMatchObject({ base_reception_value: '1300', max_reception_value: '1500', reason: 'Subió el mercado' });
    expect(sent).not.toHaveProperty('valid_from');
    expect(await screen.findByText(/Queda pendiente de aprobación/)).toBeInTheDocument();
    expect(onChanged).toHaveBeenCalled();
  });

  it('proponer parte de la vigencia en vigor: un fin de vigencia no se pierde sin querer', async () => {
    await open({ pending: null, current: version({ valid_until: '2026-12-31' }), versions: [version()],
      actions: { ...NO_ACTIONS, propose: true } });
    fireEvent.click(screen.getByRole('button', { name: 'Proponer precio' }));
    expect(screen.getByLabelText('Vigente hasta')).toHaveValue('2026-12-31');
    expect(screen.getByLabelText('Valor base de recepción')).toHaveValue('1200.00');
  });

  it('sin precio en vigor, los estimados internos se dicen del cambio pendiente', async () => {
    await open({ current: null });
    expect(screen.getByText('Reacondicionamiento (interno, del cambio pendiente)')).toBeInTheDocument();
  });

  it('un error con campo marca ese campo', async () => {
    await open({ pending: null, versions: [version()], actions: { ...NO_ACTIONS, propose: true } }, {
      'POST tariff/6/versions/': () => reply(400, {
        detail: 'La vigencia no puede empezar antes de hoy: el tarifario no es retroactivo.', code: 'retroactive',
        field: 'valid_from',
      }),
    });
    fireEvent.click(screen.getByRole('button', { name: 'Proponer precio' }));
    fireEvent.change(screen.getByLabelText('Valor base de recepción'), { target: { value: '1300' } });
    fireEvent.change(screen.getByLabelText('Valor máximo autorizado'), { target: { value: '1500' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Enviar propuesta' })); });
    expect(await screen.findByText(/no es retroactivo/)).toBeInTheDocument();
    expect(screen.getByLabelText('Vigente desde')).toHaveAttribute('aria-invalid', 'true');
  });

  it('desactivar pide motivo y lo manda', async () => {
    await open({}, { 'POST tariff/6/deactivate/': () => reply(200, detail({ is_active: false })) });
    fireEvent.click(screen.getByRole('button', { name: 'Desactivar' }));
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar desactivación' })); });
    expect(calls('POST', 'tariff/6/deactivate/')).toHaveLength(0);
    fireEvent.change(screen.getByLabelText('Motivo de la desactivación'), { target: { value: 'Ya no se recibe' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar desactivación' })); });
    expect(bodyOf(calls('POST', 'tariff/6/deactivate/')[0][1])).toEqual({ reason: 'Ya no se recibe' });
  });

  it('una entrada desactivada sólo se reactiva si el servidor lo dice', async () => {
    await open({ is_active: false, pending: null, actions: { ...NO_ACTIONS } });
    expect(screen.getAllByText('Desactivado').length).toBeGreaterThan(0);
    expect(screen.queryByRole('button', { name: 'Reactivar' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Desactivar' })).not.toBeInTheDocument();
  });
});

describe('importar con vista previa por filas', () => {
  const xlsx = (size = 2048) => new File([new Uint8Array(size)], 'tarifario.xlsx', {
    type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  });

  function batch(over: Record<string, unknown> = {}) {
    return {
      id: 9, status: 'previewed', original_filename: 'tarifario.xlsx', file_sha256: 'abc',
      summary: { create: 1, update: 1, unchanged: 0, error: 0, needs_approval: 2 },
      rows: [
        { row: 2, action: 'create', identity: { brand: 'Marca Uno', model_name: 'Modelo Nuevo', capacity: '64 GB', sim: '', region: '' },
          terms: { base_reception_value: '500.00', max_reception_value: '600.00', valid_from: '' }, reasons: ['new_entry'] },
        { row: 3, action: 'update', identity: { brand: 'Marca Uno', model_name: 'Modelo X 12', capacity: '128 GB', sim: 'eSIM', region: '' },
          terms: { base_reception_value: '1300.00', max_reception_value: '1500.00', valid_from: '2026-12-01' }, reasons: ['base_increase'] },
      ],
      created_at: '2026-11-29T10:00:00Z', created_by: 'Editora', applied_at: null, applied_by: null, ...over,
    };
  }

  async function pick(file: File) {
    await act(async () => {
      fireEvent.change(screen.getByLabelText('Archivo del tarifario (.xlsx)'), { target: { files: [file] } });
    });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Revisar archivo' })); });
  }

  it('un archivo de más de 960 KB no se sube', async () => {
    route({});
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx(960 * 1024 + 1));
    expect(screen.getByRole('alert')).toHaveTextContent('960 KB');
    expect(send).not.toHaveBeenCalled();
  });

  it('un 413 del servidor (`file_too_large`) se explica', async () => {
    route({ 'POST tariff/import/preview/': () => reply(413, {
      detail: 'El archivo pesa más de 960 KB, el límite del tarifario.', code: 'file_too_large',
    }) });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());
    expect(await screen.findByRole('alert')).toHaveTextContent('El archivo pesa más de 960 KB');
  });

  it('un 413 del proxy, sin cuerpo, también se explica', async () => {
    route({ 'POST tariff/import/preview/': () => reply(413, null) });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());
    expect(await screen.findByRole('alert')).toHaveTextContent('960 KB');
  });

  it('la vista previa sube el archivo como FormData y enseña cada fila con su acción', async () => {
    route({ 'POST tariff/import/preview/': () => reply(201, batch()) });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());

    const init = calls('POST', 'tariff/import/preview/')[0][1]!;
    expect(init.body).toBeInstanceOf(FormData);
    expect(init.headers).toBeUndefined();
    const table = await screen.findByRole('table', { name: 'Vista previa de la carga' });
    expect(within(table).getByText('Modelo Nuevo')).toBeInTheDocument();
    expect(within(table).getByText('Nuevo')).toBeInTheDocument();
    expect(within(table).getByText('Cambio de precio')).toBeInTheDocument();
    expect(within(table).getByText('Primer precio del equipo')).toBeInTheDocument();
    expect(screen.getByText(/2 necesitan aprobación/)).toBeInTheDocument();
  });

  it('con filas con error no se ofrece aplicar', async () => {
    route({ 'POST tariff/import/preview/': () => reply(201, batch({
      summary: { create: 1, update: 0, unchanged: 0, error: 1, needs_approval: 1 },
      rows: [batch().rows[0], { row: 4, action: 'error', error: 'Indica la marca del equipo.', field: 'brand', code: 'required' }],
    })) });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());
    expect(await screen.findByText('Indica la marca del equipo.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Aplicar carga' })).toBeDisabled();
  });

  it('aplicar escribe y resume lo que quedó pendiente', async () => {
    const onApplied = jest.fn();
    route({
      'POST tariff/import/preview/': () => reply(201, batch()),
      'POST tariff/import/9/apply/': () => reply(200, { import: batch({ status: 'applied' }),
        result: { created: 1, updated: 1, approved_by_policy: 0, pending: 2 } }),
    });
    await act(async () => { render(<TariffImportPanel onApplied={onApplied} />); });
    await pick(xlsx());
    await act(async () => { fireEvent.click(await screen.findByRole('button', { name: 'Aplicar carga' })); });
    expect(await screen.findByText(/1 equipo nuevo, 1 cambio de precio; 2 quedan pendientes de aprobación/)).toBeInTheDocument();
    expect(onApplied).toHaveBeenCalled();
  });

  it.each([
    ['preview_stale', 'El tarifario cambió desde la vista previa (filas 3). No se aplicó nada.', /El tarifario cambió desde la vista previa · no se aplicó nada/],
    ['preview_expired', 'Esta vista previa caducó.', /La vista previa caducó · no se aplicó nada/],
  ])('`%s` ofrece subir el archivo otra vez', async (code, detailText, title) => {
    route({
      'POST tariff/import/preview/': () => reply(201, batch()),
      'POST tariff/import/9/apply/': () => reply(409, { detail: detailText, code }),
    });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());
    await act(async () => { fireEvent.click(await screen.findByRole('button', { name: 'Aplicar carga' })); });
    expect(await screen.findByText(title)).toBeInTheDocument();
    expect(screen.getByText(detailText)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Aplicar carga' })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Subir el archivo otra vez' }));
    expect(screen.queryByRole('table', { name: 'Vista previa de la carga' })).not.toBeInTheDocument();
    expect(screen.getByLabelText('Archivo del tarifario (.xlsx)')).toHaveFocus();
  });

  it('los importes de la vista previa no inventan una moneda', async () => {
    route({ 'POST tariff/import/preview/': () => reply(201, batch()) });
    await act(async () => { render(<TariffImportPanel onApplied={() => {}} />); });
    await pick(xlsx());
    const table = await screen.findByRole('table', { name: 'Vista previa de la carga' });
    expect(within(table).getByText('500.00')).toBeInTheDocument();
    expect(within(table).queryByText(/S\//)).not.toBeInTheDocument();
  });
});
