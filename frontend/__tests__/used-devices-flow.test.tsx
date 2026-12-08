import { act, fireEvent, render, screen, within } from '@testing-library/react';

import {
  RECOMMENDED_UNIT_PHOTOS, UnitPhotoManager, shotTaken,
} from '@/app/admin/components/UnitPhotoManager';
import { fetchWithAuth } from '@/app/lib/auth';
import type { UnitPhoto } from '@/app/lib/stock-units';
import {
  UNIT_PHOTO_MAX_EDGE, fittedSize, outputType, prepareUnitPhoto, usesTransparency,
} from '@/app/lib/unit-photo-prepare';

import { reply } from './support/device-commerce-fixtures';

/**
 * USED-DEVICES-FLOW — the photos of a used device, taken on a phone.
 *
 * «Tomar foto» opens the camera, «Nueva foto» takes several; each file is sent in turn with the same side, and one
 * refused file is said by its name without stopping the others. «Fotos recomendadas» is a guide (never a gate) that
 * prepares each shot's side and text and marks the ones taken. A photo whose side was chosen wrong is corrected in
 * place. The inspector is reminded that a photo must not show the IMEI or the serial.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
const send = fetchWithAuth as jest.MockedFunction<typeof fetchWithAuth>;

type Call = { method: string; path: string; body: unknown };
let writes: Call[];

const PHOTOS: UnitPhoto[] = [
  { id: 1, url: 'http://localhost/1.jpg', alt_text: 'Frente con la pantalla encendida', view: 'main',
    view_label: 'Principal', is_primary: true, attested: true, public: true },
  { id: 2, url: 'http://localhost/2.jpg', alt_text: 'Cámaras traseras de cerca', view: 'other', view_label: 'Otra',
    is_primary: false, attested: false, public: false },
  { id: 3, url: 'http://localhost/3.jpg', alt_text: '', view: 'left', view_label: 'Lateral izquierdo',
    is_primary: false, attested: false, public: false },
];

beforeEach(() => {
  writes = [];
  send.mockReset();
  send.mockImplementation(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const method = (init.method ?? 'GET').toUpperCase();
    writes.push({
      method, path: String(input).replace(/^.*\/api/, ''),
      body: init.body instanceof FormData ? init.body : JSON.parse(String(init.body ?? '{}')),
    });
    return reply({ id: 7, photos: PHOTOS });
  });
});

function manager(props: Partial<Parameters<typeof UnitPhotoManager>[0]> = {}) {
  const onChange = jest.fn();
  render(<UnitPhotoManager unitId={7} photos={PHOTOS} canEdit canAttest={false} onChange={onChange} {...props} />);
  return onChange;
}

const jpeg = (name: string) => new File(['x'], name, { type: 'image/jpeg' });

describe('subir desde el teléfono', () => {
  it('la cámara se abre con «Tomar foto» y «Nueva foto» admite varias; nunca SVG', () => {
    manager();
    const camera = screen.getByLabelText('Tomar foto');
    expect(camera).toHaveAttribute('capture', 'environment');
    expect(camera).toHaveAttribute('accept', 'image/png,image/jpeg,image/webp,image/heic,image/heif');
    const gallery = screen.getByLabelText('Nueva foto');
    expect(gallery).toHaveAttribute('multiple');
    expect(gallery.getAttribute('accept')).not.toMatch(/svg|\*/);
  });

  it('sube varias en orden con el mismo lado y dice cuántas', async () => {
    const onChange = manager();
    fireEvent.change(screen.getByLabelText('Nueva foto'), { target: { files: [jpeg('a.jpg'), jpeg('b.jpg')] } });
    fireEvent.change(screen.getByLabelText('Qué muestra'), { target: { value: 'back' } });
    expect(screen.getByText(/se suben con el mismo «Qué muestra»/)).toBeInTheDocument();
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Subir 2 fotos' })); });
    expect(writes.map((w) => [w.method, w.path])).toEqual([
      ['POST', '/admin/inventory/units/7/photos/'], ['POST', '/admin/inventory/units/7/photos/']]);
    expect(writes.map((w) => [(w.body as FormData).get('file') instanceof File ? ((w.body as FormData).get('file') as File).name : null,
      (w.body as FormData).get('view')])).toEqual([['a.jpg', 'back'], ['b.jpg', 'back']]);
    expect(onChange).toHaveBeenCalledTimes(2);
    expect(screen.getByRole('status')).toHaveTextContent('Se subieron 2 de 2 fotos');
  });

  it('un archivo rechazado se nombra y no detiene a los demás', async () => {
    send.mockResolvedValueOnce(reply({ detail: 'Sube la imagen en PNG, JPEG o WebP.', field: 'file' }, 400));
    manager();
    fireEvent.change(screen.getByLabelText('Tomar foto'), { target: { files: [jpeg('raro.jpg'), jpeg('bien.jpg')] } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Subir 2 fotos' })); });
    expect(send).toHaveBeenCalledTimes(2);
    expect(((writes[0].body as FormData).get('file') as File).name).toBe('bien.jpg');
    expect(screen.getByRole('status')).toHaveTextContent('Se subieron 1 de 2 fotos');
    expect(screen.getByRole('alert')).toHaveTextContent('raro.jpg: Sube la imagen en PNG, JPEG o WebP.');
    // Retrying sends ONLY the refused file again: the one that went up is never uploaded twice.
    expect(screen.getByRole('button', { name: 'Subir foto' })).toBeEnabled();
    expect((screen.getByLabelText('Tomar foto') as HTMLInputElement).value).toBe('');
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Subir foto' })); });
    expect(send).toHaveBeenCalledTimes(3);
    expect(((writes[1].body as FormData).get('file') as File).name).toBe('raro.jpg');
    expect(screen.queryByRole('alert')).toBeNull();
  });
});

