import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';

import { PosCustomLines } from '@/app/admin/sales/pos/PosCustomLines';
import { emptyCustomLine, type CustomLineDraft } from '@/app/admin/lib/pos-custom-lines';

/** POS-CUSTOM-01 — «Agregar producto o servicio personalizado» en la caja. */
function Harness({ allowed = true, initial = [] as CustomLineDraft[] }) {
  const [lines, setLines] = useState<CustomLineDraft[]>(initial);
  return (
    <>
      <PosCustomLines lines={lines} onChange={setLines} allowed={allowed} />
      <output data-testid="count">{lines.length}</output>
    </>
  );
}

describe('PosCustomLines', () => {
  it('sin el permiso no ofrece nada', () => {
    const { container } = render(<Harness allowed={false} />);
    expect(container.querySelector('[data-custom-lines]')).toBeNull();
    expect(screen.queryByText(/personalizado/i)).toBeNull();
  });

  it('agrega un producto físico con su entrega pendiente y lo puede quitar', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar artículo rápido/i }));
    expect(screen.getByText('Unidad (NIU)')).toBeInTheDocument();
    expect(screen.getByText('Gravado con IGV')).toBeInTheDocument();
    expect(screen.getByText(/IMEI o serie\? Ingrésalo primero en inventario/)).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText(/cargador/i), { target: { value: 'Cable importado especial' } });
    fireEvent.change(screen.getByLabelText(/cantidad/i), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText(/precio unitario con igv/i), { target: { value: '25.50' } });
    fireEvent.click(screen.getByLabelText(/bajo pedido/i));
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByTestId('count')).toHaveTextContent('1');
    expect(screen.getByText('Cable importado especial')).toBeInTheDocument();
    expect(screen.getByText(/Artículo rápido · Accesorio · Bajo pedido/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Quitar Cable importado especial' }));
    expect(screen.getByTestId('count')).toHaveTextContent('0');
  });

  it('un servicio declara su unidad y no pregunta por la entrega', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar artículo rápido/i }));
    fireEvent.click(screen.getByLabelText('Servicio'));
    expect(screen.getByText('Servicio (ZZ)')).toBeInTheDocument();
    expect(screen.queryByText(/Entrega/)).toBeNull();
  });

  it('no agrega una línea mal escrita y dice por qué', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar artículo rápido/i }));
    fireEvent.change(screen.getByPlaceholderText(/cargador/i), { target: { value: 'Funda rara' } });
    fireEvent.change(screen.getByLabelText(/precio unitario con igv/i), { target: { value: '10.005' } });
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByRole('alert')).toHaveTextContent(/precio/i);
    expect(screen.getByTestId('count')).toHaveTextContent('0');
  });

  it('ofrece los cinco tipos y pide el motivo de un equipo', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar artículo rápido/i }));
    for (const label of ['Accesorio', 'Equipo', 'Repuesto', 'Servicio', 'Otro']) {
      expect(screen.getByLabelText(label)).toBeInTheDocument();
    }
    fireEvent.click(screen.getByLabelText('Equipo'));
    expect(screen.getByRole('note')).toHaveTextContent(/inventario/);
    fireEvent.change(screen.getByPlaceholderText(/cargador/i), { target: { value: 'Tablet usada 10 pulgadas' } });
    fireEvent.change(screen.getByLabelText(/precio unitario con igv/i), { target: { value: '300' } });
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByRole('alert')).toHaveTextContent(/motivo/i);
    fireEvent.change(screen.getByLabelText(/motivo por el que no entra al inventario/i),
      { target: { value: 'Equipo en consignación de un cliente' } });
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByTestId('count')).toHaveTextContent('1');
  });

  it('abre el formulario con lo que la búsqueda no encontró, una sola vez', async () => {
    const onStarted = jest.fn();
    const start = { description: 'Mica privacidad', nonce: 1 };
    const { unmount } = render(<PosCustomLines lines={[]} onChange={() => {}} allowed start={start} onStarted={onStarted} />);
    expect(await screen.findByDisplayValue('Mica privacidad')).toBeInTheDocument();
    expect(onStarted).toHaveBeenCalledTimes(1);
    expect(onStarted).toHaveBeenCalledWith(true);
    unmount();
    // The caller forgot it (onStarted): a new mount (next sale) opens nothing.
    render(<PosCustomLines lines={[]} onChange={() => {}} allowed start={null} onStarted={onStarted} />);
    expect(screen.queryByDisplayValue('Mica privacidad')).toBeNull();
  });

  it('no abre el formulario si no se puede agregar ahora, pero consume el pedido', async () => {
    const onStarted = jest.fn();
    render(<PosCustomLines lines={[]} onChange={() => {}} allowed disabled start={{ description: 'Funda', nonce: 2 }} onStarted={onStarted} />);
    await new Promise((resolve) => setTimeout(resolve, 10));
    expect(onStarted).toHaveBeenCalledWith(false);
    expect(screen.queryByDisplayValue('Funda')).toBeNull();
  });

  it('con una línea en edición no la pisa y lo dice', async () => {
    const onStarted = jest.fn();
    const { rerender } = render(<PosCustomLines lines={[]} onChange={() => {}} allowed onStarted={onStarted} />);
    fireEvent.click(screen.getByRole('button', { name: /agregar artículo rápido/i }));
    fireEvent.change(screen.getByPlaceholderText(/cargador/i), { target: { value: 'Lo que estaba escribiendo' } });
    rerender(<PosCustomLines lines={[]} onChange={() => {}} allowed onStarted={onStarted} start={{ description: 'Otra cosa', nonce: 3 }} />);
    expect(await screen.findByRole('status')).toHaveTextContent(/editando/);
    expect(screen.getByDisplayValue('Lo que estaba escribiendo')).toBeInTheDocument();
    expect(onStarted).toHaveBeenCalledWith(false);
  });

  it('ofrece guardar para futuras ventas sólo con permiso y nunca para un servicio', () => {
    const good = { ...emptyCustomLine('good', 'accessory', 'Cargador 20 W'), unitPrice: '35.40' };
    const service = { ...emptyCustomLine('service', 'service', 'Instalación de mica'), unitPrice: '10' };
    const { rerender } = render(<PosCustomLines lines={[good, service]} onChange={() => {}} allowed canSaveForLater />);
    expect(screen.getAllByRole('button', { name: /guardar para futuras ventas/i })).toHaveLength(1);
    rerender(<PosCustomLines lines={[good, service]} onChange={() => {}} allowed />);
    expect(screen.queryByRole('button', { name: /guardar para futuras ventas/i })).toBeNull();
  });
});
