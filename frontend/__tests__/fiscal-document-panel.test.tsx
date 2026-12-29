import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { FiscalDocumentPanel } from '@/app/admin/components/FiscalDocumentPanel';
import { fetchWithAuth } from '@/app/lib/auth';
jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

beforeEach(() => {
  jest.mocked(fetchWithAuth).mockResolvedValue({ ok: true, status: 200, json: async () => ({
    id: 1, identifier: 'B001-1', status: 'generated', status_label: 'Generado',
    environment_label: 'BETA', currency: 'PEN', total: '100.00', has_xml: false,
    can_submit: true, can_retry: false, can_download_pdf: false,
  }) } as Response);
});

it('offers signing a generated boleta before submission', async () => {
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue />);
  expect(await screen.findByRole('button', { name: 'Firmar comprobante' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
});

it('keeps a read-only operator from seeing issuance actions', async () => {
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue={false} />);
  await screen.findByText('B001-1');
  expect(screen.queryByRole('button', { name: 'Firmar comprobante' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
});

it('renders a boleta for an operator who can only consult it', async () => {
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue={false} />);
  expect(await screen.findByText('B001-1')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Firmar comprobante' })).not.toBeInTheDocument();
});

it('does not offer individual submission for a signed boleta', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue({ ok: true, status: 200, json: async () => ({
    id: 1, identifier: 'B001-1', status: 'signed', status_label: 'Firmado',
    environment_label: 'BETA', currency: 'PEN', total: '100.00', has_xml: true,
    can_submit: true, can_retry: true, can_download_pdf: true,
  }) } as Response);
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue />);
  await screen.findByText('B001-1');
  expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Reintentar el mismo comprobante' })).not.toBeInTheDocument();
  expect(screen.getByText(/Resumen Diario/)).toBeInTheDocument();
});

// E2E-01: the first step numbers and signs the document and does not talk to
// SUNAT, so it is «Preparar», never «Emitir»; sending is a separate action that
// needs a signed document.
it.each(['factura', 'boleta'] as const)('offers preparing a %s when there is none yet', async (receiptType) => {
  jest.mocked(fetchWithAuth).mockResolvedValue({
    ok: false, status: 404, json: async () => ({ detail: 'Sin comprobante.' }),
  } as Response);
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType={receiptType} canIssue />);
  expect(await screen.findByRole('button', { name: `Preparar ${receiptType}` })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /emitir/i })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
});