describe('la guía de fotos recomendadas', () => {
  it('marca las tomadas y prepara el lado y el texto de la siguiente, sin bloquear nada', () => {
    manager();
    const guide = screen.getByTestId('unit-photo-checklist');
    expect(guide).toHaveTextContent(`Fotos recomendadas (3 de ${RECOMMENDED_UNIT_PHOTOS.length})`);
    expect(within(screen.getByTestId('unit-photo-shot-screen-on')).getByText('(hecha)')).toBeInTheDocument();
    expect(within(screen.getByTestId('unit-photo-shot-cameras')).getByText('(hecha)')).toBeInTheDocument();
    expect(within(screen.getByTestId('unit-photo-shot-back')).getByText('(falta)')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Preparar: Accesorios incluidos' }));
    expect(screen.getByLabelText('Qué muestra')).toHaveValue('other');
    expect(screen.getByLabelText('Texto alternativo')).toHaveValue('Accesorios incluidos');
    expect(guide).toHaveTextContent('Tapa la etiqueta de la caja');
    expect(guide).toHaveTextContent('no va aquí: estas fotos son públicas');
    expect(guide).toHaveTextContent('después pulsa «Subir foto»');
    expect(screen.getByRole('status')).toHaveTextContent('pulsa «Subir foto»');
    // Never a gate: the upload button does not ask for the guide.
    fireEvent.change(screen.getByLabelText('Nueva foto'), { target: { files: [jpeg('x.jpg')] } });
    expect(screen.getByRole('button', { name: 'Subir foto' })).toBeEnabled();
  });

  it('reconoce cada toma por su lado, y las de «Otra» por su texto', () => {
    const cameras = RECOMMENDED_UNIT_PHOTOS.find((shot) => shot.key === 'cameras')!;
    const back = RECOMMENDED_UNIT_PHOTOS.find((shot) => shot.key === 'back')!;
    expect(shotTaken(cameras, [{ view: 'other', alt_text: '  cámaras traseras DE CERCA ' }])).toBe(true);
    expect(shotTaken(cameras, [{ view: 'back', alt_text: 'Cámaras traseras de cerca' }])).toBe(false);
    expect(shotTaken(back, [{ view: 'back', alt_text: '' }])).toBe(true);
  });

  it('sin permiso para subir, no hay guía ni cámara', () => {
    manager({ canEdit: false });
    expect(screen.queryByTestId('unit-photo-checklist')).toBeNull();
    expect(screen.queryByLabelText('Tomar foto')).toBeNull();
  });
});

describe('corregir una foto equivocada', () => {
  it('cambia el lado en su sitio; un defecto pide qué muestra', async () => {
    manager();
    fireEvent.click(screen.getByRole('button', { name: 'Cambiar el lado de la foto 3 (Lateral izquierdo)' }));
    const editor = screen.getByTestId('unit-photo-side-editor');
    fireEvent.change(within(editor).getByLabelText('Lado que muestra'), { target: { value: 'defect' } });
    await act(async () => { fireEvent.click(within(editor).getByRole('button', { name: 'Guardar lado' })); });
    expect(writes).toEqual([]);
    expect(screen.getByRole('alert')).toHaveTextContent('qué defecto muestra');
    fireEvent.change(within(editor).getByLabelText('Qué defecto muestra'), { target: { value: 'Golpe en el marco' } });
    await act(async () => { fireEvent.click(within(editor).getByRole('button', { name: 'Guardar lado' })); });
    expect(writes).toEqual([{ method: 'PATCH', path: '/admin/inventory/units/7/photos/3/',
      body: { view: 'defect', defect_note: 'Golpe en el marco' } }]);
    expect(screen.getByRole('status')).toHaveTextContent('Lado corregido');
    expect(screen.queryByTestId('unit-photo-side-editor')).toBeNull();
  });
});

describe('privacidad', () => {
  it('quien confirma ve el aviso del IMEI y la serie', () => {
    manager({ canAttest: true });
    expect(screen.getByTestId('unit-photo-privacy')).toHaveTextContent('no muestre el IMEI ni el número de serie');
  });

  it('quien sólo sube no lo necesita', () => {
    manager();
    expect(screen.queryByTestId('unit-photo-privacy')).toBeNull();
  });
});

describe('preparar una foto grande en el teléfono', () => {
  it('conserva la forma y nunca agranda', () => {
    expect(fittedSize(8064, 6048)).toEqual({ width: UNIT_PHOTO_MAX_EDGE, height: 1800 });
    expect(fittedSize(3000, 4000)).toEqual({ width: 1800, height: UNIT_PHOTO_MAX_EDGE });
    expect(fittedSize(1200, 900)).toEqual({ width: 1200, height: 900 });
  });

  it('sale en JPEG salvo que de verdad use transparencia', () => {
    expect(usesTransparency([10, 20, 30, 255, 1, 2, 3, 255])).toBe(false);
    expect(usesTransparency([10, 20, 30, 255, 1, 2, 3, 0])).toBe(true);
    expect(outputType(false)).toEqual({ type: 'image/jpeg', extension: 'jpg' });
    expect(outputType(true)).toEqual({ type: 'image/png', extension: 'png' });
  });

  it('lo que no puede dibujar lo deja igual: el servidor responde por él', async () => {
    const heic = new File(['x'], 'IMG_0001.HEIC', { type: 'image/heic' });
    await expect(prepareUnitPhoto(heic)).resolves.toBe(heic);
    const small = jpeg('a.jpg');
    await expect(prepareUnitPhoto(small)).resolves.toBe(small);
  });
});

describe('la lista de seminuevos no reabre una ficha vieja', () => {
  const UNIT = {
    id: 9, product_id: 52, product_name: 'Teléfono 128 GB Seminuevo', branch_id: 1, branch_name: 'Central',
    serial_number: 'SERQA0009', imei: '002000000000009', imei2: null, condition: 'used', condition_label: 'Usado',
    status: 'available', status_label: 'Disponible', received_at: '2026-10-01T10:00:00Z', sold_at: null, order_id: null,
    notes: '', public_id: 'abc', battery_health: null, cosmetic_grade: null, cosmetic_grade_label: '', public_notes: '',
    sale_price: null, condition_line: 'used', photos: [],
    inspection_status: 'pending', inspection_label: 'Pendiente de inspección', inspection_note: '', inspected_at: null,
    published_online: false, published_at: null, warranty_days: null, functional_state: '', defects: '', accessories: '',
    web: { offered: false, reasons: ['no_price', 'not_inspected', 'unit_not_published', 'no_photo'] },
  };

  it('tras subir fotos y guardar, «Editar» abre el equipo como lo dejó el servidor aunque la lista no haya vuelto', async () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports -- loaded after the auth mock
    const { UsedUnitsPanel } = require('@/app/admin/components/UsedUnitsPanel');
    let lists = 0;
    let hold: (() => void) | null = null;
    const saved = { ...UNIT, battery_health: 88, photos: [PHOTOS[0]] };
    send.mockImplementation(async (input: RequestInfo | URL, init: RequestInit = {}) => {
      const url = String(input);
      const method = (init.method ?? 'GET').toUpperCase();
      if (url.includes('/admin/catalog/grades/')) return reply([]);
      if (method === 'GET' && url.includes('/admin/inventory/units/')) {
        lists += 1;
        // The reload after saving never answers in time: the person is faster than the network.
        if (lists > 1) await new Promise<void>((resolve) => { hold = resolve; });
        return reply({ results: [UNIT], count: 1, page: 1, page_size: 25, statuses: [], conditions: [], can_inspect: true });
      }
      return reply(saved);
    });
    render(<UsedUnitsPanel branch="all" canEdit canSeeCost={false} canManagePrice />);
    const cards = await screen.findByTestId('used-units-cards');
    fireEvent.click(within(cards).getByRole('button', { name: 'Editar SERQA0009' }));
    const dialog = screen.getByRole('dialog');
    fireEvent.change(within(dialog).getByLabelText('Nueva foto'), { target: { files: [jpeg('a.jpg')] } });
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Subir foto' })); });
    fireEvent.change(within(dialog).getByLabelText('Batería (%)'), { target: { value: '88' } });
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Guardar' })); });
    expect(screen.queryByRole('dialog')).toBeNull();
    fireEvent.click(within(screen.getByTestId('used-units-cards')).getByRole('button', { name: 'Editar SERQA0009' }));
    const again = screen.getByRole('dialog');
    expect(within(again).getByLabelText('Batería (%)')).toHaveValue('88');
    expect(within(again).getAllByTestId('unit-photo')).toHaveLength(1);
    await act(async () => { (hold as (() => void) | null)?.(); });
  });
});
