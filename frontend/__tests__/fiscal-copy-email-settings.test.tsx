import { act, fireEvent, render, screen } from '@testing-library/react';
import type { InternalContext } from '@/app/admin/components/InternalControlGuard';
import type { BranchScope } from '@/app/admin/lib/internal-api';
import { fetchWithAuth } from '@/app/lib/auth';
import { dashboard, user } from './support/fixtures';

/**
 * FISCAL-MAIL-COPY — «Correo de copia de comprobantes electrónicos» in Configuración › Notificaciones.
 *
 * The address where each settled electronic document of THIS company is copied (XML, PDF, CDR). It is
 * edited with the rest of the company settings (one PATCH, `company.manage`), it is an e-mail input,
 * and the server's refusal shows under it.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));
jest.mock('@/app/admin/components/InternalControlGuard', () => ({
  InternalControlGuard: ({ children }: { children: (ctx: InternalContext) => React.ReactNode }) =>
    children((globalThis as { __ctx?: InternalContext }).__ctx as InternalContext),
}));
jest.mock('@/app/admin/components/AdminShell', () => ({
  AdminShell: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));

/* eslint-disable @typescript-eslint/no-require-imports */
const SettingsPage = require('@/app/admin/settings/page').default;
/* eslint-enable @typescript-eslint/no-require-imports */

const CENTRO = { id: 11, name: 'Sucursal Centro' };
const ALL: BranchScope = { mode: 'all', default_branch: CENTRO, branches: [CENTRO] };
const LABEL = 'Correo de copia de comprobantes electrónicos';

const patches: Array<Record<string, unknown>> = [];

function mockApi({ refuse = false } = {}) {
  patches.length = 0;
  jest.mocked(fetchWithAuth).mockImplementation(async (input, init) => {
    const path = String(input);
    const config = {
      company: { id: 7, name: 'Taller', legal_name: 'Taller SAC', tax_id: '20123456789', slug: 'taller', is_active: true },
      settings: { fiscal_copy_email: 'archivo@taller.test', order_notification_email: 'ventas@taller.test' },
      fulfillment_branch: CENTRO,
      status: { has_settings: true, missing: [], missing_count: 0, consequential: [], is_complete: true },
      can_manage: true,
    };
    if (path.includes('/admin/company-settings/') && init?.method === 'PATCH') {
      const body = JSON.parse(String(init.body));
      patches.push(body);
      if (refuse) {
        return {
          ok: false, status: 400,
          json: async () => ({ fiscal_copy_email: ['Escribe una sola dirección de correo, sin nombre, comas ni punto y coma.'] }),
        } as Response;
      }
      return { ok: true, status: 200, json: async () => ({ ...config, settings: { ...config.settings, ...body } }) } as Response;
    }
    let body: unknown = { results: [], count: 0 };
    if (path.includes('/admin/company-settings/')) body = config;
    else if (path.includes('/admin/sequences/')) body = { scope: 'branch', can_change_scope: true, can_manage: true, results: [], notice: '' };
    return { ok: true, status: 200, json: async () => body } as Response;
  });
}

function asManager(refuse = false) {
  (globalThis as { __ctx?: InternalContext }).__ctx = {
    user: user(), dashboard: dashboard(['company.view', 'company.manage'], { branch_scope: ALL }),
    selectedCompanyId: 7, selectCompany: jest.fn(), reload: jest.fn(),
  };
  mockApi({ refuse });
}

async function show() {
  await act(async () => { render(<SettingsPage />); });
  return (await screen.findByLabelText(LABEL)) as HTMLInputElement;
}

describe('Correo de copia de comprobantes electrónicos', () => {
  it('is an e-mail field with its current value and says what it is for', async () => {
    asManager();
    const input = await show();
    expect(input).toHaveAttribute('type', 'email');
    expect(input.value).toBe('archivo@taller.test');
    expect(input).toBeEnabled();
    expect(screen.getByText(/copia interna de cada comprobante electrónico/i)).toBeInTheDocument();
    // Re-review of #499: boletas and retries wait for the scheduled sender, which is not active by default.
    expect(screen.getByText(/requiere activación del envío programado/)).toBeInTheDocument();
  });

  it('is saved with the rest of the settings', async () => {
    asManager();
    const input = await show();
    fireEvent.change(input, { target: { value: 'contabilidad@taller.test' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar configuración' })); });
    expect(patches).toHaveLength(1);
    expect(patches[0].fiscal_copy_email).toBe('contabilidad@taller.test');
  });

  it("shows the server's refusal under the field", async () => {
    asManager(true);
    const input = await show();
    fireEvent.change(input, { target: { value: 'a@taller.test, b@taller.test' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar configuración' })); });
    expect(await screen.findByText(/Escribe una sola dirección de correo/)).toBeInTheDocument();
  });
});
