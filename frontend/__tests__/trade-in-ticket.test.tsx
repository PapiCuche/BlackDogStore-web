import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN-TICKET-01 — the trade-in quote's actions after issuing.
 *
 *  1. «Emitir cotización» shows what the automatic ticket did and follows its job briefly (every 2 s, up to 30 s):
 *     «Impreso», «En cola», «Falló — usar Imprimir ticket» or «Sin impresora predeterminada».
 *  2. «Imprimir ticket» and «Descargar PDF A4» stay; the quote, the customer's answer and the printing are separate
 *     groups; there is no «Aprobar recepción» (reception waits for the owner's decisions).
 *  3. Accepting asks for the channel (presencial, WhatsApp, teléfono, correo, otro) and sends it; the detail shows it.
 *  4. «Guardar borrador» on the assessment's review.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('next/navigation', () => ({ useRouter: () => ({ push: jest.fn() }), useParams: () => ({ id: '41' }) }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { QuoteActions } = require('@/app/admin/components/trade-in/quotes/QuoteActions');
const { TradeInQuoteDetail } = require('@/app/admin/components/trade-in/quotes/TradeInQuoteDetail');
const { ReviewStep } = require('@/app/admin/components/trade-in/assessment/ReviewStep');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: { get: () => null },
    json: async () => body,
    blob: async () => new Blob(['pdf']),
  } as unknown as Response;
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

function quote(over: Record<string, unknown> = {}) {
  return {
    id: 41, number: 'CRE-000004', revision: 1, status: 'approved', stored_status: 'approved', status_label: 'Aprobada',
    branch: 1, assessment: 11, device: 'Marca Uno Modelo X 12 128 GB', imei: '•••• 4321', serial: '',
    eligibility: 'eligible', eligibility_label: 'APTO', printable_eligibility: 'eligible', needs_approval: false,
    offered_value: '800.00', currency: 'PEN', issued_at: null, valid_until: null, valid_until_display: '',
    created_at: '2026-11-29T10:00:00Z', computed_value: '800.00', adjustment_reason: '', max_reception_value: '1200.00',
    target_price: null, difference: null, conditions: '', calculation: null, revision_reason: '', source_quote: null,
    approval_kind: 'not_needed', approved_by: null, approved_at: null, issued_by: null, decided_by: null,
    decided_at: null, decision_note: '', decision_channel: '', decision_channel_label: '', created_by: 'Ana',
    revisions: [{ id: 41, revision: 1, status: 'approved' }], public_url: null, latest_print_job: null,
    actions: { approve: false, reject: false, issue: true, decide: false, cancel: true, revise: true }, ...over,
  };
}

const ISSUED = {
  status: 'issued', stored_status: 'issued', status_label: 'Emitida', issued_at: '2026-11-29T11:00:00Z',
  valid_until: '2026-12-03T11:00:00Z', valid_until_display: '03/12/2026 06:00', issued_by: 'Ana',
  actions: { approve: false, reject: false, issue: false, decide: true, cancel: false, revise: true },
};

function job(state: string, over: Record<string, unknown> = {}) {
  return { id: 9, status: state === 'pending' ? 'pending' : state, status_label: '', state, auto: true,
    printer_name: 'Caja 1', created_at: '2026-11-29T11:00:00Z', printed_at: null, ...over };
}

function issuedWith(print: Record<string, unknown>, latest: unknown = null) {
  return { ...quote(ISSUED), latest_print_job: latest, print };
}

beforeEach(() => {
  send.mockReset();
});

afterEach(() => {
  jest.useRealTimers();
});

