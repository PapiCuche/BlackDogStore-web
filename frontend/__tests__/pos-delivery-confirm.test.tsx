import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';

import { PosDeliveryConfirm } from '@/app/admin/sales/pos/PosDeliveryConfirm';
import { fetchWithAuth } from '@/app/lib/auth';
import { confirmFiscalDelivery } from '@/app/lib/fiscal';

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

/**
 * FISCAL-ANNUL-01 · PR-4 — la caja dice si el comprobante llegó al cliente (propietario, 2026-12-05).
 *
 * Un toque, sin trabar la venta: «Entregado al cliente» es la opción destacada; «No entregado» está a la vista.
 * Imprimir no es entregar: sólo esta confirmación registra la entrega.
 */

beforeEach(() => jest.mocked(fetchWithAuth).mockReset());

it('ofrece la entrega como opción destacada y la otra a la vista, sin foco en ninguna', () => {
  // Revisión de #506: el Enter final de un lector de códigos no debe otorgar nada.
  render(<PosDeliveryConfirm orderId={7} documentNumber="B001-12" confirm={jest.fn()} />);
  const delivered = screen.getByRole('button', { name: 'Entregado al cliente' });
  const notDelivered = screen.getByRole('button', { name: 'No entregado' });
  expect(delivered).not.toHaveFocus();
  expect(notDelivered).not.toHaveFocus();
  expect(screen.getByText(/B001-12/)).toBeInTheDocument();
});

it('un Enter suelto (lector de códigos) no registra nada', async () => {
  const confirm = jest.fn();
  render(<PosDeliveryConfirm orderId={7} documentNumber="B001-12" confirm={confirm} />);
  await userEvent.keyboard('{Enter}');
  expect(confirm).not.toHaveBeenCalled();
});

it('un toque en «Entregado al cliente» lo registra y lo dice', async () => {
  const confirm = jest.fn().mockResolvedValue({ delivered: true });
  render(<PosDeliveryConfirm orderId={7} documentNumber="B001-12" confirm={confirm} />);
  await userEvent.click(screen.getByRole('button', { name: 'Entregado al cliente' }));
  expect(confirm).toHaveBeenCalledWith(7, true);
  expect(await screen.findByRole('status')).toHaveTextContent('Entrega al cliente registrada');
  expect(screen.queryByRole('button', { name: 'No entregado' })).not.toBeInTheDocument();
});

it('«No entregado» se registra como tal, sin decir que se entregó', async () => {
  const confirm = jest.fn().mockResolvedValue({ delivered: false });
  render(<PosDeliveryConfirm orderId={7} documentNumber="B001-12" confirm={confirm} />);
  await userEvent.click(screen.getByRole('button', { name: 'No entregado' }));
  expect(confirm).toHaveBeenCalledWith(7, false);
  const status = await screen.findByRole('status');
  expect(status).toHaveTextContent('Registrado: el comprobante no se entregó');
  expect(status).not.toHaveTextContent('Entrega al cliente registrada');
});

it('si el servidor no lo registra, lo avisa y deja intentarlo de nuevo', async () => {
  const confirm = jest.fn().mockRejectedValueOnce(new Error('Sin conexión')).mockResolvedValue({ delivered: true });
  render(<PosDeliveryConfirm orderId={7} documentNumber="B001-12" confirm={confirm} />);
  await userEvent.click(screen.getByRole('button', { name: 'Entregado al cliente' }));
  expect(await screen.findByRole('alert')).toHaveTextContent('Sin conexión');
  await userEvent.click(screen.getByRole('button', { name: 'Entregado al cliente' }));
  await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Entrega al cliente registrada'));
});

it('la llamada va al pedido, con un booleano explícito', async () => {
  jest.mocked(fetchWithAuth).mockResolvedValue({
    ok: true, status: 200, json: async () => ({ delivered: true, identifier: 'B001-12' }),
  } as Response);
  await confirmFiscalDelivery(7, true);
  const [url, init] = jest.mocked(fetchWithAuth).mock.calls[0];
  expect(String(url)).toMatch(/\/admin\/orders\/7\/fiscal-document\/delivery\/$/);
  expect(init?.method).toBe('POST');
  expect(JSON.parse(String(init?.body))).toEqual({ delivered: true });
});
