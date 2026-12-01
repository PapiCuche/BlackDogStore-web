import { fireEvent, render, screen } from '@testing-library/react';

import { TradeInStatusView } from '@/app/cotizacion-equipo/[token]/TradeInStatusView';
import { metadata } from '@/app/cotizacion-equipo/[token]/page';

/**
 * TRADE-IN VALUATION PRO · 5c — lo que ve quien escanea el QR de una cotización de recepción.
 *
 * Sin sesión y sin cookies: la página habla con la API pública del token. Dibuja lo que el
 * servidor manda (empresa, número, estado y vigencia) y nada más: ni un importe, ni el equipo,
 * ni un identificador. Un token que no abre nada dice lo mismo, sea cual sea el motivo.
 */

const TOKEN = 'kQ3xV9aZ0bC1dE2fG3hI4jK5lM6nO7pQ8rS9tU0vW1x';

function payload(quote: Record<string, unknown> = {}) {
  return {
    company: { name: 'Taller Uno' },
    quote: {
      number: 'CRE-000007-R2', status: 'valid', status_label: 'Vigente',
      valid_until: '2026-12-01T23:30:00+00:00', valid_until_display: '01/12/2026 18:30',
      ...quote,
    },
  };
}

let requests: { url: string; init: RequestInit }[];
let reply: { status: number; body: unknown } | Error;

beforeEach(() => {
  requests = [];
  reply = { status: 200, body: payload() };
  global.fetch = jest.fn(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    requests.push({ url: String(input), init });
    if (reply instanceof Error) throw reply;
    const { status, body } = reply;
    return { ok: status >= 200 && status < 300, status, json: async () => body } as Response;
  }) as unknown as typeof fetch;
});

test('shows the company, the number, the state and the exact validity the server sends', async () => {
  render(<TradeInStatusView token={TOKEN} />);

  expect(await screen.findByRole('heading', { level: 1, name: /CRE-000007-R2/ })).toBeInTheDocument();
  expect(screen.getByText('Taller Uno')).toBeInTheDocument();
  expect(screen.getByText('Vigente')).toBeInTheDocument();
  const until = screen.getByText('01/12/2026 18:30');
  expect(until.tagName).toBe('TIME');
  expect(until).toHaveAttribute('datetime', '2026-12-01T23:30:00+00:00');
});

test('asks the public route once, without cookies and without caching', async () => {
  render(<TradeInStatusView token={TOKEN} />);
  await screen.findByText('Vigente');

  expect(requests).toHaveLength(1);
  expect(requests[0].url).toBe(`/api/trade-in/status/${TOKEN}/`);
  expect(requests[0].init.credentials).toBe('omit');
  expect(requests[0].init.cache).toBe('no-store');
  expect(requests[0].init.method ?? 'GET').toBe('GET');
});

test('the token is sent encoded: it never reshapes the path', async () => {
  render(<TradeInStatusView token="a/b?c" />);
  await screen.findByText('Vigente');
  expect(requests[0].url).toBe('/api/trade-in/status/a%2Fb%3Fc/');
});

test.each([
  ['expired', 'Vencida', /venció/i],
  ['superseded', 'Reemplazada', /reemplazada por una revisión/i],
  ['accepted', 'Aceptada', /aceptaste/i],
  ['declined', 'No aceptada', /no fue aceptada/i],
])('a %s quote says so and what it means', async (status, label, meaning) => {
  reply = { status: 200, body: payload({ status, status_label: label }) };
  render(<TradeInStatusView token={TOKEN} />);

  expect(await screen.findByText(label)).toBeInTheDocument();
  expect(screen.getByText(meaning)).toBeInTheDocument();
});

test('a valid quote explains it is referential, and draws no amount or identifier', async () => {
  const { container } = render(<TradeInStatusView token={TOKEN} />);
  await screen.findByText('Vigente');

  expect(screen.getByText(/no es un comprobante de pago/i)).toBeInTheDocument();
  expect(container.textContent).not.toMatch(/S\/|PEN|\d+\.\d{2}|IMEI|\*{4}/);
});

test('a token that opens nothing shows one message, whatever the reason', async () => {
  reply = { status: 404, body: { detail: 'No encontrado.' } };
  render(<TradeInStatusView token={TOKEN} />);

  expect(await screen.findByRole('heading', { level: 1, name: 'Esta cotización no está disponible' })).toBeInTheDocument();
  expect(screen.queryByText('No encontrado.')).not.toBeInTheDocument();
});

test.each([
  ['too many requests', { status: 429, body: { detail: 'Solicitud fue regulada.' } }],
  ['a server error', { status: 500, body: null }],
  ['no network', new TypeError('Failed to fetch')],
])('%s is not a missing quote: it asks to try again', async (_name, failure) => {
  reply = failure;
  render(<TradeInStatusView token={TOKEN} />);

  expect(await screen.findByRole('alert')).toHaveTextContent(/inténtalo de nuevo/i);
  expect(screen.queryByText('Esta cotización no está disponible')).not.toBeInTheDocument();
});

test('trying again asks the server again and draws its answer; every state has a page heading', async () => {
  reply = { status: 503, body: null };
  render(<TradeInStatusView token={TOKEN} />);
  expect(await screen.findByRole('alert')).toBeInTheDocument();
  expect(screen.getByRole('heading', { level: 1, name: 'Estado de tu cotización' })).toBeInTheDocument();

  reply = { status: 200, body: payload() };
  fireEvent.click(screen.getByRole('button', { name: 'Volver a intentar' }));
  expect(await screen.findByText('Vigente')).toBeInTheDocument();
  expect(requests).toHaveLength(2);
});

test('a late reply for an earlier token is not drawn over the current one', async () => {
  const pending: ((value: Response) => void)[] = [];
  global.fetch = jest.fn(() => new Promise<Response>((resolve) => { pending.push(resolve); })) as unknown as typeof fetch;
  const ok = (body: unknown) => ({ ok: true, status: 200, json: async () => body } as Response);
  const { rerender } = render(<TradeInStatusView token="primero" />);
  rerender(<TradeInStatusView token="segundo" />);
  expect(pending).toHaveLength(2);

  pending[1](ok(payload()));
  expect(await screen.findByText('Vigente')).toBeInTheDocument();
  pending[0](ok(payload({ status: 'expired', status_label: 'Vencida' })));
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(screen.queryByText('Vencida')).not.toBeInTheDocument();
  expect(screen.getByText('Vigente')).toBeInTheDocument();
});

test('a body that is not the closed list is not drawn', async () => {
  reply = { status: 200, body: { company: { name: 'Taller Uno' } } };
  render(<TradeInStatusView token={TOKEN} />);

  expect(await screen.findByRole('alert')).toHaveTextContent(/inténtalo de nuevo/i);
});

test('the page is never indexed and never hands its address on', () => {
  expect(metadata.robots).toEqual({ index: false, follow: false, nocache: true });
  expect(metadata.referrer).toBe('no-referrer');
});
