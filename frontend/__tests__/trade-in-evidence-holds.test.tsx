import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import { INTERNAL_MODULES, isNavigable, sidebarSections, type ModuleAccessContext } from '@/app/admin/lib/internal-modules';

/**
 * TRADE-IN PHOTO RETENTION (owner, 2026-12-07) — «Retención de evidencia».
 *  - the entry and the page open only with `sales.tradein.evidence_hold`, the same capability every endpoint behind
 *    asks (no read-only view: the stricter option); sales, technicians and the default admin never see it;
 *  - the list shows each hold with its kind, reason, who, when and its release;
 *  - placing a hold sends the assessment, the kind and the reason; a refusal (IMEI, e-mail, phone) is said as the
 *    server says it, next to the reason;
 *  - releasing asks for a reason and sends it.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { EvidenceHoldsScreen } = require('@/app/admin/components/trade-in/evidence/EvidenceHoldsScreen');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;
const CAP = 'sales.tradein.evidence_hold';

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
}

const KINDS = [
  { value: 'reception', label: 'Equipo recibido' }, { value: 'dispute', label: 'Caso en disputa' },
  { value: 'legal', label: 'Obligación legal o contractual' }, { value: 'administrative', label: 'Retención administrativa' },
];

function hold(over: Record<string, unknown> = {}) {
  return {
    id: 11, number: 'EVA-000011', status: 'cancelled', status_label: 'Anulada', branch_name: 'Centro',
    device: 'Marca Modelo 128 GB', held: true, kind: 'dispute', kind_label: 'Caso en disputa',
    reason: 'Reclamo por la pantalla', held_by: 'Ana', held_at: '2026-12-07T10:00:00Z', release_reason: '',
    released_by: null, released_at: null, photos_stored: 4, ...over,
  };
}

function path(url: string) {
  return url.split('/admin/trade-in/')[1];
}

function route(handler: (method: string, p: string, init?: RequestInit) => Response) {
  send.mockImplementation(async (url: string, init?: RequestInit) =>
    handler((init?.method ?? 'GET').toUpperCase(), path(url), init));
}

const member = (capabilities: string[]): ModuleAccessContext => ({
  capabilities, legacyRole: 'admin', isPlatformAdmin: false, hasCompanyContext: true,
});

beforeEach(() => send.mockReset());

describe('acceso', () => {
  const entry = () => INTERNAL_MODULES.find((m) => m.id === 'sales.tradein.evidence')!;

  it('una sola entrada, sólo con el permiso explícito y sin puente legacy', () => {
    expect(entry().href).toBe('/admin/trade-in/evidence');
    expect(entry().requiredCapabilities).toEqual([CAP]);
    expect(entry().legacyRoles ?? []).toEqual([]);
    expect(isNavigable(entry(), member([CAP]))).toBe(true);
    for (const caps of [
      ['sales.pos.use', 'sales.quotes.manage', 'sales.orders.view'],
      ['service.manage', 'service.orders.manage'],
      ['sales.tradein.view', 'sales.tradein.value', 'sales.tradein.approve', 'sales.tradein.tariff.manage'],
    ]) {
      expect(isNavigable(entry(), member(caps))).toBe(false);
    }
    expect(isNavigable(entry(), { capabilities: [], legacyRole: 'admin', isPlatformAdmin: false, hasCompanyContext: false }))
      .toBe(false);
    const links = sidebarSections(member([CAP])).flatMap((s) => s.items.flatMap((i) => [i.href, ...i.children.map((c) => c.href)]));
    expect(links).toContain('/admin/trade-in/evidence');
    expect(INTERNAL_MODULES.filter((m) => m.href === '/admin/trade-in/evidence')).toHaveLength(1);
  });

  it('la página pide la misma capacidad que su API', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const source = require('fs').readFileSync(require('path').join(__dirname, '../app/admin/trade-in/evidence/page.tsx'), 'utf8');
    expect(source).toMatch(/<AccessGuard capability="sales\.tradein\.evidence_hold" legacyRoles=\{\[\]\}/);
  });
});

describe('pantalla', () => {
  it('lista las retenciones con su tipo, motivo, quién, cuándo y su liberación', async () => {
    route((method, p) => {
      if (method === 'GET' && p.startsWith('evidence-holds/?state=released')) {
        return reply(200, { count: 1, kinds: KINDS, results: [hold({ held: false, release_reason: 'Reclamo cerrado',
          released_by: 'Luis', released_at: '2026-12-08T10:00:00Z' })] });
      }
      if (method === 'GET' && p.startsWith('evidence-holds/')) return reply(200, { count: 1, kinds: KINDS, results: [hold()] });
      throw new Error(`inesperada ${method} ${p}`);
    });
    render(<EvidenceHoldsScreen />);
    const row = await screen.findByRole('row', { name: /EVA-000011/ });
    expect(within(row).getByText('Caso en disputa')).toBeInTheDocument();
    expect(within(row).getByText('Reclamo por la pantalla')).toBeInTheDocument();
    expect(within(row).getByText(/Ana/)).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Mostrar'), { target: { value: 'released' } });
    const released = await screen.findByRole('row', { name: /Reclamo cerrado/ });
    expect(within(released).getByText(/Luis/)).toBeInTheDocument();
  });

  it('retener envía evaluación, tipo y motivo, y el rechazo del servidor se dice junto al motivo', async () => {
    const posted: unknown[] = [];
    route((method, p, init) => {
      if (method === 'GET') return reply(200, { count: 0, kinds: KINDS, results: [] });
      if (method === 'POST' && p === 'evidence-holds/') {
        const body = JSON.parse(String(init?.body));
        posted.push(body);
        if (String(body.reason).includes('@')) {
          return reply(400, { detail: 'El motivo no lleva correos ni teléfonos: describe el caso, no a la persona.',
            code: 'contact_in_reason', field: 'reason' });
        }
        return reply(201, hold({ number: 'EVA-000012', id: 12 }));
      }
      throw new Error(`inesperada ${method} ${p}`);
    });
    render(<EvidenceHoldsScreen />);
    await screen.findByText(/No hay retenciones/);
    fireEvent.change(screen.getByLabelText('Evaluación'), { target: { value: 'EVA-000012' } });
    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'legal' } });
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'Escribir a persona@ejemplo.invalid' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener evidencia' })); });
    const refusal = await screen.findByText(/no lleva correos ni teléfonos/);
    expect(refusal.closest('[role="alert"]')).not.toBeNull();
    expect(screen.getByLabelText('Motivo')).toHaveAttribute('aria-invalid', 'true');
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'Plazo de garantía del contrato' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener evidencia' })); });
    await screen.findByText(/EVA-000012: evidencia retenida/);
    expect(posted).toEqual([
      { assessment: 'EVA-000012', kind: 'legal', reason: 'Escribir a persona@ejemplo.invalid' },
      { assessment: 'EVA-000012', kind: 'legal', reason: 'Plazo de garantía del contrato' },
    ]);
  });

  it('liberar pide motivo y lo envía', async () => {
    const posted: unknown[] = [];
    route((method, p, init) => {
      if (method === 'GET') return reply(200, { count: 1, kinds: KINDS, results: [hold()] });
      if (method === 'POST' && p === 'evidence-holds/11/release/') {
        posted.push(JSON.parse(String(init?.body)));
        return reply(200, hold({ held: false, release_reason: 'Reclamo cerrado', released_by: 'Ana',
          released_at: '2026-12-08T10:00:00Z' }));
      }
      throw new Error(`inesperada ${method} ${p}`);
    });
    render(<EvidenceHoldsScreen />);
    const row = await screen.findByRole('row', { name: /EVA-000011/ });
    fireEvent.click(within(row).getByRole('button', { name: 'Liberar EVA-000011' }));
    const confirm = screen.getByRole('button', { name: 'Confirmar liberación' });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText('Motivo de la liberación'), { target: { value: 'Reclamo cerrado' } });
    await act(async () => { fireEvent.click(confirm); });
    await waitFor(() => expect(posted).toEqual([{ reason: 'Reclamo cerrado' }]));
    await screen.findByText(/EVA-000011: evidencia liberada/);
  });
});

describe('revisión independiente', () => {
  it('dice cuántas hay cuando la lista se corta', async () => {
    route(() => reply(200, { count: 250, kinds: KINDS, results: [hold()] }));
    render(<EvidenceHoldsScreen />);
    expect(await screen.findByText('Se muestran 1 de 250.')).toBeInTheDocument();
  });

  it('una respuesta tardía de otro filtro no pisa la lista elegida', async () => {
    let lateActive: ((r: Response) => void) | null = null;
    let actives = 0;
    send.mockImplementation((url: string, init?: RequestInit) => {
      const method = (init?.method ?? 'GET').toUpperCase();
      const p = path(url);
      if (method === 'POST') return Promise.resolve(reply(201, hold({ id: 12, number: 'EVA-000012' })));
      if (p.startsWith('evidence-holds/?state=released')) {
        return Promise.resolve(reply(200, { count: 1, kinds: KINDS, results: [hold({ id: 30, number: 'EVA-000030', held: false })] }));
      }
      actives += 1;
      if (actives === 1) return Promise.resolve(reply(200, { count: 0, kinds: KINDS, results: [] }));
      return new Promise<Response>((resolve) => { lateActive = resolve; });
    });
    render(<EvidenceHoldsScreen />);
    await screen.findByText(/No hay retenciones/);
    fireEvent.change(screen.getByLabelText('Evaluación'), { target: { value: 'EVA-000012' } });
    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'dispute' } });
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'Reclamo' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener evidencia' })); });
    fireEvent.change(screen.getByLabelText('Mostrar'), { target: { value: 'released' } });
    await screen.findByRole('row', { name: /EVA-000030/ });
    await act(async () => { lateActive!(reply(200, { count: 1, kinds: KINDS, results: [hold({ id: 99, number: 'EVA-000099' })] })); });
    expect(screen.queryByRole('row', { name: /EVA-000099/ })).toBeNull();
    expect(screen.getByRole('row', { name: /EVA-000030/ })).toBeInTheDocument();
  });

  it('el foco va al motivo de la liberación y vuelve al botón al cancelar', async () => {
    route(() => reply(200, { count: 1, kinds: KINDS, results: [hold()] }));
    render(<EvidenceHoldsScreen />);
    const row = await screen.findByRole('row', { name: /EVA-000011/ });
    fireEvent.click(within(row).getByRole('button', { name: 'Liberar EVA-000011' }));
    expect(screen.getByLabelText('Motivo de la liberación')).toHaveFocus();
    fireEvent.click(screen.getByRole('button', { name: 'Cancelar' }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'Liberar EVA-000011' })).toHaveFocus());
  });

  it('una evaluación que no existe se marca en su campo y el error lo describe', async () => {
    route((method) => (method === 'GET' ? reply(200, { count: 0, kinds: KINDS, results: [] })
      : reply(404, { detail: 'No encontrado.', field: 'assessment', code: 'not_found' })));
    render(<EvidenceHoldsScreen />);
    await screen.findByText(/No hay retenciones/);
    fireEvent.change(screen.getByLabelText('Evaluación'), { target: { value: 'EVA-999999' } });
    fireEvent.change(screen.getByLabelText('Tipo'), { target: { value: 'dispute' } });
    fireEvent.change(screen.getByLabelText('Motivo'), { target: { value: 'Reclamo' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retener evidencia' })); });
    const input = await screen.findByLabelText('Evaluación');
    await waitFor(() => expect(input).toHaveAttribute('aria-invalid', 'true'));
    const described = (input.getAttribute('aria-describedby') ?? '').split(' ').map((id) => document.getElementById(id)?.textContent ?? '');
    expect(described.join(' ')).toMatch(/No encontrado/);
  });
});
