import { act, fireEvent, render, screen } from '@testing-library/react';
import type { InternalContext } from '@/app/admin/components/InternalControlGuard';
import type { BranchScope } from '@/app/admin/lib/internal-api';
import { fetchWithAuth } from '@/app/lib/auth';
import { dashboard, user } from './support/fixtures';

/**
 * MEDIA-OPT-01 (D-MED-3) — Configuración › Imágenes: the quality and the longest side of the company's new public
 * pictures. Edited with the rest of the settings (one PATCH, `company.manage`); empty means the platform's value,
 * and the server's refusal (outside the platform's bounds) shows under the field.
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
const QUALITY = 'Calidad de las fotos (70–95)';
const EDGE = 'Lado mayor de las fotos (1200–2400 px)';

const patches: Array<Record<string, unknown>> = [];

function mockApi({ refuse = false } = {}) {
  patches.length = 0;
  jest.mocked(fetchWithAuth).mockImplementation(async (input, init) => {
    const path = String(input);
    const config = {
      company: { id: 7, name: 'Taller', legal_name: 'Taller SAC', tax_id: '20123456789', slug: 'taller', is_active: true },
      settings: { image_quality: 85, image_max_edge: null },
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
          json: async () => ({ image_quality: ['Asegúrese de que este valor es menor o igual a 95.'] }),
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
  return (await screen.findByLabelText(QUALITY)) as HTMLInputElement;
}

describe('Configuración › Imágenes', () => {
  it('shows the current quality, an empty longest side and what each one does', async () => {
    asManager();
    const quality = await show();
    expect(quality.value).toBe('85');
    expect(quality).toBeEnabled();
    expect((screen.getByLabelText(EDGE) as HTMLInputElement).value).toBe('');
    expect(screen.getByText(/no cambia las ya subidas ni las evidencias/i)).toBeInTheDocument();
    expect(screen.getByText(/nunca se amplía/i)).toBeInTheDocument();
  });

  it('is saved with the rest of the settings', async () => {
    asManager();
    const quality = await show();
    fireEvent.change(quality, { target: { value: '80' } });
    fireEvent.change(screen.getByLabelText(EDGE), { target: { value: '1600' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar configuración' })); });
    expect(patches).toHaveLength(1);
    expect(patches[0].image_quality).toBe('80');
    expect(patches[0].image_max_edge).toBe('1600');
  });

  it("shows the server's refusal under the field", async () => {
    asManager(true);
    const quality = await show();
    fireEvent.change(quality, { target: { value: '99' } });
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Guardar configuración' })); });
    expect(await screen.findByText(/menor o igual a 95/)).toBeInTheDocument();
  });
});
