import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { FiscalAdministrativeReview } from '@/app/admin/components/FiscalAdministrativeReview';
import { fetchWithAuth } from '@/app/lib/auth';
jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

// SUNAT 1033 (docs/adr-fiscal-1033-review.md): the administrative review is recorded by the MASTER only, with
// the identifier typed, and the panel says plainly that it is not a fiscal acceptance or rejection.

const ok = (body: object, status = 200) => ({ ok: status < 400, status, json: async () => body } as Response);

const document = { id: 7, identifier: 'F001-7', registered_with_other_data: true };

const review = {
  id: 3, sequence: 1, outcome: 'inconclusive', outcome_label: 'No concluyente', accountant_name: 'CPC Ana Pérez',
  accountant_registration: 'Matrícula 123', portal_result: 'La consulta de validez no responde.', notes: '',
  document_status: 'submission_unknown', document_status_label: 'Envío con resultado incierto', corrects: null,
  corrects_sequence: null, reviewed_by: 'master', created_at: '2026-12-03T15:00:00Z',
  evidence: [{ id: 9, mime_type: 'application/pdf', byte_size: 1200, sha256: 'a'.repeat(64) }],
};

const listing = (over: object = {}) => ({
  identifier: 'F001-7', applies: true, can_record: true, can_download_evidence: true,
  notice: 'La revisión administrativa no es una aceptación ni un rechazo ante SUNAT. No cambia el estado del comprobante, no lo reenvía y no libera su número.',
  outcomes: [
    { value: 'other_document', label: 'SUNAT tiene otro comprobante con este número' },
    { value: 'same_document', label: 'SUNAT tiene este mismo comprobante' },
    { value: 'inconclusive', label: 'No concluyente' },
  ],
  summary: { reviewed: true, last_reviewed_at: '2026-12-03T15:00:00Z', last_outcome: 'inconclusive',
    last_outcome_label: 'No concluyente', text: '1033 — revisión administrativa registrada el 03/12/2026: No concluyente' },
  reviews: [review],
  ...over,
});

/** What the server sends to anybody who is not the MASTER (P3): no history, no outcomes, no evidence. */
const summaryOnly = (over: object = {}) => {
  const full: Record<string, unknown> = listing({ can_record: false, can_download_evidence: false });
  delete full.reviews;
  delete full.outcomes;
  return { ...full, ...over };
};

function fill() {
  fireEvent.click(screen.getByLabelText('SUNAT tiene otro comprobante con este número'));
  fireEvent.change(screen.getByLabelText('Contador (nombre)'), { target: { value: 'CPC Ana Pérez' } });
  fireEvent.change(screen.getByLabelText(/Qué se verificó en el portal de SUNAT/),
    { target: { value: 'Figura con otro importe.' } });
}

beforeEach(() => jest.mocked(fetchWithAuth).mockReset());

it('shows nothing when SUNAT never answered 1033', () => {
  const { container } = render(
    <FiscalAdministrativeReview document={{ ...document, registered_with_other_data: false }} />);
  expect(container).toBeEmptyDOMElement();
  expect(fetchWithAuth).not.toHaveBeenCalled();
});

it('a fiscal viewer sees only the summary of the incident, never the history', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue(ok(summaryOnly()));
  render(<FiscalAdministrativeReview document={document} />);
  expect(await screen.findByTestId('fiscal-review-summary'))
    .toHaveTextContent('1033 — revisión administrativa registrada el 03/12/2026: No concluyente');
  expect(screen.getByText(/no es una aceptación ni un rechazo ante SUNAT/)).toBeInTheDocument();
  expect(screen.queryByText(/CPC Ana Pérez/)).not.toBeInTheDocument();
  expect(screen.queryByText(/Revisión 1/)).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Registrar revisión administrativa (1033)' })).not.toBeInTheDocument();
  expect(screen.queryByRole('button', { name: /Descargar evidencia/ })).not.toBeInTheDocument();
});

it('a fiscal viewer of an unreviewed incident reads that it was not reviewed', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue(ok(summaryOnly({
    summary: { reviewed: false, last_reviewed_at: null, last_outcome: '', last_outcome_label: '',
      text: '1033 — sin revisión administrativa' },
  })));
  render(<FiscalAdministrativeReview document={document} />);
  expect(await screen.findByTestId('fiscal-review-summary')).toHaveTextContent('1033 — sin revisión administrativa');
});

it('the MASTER sees the full history', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue(ok(listing({ can_record: false })));
  render(<FiscalAdministrativeReview document={document} />);
  expect(await screen.findByText('No concluyente')).toBeInTheDocument();
  expect(screen.getByText(/CPC Ana Pérez/)).toBeInTheDocument();
  expect(screen.getByText('La consulta de validez no responde.')).toBeInTheDocument();
  expect(screen.queryByTestId('fiscal-review-summary')).not.toBeInTheDocument();
});

