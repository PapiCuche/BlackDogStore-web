import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { INTERNAL_MODULES, isNavigable, sidebarSections, type ModuleAccessContext } from '@/app/admin/lib/internal-modules';

/**
 * UNIT-HOLD-01 — «Retención de fotos» de un equipo (MEDIA-OPT-01 `UnitEvidenceHold`).
 *  - la ficha del equipo muestra la retención activa (tipo, motivo, quién, cuándo) o «Sin retención»;
 *  - retener y liberar sólo se ofrecen cuando el servidor dice `can_manage`; el motivo es obligatorio y liberar se
 *    confirma; tras cada escritura se vuelve a pedir al servidor (sin estado optimista); su rechazo se dice tal cual;
 *  - la pantalla «Retenciones de fotos de equipos» abre sólo con `inventory.units.evidence_hold`, filtra por estado y
 *    enlaza cada fila con el equipo; nunca muestra el IMEI completo (sólo los 4 últimos dígitos).
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { UnitEvidenceHoldPanel } = require('@/app/admin/components/UnitEvidenceHoldPanel');
const { UnitEvidenceHoldsScreen } = require('@/app/admin/components/UnitEvidenceHoldsScreen');
const { usedUnitLinkUnit } = require('@/app/admin/lib/used-units-access');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;
const CAP = 'inventory.units.evidence_hold';

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
}

const KINDS = [
  { value: 'dispute', label: 'Disputa o reclamo' }, { value: 'legal', label: 'Obligación legal' },
  { value: 'warranty', label: 'Garantía' }, { value: 'administrative', label: 'Retención administrativa' },
];

const DEVICE = {
  id: 7, product_id: 52, product_name: 'Equipo X seminuevo', condition_line: 'used', branch_name: 'Central',
  status: 'sold', status_label: 'Vendido', label_code: 'EQ-0007', imei_last4: '5678',
};

function hold(over: Record<string, unknown> = {}) {
  return {
    id: 3, kind: 'dispute', kind_label: 'Disputa o reclamo', reason: 'Reclamo por la pantalla', active: true,
    placed_by: 'Ana', placed_at: '2026-12-08T10:00:00Z', release_reason: '', released_by: null, released_at: null, ...over,
  };
}

function detail(over: Record<string, unknown> = {}) {
  return { unit: DEVICE, can_manage: true, active: null, results: [], kinds: KINDS, ...over };
}

function path(url: string) {
  return url.split('/api/admin/inventory/')[1];
}

type Call = { method: string; path: string; body: unknown };
let calls: Call[];

function route(handler: (method: string, p: string, body: unknown) => Response) {
  send.mockImplementation(async (url: string, init?: RequestInit) => {
    const method = (init?.method ?? 'GET').toUpperCase();
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, path: path(url), body });
    return handler(method, path(url), body);
  });
}

const gets = () => calls.filter((c) => c.method === 'GET').length;

beforeEach(() => { send.mockReset(); calls = []; });

describe('la ficha del equipo', () => {
  it('quien sólo ve el equipo lee la retención activa, sin retener ni liberar', async () => {
    route(() => reply(200, detail({ can_manage: false, active: hold(), results: [hold()] })));
    render(<UnitEvidenceHoldPanel unitId={7} />);
    expect(await screen.findByText('Reclamo por la pantalla')).toBeInTheDocument();
    expect(screen.getByText(/Retención activa · Disputa o reclamo/)).toBeInTheDocument();
    expect(screen.getByText(/Retenida por Ana/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Liberar retención' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retener fotos' })).toBeNull();
    expect(screen.getByText(/pide el permiso «Retener fotos de un equipo»/)).toBeInTheDocument();
    expect(calls).toEqual([{ method: 'GET', path: 'units/7/evidence-holds/', body: undefined }]);
  });

  it('sin retención y sin permiso sólo dice «Sin retención»', async () => {
    route(() => reply(200, detail({ can_manage: false })));
    render(<UnitEvidenceHoldPanel unitId={7} />);
    expect(await screen.findByText('Sin retención')).toBeInTheDocument();
    expect(screen.queryByLabelText('Motivo de la retención')).toBeNull();
  });

  it('retener pide tipo y motivo, envía ambos y muestra lo que responde el servidor al volver a pedirla', async () => {
    let held = false;
    route((method, p) => {
      if (method === 'POST' && p === 'units/7/evidence-holds/') { held = true; return reply(201, hold()); }
      return reply(200, held ? detail({ active: hold(), results: [hold()] }) : detail());
    });
    render(<UnitEvidenceHoldPanel unitId={7} />);
    expect(await screen.findByText('Sin retención')).toBeInTheDocument();
    const button = screen.getByRole('button', { name: 'Retener fotos' });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Tipo de retención'), { target: { value: 'dispute' } });
    expect(button).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Motivo de la retención'), { target: { value: 'Reclamo por la pantalla' } });
    await act(async () => { fireEvent.click(button); });
    expect(calls.filter((c) => c.method === 'POST')).toEqual([
      { method: 'POST', path: 'units/7/evidence-holds/', body: { kind: 'dispute', reason: 'Reclamo por la pantalla' } },
    ]);
    expect(await screen.findByRole('status')).toHaveTextContent('Fotos retenidas');
    expect(screen.getByText(/Retención activa · Disputa o reclamo/)).toBeInTheDocument();
    expect(gets()).toBe(2);
  });

  it('liberar se confirma con motivo antes de enviarse; cancelar no envía nada', async () => {
    let released = false;
    route((method, p) => {
      if (method === 'POST' && p === 'units/7/evidence-holds/release/') {
        released = true;
        return reply(200, hold({ active: false, released_at: '2026-12-09T10:00:00Z', released_by: 'Luis', release_reason: 'Reclamo cerrado' }));
      }
      const old = hold({ active: false, released_at: '2026-12-09T10:00:00Z', released_by: 'Luis', release_reason: 'Reclamo cerrado' });
      return reply(200, released ? detail({ results: [old] }) : detail({ active: hold(), results: [hold()] }));
    });
    render(<UnitEvidenceHoldPanel unitId={7} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Liberar retención' }));
    expect(screen.getByLabelText('Motivo de la liberación')).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Liberar retención' })).toHaveFocus());
    expect(calls.filter((c) => c.method === 'POST')).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: 'Liberar retención' }));
    const confirm = screen.getByRole('button', { name: 'Confirmar liberación' });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Motivo de la liberación'), { target: { value: 'Reclamo cerrado' } });
    await act(async () => { fireEvent.click(confirm); });
    expect(calls.filter((c) => c.method === 'POST')).toEqual([
      { method: 'POST', path: 'units/7/evidence-holds/release/', body: { reason: 'Reclamo cerrado' } },
    ]);
    expect(await screen.findByText('Sin retención')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Retención liberada');
    expect(screen.getByText('Historial (1)')).toBeInTheDocument();
  });

  it('un rechazo (otra persona ya retuvo) se dice con sus palabras y vuelve a pedir la retención al servidor', async () => {
    // Revisión de #536 (P2-2): con el formulario viejo a la vista, el 409 no se podía resolver sin recargar.
    let posted = false;
    route((method) => {
      if (method === 'POST') { posted = true; return reply(409, { detail: 'El equipo ya tiene una retención activa.' }); }
      return reply(200, posted ? detail({ active: hold({ placed_by: 'Luis' }), results: [hold({ placed_by: 'Luis' })] }) : detail());
    });
    render(<UnitEvidenceHoldPanel unitId={7} />);
    await screen.findByText('Sin retención');
    fireEvent.change(screen.getByLabelText('Tipo de retención'), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText('Motivo de la retención'), { target: { value: 'Oficio' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener fotos' })); });
    expect(await screen.findByRole('alert')).toHaveTextContent('El equipo ya tiene una retención activa.');
    expect(screen.queryByRole('status')).toBeNull();
    expect(await screen.findByText(/Retenida por Luis/)).toBeInTheDocument();
    expect(screen.queryByLabelText('Motivo de la retención')).toBeNull();
    expect(gets()).toBe(2);
  });

  it('liberar lo que otra persona ya liberó también vuelve a pedir la retención', async () => {
    let posted = false;
    route((method) => {
      if (method === 'POST') { posted = true; return reply(409, { detail: 'El equipo no tiene una retención activa.' }); }
      return reply(200, posted ? detail() : detail({ active: hold(), results: [hold()] }));
    });
    render(<UnitEvidenceHoldPanel unitId={7} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Liberar retención' }));
    fireEvent.change(screen.getByLabelText('Motivo de la liberación'), { target: { value: 'Cerrado' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar liberación' })); });
    expect(await screen.findByText('Sin retención')).toBeInTheDocument();
    expect(screen.getByRole('alert')).toHaveTextContent('El equipo no tiene una retención activa.');
    expect(screen.queryByLabelText('Motivo de la liberación')).toBeNull();
  });

  it('si después de retener no se puede volver a leer, no dice «retenidas» junto a lo viejo: pide recargar', async () => {
    let posted = false;
    route((method) => {
      if (method === 'POST') { posted = true; return reply(201, hold()); }
      return posted ? reply(500, {}) : reply(200, detail());
    });
    render(<UnitEvidenceHoldPanel unitId={7} />);
    await screen.findByText('Sin retención');
    fireEvent.change(screen.getByLabelText('Tipo de retención'), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText('Motivo de la retención'), { target: { value: 'Oficio' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener fotos' })); });
    expect(await screen.findByRole('alert')).toHaveTextContent(/recarga la página/);
    expect(screen.queryByRole('status')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Retener fotos' })).toBeNull();
  });
});

const member = (capabilities: string[]): ModuleAccessContext => ({
  capabilities, legacyRole: 'admin', isPlatformAdmin: false, hasCompanyContext: true,
});

describe('acceso a la pantalla', () => {
  const entry = () => INTERNAL_MODULES.find((m) => m.id === 'inventory.evidence_holds')!;

  it('una sola entrada, sólo con el permiso explícito y sin puente legacy', () => {
    expect(entry().href).toBe('/admin/inventory/evidence-holds');
    expect(entry().requiredCapabilities).toEqual([CAP]);
    expect(entry().legacyRoles ?? []).toEqual([]);
    expect(isNavigable(entry(), member([CAP]))).toBe(true);
    for (const caps of [['inventory.view', 'inventory.adjust', 'inventory.units.inspect'], ['sales.tradein.evidence_hold']]) {
      expect(isNavigable(entry(), member(caps))).toBe(false);
    }
    const links = sidebarSections(member([CAP])).flatMap((s) => s.items.flatMap((i) => [i.href, ...i.children.map((c) => c.href)]));
    expect(links).toContain('/admin/inventory/evidence-holds');
    expect(INTERNAL_MODULES.filter((m) => m.href === '/admin/inventory/evidence-holds')).toHaveLength(1);
  });

  it('la página pide la misma capacidad que su API', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const source = require('fs').readFileSync(require('path').join(__dirname, '../app/admin/inventory/evidence-holds/page.tsx'), 'utf8');
    expect(source).toMatch(/<AccessGuard capability="inventory\.units\.evidence_hold" legacyRoles=\{\[\]\}/);
  });
});

describe('la pantalla «Retenciones de fotos de equipos»', () => {
  it('lista cada retención con el equipo (sin IMEI completo), tipo, motivo, quién y cuándo, y enlaza al equipo', async () => {
    route((_method, p) => {
      if (p.startsWith('evidence-holds/?state=released')) {
        return reply(200, { count: 1, kinds: KINDS, results: [{ ...hold({ id: 4, active: false, released_by: 'Luis',
          released_at: '2026-12-09T10:00:00Z', release_reason: 'Reclamo cerrado' }), unit: DEVICE }] });
      }
      return reply(200, { count: 1, kinds: KINDS, results: [{ ...hold(), unit: DEVICE }] });
    });
    render(<UnitEvidenceHoldsScreen canOpenUnits />);
    const row = await screen.findByRole('row', { name: /Equipo X seminuevo/ });
    expect(within(row).getByText(/IMEI …5678/)).toBeInTheDocument();
    expect(within(row).getByText('Disputa o reclamo')).toBeInTheDocument();
    expect(within(row).getByText('Reclamo por la pantalla')).toBeInTheDocument();
    expect(within(row).getByText(/Ana/)).toBeInTheDocument();
    expect(within(row).getByRole('link', { name: /Abrir el equipo/ })).toHaveAttribute('href', '/admin/inventory/used?product=52&unit=7');
    expect(calls[0].path).toBe('evidence-holds/?state=active');
    fireEvent.change(screen.getByLabelText('Mostrar'), { target: { value: 'released' } });
    const released = await screen.findByRole('row', { name: /Reclamo cerrado/ });
    expect(within(released).getByText(/Luis/)).toBeInTheDocument();
  });

  it('dice cuántas hay cuando la lista se corta, y cuando no hay ninguna', async () => {
    route(() => reply(200, { count: 250, kinds: KINDS, results: [{ ...hold(), unit: DEVICE }] }));
    const { unmount } = render(<UnitEvidenceHoldsScreen />);
    expect(await screen.findByText('Se muestran 1 de 250.')).toBeInTheDocument();
    unmount();
    route(() => reply(200, { count: 0, kinds: KINDS, results: [] }));
    render(<UnitEvidenceHoldsScreen />);
    expect(await screen.findByText(/No hay retenciones/)).toBeInTheDocument();
  });

  it('sin acceso a los equipos, el equipo se nombra sin enlace (revisión de #536, P2-6)', async () => {
    route(() => reply(200, { count: 1, kinds: KINDS, results: [{ ...hold(), unit: DEVICE }] }));
    render(<UnitEvidenceHoldsScreen canOpenUnits={false} />);
    const row = await screen.findByRole('row', { name: /Equipo X seminuevo/ });
    expect(within(row).queryByRole('link')).toBeNull();
  });

  it('una retención se libera desde la lista, con motivo y confirmación, aunque su sucursal esté desactivada (P2-4)', async () => {
    let released = false;
    const far = { ...DEVICE, branch_active: false };
    route((method, p) => {
      if (method === 'POST' && p === 'units/7/evidence-holds/release/') { released = true; return reply(200, hold({ active: false })); }
      return reply(200, { count: released ? 0 : 1, kinds: KINDS, results: released ? [] : [{ ...hold(), unit: far }] });
    });
    render(<UnitEvidenceHoldsScreen canOpenUnits />);
    const row = await screen.findByRole('row', { name: /Equipo X seminuevo/ });
    expect(within(row).getByText(/sucursal desactivada/)).toBeInTheDocument();
    fireEvent.click(within(row).getByRole('button', { name: /^Liberar Equipo X seminuevo/ }));
    const confirm = screen.getByRole('button', { name: 'Confirmar liberación' });
    expect(confirm).toBeDisabled();
    expect(calls.filter((c) => c.method === 'POST')).toEqual([]);
    fireEvent.change(screen.getByLabelText('Motivo de la liberación'), { target: { value: 'Sucursal cerrada' } });
    await act(async () => { fireEvent.click(confirm); });
    expect(calls.filter((c) => c.method === 'POST')).toEqual([
      { method: 'POST', path: 'units/7/evidence-holds/release/', body: { reason: 'Sucursal cerrada' } },
    ]);
    expect(await screen.findByText(/No hay retenciones/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Retención liberada');
  });

  it('liberar desde la lista lo que otra persona ya liberó dice el rechazo y vuelve a pedir la lista (revisión de #536, P2-A)', async () => {
    let lists = 0;
    route((method, p) => {
      if (method === 'POST' && p === 'units/7/evidence-holds/release/') {
        return reply(409, { detail: 'El equipo no tiene una retención activa.' });
      }
      lists += 1;
      const row = lists === 1 ? hold() : hold({ active: false, released_by: 'Ana', released_at: '2026-12-09T10:00:00Z', release_reason: 'Resuelto' });
      return reply(200, { count: 1, kinds: KINDS, results: [{ ...row, unit: DEVICE }] });
    });
    render(<UnitEvidenceHoldsScreen canOpenUnits />);
    const row = await screen.findByRole('row', { name: /Equipo X seminuevo/ });
    fireEvent.click(within(row).getByRole('button', { name: /^Liberar Equipo X seminuevo/ }));
    fireEvent.change(screen.getByLabelText('Motivo de la liberación'), { target: { value: 'Cierre' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Confirmar liberación' })); });
    expect(await screen.findByRole('alert')).toHaveTextContent('El equipo no tiene una retención activa.');
    await waitFor(() => expect(lists).toBe(2));
    const fresh = await screen.findByRole('row', { name: /Equipo X seminuevo/ });
    expect(await within(fresh).findByText('Resuelto')).toBeInTheDocument();
    expect(within(fresh).queryByRole('button', { name: /^Liberar/ })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Confirmar liberación' })).toBeNull();
  });

  it('un error del servidor se dice', async () => {
    route(() => reply(403, { detail: 'No tienes permiso para retener las fotos de un equipo.' }));
    render(<UnitEvidenceHoldsScreen />);
    expect(await screen.findByRole('alert')).toHaveTextContent('No tienes permiso para retener las fotos de un equipo.');
  });
});

describe('el enlace al equipo', () => {
  it('«Equipos seminuevos» lee el equipo a abrir de la dirección, sólo si es un número', () => {
    expect(usedUnitLinkUnit('?product=52&unit=7')).toBe('7');
    expect(usedUnitLinkUnit('?unit=abc')).toBe('');
    expect(usedUnitLinkUnit('')).toBe('');
  });
});

describe('dentro de «Equipos seminuevos»', () => {
  const UNIT = {
    id: 7, product_id: 52, product_name: 'Equipo X seminuevo', branch_id: 1, branch_name: 'Central',
    serial_number: 'SER123', imei: null, imei2: null, condition: 'used', condition_label: 'Usado',
    status: 'sold', status_label: 'Vendido', received_at: '2026-10-01T10:00:00Z', sold_at: null, order_id: null,
    notes: '', public_id: 'abc', battery_health: null, cosmetic_grade: null, cosmetic_grade_label: '', public_notes: '',
    sale_price: null, condition_line: 'used', photos: [],
  };

  beforeEach(() => {
    route((_method, p) => {
      if (p.startsWith('units/7/evidence-holds/')) return reply(200, detail({ can_manage: false, active: hold(), results: [hold()] }));
      if (p.startsWith('units/')) return reply(200, { results: [UNIT], count: 1, page: 1, page_size: 25, statuses: [], conditions: [] });
      return reply(200, []);
    });
  });

  it('la ficha del equipo muestra su retención de fotos', async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { UnitListingDialog } = require('@/app/admin/components/UsedUnitsPanel');
    render(<UnitListingDialog unit={UNIT} grades={[]} canEdit={false} canManagePrice={false} canSeeCost={false}
      onClose={() => {}} onSaved={() => {}} />);
    const section = await screen.findByRole('region', { name: 'Retención de fotos' });
    expect(await within(section).findByText('Reclamo por la pantalla')).toBeInTheDocument();
  });

  it('si el equipo enlazado no está en la primera página, se pide y se abre su ficha (P2-3)', async () => {
    const other = { ...UNIT, id: 9, serial_number: 'SER999', product_name: 'Equipo X lejano' };
    route((_method, p) => {
      if (p === 'units/9/') return reply(200, other);
      if (p.startsWith('units/9/evidence-holds/')) return reply(200, detail({ can_manage: false }));
      if (p.startsWith('units/')) return reply(200, { results: [UNIT], count: 60, page: 1, page_size: 25, statuses: [], conditions: [] });
      return reply(200, []);
    });
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { UsedUnitsPanel } = require('@/app/admin/components/UsedUnitsPanel');
    render(<UsedUnitsPanel branch="all" canEdit={false} canSeeCost={false} initialProduct="52" initialUnit="9" />);
    expect(await screen.findByRole('dialog', { name: 'Equipo X lejano' })).toBeInTheDocument();
  });

  it('si el equipo enlazado no se puede abrir, lo dice', async () => {
    route((_method, p) => {
      if (p === 'units/9/') return reply(404, { detail: 'Equipo no encontrado.' });
      if (p.startsWith('units/')) return reply(200, { results: [UNIT], count: 1, page: 1, page_size: 25, statuses: [], conditions: [] });
      return reply(200, []);
    });
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { UsedUnitsPanel } = require('@/app/admin/components/UsedUnitsPanel');
    render(<UsedUnitsPanel branch="all" canEdit={false} canSeeCost={false} initialProduct="52" initialUnit="9" />);
    expect(await screen.findByRole('alert')).toHaveTextContent(/No se pudo abrir el equipo enlazado/);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('el enlace de la pantalla abre la ficha de ese equipo', async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { UsedUnitsPanel } = require('@/app/admin/components/UsedUnitsPanel');
    render(<UsedUnitsPanel branch="all" canEdit={false} canSeeCost={false} initialProduct="52" initialUnit="7" />);
    expect(await screen.findByRole('dialog', { name: 'Equipo X seminuevo' })).toBeInTheDocument();
  });
});
