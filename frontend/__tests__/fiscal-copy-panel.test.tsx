import { act, fireEvent, render, screen, within } from '@testing-library/react';
import { fetchWithAuth } from '@/app/lib/auth';
import { FiscalCopyPanel } from '@/app/admin/components/FiscalCopyPanel';

/**
 * FISCAL-MAIL-COPY · panel «Copias fiscales por correo» (owner, 2026-12-05).
 *
 * The address (masked for whoever cannot manage the company), what went today, what waits and what
 * failed, the last send, and the last failed or pending copies with «Reenviar» — only for
 * `company.manage`, and only after a confirmation. The server decides both: `can_resend` and the address.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

type Calls = Array<{ url: string; method: string }>;

const ROWS = [
  {
    id: 31, kind: 'copy', status: 'failed', attempts: 2, last_error: 'SMTPServerDisconnected',
    target_type: 'document', target_id: 5, target_label: 'F001-60', recipient_masked: 'ar***@taller.test',
    created_at: '2026-12-05T10:00:00-05:00', resend_url: '/admin/fiscal-documents/5/send-copy/',
  },
  {
    id: 32, kind: 'copy', status: 'pending', attempts: 0, last_error: '',
    target_type: 'document', target_id: 6, target_label: 'B001-12', recipient_masked: 'ar***@taller.test',
    created_at: '2026-12-05T10:05:00-05:00', resend_url: '/admin/fiscal-documents/6/send-copy/',
  },
];

function mockApi({ canResend = true, address = 'archivo@taller.test', rows = ROWS } = {}): Calls {
  const calls: Calls = [];
  jest.mocked(fetchWithAuth).mockImplementation(async (input, init) => {
    const url = String(input);
    calls.push({ url, method: init?.method ?? 'GET' });
    if (init?.method === 'POST') {
      return { ok: true, status: 200, json: async () => ({ status: 'sent', detail: 'Copia enviada a ar***@taller.test.' }) } as Response;
    }
    return {
      ok: true, status: 200,
      json: async () => ({
        address, address_configured: true, can_resend: canResend,
        counts: { sent_today: 3, pending: 1, failed: 1 },
        last_sent: { sent_at: '2026-12-05T09:30:00-05:00', target_label: 'F001-59', target_type: 'document' },
        rows,
      }),
    } as Response;
  });
  return calls;
}

async function show() {
  await act(async () => { render(<FiscalCopyPanel companyId={7} />); });
  await screen.findByText('Enviadas hoy');
}

afterEach(() => jest.restoreAllMocks());

describe('Copias fiscales por correo', () => {
  it('shows the address, the counts, the last send and the rows', async () => {
    mockApi();
    await show();
    expect(screen.getByText('archivo@taller.test')).toBeInTheDocument();
    expect(within(screen.getByText('Enviadas hoy').parentElement as HTMLElement).getByText('3')).toBeInTheDocument();
    expect(within(screen.getByText('Pendientes').parentElement as HTMLElement).getByText('1')).toBeInTheDocument();
    expect(within(screen.getByText('Fallidas').parentElement as HTMLElement).getByText('1')).toBeInTheDocument();
    expect(screen.getByText(/F001-59/)).toBeInTheDocument();
    expect(screen.getByText('F001-60')).toBeInTheDocument();
    expect(screen.getByText('B001-12')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /Reenviar/ })).toHaveLength(2);
  });

  it('resends only after a confirmation, through the manual endpoint', async () => {
    const calls = mockApi();
    const confirm = jest.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValueOnce(true);
    await show();
    const [first] = screen.getAllByRole('button', { name: /Reenviar/ });

    await act(async () => { fireEvent.click(first); });
    expect(calls.filter((c) => c.method === 'POST')).toHaveLength(0);

    await act(async () => { fireEvent.click(first); });
    const posts = calls.filter((c) => c.method === 'POST');
    expect(confirm).toHaveBeenCalledTimes(2);
    expect(posts).toHaveLength(1);
    expect(posts[0].url).toMatch(/\/admin\/fiscal-documents\/5\/send-copy\/\?company=7$/);
    expect(await screen.findByText(/Copia enviada/)).toBeInTheDocument();
  });

  it('without company.manage: the address masked and no resend', async () => {
    mockApi({ canResend: false, address: 'ar***@taller.test' });
    await show();
    expect(screen.getByText('ar***@taller.test')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Reenviar/ })).not.toBeInTheDocument();
  });

  it('says so when nothing waits or failed', async () => {
    mockApi({ rows: [] });
    await show();
    expect(screen.getByText('No hay copias pendientes ni fallidas.')).toBeInTheDocument();
  });
});