it('offers the action to the MASTER only when the server says so', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue(ok(listing()));
  render(<FiscalAdministrativeReview document={document} />);
  expect(await screen.findByRole('button', { name: 'Registrar revisión administrativa (1033)' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: /Descargar evidencia 1/ })).toBeInTheDocument();
});

it('keeps saving disabled until the exact identifier is typed, then records with FormData', async () => {
  jest.mocked(fetchWithAuth)
    .mockResolvedValueOnce(ok(listing()))
    .mockResolvedValueOnce(ok({ review: { ...review, id: 4, sequence: 2 } }, 201))
    .mockResolvedValueOnce(ok(listing({ reviews: [{ ...review, id: 4, sequence: 2, outcome_label: 'SUNAT tiene otro comprobante con este número' }, review] })));
  render(<FiscalAdministrativeReview document={document} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Registrar revisión administrativa (1033)' }));
  fill();
  const save = screen.getByRole('button', { name: 'Guardar revisión administrativa' });
  const confirm = screen.getByLabelText(/Escribe F001-7 para confirmar/);
  fireEvent.change(confirm, { target: { value: 'F001-' } });
  expect(save).toBeDisabled();
  fireEvent.change(confirm, { target: { value: 'f001-7' } });
  expect(save).toBeDisabled();
  fireEvent.change(confirm, { target: { value: 'F001-7' } });
  expect(save).toBeEnabled();
  fireEvent.click(save);
  await waitFor(() => expect(fetchWithAuth).toHaveBeenCalledTimes(3));
  const [url, init] = jest.mocked(fetchWithAuth).mock.calls[1];
  expect(url).toMatch(/\/admin\/fiscal-documents\/7\/administrative-reviews\/$/);
  expect(init?.method).toBe('POST');
  const body = init?.body as FormData;
  expect(body).toBeInstanceOf(FormData);
  expect(body.get('confirm')).toBe('F001-7');
  expect(body.get('outcome')).toBe('other_document');
  expect(body.get('accountant_name')).toBe('CPC Ana Pérez');
  expect((init?.headers as Record<string, string> | undefined)?.['Content-Type']).toBeUndefined();
  expect(await screen.findByText('Revisión 2')).toBeInTheDocument();
});

it('a correction names the review it corrects', async () => {
  jest.mocked(fetchWithAuth)
    .mockResolvedValueOnce(ok(listing()))
    .mockResolvedValueOnce(ok({ review: { ...review, id: 4, sequence: 2, corrects: 3, corrects_sequence: 1 } }, 201))
    .mockResolvedValueOnce(ok(listing()));
  render(<FiscalAdministrativeReview document={document} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Registrar revisión administrativa (1033)' }));
  fill();
  fireEvent.change(screen.getByLabelText('Corrige a'), { target: { value: '3' } });
  fireEvent.change(screen.getByLabelText(/Escribe F001-7 para confirmar/), { target: { value: 'F001-7' } });
  fireEvent.click(screen.getByRole('button', { name: 'Guardar revisión administrativa' }));
  await waitFor(() => expect(fetchWithAuth).toHaveBeenCalledTimes(3));
  expect((jest.mocked(fetchWithAuth).mock.calls[1][1]?.body as FormData).get('corrects')).toBe('3');
});

it('shows the server refusal and keeps the form', async () => {
  jest.mocked(fetchWithAuth)
    .mockResolvedValueOnce(ok(listing()))
    .mockResolvedValueOnce(ok({ detail: 'Revisa los datos de la revisión.', errors: { portal_result: 'Es obligatorio.' } }, 400));
  render(<FiscalAdministrativeReview document={document} />);
  fireEvent.click(await screen.findByRole('button', { name: 'Registrar revisión administrativa (1033)' }));
  fill();
  fireEvent.change(screen.getByLabelText(/Escribe F001-7 para confirmar/), { target: { value: 'F001-7' } });
  fireEvent.click(screen.getByRole('button', { name: 'Guardar revisión administrativa' }));
  expect(await screen.findByText('Revisa los datos de la revisión.')).toBeInTheDocument();
  expect(screen.getByText('Es obligatorio.')).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Guardar revisión administrativa' })).toBeInTheDocument();
});

it('a document already settled shows its history without the action', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue(ok(listing({ applies: false, can_record: false })));
  // The MASTER, after a CDR that proved our content settled the document.
  render(<FiscalAdministrativeReview document={document} />);
  expect(await screen.findByText('No concluyente')).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'Registrar revisión administrativa (1033)' })).not.toBeInTheDocument();
});