describe('Emitir cotización: el ticket automático', () => {
  it('sin impresora predeterminada lo dice y deja «Imprimir ticket»', async () => {
    route({ 'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'none', job_id: null, reason: 'no_printer', printer_name: '' })) });
    const onChange = jest.fn();
    const { rerender } = render(<QuoteActions quote={quote()} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' }));
    expect(await screen.findByText('Sin impresora predeterminada')).toBeInTheDocument();
    const issued = onChange.mock.calls[0][0];
    rerender(<QuoteActions quote={issued} onChange={onChange} />);
    expect(screen.getByText('Sin impresora predeterminada')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Imprimir ticket' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Descargar PDF A4' })).toBeInTheDocument();
    expect(calls('GET', 'trade-in/quotes/41/')).toHaveLength(0);
  });

  it('un agente desconectado o una cola caída: «Falló — usar Imprimir ticket»', async () => {
    route({ 'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'failed', job_id: null, reason: 'agent_offline', printer_name: 'Caja 1' })) });
    render(<QuoteActions quote={quote()} onChange={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' }));
    expect(await screen.findByText('Falló — usar Imprimir ticket')).toBeInTheDocument();
  });

  it('en cola: consulta el trabajo cada 2 s hasta que sale impreso', async () => {
    jest.useFakeTimers();
    let polls = 0;
    route({
      'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'pending', job_id: 9, reason: '', printer_name: 'Caja 1' }, job('pending'))),
      'GET trade-in/quotes/41/': () => {
        polls += 1;
        return reply(200, { ...quote(ISSUED), latest_print_job: job(polls >= 2 ? 'printed' : 'pending') });
      },
    });
    render(<QuoteActions quote={quote()} onChange={jest.fn()} />);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' })); });
    expect(await screen.findByText('En cola')).toBeInTheDocument();
    await act(async () => { await jest.advanceTimersByTimeAsync(2000); });
    expect(screen.getByText('En cola')).toBeInTheDocument();
    await act(async () => { await jest.advanceTimersByTimeAsync(2000); });
    expect(screen.getByText('Impreso')).toBeInTheDocument();
    await act(async () => { await jest.advanceTimersByTimeAsync(10000); });
    expect(polls).toBe(2);
  });

  it('un trabajo que falla mientras se sigue lo dice', async () => {
    jest.useFakeTimers();
    route({
      'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'pending', job_id: 9, reason: '', printer_name: 'Caja 1' })),
      'GET trade-in/quotes/41/': () => reply(200, { ...quote(ISSUED), latest_print_job: job('failed') }),
    });
    render(<QuoteActions quote={quote()} onChange={jest.fn()} />);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' })); });
    await act(async () => { await jest.advanceTimersByTimeAsync(2000); });
    expect(screen.getByText('Falló — usar Imprimir ticket')).toBeInTheDocument();
  });

  it('deja de consultar a los 30 s y queda «En cola»', async () => {
    jest.useFakeTimers();
    route({
      'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'pending', job_id: 9, reason: '', printer_name: 'Caja 1' })),
      'GET trade-in/quotes/41/': () => reply(200, { ...quote(ISSUED), latest_print_job: job('pending') }),
    });
    render(<QuoteActions quote={quote()} onChange={jest.fn()} />);
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' })); });
    await act(async () => { await jest.advanceTimersByTimeAsync(60000); });
    expect(calls('GET', 'trade-in/quotes/41/')).toHaveLength(15);
    expect(screen.getByText('En cola')).toBeInTheDocument();
  });

  it('ya impreso al emitir: «Impreso» sin consultar', async () => {
    route({ 'POST trade-in/quotes/41/issue/': () => reply(200, issuedWith({ status: 'printed', job_id: 9, reason: '', printer_name: 'Caja 1' })) });
    render(<QuoteActions quote={quote()} onChange={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Emitir cotización' }));
    expect(await screen.findByText('Impreso')).toBeInTheDocument();
    expect(calls('GET', 'trade-in/quotes/41/')).toHaveLength(0);
  });
});

describe('Acciones separadas', () => {
  it('la cotización, la respuesta del cliente y la impresión son grupos distintos; no hay «Aprobar recepción»', () => {
    route({});
    render(<QuoteActions quote={quote(ISSUED)} onChange={jest.fn()} />);
    const printing = screen.getByRole('group', { name: 'Impresión' });
    expect(within(printing).getByRole('button', { name: 'Imprimir ticket' })).toBeInTheDocument();
    expect(within(printing).getByRole('button', { name: 'Descargar PDF A4' })).toBeInTheDocument();
    expect(within(screen.getByRole('group', { name: 'Respuesta del cliente' })).getByRole('button', { name: 'El cliente acepta' })).toBeInTheDocument();
    expect(within(screen.getByRole('group', { name: 'Cotización' })).getByRole('button', { name: 'Revisar' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /recepción/i })).not.toBeInTheDocument();
  });

  it('la revisión de la evaluación guarda un borrador', () => {
    route({});
    const assessment = {
      id: 11, number: 'EVA-000011', status: 'calculated', status_label: 'Calculada', device: 'Marca Uno', imei: '', serial: '',
      eligibility: 'eligible', eligibility_label: 'APTO', offered_value: '800.00', approved_by: null, calculation: null,
      actions: { edit: true, calculate: true, approve: false, cancel: false, quote: true },
    };
    render(<ReviewStep assessment={assessment} check={null} onCheck={jest.fn()} quote={null} onAssessment={jest.fn()}
      onQuote={jest.fn()} onGoTo={jest.fn()} onExit={jest.fn()} />);
    expect(screen.getByRole('button', { name: 'Guardar borrador' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /recepción/i })).not.toBeInTheDocument();
  });
});

describe('Canal de la respuesta', () => {
  it('aceptar pide el canal y lo envía', async () => {
    route({ 'POST trade-in/quotes/41/accept/': () => reply(200, quote({ ...ISSUED, status: 'accepted', decision_channel: 'whatsapp', decision_channel_label: 'WhatsApp' })) });
    const onChange = jest.fn();
    render(<QuoteActions quote={quote(ISSUED)} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'El cliente acepta' }));
    const channel = screen.getByLabelText('Canal de la respuesta');
    expect(within(channel).getAllByRole('option').map((o) => o.textContent)).toEqual(
      ['Elige el canal', 'Presencial', 'WhatsApp', 'Teléfono', 'Correo', 'Otro']);
    fireEvent.click(screen.getByRole('button', { name: 'Registrar que acepta' }));
    expect(await screen.findByText('Indica el canal.')).toBeInTheDocument();
    expect(calls('POST', 'trade-in/quotes/41/accept/')).toHaveLength(0);
    fireEvent.change(channel, { target: { value: 'whatsapp' } });
    fireEvent.click(screen.getByRole('button', { name: 'Registrar que acepta' }));
    await waitFor(() => expect(onChange).toHaveBeenCalledWith(expect.objectContaining({ status: 'accepted' })));
    expect(JSON.parse(String(calls('POST', 'trade-in/quotes/41/accept/')[0][1]?.body))).toEqual({ decision_channel: 'whatsapp' });
  });

  it('no aceptar admite el canal sin exigirlo', async () => {
    route({ 'POST trade-in/quotes/41/decline/': () => reply(200, quote({ ...ISSUED, status: 'declined' })) });
    const onChange = jest.fn();
    render(<QuoteActions quote={quote(ISSUED)} onChange={onChange} />);
    fireEvent.click(screen.getByRole('button', { name: 'El cliente no acepta' }));
    fireEvent.click(screen.getByRole('button', { name: 'Registrar que no acepta' }));
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    expect(JSON.parse(String(calls('POST', 'trade-in/quotes/41/decline/')[0][1]?.body))).toEqual({});
  });

  it('el detalle muestra el canal registrado', () => {
    route({ 'GET trade-in/assessments/11/questions/': () => reply(200, { results: [] }) });
    render(<TradeInQuoteDetail quote={quote({ ...ISSUED, status: 'accepted', status_label: 'Aceptada', decided_by: 'Ana',
      decision_channel: 'telefono', decision_channel_label: 'Teléfono', actions: { ...ISSUED.actions, decide: false } })} onChange={jest.fn()} />);
    expect(screen.getByText('Canal de la respuesta')).toBeInTheDocument();
    expect(screen.getByText('Teléfono')).toBeInTheDocument();
  });
});
