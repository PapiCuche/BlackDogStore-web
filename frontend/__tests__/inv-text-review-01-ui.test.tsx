/**
 * INV-TEXT-REVIEW-01 · la lista pegada en «Recibir mercadería»: estado escrito por fila (Conflicto, Incompleto, Por
 * confirmar, Reconocido, Listo para registrar), avance «N de M listos», filtro «Sólo incompletos y conflictos», datos
 * comunes de un grupo, la vista previa del Kardex y el equipo vendido que vuelve como devolución.
 *
 * El servidor es un catálogo falso en memoria. Datos ficticios: ni IMEI ni series reales (IMEI «35…» con su dígito de
 * control calculado aquí).
 */
import React from 'react';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { ReceivingWizard, type ReceivingAccess } from '@/app/admin/components/ReceivingWizard';
import { luhnCheckDigit } from '@/app/admin/lib/inventory-text-preview';
import * as receipts from '@/app/admin/lib/inventory-receipts';
import { forgetBranch } from '@/app/admin/lib/last-branch';
import { fetchWithAuth } from '@/app/lib/auth';

const mockRouter = { push: jest.fn(), replace: jest.fn(), refresh: jest.fn(), back: jest.fn(), forward: jest.fn(), prefetch: jest.fn() };
jest.mock('next/navigation', () => ({ usePathname: () => '/admin/inventory/receive', useRouter: () => mockRouter }));
jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/lib/admin', () => ({
  ...jest.requireActual('@/app/lib/admin'),
  fetchAdminProducts: jest.fn(async () => ({ count: 0, page: 1, page_size: 8, results: [] })),
  fetchAdminProductDetail: jest.fn(),
}));
jest.mock('@/app/admin/lib/internal-api', () => ({
  ...jest.requireActual('@/app/admin/lib/internal-api'),
  fetchSuppliers: jest.fn(async () => ({ count: 0, page: 1, page_size: 25, results: [] })),
}));

const send = fetchWithAuth as jest.MockedFunction<typeof fetchWithAuth>;
const reply = (status: number, body: unknown) =>
  ({ ok: status >= 200 && status < 300, status, json: async () => body, headers: new Headers() }) as Response;

const ACCESS: ReceivingAccess = { costs: true, manageProducts: true, viewProducts: true, labels: true, viewInventory: true };
const fakeImei = (n: number) => { const body = `35${String(n).padStart(12, '0')}`; return body + luhnCheckDigit(body); };

const variant = (id: number, name: string) => ({
  product_id: id, name, condition_line: 'used', options: [], is_serialized: true, requires_imei: true, is_active: true,
});
const I13 = variant(13, 'iPhone 13 128 GB Azul Seminuevo');
const I14 = [variant(41, 'iPhone 14 128 GB Negro Seminuevo'), variant(42, 'iPhone 14 128 GB Negro Seminuevo (eSIM)')];

type Body = {
  candidates: { key: string; model: string; capacityGb: number | null; colour: string }[];
  lines: { kind: string; product: number; units: Record<string, unknown>[] }[]; branch: number; document_ref: string;
};
/** What the receipt preview says about the first device: nothing (ok) or «sold». */
let soldFirst = false;

function route(url: string, init?: RequestInit): Response {
  const body = (init?.body ? JSON.parse(String(init.body)) : undefined) as Body;
  if (url.includes('/text-preview/match/')) {
    const matches: Record<string, unknown> = {};
    for (const c of body.candidates) {
      matches[c.key] = c.model === 'iPhone 13' && c.colour === 'azul'
        ? { status: 'exact', reason: '', options: [I13] }
        : c.model === 'iPhone 14' ? { status: 'ambiguous', reason: 'Varias variantes coinciden: elige una.', options: I14 }
          : { status: 'none', reason: 'No existe.', options: [] };
    }
    return reply(200, { matches });
  }
  if (url.includes('/receipts/preview/')) {
    const lines = body.lines.map((l, index) => {
      const sold = soldFirst && index === 0;
      const message = 'Equipo 1: Equipo vendido: registrar como devolución. Ese identificador es de un equipo que la empresa ya vendió.';
      return {
        index, kind: l.kind, product: { id: l.product, name: I13.name, sku: '', is_serialized: true, price: '0.00', condition_line: 'used' },
        status: sold ? 'error' : 'ok', errors: [], warnings: [], will_receive: sold ? 0 : l.units.length, labels: sold ? 0 : l.units.length,
        duplicates: sold ? [message] : [], codes: sold ? ['unit_sold'] : [],
        unit_issues: sold ? [{ unit: 0, field: 'imei', kind: 'duplicate', message, code: 'unit_sold', return_url: '/admin/orders/9' }] : [],
      };
    });
    const ok = lines.every((l) => l.status === 'ok');
    return reply(200, {
      ok, branch: { id: body.branch, name: 'Miraflores' }, supplier: null, document_ref: body.document_ref,
      totals: { lines: lines.length, quantity_units: 0, devices: lines.reduce((n, l) => n + l.will_receive, 0), labels: lines.reduce((n, l) => n + l.labels, 0) },
      lines,
    });
  }
  if (url.includes('/catalog/grades/')) return reply(200, { results: [] });
  if (url.includes('/catalog-proposal/')) return reply(200, { plan: { models: [], options: [], variants: [] }, rows: [], counts: {} });
  return reply(404, { detail: 'no' });
}

