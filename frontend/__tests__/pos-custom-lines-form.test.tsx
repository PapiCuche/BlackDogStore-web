import { fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';

import { PosCustomLines } from '@/app/admin/sales/pos/PosCustomLines';
import type { CustomLineDraft } from '@/app/admin/lib/pos-custom-lines';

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
    fireEvent.click(screen.getByRole('button', { name: /agregar producto o servicio personalizado/i }));
    expect(screen.getByText('Unidad (NIU)')).toBeInTheDocument();
    expect(screen.getByText('Gravado con IGV')).toBeInTheDocument();
    expect(screen.getByText(/IMEI o serie\? Ingrésalo primero en inventario/)).toBeInTheDocument();
    fireEvent.change(screen.getByPlaceholderText(/adaptador/i), { target: { value: 'Cable importado especial' } });
    fireEvent.change(screen.getByLabelText(/cantidad/i), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText(/precio unitario con igv/i), { target: { value: '25.50' } });
    fireEvent.click(screen.getByLabelText(/bajo pedido/i));
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByTestId('count')).toHaveTextContent('1');
    expect(screen.getByText('Cable importado especial')).toBeInTheDocument();
    expect(screen.getByText(/Producto personalizado · Bajo pedido/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Quitar Cable importado especial' }));
    expect(screen.getByTestId('count')).toHaveTextContent('0');
  });

  it('un servicio declara su unidad y no pregunta por la entrega', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar producto o servicio personalizado/i }));
    fireEvent.click(screen.getByLabelText('Servicio'));
    expect(screen.getByText('Servicio (ZZ)')).toBeInTheDocument();
    expect(screen.queryByText(/Entrega/)).toBeNull();
  });

  it('no agrega una línea mal escrita y dice por qué', () => {
    render(<Harness />);
    fireEvent.click(screen.getByRole('button', { name: /agregar producto o servicio personalizado/i }));
    fireEvent.change(screen.getByPlaceholderText(/adaptador/i), { target: { value: 'Funda rara' } });
    fireEvent.change(screen.getByLabelText(/precio unitario con igv/i), { target: { value: '10.005' } });
    fireEvent.click(screen.getByRole('button', { name: /agregar a la venta/i }));
    expect(screen.getByRole('alert')).toHaveTextContent(/precio/i);
    expect(screen.getByTestId('count')).toHaveTextContent('0');
  });
});
