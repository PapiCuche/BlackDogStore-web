import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { FiscalCredentialsPanel } from '@/app/admin/settings/fiscal-credentials/FiscalCredentialsPanel';
import * as api from '@/app/lib/fiscal-credentials';
import { canAccessModule, INTERNAL_MODULES } from '@/app/admin/lib/internal-modules';

/**
 * G6 — the company's own SUNAT credentials. Secrets are write-only: the screen sends what was
 * typed once and only ever shows whether each one is configured. The SUNAT connection test is
 * disabled: nothing in this phase talks to SUNAT.
 */

jest.mock('@/app/lib/auth', () => ({ fetchWithAuth: jest.fn() }));

jest.mock('@/app/lib/fiscal-credentials', () => {
  const actual = jest.requireActual('@/app/lib/fiscal-credentials');
  return {
    ...actual,
    fetchFiscalCredentials: jest.fn(),
    saveCredentialDraft: jest.fn(),
    discardCredentialDraft: jest.fn(),
    verifyCredentialDraft: jest.fn(),
    activateCredentialDraft: jest.fn(),
    revokeCredential: jest.fn(),
  };
});

const SECRET = 'clave-sol-NoEsReal';

const version = (overrides: Partial<api.CredentialVersion> = {}): api.CredentialVersion => ({
  id: 1, environment: 'beta', version: 1, status: 'active', status_label: 'Activa', ruc: '20999999991',
  sol_user: 'US••••••',
  secrets: {
    sol_password: { configured: true, updated_by: 'gestor' },
    certificate_p12: { configured: true, updated_by: 'gestor' },
    certificate_password: { configured: false },
  },
  certificate: { fingerprint: 'abcdef0123456789', not_before: null, not_after: '2027-11-30T00:00:00Z',
    self_signed: true, ruc_in_subject: true },
  validated: true, last_verified_at: null, last_verified_status: 'ok', last_verified_message: 'Vigente.',
  row_version: 3, created_at: null, created_by: 'gestor', activated_at: null, activated_by: 'gestor',
  ended_at: null, ended_by: '', end_reason: '',
  ...overrides,
});

const environment = (overrides: Partial<api.EnvironmentState> = {}): api.EnvironmentState => ({
  environment: 'beta', label: 'Pruebas', active: null, draft: null, history: [], activation_word: 'ACTIVAR',
  revoke_word: 'REVOCAR', master_only: false, ...overrides,
});

const state = (overrides: Partial<api.FiscalCredentialsState> = {}): api.FiscalCredentialsState => ({
  company: { id: 9, name: 'Empresa B', has_valid_ruc: true },
  switch_enabled: false, installation_owner: false, production_allowed: false, can_manage: true,
  can_manage_production: false,
  environments: [
    environment(),
    environment({ environment: 'production', label: 'Producción', activation_word: 'PRODUCCION 20999999991',
      master_only: true }),
  ],
  ...overrides,
});

const mocked = api as jest.Mocked<typeof api>;

beforeEach(() => {
  jest.resetAllMocks();
  mocked.fetchFiscalCredentials.mockResolvedValue(state());
});

it('says that the installation does not use per-company credentials yet', async () => {
  render(<FiscalCredentialsPanel />);
  expect(await screen.findByText(/todavía no usa credenciales por empresa/)).toBeInTheDocument();
});

it('sends the typed secret once and then forgets it', async () => {
  mocked.saveCredentialDraft.mockResolvedValue(version({ status: 'draft' }));
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  await userEvent.type(within(beta).getByLabelText('Usuario SOL (BETA)'), 'USUARIOB');
  const password = within(beta).getByLabelText('Clave SOL (BETA)');
  expect(password).toHaveAttribute('type', 'password');
  await userEvent.type(password, SECRET);
  await userEvent.click(within(beta).getByRole('button', { name: 'Guardar borrador' }));
  await waitFor(() => expect(mocked.saveCredentialDraft).toHaveBeenCalledWith(9, 'beta', {
    sol_user: 'USUARIOB', secrets: { sol_password: SECRET }, version: null,
  }));
  await waitFor(() => expect(password).toHaveValue(''));
  expect(document.body.textContent).not.toContain(SECRET);
});

