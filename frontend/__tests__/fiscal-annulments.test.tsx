import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * FISCAL-ANNUL-01 · PR-3 — «Facturación › Anulaciones y ajustes SUNAT».
 *
 * Lo que se fija (docs/adr-fiscal-anulaciones-ajustes.md §9 y las reglas del propietario):
 *  - la pantalla se abre con `sales.fiscal.view`; pedir, consultar y retirar, sólo con `sales.fiscal.annul`;
 *  - el botón nunca dice «Eliminar»: dice «Solicitar anulación o ajuste»;
 *  - antes de confirmar se muestra el mecanismo que eligió el SERVIDOR (baja, nota de crédito o bloqueo con su
 *    motivo), lo que se emitirá, las consecuencias comerciales y lo que NO pasa;
 *  - un bloqueo no tiene botón de confirmar;
 *  - se confirma escribiendo exactamente el número del comprobante;
 *  - la clave de idempotencia se genera en el cliente y se reutiliza en cada reintento;
 *  - nunca se dice «anulado» ni «dado de baja» antes de que SUNAT lo acepte;
 *  - «Consultar en SUNAT» y «Retirar solicitud» aparecen sólo cuando el servidor lo permite.
 */

const mockList = jest.fn();
const mockDetail = jest.fn();
const mockPreview = jest.fn();
const mockCreate = jest.fn();
const mockCheck = jest.fn();
const mockWithdraw = jest.fn();
const mockAttest = jest.fn();
jest.mock('@/app/lib/fiscal-annulments', () => {
  const actual = jest.requireActual('@/app/lib/fiscal-annulments');
  return {
    ...actual,
    fetchAnnulments: (...args: unknown[]) => mockList(...args),
    fetchAnnulment: (...args: unknown[]) => mockDetail(...args),
    previewAnnulment: (...args: unknown[]) => mockPreview(...args),
    createAnnulment: (...args: unknown[]) => mockCreate(...args),
    checkAnnulment: (...args: unknown[]) => mockCheck(...args),
    withdrawAnnulment: (...args: unknown[]) => mockWithdraw(...args),
    attestNotGranted: (...args: unknown[]) => mockAttest(...args),
  };
});

const mockFiscalDocument = jest.fn();
const mockDownload = jest.fn();
jest.mock('@/app/lib/fiscal', () => {
  const actual = jest.requireActual('@/app/lib/fiscal');
  return {
    ...actual,
    fetchFiscalDocument: (...args: unknown[]) => mockFiscalDocument(...args),
    downloadFiscalArtifact: (...args: unknown[]) => mockDownload(...args),
    fetchFiscalIssueContext: jest.fn(),
  };
});

/* eslint-disable @typescript-eslint/no-require-imports */
const {
  ANNULMENT_STATUSES, DecisionChangedError, MECHANISM_LABELS, annulmentArtifactStatusLabel, annulmentStatusLabel,
} = require('@/app/lib/fiscal-annulments');
const { AnnulmentStatusBadge } = require('@/app/admin/components/fiscal-annulments/AnnulmentStatusBadge');
const { AnnulmentRequestDialog } = require('@/app/admin/components/fiscal-annulments/AnnulmentRequestDialog');
const { AnnulmentDetail } = require('@/app/admin/components/fiscal-annulments/AnnulmentDetail');
const { AnnulmentsScreen } = require('@/app/admin/components/fiscal-annulments/AnnulmentsScreen');
const { FiscalDocumentPanel } = require('@/app/admin/components/FiscalDocumentPanel');
/* eslint-enable @typescript-eslint/no-require-imports */

const TARGET = { id: 11, identifier: 'F001-60' };

function preview(overrides: Record<string, unknown> = {}) {
  return {
    document_id: 11, identifier: 'F001-60', environment: 'production', intent: 'anular_operacion',
    mechanism: 'credit_note', rule: 'M8', note_reason_code: '01', blocker_code: '',
    detail: 'No procede la comunicación de baja: fue entregado al cliente (otorgado).',
    emits: 'Nota de crédito motivo 01 por PEN 1180.00 sobre F001-60', void_deadline: '2026-12-10',
    facts: {}, consequences: [
      { code: 'refund', label: 'Reembolso al cliente', detail: 'Se registra aparte.' },
      { code: 'stock', label: 'Stock y Kardex', detail: 'El stock no se mueve automáticamente.' },
    ],
    never: ['No devuelve dinero.', 'No repone stock ni mueve el Kardex.'],
    email_copy: 'Cuando SUNAT la acepte, sale la copia interna por correo (si la empresa la configuró).',
    confirm_with: 'F001-60', matrix_version: '2026-12-05.1',
    ...overrides,
  };
}