async function paste(text: string) {
  const u = userEvent.setup();
  await act(async () => {
    render(<ReceivingWizard access={ACCESS} scope={{ user: 1, company: 7 }} branches={[{ id: 1, name: 'Miraflores' }]} defaultBranch={1} />);
  });
  await u.click(screen.getByRole('button', { name: /Siguiente: artículos/ }));
  await screen.findByRole('heading', { name: '¿Qué llegó?' });
  await u.click(screen.getByRole('button', { name: /^Pegar una lista/ }));
  fireEvent.change(screen.getByLabelText('Texto para reconocer'), { target: { value: text } });
  await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Analizar y preparar' })); });
  await screen.findByText(/Reconocimos/);
  return u;
}

const COMPLETE = (n: number) => ['iPhone 13 128GB azul', 'Bateria 90%', `NS: FAKEUI000${n}`, `IMEI: ${fakeImei(300 + n)}`, 'Costo: 1650'].join('\n');
const MESSAGE = [
  'Hola, te mando lo que llegó hoy',
  COMPLETE(1),
  '',
  'iPhone 13 128GB azul seminuevo sin caja',
  '',
  ['iPhone 14 128GB negro', `NS: FAKEUI0003`, `IMEI: ${fakeImei(303)}`].join('\n'),
].join('\n');

beforeEach(() => {
  window.scrollTo = jest.fn();
  window.history.replaceState(null, '');
  forgetBranch();
  receipts.forgetStashedDraft();
  soldFirst = false;
  mockRouter.push.mockReset();
  send.mockReset().mockImplementation(async (url, init) => route(String(url), init as RequestInit));
});

it('el paso de pegar dice que reconocer un mensaje no es una compra ni una recepción y no cambia el stock', async () => {
  await paste(COMPLETE(1));
  expect(screen.getByText(/no es una orden de compra ni la recepción física/)).toHaveTextContent(/no cambia el stock/);
}, 60_000);