it('shows only whether each secret is configured, and a disabled SUNAT test', async () => {
  mocked.fetchFiscalCredentials.mockResolvedValue(state({ environments: [environment({ active: version() })] }));
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  expect(within(beta).getByText('US••••••')).toBeInTheDocument();
  expect(within(beta).getAllByText(/configurado por gestor/).length).toBe(2);
  expect(within(beta).getByRole('button', { name: 'Probar conexión con SUNAT' })).toBeDisabled();
});

it('activates a verified draft with the word the server names', async () => {
  const draft = version({ status: 'draft', row_version: 7 });
  mocked.fetchFiscalCredentials.mockResolvedValue(state({ environments: [environment({ draft })] }));
  mocked.activateCredentialDraft.mockResolvedValue(version());
  jest.spyOn(window, 'prompt').mockReturnValue('ACTIVAR');
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  await userEvent.click(within(beta).getByRole('button', { name: 'Activar BETA' }));
  await waitFor(() => expect(mocked.activateCredentialDraft).toHaveBeenCalledWith(9, 'beta', draft, 'ACTIVAR'));
});

it('a company manager is not offered to activate or revoke PRODUCTION', async () => {
  mocked.fetchFiscalCredentials.mockResolvedValue(state({ environments: [
    environment({ environment: 'production', master_only: true, active: version({ environment: 'production' }),
      draft: version({ environment: 'production', status: 'draft' }) }),
  ] }));
  render(<FiscalCredentialsPanel />);
  const production = await screen.findByRole('region', { name: 'Credenciales PRODUCCIÓN' });
  expect(within(production).queryByRole('button', { name: 'Activar PRODUCCIÓN' })).not.toBeInTheDocument();
  expect(within(production).queryByRole('button', { name: 'Revocar PRODUCCIÓN' })).not.toBeInTheDocument();
});

it('shows the server refusal without echoing anything typed', async () => {
  mocked.saveCredentialDraft.mockRejectedValue(
    new api.FiscalCredentialsError('Revisa los campos señalados.', 400, { certificate_p12: 'No se pudo abrir el certificado.' }));
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  await userEvent.type(within(beta).getByLabelText('Clave SOL (BETA)'), SECRET);
  await userEvent.click(within(beta).getByRole('button', { name: 'Guardar borrador' }));
  expect(await within(beta).findByRole('alert')).toHaveTextContent('No se pudo abrir el certificado.');
});

it('the menu entry opens only with one of the explicit capabilities', () => {
  const entry = INTERNAL_MODULES.find((m) => m.id === 'admin.fiscal_credentials')!;
  const ctx = { legacyRole: 'admin', isPlatformAdmin: false, hasCompanyContext: true };
  expect(canAccessModule(entry, { ...ctx, capabilities: ['company.manage'] })).toBe(false);
  expect(canAccessModule(entry, { ...ctx, capabilities: ['sales.fiscal.credentials.view'] })).toBe(true);
  expect(canAccessModule(entry, { ...ctx, capabilities: [], isPlatformAdmin: true })).toBe(true);
});

it('can say the certificate has no password, which clears the one copied from the active version', async () => {
  mocked.fetchFiscalCredentials.mockResolvedValue(state({ environments: [environment({ active: version() })] }));
  mocked.saveCredentialDraft.mockResolvedValue(version({ status: 'draft' }));
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  await userEvent.click(within(beta).getByLabelText('El certificado no tiene contraseña (BETA)'));
  await userEvent.click(within(beta).getByRole('button', { name: 'Guardar borrador' }));
  await waitFor(() => expect(mocked.saveCredentialDraft).toHaveBeenCalledWith(9, 'beta', {
    secrets: { certificate_password: null }, version: null,
  }));
});