function request(overrides: Record<string, unknown> = {}) {
  return {
    id: 5, document_id: 11, identifier: 'F001-60',
    document: {
      id: 11, order_id: 42, identifier: 'F001-60', document_type_label: 'Factura',
      customer_legal_name: 'CLIENTE EJEMPLO SAC', currency: 'PEN', total: '1180.00',
      issued_at: '2026-12-03T15:00:00Z', sunat_state: { code: 'accepted', label: 'Aceptado por SUNAT (con CDR)' },
      has_xml: true, has_cdr: true,
    },
    environment: 'production', intent: 'anular_operacion',
    intent_label: 'Anular la operación (se emitió por error o la venta no se realizó)',
    reason: 'VENTA NO REALIZADA', request_key: 'k-1', mechanism: 'credit_note', mechanism_label: 'Nota de crédito',
    rule: 'M8', note_reason_code: '01', blocker_code: '', blocker_detail: '', intervention_code: '',
    status: 'pendiente_respuesta', status_label: 'Pendiente de respuesta', is_annulled: false,
    sunat_code: '', sunat_message: '',
    artifact: { type: 'credit_note', id: 12, identifier: 'FC01-3', status: 'submitted', status_label: 'Enviado',
                has_xml: true, has_cdr: false },
    actions: { can_check: true, can_withdraw: false },
    requested_by: 'Ana Caja', created_at: '2026-12-04T15:00:00Z', closed_at: null,
    events: [
      { sequence: 1, from: '', to: 'solicitada', by: 'Ana Caja', at: '2026-12-04T15:00:00Z', detail: {} },
      { sequence: 2, from: 'solicitada', to: 'pendiente_respuesta', by: 'Ana Caja', at: '2026-12-04T15:01:00Z',
        detail: {} },
    ],
    ...overrides,
  };
}

beforeEach(() => {
  jest.clearAllMocks();
  mockList.mockResolvedValue({ results: [request()] });
  mockDetail.mockResolvedValue(request());
});

async function fillUntilPreview(intentLabel = /Anular la operación/) {
  fireEvent.click(screen.getByRole('radio', { name: intentLabel }));
  fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: 'VENTA NO REALIZADA' } });
  fireEvent.click(screen.getByRole('button', { name: 'Ver qué se hará' }));
  await waitFor(() => expect(mockPreview).toHaveBeenCalled());
}

// ---------------------------------------------------------------------------------------------------------------

