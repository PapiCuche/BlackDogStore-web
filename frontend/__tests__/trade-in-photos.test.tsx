import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

/**
 * TRADE-IN V2 · slice F — the «Fotografías» step.
 *  - each required shot offers the phone's camera (`capture="environment"`) and a file;
 *  - the photo is reduced on the phone (`prepareTradeInPhoto`) and sent as multipart with its shot;
 *  - thumbnails come from this API (private, staff only), never a public address;
 *  - damage evidence appears when the server requires it; the identification shot stays locked (D6);
 *  - a photo is withdrawn with a reason; without edit nothing is offered; a server refusal is said.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/admin/lib/trade-in-photo-prepare', () => ({ prepareTradeInPhoto: jest.fn(async (file: File) => file) }));

/* eslint-disable @typescript-eslint/no-require-imports */
const { fetchWithAuth } = require('@/app/lib/auth');
const { prepareTradeInPhoto } = require('@/app/admin/lib/trade-in-photo-prepare');
const { PhotosStep } = require('@/app/admin/components/trade-in/assessment/PhotosStep');
/* eslint-enable @typescript-eslint/no-require-imports */

const send = fetchWithAuth as jest.Mock;

function reply(status: number, body: unknown): Response {
  return { ok: status >= 200 && status < 300, status, headers: { get: () => null }, json: async () => body } as unknown as Response;
}

type Handler = (init: RequestInit | undefined, url: string) => Response;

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

const EDIT = { edit: true, calculate: true, approve: false, cancel: true, quote: false };

function assessment(over: Record<string, unknown> = {}) {
  return { id: 11, number: 'EVA-000011', status: 'draft', actions: EDIT, device: 'Equipo', ...over };
}

function photo(over: Record<string, unknown> = {}) {
  return { id: 5, view: 'front', view_label: 'Frente', factor: '', note: '', mime_type: 'image/webp', width: 800,
    height: 600, byte_size: 51234, sha256: 'a'.repeat(64), uploaded_by: 'Ana', uploaded_at: '2026-12-06T10:00:00Z',
    url: '/api/admin/trade-in/assessments/11/photos/5/', ...over };
}

function listing(results: unknown[], missing = ['back', 'edges', 'screen_on'], required = ['front', 'back', 'edges', 'screen_on']) {
  return { results, required: { required, missing }, max_upload_bytes: 983040, max_photos: 12 };
}

beforeEach(() => {
  send.mockReset();
  (prepareTradeInPhoto as jest.Mock).mockClear();
});