it('every write names the company the screen shows, not whatever is selected later', async () => {
  const real = jest.requireActual('@/app/lib/fiscal-credentials') as typeof api;
  const auth = jest.requireMock('@/app/lib/auth') as { fetchWithAuth: jest.Mock };
  auth.fetchWithAuth.mockResolvedValue({ status: 200, ok: true, json: async () => ({ ok: true }) });
  await real.verifyCredentialDraft(9, 'beta', { id: 21, row_version: 4 });
  expect(auth.fetchWithAuth.mock.calls[0][0]).toMatch(/\/admin\/fiscal-credentials\/beta\/verify\/\?company=9$/);
  expect(JSON.parse(auth.fetchWithAuth.mock.calls[0][1].body)).toEqual({ id: 21, version: 4 });
});

it('verify and revoke name the version on screen; reloads name the company on screen', async () => {
  const draft = version({ id: 2, status: 'draft', row_version: 7, validated: false, last_verified_status: '' });
  const active = version({ id: 1, row_version: 3 });
  mocked.fetchFiscalCredentials.mockResolvedValue(state({ environments: [environment({ active, draft }),
    environment({ environment: 'production', label: 'Producción', master_only: true })] }));
  mocked.verifyCredentialDraft.mockResolvedValue({ ok: true, status: 'ok', message: 'Vigente.', row_version: 8 });
  mocked.revokeCredential.mockResolvedValue(version({ status: 'revoked' }));
  jest.spyOn(window, 'prompt').mockReturnValue('REVOCAR');
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  expect(mocked.fetchFiscalCredentials).toHaveBeenLastCalledWith(null);
  await userEvent.click(within(beta).getByRole('button', { name: 'Comprobar (sin conectar con SUNAT)' }));
  await waitFor(() => expect(mocked.verifyCredentialDraft).toHaveBeenCalledWith(9, 'beta', draft));
  await waitFor(() => expect(mocked.fetchFiscalCredentials).toHaveBeenLastCalledWith(9));
  await waitFor(() => expect(within(beta).getByRole('button', { name: 'Revocar BETA' })).toBeEnabled());
  await userEvent.click(within(beta).getByRole('button', { name: 'Revocar BETA' }));
  await waitFor(() => expect(mocked.revokeCredential).toHaveBeenCalledWith(9, 'beta', active, 'REVOCAR'));
});

it('the reload names the company id', async () => {
  const real = jest.requireActual('@/app/lib/fiscal-credentials') as typeof api;
  const auth = jest.requireMock('@/app/lib/auth') as { fetchWithAuth: jest.Mock };
  auth.fetchWithAuth.mockResolvedValue({ status: 200, ok: true, json: async () => state() });
  await real.fetchFiscalCredentials(9);
  expect(auth.fetchWithAuth.mock.calls[0][0]).toMatch(/\/admin\/fiscal-credentials\/\?company=9$/);
});

it('keeps the buttons busy until the fresh state is loaded after an action', async () => {
  const draft = version({ status: 'draft', row_version: 4, validated: false, last_verified_status: '' });
  mocked.fetchFiscalCredentials.mockResolvedValueOnce(state({ environments: [environment({ draft }),
    environment({ environment: 'production', label: 'Producción', master_only: true })] }));
  let release: (value: api.FiscalCredentialsState) => void = () => undefined;
  mocked.fetchFiscalCredentials.mockImplementationOnce(() => new Promise((resolve) => { release = resolve; }));
  mocked.verifyCredentialDraft.mockResolvedValue({ ok: true, status: 'ok', message: 'Vigente.', row_version: 5 });
  render(<FiscalCredentialsPanel />);
  const beta = await screen.findByRole('region', { name: 'Credenciales BETA' });
  await userEvent.click(within(beta).getByRole('button', { name: 'Comprobar (sin conectar con SUNAT)' }));
  // The verification answered, the reload has not: acting now would name a stale row_version.
  expect(await within(beta).findByRole('status')).toHaveTextContent('Vigente.');
  expect(within(beta).getByRole('button', { name: 'Comprobar (sin conectar con SUNAT)' })).toBeDisabled();
  release(state({ environments: [environment({ draft: { ...draft, row_version: 5, validated: true } }),
    environment({ environment: 'production', label: 'Producción', master_only: true })] }));
  await waitFor(() => expect(within(beta).getByRole('button', { name: 'Comprobar (sin conectar con SUNAT)' }))
    .toBeEnabled());
});