describe('SUNAT C3b · D1 — «Preparar» shows what it would issue and confirms a real emission', () => {
  function context(environment: 'beta' | 'production', extra: Record<string, unknown> = {}) {
    return {
      company: { name: 'Emisora', legal_name: 'Empresa Emisora SAC', tax_id: '20100066603' },
      environment,
      environment_label: environment === 'production' ? 'PRODUCCIÓN' : 'BETA',
      environment_notice: environment === 'production'
        ? 'PRODUCCIÓN: el comprobante es REAL ante SUNAT.' : 'BETA (pruebas de SUNAT): sin validez tributaria.',
      document_type: '01', document_label: 'Factura electrónica', series: 'F001',
      can_issue: true, requires_confirmation: environment === 'production', problems: [], document: null, ...extra,
    };
  }

  function serve(contexts: unknown[], issue: (body: unknown) => { status: number; body: unknown }) {
    const posted: unknown[] = [];
    jest.mocked(fetchWithAuth).mockImplementation(async (url: RequestInfo | URL, init?: RequestInit) => {
      const path = String(url);
      if (path.endsWith('/fiscal-document/context/')) {
        const next = contexts.length > 1 ? contexts.shift() : contexts[0];
        return { ok: true, status: 200, json: async () => next } as Response;
      }
      if (init?.method === 'POST') {
        const body = init.body ? JSON.parse(String(init.body)) : undefined;
        posted.push(body);
        const answer = issue(body);
        return { ok: answer.status < 300, status: answer.status, json: async () => answer.body } as Response;
      }
      return { ok: false, status: 404, json: async () => ({ detail: 'Sin comprobante.' }) } as Response;
    });
    return posted;
  }

  const issued = { id: 7, identifier: 'F001-1', status: 'signed', status_label: 'Firmado', environment_label: 'BETA',
    currency: 'PEN', total: '118.00', has_xml: true, can_submit: false, can_retry: false, can_download_pdf: false };

  it('BETA: shows company, RUC, environment, document and series, says it has no tax validity, sends the environment', async () => {
    const posted = serve([context('beta')], () => ({ status: 201, body: issued }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByText('Empresa Emisora SAC')).toBeInTheDocument();
    expect(screen.getByText('20100066603')).toBeInTheDocument();
    expect(screen.getByText('BETA')).toBeInTheDocument();
    expect(screen.getByText(/Factura electrónica · serie F001/)).toBeInTheDocument();
    expect(screen.getByText(/sin validez tributaria/)).toBeInTheDocument();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preparar factura' }));
    await screen.findByText('F001-1');
    expect(posted).toEqual([{ expected_environment: 'beta' }]);
  });

  it('PRODUCCIÓN: nothing is issued until the real emission is confirmed', async () => {
    const posted = serve([context('production')], () => ({ status: 201, body: { ...issued, environment_label: 'PRODUCCIÓN' } }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByText('PRODUCCIÓN')).toBeInTheDocument();
    const prepare = screen.getByRole('button', { name: 'Preparar factura' });
    expect(prepare).toBeDisabled();
    fireEvent.click(screen.getByRole('checkbox', { name: /Confirmo la emisión REAL ante SUNAT/ }));
    expect(prepare).toBeEnabled();
    fireEvent.click(prepare);
    await screen.findByText('F001-1');
    expect(posted).toEqual([{ expected_environment: 'production', confirm_real_emission: true }]);
  });

  it('a 409 environment_changed issues nothing, reads the context again and asks again', async () => {
    const posted = serve([context('beta'), context('production')], () => ({
      status: 409, body: { detail: 'Cambió', code: 'environment_changed', environment: 'production' } }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    await screen.findByText('BETA');                     // the context is on screen before anything is issued
    fireEvent.click(screen.getByRole('button', { name: 'Preparar factura' }));
    expect(await screen.findByText(/El ambiente de SUNAT cambió y no se emitió nada: ahora es PRODUCCIÓN/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText('PRODUCCIÓN')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Preparar factura' })).toBeDisabled();   // confirm again first
    expect(posted).toHaveLength(1);
  });

  it('a context that cannot issue explains why and offers nothing', async () => {
    serve([context('production', { can_issue: false, series: null, problems: ['No hay una serie de factura activa.'] })],
      () => ({ status: 500, body: {} }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByText('No hay una serie de factura activa.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Preparar factura' })).toBeDisabled();
    expect(screen.queryByRole('checkbox')).not.toBeInTheDocument();
  });
});

it('a document prepared meanwhile by somebody else is shown instead of a dead button', async () => {
  let documentAsks = 0;
  jest.mocked(fetchWithAuth).mockImplementation(async (url: RequestInfo | URL) => {
    const path = String(url);
    if (path.endsWith('/fiscal-document/context/')) {
      return { ok: true, status: 200, json: async () => ({
        company: { name: 'Emisora', legal_name: 'Empresa Emisora SAC', tax_id: '20100066603' }, environment: 'production',
        environment_label: 'PRODUCCIÓN', environment_notice: '', document_type: '01', document_label: 'Factura electrónica',
        series: 'F001', can_issue: false, requires_confirmation: true, problems: [],
        document: { id: 9, identifier: 'F001-4', environment: 'production' } }) } as Response;
    }
    documentAsks += 1;
    return documentAsks === 1
      ? { ok: false, status: 404, json: async () => ({ detail: 'Sin comprobante.' }) } as Response
      : { ok: true, status: 200, json: async () => ({ id: 9, identifier: 'F001-4', status: 'signed', status_label: 'Firmado',
          environment_label: 'PRODUCCIÓN', currency: 'PEN', total: '118.00', has_xml: true, can_submit: false,
          can_retry: false, can_download_pdf: false }) } as Response;
  });
  render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
  expect(await screen.findByText('F001-4')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Preparar factura' })).not.toBeInTheDocument();
});

// G5 (review of #467): an uncertain send is never sent again; the only way out is
// asking SUNAT for its CDR. The panel offers exactly that, and nothing else.
describe('an uncertain send', () => {
  const uncertain = {
    id: 7, identifier: 'F001-7', status: 'submission_unknown', status_label: 'Envío con resultado incierto',
    environment_label: 'BETA', currency: 'PEN', total: '118.00', has_xml: true,
    can_submit: false, can_retry: false, can_download_pdf: true, can_reconcile: true, submission_uncertain: true,
  };
  const ok = (body: object, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

  it('offers consulting the CDR and never a resend', async () => {
    jest.mocked(fetchWithAuth).mockResolvedValue(ok(uncertain));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reintentar el mismo comprobante' })).not.toBeInTheDocument();
    expect(screen.getByText(/pudo haberlo recibido/)).toBeInTheDocument();
  });

  it('is not offered to an operator who can only consult', async () => {
    jest.mocked(fetchWithAuth).mockResolvedValue(ok(uncertain));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue={false} />);
    await screen.findByText('F001-7');
    expect(screen.queryByRole('button', { name: 'Consultar constancia en SUNAT' })).not.toBeInTheDocument();
  });

  it('posts to the reconcile endpoint and shows the verdict', async () => {
    jest.mocked(fetchWithAuth)
      .mockResolvedValueOnce(ok(uncertain))
      .mockResolvedValueOnce(ok({ ...uncertain, status: 'accepted', status_label: 'Aceptado por SUNAT',
        can_reconcile: false, submission_uncertain: false, reconcile_action: 'reconciled' }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    fireEvent.click(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText('Aceptado por SUNAT')).toBeInTheDocument();
    expect(jest.mocked(fetchWithAuth)).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/admin\/fiscal-documents\/7\/reconcile\/$/), { method: 'POST' });
    expect(screen.queryByRole('button', { name: 'Consultar constancia en SUNAT' })).not.toBeInTheDocument();
  });

  it('says so when SUNAT has no CDR yet, and keeps the document uncertain', async () => {
    jest.mocked(fetchWithAuth)
      .mockResolvedValueOnce(ok(uncertain))
      .mockResolvedValueOnce(ok({ ...uncertain, reconcile_action: 'not_available' }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    fireEvent.click(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText(/todavía no entrega la constancia/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Consultar constancia en SUNAT' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reintentar el mismo comprobante' })).not.toBeInTheDocument();
  });

  it('says SUNAT refused the SOL credentials when the lookup was not authorised', async () => {
    jest.mocked(fetchWithAuth)
      .mockResolvedValueOnce(ok(uncertain))
      .mockResolvedValueOnce(ok({ ...uncertain, reconcile_action: 'auth_failed' }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    fireEvent.click(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText(/rechazó el usuario o la Clave SOL/)).toBeInTheDocument();
    expect(screen.queryByText(/no se pudo interpretar/)).not.toBeInTheDocument();
  });

  // Re-review of #467, N1/N5: after a 1033 SUNAT holds this number with OTHER data;
  // no verdict is applied by itself and the panel says it needs a person.
  it('warns when SUNAT holds the number with other data, and after a lookup', async () => {
    const elsewhere = { ...uncertain, registered_with_other_data: true };
    // The administrative review (1033) reads its own route; the document answers come in order.
    const answers = [ok(elsewhere), ok({ ...elsewhere, reconcile_action: 'content_unverified' })];
    jest.mocked(fetchWithAuth).mockImplementation(async (url) => String(url).includes('/administrative-reviews/')
      ? ok({ identifier: 'F001-7', applies: true, can_record: false, can_download_evidence: false,
        notice: 'La revisión administrativa no es una aceptación ni un rechazo ante SUNAT.',
        summary: { reviewed: false, last_reviewed_at: null, last_outcome: '', last_outcome_label: '',
          text: '1033 — sin revisión administrativa' } })
      : answers.shift()!);
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByText(/registrado con otros datos/)).toBeInTheDocument();
    expect(await screen.findByText('Revisión administrativa (1033)')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Registrar revisión administrativa (1033)' })).not.toBeInTheDocument();
    expect(screen.getByText('1033 — sin revisión administrativa')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText(/no prueba que corresponda a este comprobante/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Reintentar el mismo comprobante' })).not.toBeInTheDocument();
  });

  it('drops the 1033 warning once a CDR proving our content settled it', async () => {
    jest.mocked(fetchWithAuth).mockResolvedValue(ok({
      ...uncertain, status: 'accepted', status_label: 'Aceptado por SUNAT', can_reconcile: false,
      submission_uncertain: false, registered_with_other_data: true,
    }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    expect(await screen.findByText('Aceptado por SUNAT')).toBeInTheDocument();
    expect(screen.queryByText(/registrado con otros datos/)).not.toBeInTheDocument();
  });

  it('names a conflict with what was already recorded', async () => {
    jest.mocked(fetchWithAuth)
      .mockResolvedValueOnce(ok(uncertain))
      .mockResolvedValueOnce(ok({ ...uncertain, reconcile_action: 'reconciliation_conflict' }));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    fireEvent.click(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText(/distinto del ya registrado/)).toBeInTheDocument();
  });

  it('shows the reason when the consult service is not available', async () => {
    jest.mocked(fetchWithAuth)
      .mockResolvedValueOnce(ok(uncertain))
      .mockResolvedValueOnce(ok({ detail: 'La consulta de CDR no está disponible en BETA.' }, 503));
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    fireEvent.click(await screen.findByRole('button', { name: 'Consultar constancia en SUNAT' }));
    expect(await screen.findByText('La consulta de CDR no está disponible en BETA.')).toBeInTheDocument();
  });
});

// FISCAL-BOLETA-STATE: a boleta stays «Firmado» for ever; the panel says whether its Resumen Diario already
// informed it, with the sentence the backend derives. A factura is sent on its own and shows nothing new.
describe('FISCAL-BOLETA-STATE — the boleta says where it stands at SUNAT', () => {
  function serveBoleta(extra: Record<string, unknown>) {
    jest.mocked(fetchWithAuth).mockResolvedValue({ ok: true, status: 200, json: async () => ({
      id: 1, identifier: 'B001-9', document_type: '03', status: 'signed', status_label: 'Firmado',
      environment_label: 'PRODUCCIÓN', currency: 'PEN', total: '100.00', has_xml: true,
      can_submit: false, can_retry: false, can_download_pdf: true, ...extra,
    }) } as Response);
  }

  it('says a boleta was informed by an accepted summary, in the success tone', async () => {
    serveBoleta({
      daily_summary: { identifier: 'RC-20261205-1', status: 'accepted', status_label: 'Aceptado por SUNAT',
        reference_date: '2026-12-05' },
      sunat_state: 'reported_by_summary', sunat_state_tone: 'ok',
      sunat_state_label: 'Informada a SUNAT (resumen RC-20261205-1 aceptado)',
    });
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue />);
    const state = await screen.findByTestId('fiscal-sunat-state');
    expect(state).toHaveTextContent('Informada a SUNAT (resumen RC-20261205-1 aceptado)');
    expect(state).toHaveAttribute('data-tone', 'ok');
    expect(state.className).toMatch(/success/);
  });

  it('says a signed boleta goes in tonight’s summary and nothing has to be sent by hand', async () => {
    serveBoleta({
      daily_summary: null, sunat_state: 'pending_summary', sunat_state_tone: 'info',
      sunat_state_label: 'Firmada. Se informa a SUNAT en el Resumen Diario automático de esta noche (23:30).',
    });
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue />);
    const state = await screen.findByTestId('fiscal-sunat-state');
    expect(state).toHaveTextContent('de esta noche (23:30)');
    expect(state).toHaveAttribute('data-tone', 'info');
    expect(screen.getByText(/no hace falta enviarlas a mano/)).toBeInTheDocument();
    expect(screen.queryByText(/aún no está disponible en la web/)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Enviar a SUNAT' })).not.toBeInTheDocument();
  });

  it('marks a rejected summary as needing review', async () => {
    serveBoleta({
      daily_summary: { identifier: 'RC-20261205-2', status: 'rejected', status_label: 'Rechazado por SUNAT',
        reference_date: '2026-12-05' },
      sunat_state: 'pending_summary_after_rejection', sunat_state_tone: 'warn',
      sunat_state_label: 'Resumen RC-20261205-2 rechazado — necesita revisión',
    });
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="boleta" canIssue />);
    const state = await screen.findByTestId('fiscal-sunat-state');
    expect(state).toHaveTextContent('necesita revisión');
    expect(state).toHaveAttribute('data-tone', 'warn');
    expect(state.className).toMatch(/warning/);
  });

  it('shows nothing new for a factura', async () => {
    jest.mocked(fetchWithAuth).mockResolvedValue({ ok: true, status: 200, json: async () => ({
      id: 2, identifier: 'F001-3', document_type: '01', status: 'signed', status_label: 'Firmado',
      environment_label: 'PRODUCCIÓN', currency: 'PEN', total: '118.00', has_xml: true,
      can_submit: true, can_retry: false, can_download_pdf: true,
      daily_summary: null, sunat_state: null, sunat_state_label: null, sunat_state_tone: null,
    }) } as Response);
    render(<FiscalDocumentPanel orderId={1} isPaid receiptType="factura" canIssue />);
    await screen.findByText('F001-3');
    expect(screen.queryByTestId('fiscal-sunat-state')).not.toBeInTheDocument();
    expect(screen.queryByText(/Resumen Diario/)).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Enviar a SUNAT' })).toBeInTheDocument();
  });
});