describe('los estados de la solicitud', () => {
  it('cubre los diez estados y nunca dice «anulado» ni «dado de baja» antes de que SUNAT acepte', () => {
    expect(ANNULMENT_STATUSES).toHaveLength(10);
    for (const status of ANNULMENT_STATUSES) {
      for (const mechanism of ['ra', 'rc_void', 'credit_note', 'blocked']) {
        // Aunque llegara `is_annulled` por error: sólo `aceptada` lo dice.
        const label = annulmentStatusLabel({ status, mechanism, is_annulled: status !== 'aceptada' });
        expect(label).toBeTruthy();
        if (status !== 'aceptada') {
          expect(label).not.toMatch(/anulad|dad[oa] de baja/i);
        }
      }
    }
  });

  it('aceptada dice el resultado según el mecanismo', () => {
    expect(annulmentStatusLabel({ status: 'aceptada', mechanism: 'ra', is_annulled: true }))
      .toBe('Dado de baja (SUNAT aceptó)');
    expect(annulmentStatusLabel({ status: 'aceptada', mechanism: 'credit_note', is_annulled: true }))
      .toBe('Anulado por nota de crédito (SUNAT aceptó)');
    expect(annulmentStatusLabel({ status: 'incierta', mechanism: 'ra', is_annulled: false }))
      .toBe('Resultado incierto: se consulta, no se reenvía');
    expect(annulmentStatusLabel({ status: 'pendiente_respuesta', mechanism: 'ra', is_annulled: false }))
      .toBe('Baja solicitada — esperando a SUNAT');
  });

  it('la baja por resumen diario tiene su propio nombre y sus propios textos', () => {
    expect(MECHANISM_LABELS.rc_void).toBe('Baja por resumen diario');
    expect(annulmentStatusLabel({ status: 'pendiente_respuesta', mechanism: 'rc_void', is_annulled: false }))
      .toBe('Baja enviada en resumen diario — esperando a SUNAT');
    expect(annulmentStatusLabel({ status: 'aceptada', mechanism: 'rc_void', is_annulled: true }))
      .toBe('Dada de baja por resumen diario (SUNAT aceptó)');
  });

  it('la marca pinta la misma etiqueta', () => {
    render(<AnnulmentStatusBadge request={{ status: 'pendiente_respuesta', mechanism: 'credit_note', is_annulled: false }} />);
    expect(screen.getByText('Nota enviada — esperando a SUNAT')).toBeInTheDocument();
    expect(screen.queryByText(/anulad/i)).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('«Solicitar anulación o ajuste»', () => {
  it('exige la intención y el motivo antes de pedir la vista previa', async () => {
    mockPreview.mockResolvedValue(preview());
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    expect(screen.getByRole('dialog', { name: /F001-60/ })).toBeInTheDocument();
    const next = screen.getByRole('button', { name: 'Ver qué se hará' });
    expect(next).toBeDisabled();
    fireEvent.click(screen.getByRole('radio', { name: /El cliente devolvió todo/ }));
    expect(next).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: 'ok' } });
    expect(next).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: 'DEVOLVIÓ TODO' } });
    expect(next).toBeEnabled();
    // Sólo las tres intenciones de esta versión.
    expect(screen.getAllByRole('radio')).toHaveLength(3);
    expect(screen.queryByText(/Eliminar/i)).not.toBeInTheDocument();
    fireEvent.click(next);
    await waitFor(() => expect(mockPreview).toHaveBeenCalledWith(11, 'devolucion_total'));
  });

  it('una nota de crédito: muestra el mecanismo, lo que se emitirá, las consecuencias y lo que nunca pasa', async () => {
    mockPreview.mockResolvedValue(preview());
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    const section = await screen.findByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Nota de crédito')).toBeInTheDocument();
    expect(within(section).getByText(/fue entregado al cliente/)).toBeInTheDocument();
    expect(within(section).getByText('Nota de crédito motivo 01 por PEN 1180.00 sobre F001-60')).toBeInTheDocument();
    expect(within(section).getByText('Reembolso al cliente')).toBeInTheDocument();
    expect(within(section).getByText('Stock y Kardex')).toBeInTheDocument();
    expect(within(section).getByText('No devuelve dinero.')).toBeInTheDocument();
    expect(within(section).getByText('No repone stock ni mueve el Kardex.')).toBeInTheDocument();
    expect(screen.getByText(/PRODUCCIÓN — tiene efecto tributario/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Emitir nota de crédito' })).toBeInTheDocument();
  });

  it('una comunicación de baja: el botón dice el verbo exacto', async () => {
    mockPreview.mockResolvedValue(preview({
      mechanism: 'ra', rule: 'M7', note_reason_code: '', detail: '', emits: 'Comunicación de baja de F001-60',
      environment: 'beta',
    }));
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    const section = await screen.findByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Comunicación de baja')).toBeInTheDocument();
    expect(within(section).getByText('Comunicación de baja de F001-60')).toBeInTheDocument();
    expect(screen.getByText(/PRUEBA/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Emitir comunicación de baja' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Emitir nota de crédito' })).not.toBeInTheDocument();
  });

  it('una baja por resumen diario: el mecanismo, el plazo y el verbo exacto', async () => {
    mockPreview.mockResolvedValue(preview({
      identifier: 'B001-9', confirm_with: 'B001-9', mechanism: 'rc_void', rule: 'M15', note_reason_code: '',
      detail: '', emits: 'Resumen diario con B001-9 en condición 3 (baja)', void_deadline: '2026-12-12',
      environment: 'beta',
    }));
    render(<AnnulmentRequestDialog document={{ id: 11, identifier: 'B001-9' }} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    const section = await screen.findByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Baja por resumen diario')).toBeInTheDocument();
    expect(within(section).getByText('Plazo de la baja: hasta el 2026-12-12')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Emitir baja por resumen diario' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /comunicación de baja|nota de crédito/ })).not.toBeInTheDocument();
  });

  it('una nota de crédito de boleta: el mecanismo dice que va por el resumen diario y el botón lo nombra', async () => {
    mockPreview.mockResolvedValue(preview({
      identifier: 'B001-9', confirm_with: 'B001-9', mechanism: 'credit_note', rule: 'M16',
      mechanism_label: 'Nota de crédito de boleta (resumen diario)', via_summary: true, void_deadline: null,
      emits: 'Nota de crédito de boleta (serie BC01) motivo 01 por PEN 118.00 sobre B001-9. Se informa a SUNAT en '
        + 'el resumen diario; no se envía sola.',
    }));
    render(<AnnulmentRequestDialog document={{ id: 11, identifier: 'B001-9' }} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    const section = await screen.findByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Nota de crédito de boleta (resumen diario)')).toBeInTheDocument();
    expect(within(section).getByText(/Se informa a SUNAT en el resumen diario de boletas/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Emitir nota de crédito de boleta' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Emitir nota de crédito' })).not.toBeInTheDocument();
  });

  it('un bloqueo muestra su motivo y no ofrece confirmar', async () => {
    mockPreview.mockResolvedValue(preview({
      mechanism: 'blocked', rule: 'M15', note_reason_code: '', blocker_code: 'boleta_pending', emits: '',
      detail: 'La anulación de una boleta todavía no está disponible. Requiere revisión del contador.',
    }));
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    const section = await screen.findByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Sin ruta automática')).toBeInTheDocument();
    expect(within(section).getByText(/Requiere revisión del contador/)).toBeInTheDocument();
    expect(within(section).getByText('boleta_pending')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Emitir/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Escriba el número del comprobante/)).not.toBeInTheDocument();
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it('se confirma escribiendo exactamente el número del comprobante', async () => {
    mockPreview.mockResolvedValue(preview());
    mockCreate.mockResolvedValue(request());
    const onCreated = jest.fn();
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={onCreated} />);
    await fillUntilPreview();
    const emit = await screen.findByRole('button', { name: 'Emitir nota de crédito' });
    const typed = screen.getByLabelText(/Escriba el número del comprobante/);
    expect(emit).toBeDisabled();
    fireEvent.change(typed, { target: { value: 'F001-6' } });
    expect(emit).toBeDisabled();
    fireEvent.change(typed, { target: { value: 'F001-600' } });
    expect(emit).toBeDisabled();
    fireEvent.change(typed, { target: { value: 'F001-60' } });
    expect(emit).toBeEnabled();
    fireEvent.click(emit);
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(mockCreate).toHaveBeenCalledWith(expect.objectContaining({
      document_id: 11, intent: 'anular_operacion', reason: 'VENTA NO REALIZADA', confirm: 'F001-60',
      // What the person saw: the server decides again and refuses if it differs (review of #512).
      expected: { mechanism: 'credit_note', rule: 'M8', matrix_version: '2026-12-05.1' },
    }));
  });

  it('la clave de idempotencia se genera en el cliente y se reutiliza al reintentar', async () => {
    mockPreview.mockResolvedValue(preview());
    mockCreate.mockRejectedValueOnce(new Error('Sin conexión.')).mockResolvedValueOnce(request());
    const onCreated = jest.fn();
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={onCreated} />);
    await fillUntilPreview();
    fireEvent.change(await screen.findByLabelText(/Escriba el número del comprobante/), { target: { value: 'F001-60' } });
    fireEvent.click(screen.getByRole('button', { name: 'Emitir nota de crédito' }));
    expect(await screen.findByText('Sin conexión.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Emitir nota de crédito' }));
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(mockCreate).toHaveBeenCalledTimes(2);
    const [first, second] = mockCreate.mock.calls.map((call) => call[0].request_key);
    expect(first).toEqual(expect.any(String));
    expect(first.length).toBeGreaterThanOrEqual(16);
    expect(second).toBe(first);
  });

  it('desde la lista, el comprobante se busca por el número de pedido', async () => {
    mockFiscalDocument.mockResolvedValue({ id: 11, identifier: 'F001-60', customer_legal_name: 'CLIENTE EJEMPLO SAC',
      currency: 'PEN', total: '1180.00', status_label: 'Aceptado', environment_label: 'PRODUCCIÓN' });
    mockPreview.mockResolvedValue(preview());
    render(<AnnulmentRequestDialog onClose={jest.fn()} onCreated={jest.fn()} />);
    fireEvent.change(screen.getByLabelText(/Número de pedido/), { target: { value: '42' } });
    fireEvent.click(screen.getByRole('button', { name: 'Buscar comprobante' }));
    await waitFor(() => expect(mockFiscalDocument).toHaveBeenCalledWith(42));
    expect(await screen.findByText('F001-60')).toBeInTheDocument();
    await fillUntilPreview();
    expect(mockPreview).toHaveBeenCalledWith(11, 'anular_operacion');
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('el detalle de una solicitud', () => {
  it('muestra el original, la decisión, el documento enlazado, el historial y la copia por correo', () => {
    render(<AnnulmentDetail request={request()} canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.getByText('CLIENTE EJEMPLO SAC')).toBeInTheDocument();
    expect(screen.getByText('Aceptado por SUNAT (con CDR)')).toBeInTheDocument();
    expect(screen.getByText('FC01-3')).toBeInTheDocument();
    expect(screen.getByText(/Anular la operación/)).toBeInTheDocument();
    expect(screen.getByRole('list', { name: 'Historial' }).querySelectorAll('li')).toHaveLength(2);
    expect(screen.getByText(/correo de copias fiscales de la empresa/)).toBeInTheDocument();
    expect(screen.queryByText(/anulad/i)).not.toBeInTheDocument();
  });

  it('descarga el XML y el CDR por los endpoints fiscales existentes', async () => {
    mockDownload.mockResolvedValue(undefined);
    render(<AnnulmentDetail request={request()} canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'XML de F001-60' }));
    expect(mockDownload).toHaveBeenCalledWith(11, 'xml');
    // One download at a time: the next button is free again once the first ends.
    await waitFor(() => expect(screen.getByRole('button', { name: 'XML de FC01-3' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'XML de FC01-3' }));
    expect(mockDownload).toHaveBeenCalledWith(12, 'xml');
    await waitFor(() => expect(screen.getByRole('button', { name: 'XML de FC01-3' })).toBeEnabled());
    // La nota todavía no tiene constancia: no se ofrece un CDR que no existe.
    expect(screen.queryByRole('button', { name: 'CDR de FC01-3' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'CDR de F001-60' })).toBeInTheDocument();
  });

  it('«Consultar en SUNAT» y «Retirar solicitud» sólo cuando el servidor lo permite y con el permiso', async () => {
    const { rerender } = render(
      <AnnulmentDetail request={request({ actions: { can_check: true, can_withdraw: false } })} canAnnul
        onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.getByRole('button', { name: 'Consultar en SUNAT' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retirar solicitud' })).not.toBeInTheDocument();

    rerender(<AnnulmentDetail request={request({ actions: { can_check: false, can_withdraw: true } })} canAnnul
      onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.queryByRole('button', { name: 'Consultar en SUNAT' })).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retirar solicitud' })).toBeInTheDocument();

    rerender(<AnnulmentDetail request={request({ actions: { can_check: true, can_withdraw: true } })}
      canAnnul={false} onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.queryByRole('button', { name: 'Consultar en SUNAT' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Retirar solicitud' })).not.toBeInTheDocument();
  });

  it('consultar llama al servidor y pinta lo que contesta', async () => {
    mockCheck.mockResolvedValue(request({ status: 'aceptada', is_annulled: true,
      actions: { can_check: false, can_withdraw: false } }));
    const onChanged = jest.fn();
    render(<AnnulmentDetail request={request()} canAnnul onChanged={onChanged} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Consultar en SUNAT' }));
    await waitFor(() => expect(onChanged).toHaveBeenCalledWith(expect.objectContaining({ status: 'aceptada' })));
    expect(mockCheck).toHaveBeenCalledWith(5);
  });

  it('retirar exige un motivo', async () => {
    mockWithdraw.mockResolvedValue(request({ status: 'descartada', actions: { can_check: false, can_withdraw: false } }));
    const onChanged = jest.fn();
    render(<AnnulmentDetail request={request({ status: 'lista_para_envio', actions: { can_check: true, can_withdraw: true } })}
      canAnnul onChanged={onChanged} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: 'Retirar solicitud' }));
    const confirm = screen.getByRole('button', { name: 'Confirmar retiro' });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText(/Motivo del retiro/), { target: { value: 'SE ENTREGÓ, CORRESPONDE NOTA' } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() => expect(mockWithdraw).toHaveBeenCalledWith(5, 'SE ENTREGÓ, CORRESPONDE NOTA'));
    await waitFor(() => expect(onChanged).toHaveBeenCalled());
  });

  it('una baja por resumen diario muestra el resumen, su estado y su ticket, sin descargas de nota', () => {
    render(<AnnulmentDetail request={request({
      document: { ...request().document, identifier: 'B001-9', document_type_label: 'Boleta' },
      identifier: 'B001-9', mechanism: 'rc_void', mechanism_label: '', status: 'pendiente_respuesta',
      artifact: { type: 'rc_void', id: 30, identifier: 'RC-20261205-2', status: 'submitted', status_label: '',
                  ticket: 'T-777', condition_code: '3', has_xml: true, has_cdr: false },
    })} canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.getByRole('heading', { name: 'Resumen diario (baja)' })).toBeInTheDocument();
    expect(screen.getByText('Baja por resumen diario')).toBeInTheDocument();
    expect(screen.getByText('RC-20261205-2')).toBeInTheDocument();
    expect(screen.getByText('Enviado (ticket recibido)')).toBeInTheDocument();
    expect(screen.getByText('T-777')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /de RC-20261205-2/ })).not.toBeInTheDocument();
    expect(screen.queryByText(/Comunicación de baja|Nota de crédito/)).not.toBeInTheDocument();
  });

  it('los estados del resumen se nombran aunque el servidor no mande la etiqueta', () => {
    const summary = (status: string) => ({ type: 'rc_void', status, status_label: '' });
    expect(annulmentArtifactStatusLabel(summary('generated'))).toBe('Generado');
    expect(annulmentArtifactStatusLabel(summary('signed'))).toBe('Firmado');
    expect(annulmentArtifactStatusLabel(summary('submitted'))).toBe('Enviado (ticket recibido)');
    expect(annulmentArtifactStatusLabel(summary('accepted'))).toBe('Aceptado por SUNAT');
    expect(annulmentArtifactStatusLabel(summary('accepted_observed'))).toBe('Aceptado con observaciones');
    expect(annulmentArtifactStatusLabel(summary('rejected'))).toBe('Rechazado por SUNAT');
    expect(annulmentArtifactStatusLabel(summary('submission_error'))).toBe('Error de envío (no transmitido)');
    expect(annulmentArtifactStatusLabel(summary('submission_unknown'))).toBe('Envío con resultado incierto');
    // La etiqueta del servidor manda; un estado desconocido se muestra tal cual.
    expect(annulmentArtifactStatusLabel({ type: 'rc_void', status: 'accepted', status_label: 'Aceptado' })).toBe('Aceptado');
    expect(annulmentArtifactStatusLabel(summary('otro'))).toBe('otro');
  });

  it('la nota de una boleta muestra el resumen diario que la lleva, o que lo espera', () => {
    const boletaNote = (summary: unknown) => request({
      identifier: 'B001-9', mechanism: 'credit_note', mechanism_label: 'Nota de crédito de boleta (resumen diario)',
      status: 'lista_para_envio',
      artifact: { type: 'credit_note', id: 40, identifier: 'BC01-1', status: 'signed', status_label: 'Firmado',
                  has_xml: true, has_cdr: false, summary },
    });
    const { unmount } = render(<AnnulmentDetail request={boletaNote(null)} canAnnul onChanged={jest.fn()}
      onClose={jest.fn()} />);
    expect(screen.getByText('Nota de crédito de boleta (resumen diario)')).toBeInTheDocument();
    expect(screen.getByText(/Espera el resumen diario/)).toBeInTheDocument();
    unmount();
    render(<AnnulmentDetail request={boletaNote({ id: 7, identifier: 'RC-20261206-3', status: 'submitted',
      status_label: 'Enviado (ticket recibido)', ticket: 'T-9' })} canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    const dl = screen.getByText('Resumen diario').closest('div') as HTMLElement;
    expect(within(dl).getByText(/RC-20261206-3/)).toBeInTheDocument();
    expect(within(dl).getByText(/Enviado \(ticket recibido\)/)).toBeInTheDocument();
  });

  it('la nota de una factura no habla de resumen diario', () => {
    render(<AnnulmentDetail request={request()} canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.queryByText('Resumen diario')).not.toBeInTheDocument();
  });

  it('un bloqueo muestra su código y su motivo; una intervención, su código', () => {
    render(<AnnulmentDetail request={request({ mechanism: 'blocked', mechanism_label: 'Sin ruta automática',
      blocker_code: 'already_credited', blocker_detail: 'El comprobante ya tiene la nota de crédito FC01-1.',
      status: 'requiere_intervencion', artifact: null, actions: { can_check: false, can_withdraw: true } })}
      canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.getByText('already_credited')).toBeInTheDocument();
    expect(screen.getByText('El comprobante ya tiene la nota de crédito FC01-1.')).toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('la lista', () => {
  it('pinta estado, mecanismo y el código de intervención; filtra en el servidor', async () => {
    mockList.mockResolvedValue({ results: [
      request(),
      request({ id: 6, identifier: 'F001-61', status: 'requiere_intervencion', intervention_code: 'deadline_passed',
        mechanism: 'ra', mechanism_label: 'Comunicación de baja' }),
    ] });
    render(<AnnulmentsScreen canAnnul />);
    const row = await screen.findByTestId('annulment-row-6');
    expect(within(row).getByText('deadline_passed')).toBeInTheDocument();
    expect(within(row).getByText('Requiere intervención')).toBeInTheDocument();
    expect(within(screen.getByTestId('annulment-row-5')).getByText('Nota enviada — esperando a SUNAT')).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText('Estado'), { target: { value: 'incierta' } });
    await waitFor(() => expect(mockList).toHaveBeenLastCalledWith(expect.objectContaining({ status: 'incierta' })));
    fireEvent.change(screen.getByLabelText('Desde'), { target: { value: '2026-12-01' } });
    await waitFor(() => expect(mockList).toHaveBeenLastCalledWith(expect.objectContaining({ date_from: '2026-12-01' })));
    fireEvent.change(screen.getByLabelText(/Buscar/), { target: { value: 'F001-60' } });
    fireEvent.submit(screen.getByRole('search'));
    await waitFor(() => expect(mockList).toHaveBeenLastCalledWith(expect.objectContaining({ q: 'F001-60' })));
    // Las diez opciones de estado, más «Todos».
    expect(within(screen.getByLabelText('Estado')).getAllByRole('option')).toHaveLength(11);
  });

  it('sin sales.fiscal.annul sólo se consulta: no hay «Solicitar anulación o ajuste»', async () => {
    render(<AnnulmentsScreen canAnnul={false} />);
    await screen.findByTestId('annulment-row-5');
    expect(screen.queryByRole('button', { name: 'Solicitar anulación o ajuste' })).not.toBeInTheDocument();
  });

  it('con sales.fiscal.annul abre el flujo desde la lista', async () => {
    render(<AnnulmentsScreen canAnnul />);
    await screen.findByTestId('annulment-row-5');
    fireEvent.click(screen.getByRole('button', { name: 'Solicitar anulación o ajuste' }));
    expect(screen.getByRole('dialog', { name: /Solicitar anulación o ajuste/ })).toBeInTheDocument();
  });

  it('abre el detalle pedido en la dirección (?id=)', async () => {
    window.history.pushState({}, '', '/admin/sales/fiscal-adjustments?id=5');
    render(<AnnulmentsScreen canAnnul />);
    expect(await screen.findByRole('region', { name: /Solicitud F001-60/ })).toBeInTheDocument();
    expect(mockDetail).toHaveBeenCalledWith(5);
    window.history.pushState({}, '', '/');
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('la entrada desde el pedido (FiscalDocumentPanel)', () => {
  const doc = {
    id: 11, order_id: 42, identifier: 'F001-60', status: 'accepted', status_label: 'Aceptado',
    environment_label: 'PRODUCCIÓN', currency: 'PEN', total: '1180.00', has_xml: true, has_cdr: true,
    can_submit: false, can_retry: false, can_download_pdf: true,
  };

  it('con sales.fiscal.annul ofrece «Solicitar anulación o ajuste» con el comprobante fijado', async () => {
    mockFiscalDocument.mockResolvedValue(doc);
    render(<FiscalDocumentPanel orderId={42} isPaid receiptType="factura" canIssue canAnnul />);
    const open = await screen.findByRole('button', { name: 'Solicitar anulación o ajuste' });
    expect(screen.queryByRole('button', { name: /Eliminar/i })).not.toBeInTheDocument();
    await act(async () => { fireEvent.click(open); });
    const dialog = screen.getByRole('dialog', { name: /F001-60/ });
    expect(within(dialog).queryByLabelText(/Número de pedido/)).not.toBeInTheDocument();
  });

  it('sin sales.fiscal.annul no lo ofrece', async () => {
    mockFiscalDocument.mockResolvedValue(doc);
    render(<FiscalDocumentPanel orderId={42} isPaid receiptType="factura" canIssue />);
    await screen.findByText('F001-60');
    expect(screen.queryByRole('button', { name: 'Solicitar anulación o ajuste' })).not.toBeInTheDocument();
  });

  it('sin comprobante no hay nada que anular', async () => {
    mockFiscalDocument.mockResolvedValue(null);
    render(<FiscalDocumentPanel orderId={42} isPaid receiptType="factura" canIssue={false} canAnnul />);
    await screen.findByText(/todavía no tiene comprobante/);
    expect(screen.queryByRole('button', { name: 'Solicitar anulación o ajuste' })).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('la declaración «no entregado» (atestación)', () => {
  const ATTEST = 'Declarar que el comprobante NO fue entregado al cliente';

  async function openAttestation() {
    mockPreview.mockResolvedValueOnce(preview({ void_if_attested: true, can_attest: true }));
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    expect(await screen.findByText(/procedería la comunicación de baja/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: ATTEST }));
    return screen.getByRole('region', { name: ATTEST });
  }

  it('sólo se ofrece cuando el servidor dice que la baja procedería con ella', async () => {
    mockPreview.mockResolvedValue(preview({ void_if_attested: false }));
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    await screen.findByRole('button', { name: 'Emitir nota de crédito' });
    expect(screen.queryByRole('button', { name: ATTEST })).not.toBeInTheDocument();
  });

  it('es un paso aparte: motivo, aviso de auditoría y confirmación; después se vuelve a pedir la vista previa', async () => {
    mockAttest.mockResolvedValue({ identifier: 'F001-60', not_granted_at: '2026-12-06T15:00:00Z' });
    const step = await openAttestation();
    expect(within(step).getByText(/queda auditada/)).toBeInTheDocument();
    expect(within(step).getByText(/no oculta ninguna evidencia de entrega/)).toBeInTheDocument();
    // While declaring, nothing is emitted.
    expect(screen.queryByRole('button', { name: /^Emitir/ })).not.toBeInTheDocument();
    const confirm = within(step).getByRole('button', { name: 'Declarar no entregado' });
    expect(confirm).toBeDisabled();
    fireEvent.change(within(step).getByLabelText(/Motivo de la declaración/), { target: { value: 'SE EMITIÓ POR ERROR' } });
    expect(confirm).toBeDisabled();
    fireEvent.click(within(step).getByRole('checkbox'));
    expect(confirm).toBeEnabled();

    mockPreview.mockResolvedValueOnce(preview({ mechanism: 'ra', rule: 'M7', note_reason_code: '', detail: '',
      emits: 'Comunicación de baja de F001-60', void_if_attested: false }));
    fireEvent.click(confirm);
    await waitFor(() => expect(mockAttest).toHaveBeenCalledWith(11, 'SE EMITIÓ POR ERROR'));
    expect(await screen.findByRole('button', { name: 'Emitir comunicación de baja' })).toBeInTheDocument();
    expect(mockPreview).toHaveBeenCalledTimes(2);
    expect(mockPreview).toHaveBeenLastCalledWith(11, 'anular_operacion');
    expect(screen.getByText(/Declaración registrada/)).toBeInTheDocument();
  });

  it('si hay evidencia de entrega, el servidor la niega y se dice claramente', async () => {
    mockAttest.mockRejectedValue(new Error(
      'F001-60 tiene evidencia de entrega al cliente registrada: no se puede atestiguar que no se otorgó.'));
    const step = await openAttestation();
    fireEvent.change(within(step).getByLabelText(/Motivo de la declaración/), { target: { value: 'NO SE ENTREGÓ' } });
    fireEvent.click(within(step).getByRole('checkbox'));
    fireEvent.click(within(step).getByRole('button', { name: 'Declarar no entregado' }));
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByText('No se registró la declaración')).toBeInTheDocument();
    expect(within(alert).getByText(/tiene evidencia de entrega al cliente registrada/)).toBeInTheDocument();
    expect(mockPreview).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('button', { name: 'Emitir comunicación de baja' })).not.toBeInTheDocument();
  });

  it('una solicitud detenida por falta de atestación la ofrece en el detalle', async () => {
    mockAttest.mockResolvedValue({ identifier: 'F001-60', not_granted_at: '2026-12-06T15:00:00Z' });
    render(<AnnulmentDetail request={request({ mechanism: 'ra', status: 'requiere_intervencion',
      intervention_code: 'attestation_missing', artifact: null,
      actions: { can_check: false, can_withdraw: false, can_attest: true } })}
      canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: ATTEST }));
    const step = screen.getByRole('region', { name: ATTEST });
    fireEvent.change(within(step).getByLabelText(/Motivo de la declaración/), { target: { value: 'NO SE ENTREGÓ' } });
    fireEvent.click(within(step).getByRole('checkbox'));
    fireEvent.click(within(step).getByRole('button', { name: 'Declarar no entregado' }));
    await waitFor(() => expect(mockAttest).toHaveBeenCalledWith(11, 'NO SE ENTREGÓ'));
    expect(await screen.findByText(/Solicite de nuevo la anulación/)).toBeInTheDocument();
  });

  it('sólo a quien el servidor dice que puede declararla (can_attest)', async () => {
    mockPreview.mockResolvedValue(preview({ void_if_attested: true, can_attest: false }));
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    expect(await screen.findByText(/procedería la comunicación de baja/)).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: ATTEST })).not.toBeInTheDocument();
    expect(screen.getByText(/no tienes el permiso para declararlo/)).toBeInTheDocument();
  });

  it('en el detalle, sin can_attest no se ofrece', () => {
    render(<AnnulmentDetail request={request({ status: 'requiere_intervencion', intervention_code: 'attestation_missing',
      artifact: null, actions: { can_check: false, can_withdraw: false, can_attest: false } })}
      canAnnul onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.queryByRole('button', { name: ATTEST })).not.toBeInTheDocument();
  });

  it('si la nueva vista previa falla tras declararla, no queda nada que confirmar', async () => {
    mockAttest.mockResolvedValue({ identifier: 'F001-60', not_granted_at: '2026-12-06T15:00:00Z' });
    const step = await openAttestation();
    fireEvent.change(within(step).getByLabelText(/Motivo de la declaración/), { target: { value: 'NO SE ENTREGÓ' } });
    fireEvent.click(within(step).getByRole('checkbox'));
    mockPreview.mockRejectedValueOnce(new Error('Sin conexión.'));
    fireEvent.click(within(step).getByRole('button', { name: 'Declarar no entregado' }));
    expect(await screen.findByText('Sin conexión.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Emitir/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/Escriba el número del comprobante/)).not.toBeInTheDocument();
    expect(mockCreate).not.toHaveBeenCalled();
  });

  it('sin sales.fiscal.annul, el detalle no la ofrece', () => {
    render(<AnnulmentDetail request={request({ status: 'requiere_intervencion', intervention_code: 'attestation_missing' })}
      canAnnul={false} onChanged={jest.fn()} onClose={jest.fn()} />);
    expect(screen.queryByRole('button', { name: ATTEST })).not.toBeInTheDocument();
  });
});

// ---------------------------------------------------------------------------------------------------------------

describe('la decisión cambió entre la vista previa y la confirmación (revisión de #512)', () => {
  it('409 decision_changed: muestra el nuevo mecanismo, borra lo escrito y exige confirmar de nuevo', async () => {
    mockPreview.mockResolvedValue(preview({ environment: 'beta' }));
    const fresh = preview({ mechanism: 'ra', rule: 'M7', note_reason_code: '', detail: '', environment: 'beta',
      emits: 'Comunicación de baja de F001-60' });
    mockCreate
      .mockRejectedValueOnce(new DecisionChangedError(
        'La decisión cambió desde la vista previa: ahora corresponde «Comunicación de baja» (regla M7).', fresh))
      .mockResolvedValueOnce(request({ mechanism: 'ra' }));
    const onCreated = jest.fn();
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={onCreated} />);
    await fillUntilPreview();
    fireEvent.change(await screen.findByLabelText(/Escriba el número del comprobante/), { target: { value: 'F001-60' } });
    fireEvent.click(screen.getByRole('button', { name: 'Emitir nota de crédito' }));

    expect(await screen.findByText(/La decisión cambió desde la vista previa/)).toBeInTheDocument();
    const section = screen.getByRole('region', { name: 'Lo que decidió el servidor' });
    expect(within(section).getByText('Comunicación de baja')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Emitir nota de crédito' })).not.toBeInTheDocument();
    const emit = screen.getByRole('button', { name: 'Emitir comunicación de baja' });
    expect(screen.getByLabelText(/Escriba el número del comprobante/)).toHaveValue('');
    expect(emit).toBeDisabled();
    expect(onCreated).not.toHaveBeenCalled();

    fireEvent.change(screen.getByLabelText(/Escriba el número del comprobante/), { target: { value: 'F001-60' } });
    fireEvent.click(emit);
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    expect(mockCreate.mock.calls[1][0].expected).toEqual({ mechanism: 'ra', rule: 'M7', matrix_version: '2026-12-05.1' });
  });

  it('un motivo corregido tras una respuesta perdida es otra solicitud: otra clave', async () => {
    mockPreview.mockResolvedValue(preview());
    mockCreate.mockRejectedValueOnce(new Error('Sin conexión.')).mockResolvedValueOnce(request());
    render(<AnnulmentRequestDialog document={TARGET} onClose={jest.fn()} onCreated={jest.fn()} />);
    await fillUntilPreview();
    fireEvent.change(await screen.findByLabelText(/Escriba el número del comprobante/), { target: { value: 'F001-60' } });
    fireEvent.click(screen.getByRole('button', { name: 'Emitir nota de crédito' }));
    await screen.findByText('Sin conexión.');
    fireEvent.click(screen.getByRole('button', { name: 'Volver' }));
    fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: 'VENTA ANULADA POR EL CLIENTE' } });
    fireEvent.click(screen.getByRole('button', { name: 'Ver qué se hará' }));
    fireEvent.change(await screen.findByLabelText(/Escriba el número del comprobante/), { target: { value: 'F001-60' } });
    fireEvent.click(screen.getByRole('button', { name: 'Emitir nota de crédito' }));
    await waitFor(() => expect(mockCreate).toHaveBeenCalledTimes(2));
    const [first, second] = mockCreate.mock.calls.map((call) => call[0].request_key);
    expect(second).not.toBe(first);
  });
});