it('cada fila dice su estado con palabras, el avance cuenta los listos y el filtro deja sólo lo que hay que resolver', async () => {
  const u = await paste(MESSAGE);
  // The cost read from the text is «Por confirmar» and does not enter until confirmed (never authoritative by itself).
  await waitFor(() => expect(document.querySelector('[data-review-state="to_confirm"]')).toHaveTextContent('Por confirmar'));
  expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent('0 de 3 listos');
  expect(screen.getByText('Costo S/ 1650 (del texto, por confirmar)')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Nada listo todavía' })).toBeDisabled();
  // «Sólo pendientes» keeps what is to confirm too.
  await u.click(screen.getByLabelText('Sólo pendientes (por confirmar, incompletos y conflictos)'));
  expect(document.querySelectorAll('[data-review-state]')).toHaveLength(3);
  await u.click(screen.getByLabelText('Sólo pendientes (por confirmar, incompletos y conflictos)'));
  await u.click(screen.getByRole('button', { name: 'Confirmar el costo tomado del texto' }));
  await waitFor(() => expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent('1 de 3 listos'));
  expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent(/datos pendientes/);
  const byState = screen.getByRole('list', { name: 'Filas por estado de revisión' });
  expect(byState).toHaveTextContent('Conflicto: 1');
  expect(byState).toHaveTextContent('Incompleto: 1');
  expect(byState).toHaveTextContent('Listo para registrar: 1');

  expect(document.querySelector('[data-review-state="ready"]')).toHaveTextContent('Listo para registrar');
  expect(document.querySelector('[data-review-state="incomplete"]')).toHaveTextContent('Incompleto');
  expect(document.querySelector('[data-review-state="conflict"]')).toHaveTextContent('Conflicto');
  expect(screen.getByText('Falta: serie, IMEI')).toBeInTheDocument();
  expect(screen.getByText(/Varias variantes del catálogo coinciden/)).toBeInTheDocument();

  await u.click(screen.getByLabelText('Sólo pendientes (por confirmar, incompletos y conflictos)'));
  expect(document.querySelector('[data-review-state="ready"]')).toBeNull();
  expect(document.querySelectorAll('[data-review-state]')).toHaveLength(2);
  // Filtering changes nothing: the ready device is still added.
  expect(screen.getByRole('button', { name: 'Agregar 1 equipo listo a la recepción' })).toBeInTheDocument();

  // Choosing the variant ends the conflict: it becomes complete.
  const card = screen.getByLabelText('Variante de iPhone 14 128 GB negro').closest('li')!;
  fireEvent.change(within(card).getByLabelText('Variante de iPhone 14 128 GB negro'), { target: { value: '41' } });
  await u.click(within(card).getByRole('button', { name: 'Usar para 1 equipo' }));
  await waitFor(() => expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent('2 de 3 listos'));
}, 60_000);

it('datos comunes del grupo: un costo para los tres equipos, nunca su serie, IMEI ni batería', async () => {
  const u = await paste('iPhone 13 128GB azul seminuevo x3 bateria 90%');
  await waitFor(() => expect(screen.getAllByText('Asociado automáticamente')).toHaveLength(1));
  await u.click(screen.getByText('Datos comunes para los 3 equipos'));
  const shared = screen.getByRole('group', { name: 'Datos comunes para los 3 equipos' });
  expect(within(shared).queryByLabelText(/IMEI|serie|Batería/i)).toBeNull();
  fireEvent.change(within(shared).getByLabelText('Costo por equipo (S/)'), { target: { value: '1500.00' } });
  await u.click(within(shared).getByRole('button', { name: 'Usar costo para 3 equipos' }));
  expect(screen.getAllByText('Costo S/ 1500.00')).toHaveLength(3);
  expect(screen.getByText(/Costo puesto en 3 equipos/)).toBeInTheDocument();
  // Each device still needs its own serial and IMEI.
  expect(screen.getAllByText('Falta: serie, IMEI')).toHaveLength(3);
}, 60_000);

it('antes de confirmar se ve lo que quedará en el Kardex, calculado de las líneas', async () => {
  const u = await paste([COMPLETE(1), COMPLETE(2).replace('1650', '1700.50')].join('\n\n'));
  await u.click(await screen.findByRole('button', { name: 'Confirmar los 2 costos tomados del texto' }));
  await waitFor(() => expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent('2 de 2 listos'));
  await u.click(screen.getByRole('button', { name: 'Agregar 2 equipos listos a la recepción' }));
  await u.click(screen.getByRole('button', { name: /Siguiente: revisar/ }));
  const kardex = await screen.findByRole('region', { name: 'Vista previa del Kardex' });
  expect(kardex).toHaveTextContent('Se registrarán 2 unidades en 1 movimiento de entrada (uno por artículo) en Miraflores.');
  expect(kardex).toHaveTextContent('iPhone 13 128 GB Azul Seminuevo: 2 equipos · costo S/ 3350.50');
  expect(kardex).toHaveTextContent('Costo total: S/ 3350.50');
  expect(send.mock.calls.filter(([url]) => String(url).includes('/confirm/'))).toHaveLength(0);
}, 60_000);

it('un equipo vendido por la empresa es un conflicto con su camino a la devolución, y no se puede confirmar', async () => {
  soldFirst = true;
  const u = await paste(COMPLETE(1));
  await u.click(await screen.findByRole('button', { name: 'Confirmar el costo tomado del texto' }));
  await waitFor(() => expect(screen.getByLabelText('Avance de la revisión')).toHaveTextContent('1 de 1 listos'));
  await u.click(screen.getByRole('button', { name: 'Agregar 1 equipo listo a la recepción' }));
  await u.click(screen.getByRole('button', { name: /Siguiente: revisar/ }));
  const link = await screen.findByRole('link', { name: /Registrar como devolución/ });
  expect(link).toHaveAttribute('href', '/admin/orders/9');
  const box = link.closest('[role="alert"]')!;
  expect(box).toHaveTextContent('Conflicto');
  expect(box).toHaveTextContent('Equipo vendido: registrar como devolución');
  expect(screen.queryByRole('region', { name: 'Vista previa del Kardex' })).toBeNull();
  expect(screen.getByRole('button', { name: 'Confirmar recepción' })).toBeDisabled();
}, 60_000);