describe('«Fotografías»', () => {
  it('cada toma ofrece la cámara del teléfono y un archivo; la miniatura sale de esta API', async () => {
    route({ 'GET assessments/11/photos/': () => reply(200, listing([photo()])) });
    await act(async () => { render(<PhotosStep assessment={assessment()} onContinue={jest.fn()} />); });
    expect(await screen.findByText('Faltan 3 fotos: Posterior, Bordes, Pantalla encendida.')).toBeInTheDocument();
    for (const shot of ['Frente', 'Posterior', 'Bordes', 'Pantalla encendida']) {
      expect(screen.getByLabelText(`Tomar foto: ${shot}`)).toHaveAttribute('capture', 'environment');
      expect(screen.getByLabelText(`Subir archivo: ${shot}`)).not.toHaveAttribute('capture');
    }
    const thumbnail = screen.getByRole('img', { name: 'Frente del equipo' });
    expect(thumbnail).toHaveAttribute('src', '/api/admin/trade-in/assessments/11/photos/5/');
    expect(screen.queryByText('Evidencia de daño')).not.toBeInTheDocument();
  });

  it('una foto se reduce en el teléfono y se manda con su toma; después se vuelve a leer la evaluación', async () => {
    route({
      'GET assessments/11/photos/': () => reply(200, listing([])),
      'POST assessments/11/photos/': () => reply(201, photo({ id: 6, view: 'back' })),
      'GET assessments/11/': () => reply(200, assessment({ status: 'draft' })),
    });
    const onAssessment = jest.fn();
    await act(async () => { render(<PhotosStep assessment={assessment()} onAssessment={onAssessment} onContinue={jest.fn()} />); });
    const file = new File(['x'], 'IMG_0001.jpg', { type: 'image/jpeg' });
    await act(async () => { fireEvent.change(screen.getByLabelText('Tomar foto: Posterior'), { target: { files: [file] } }); });
    await waitFor(() => expect(onAssessment).toHaveBeenCalled());
    expect(prepareTradeInPhoto).toHaveBeenCalledWith(file);
    const [, init] = calls('POST', 'assessments/11/photos/')[0];
    const body = init?.body as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect(body.get('view')).toBe('back');
    expect(body.get('file')).toBe(file);
    expect(new Headers(init?.headers).has('Content-Type')).toBe(false);
    expect(await screen.findByText('Foto guardada: Posterior.')).toBeInTheDocument();
  });

  it('la evidencia de daño aparece cuando el servidor la pide; la toma de identificación sigue bloqueada (D6)', async () => {
    route({ 'GET assessments/11/photos/': () => reply(200, listing([], ['front', 'back', 'edges', 'screen_on', 'damage'],
      ['front', 'back', 'edges', 'screen_on', 'damage'])) });
    await act(async () => { render(<PhotosStep assessment={assessment()} onContinue={jest.fn()} />); });
    expect(await screen.findByLabelText('Tomar foto: Evidencia de daño')).toHaveAttribute('capture', 'environment');
    const identity = document.querySelector('[data-identity-shot]') as HTMLElement;
    expect(within(identity).getByRole('button', { name: 'Tomar foto' })).toBeDisabled();
    expect(within(identity).queryByRole('textbox')).toBeNull();
    expect(screen.queryByLabelText('Tomar foto: Identificación (IMEI)')).not.toBeInTheDocument();
  });

  it('retirar pide un motivo y lo manda', async () => {
    route({
      'GET assessments/11/photos/': () => reply(200, listing([photo()])),
      'DELETE assessments/11/photos/5/': () => reply(200, { id: 5, removed: true }),
      'GET assessments/11/': () => reply(200, assessment()),
    });
    await act(async () => { render(<PhotosStep assessment={assessment()} onAssessment={jest.fn()} onContinue={jest.fn()} />); });
    fireEvent.click(await screen.findByRole('button', { name: /Retirar la foto Frente/ }));
    fireEvent.change(screen.getByLabelText(/Motivo/), { target: { value: 'Foto movida' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Retirar la foto' })); });
    await waitFor(() => expect(calls('DELETE', 'assessments/11/photos/5/')).toHaveLength(1));
    expect(JSON.parse(String(calls('DELETE', 'assessments/11/photos/5/')[0][1]?.body))).toEqual({ reason: 'Foto movida' });
  });

  it('un rechazo del servidor se dice (p. ej. demasiado grande o no es una imagen)', async () => {
    route({
      'GET assessments/11/photos/': () => reply(200, listing([])),
      'POST assessments/11/photos/': () => reply(413, { detail: 'La foto pesa más de 960 KB: tómala otra vez o redúcela.', code: 'file_too_large', field: 'file' }),
    });
    await act(async () => { render(<PhotosStep assessment={assessment()} onContinue={jest.fn()} />); });
    await act(async () => {
      fireEvent.change(await screen.findByLabelText('Subir archivo: Frente'), { target: { files: [new File(['x'], 'a.jpg', { type: 'image/jpeg' })] } });
    });
    expect(await screen.findByRole('alert')).toHaveTextContent('La foto pesa más de 960 KB');
  });

  it('sin edición se ven las fotos y no se ofrece tomar, subir ni retirar', async () => {
    route({ 'GET assessments/11/photos/': () => reply(200, listing([photo()])) });
    await act(async () => { render(<PhotosStep assessment={assessment({ actions: { ...EDIT, edit: false } })} onContinue={jest.fn()} />); });
    expect(await screen.findByRole('img', { name: 'Frente del equipo' })).toBeInTheDocument();
    expect(screen.queryByLabelText(/Tomar foto: /)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Retirar/ })).not.toBeInTheDocument();
  });
});
