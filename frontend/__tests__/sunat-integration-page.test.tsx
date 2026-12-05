import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

import type { InternalContext } from '@/app/admin/components/InternalControlGuard';
import { fetchWithAuth } from '@/app/lib/auth';
import type { FiscalOverview, OverviewEnvironment } from '@/app/lib/fiscal-overview';

/**
 * SUNAT-UNIFY-01 · Configuración › Integraciones › SUNAT, la única entrada de SUNAT del master.
 *
 * Lo que estas pruebas fijan:
 *
 *   · sólo el master: a cualquier otra cuenta no se le pide nada al servidor;
 *   · las ocho secciones, con su índice;
 *   · cada estado es el del servidor: un borrador nunca se llama «activa», BETA nunca se llama producción,
 *     y si el servidor se negaría a emitir eso es lo que se ve, nunca «BETA» en su lugar;
 *   · copiar las credenciales de Integraciones exige la palabra exacta, se envía una vez y refresca;
 *   · ningún secreto llega a la pantalla, y un preflight NO-GO se ve como tal.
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
const SunatPage = require('@/app/admin/settings/integrations/sunat/page').default;

const send = jest.mocked(fetchWithAuth);
const SECRET = 'clave-sol-NoEsReal-123';
const RUC = '20999999991';

const SECTIONS = [
  'Estado de SUNAT', 'Identidad fiscal de la empresa', 'Credenciales y certificado', 'Series fiscales',
  'Ambiente BETA / PRODUCCIÓN', 'Pruebas de conexión', 'Activación y pausa', 'Diagnóstico y auditoría',
];

function context(access: Record<string, unknown> | null): InternalContext {
  return {
    user: { id: 1, username: 'alguien' },
    dashboard: access ? { company: { id: 3, slug: 'taller', name: 'Taller' }, access } : null,
    selectedCompanyId: 3, selectCompany: () => undefined, reload: () => undefined,
  } as unknown as InternalContext;
}

const master = () => context({ is_platform_admin: true, capabilities: [] });

const CERT = {
  fingerprint: 'abcdef0123456789', not_before: '2026-01-01T00:00:00Z', not_after: '2027-11-30T00:00:00Z',
  self_signed: false, ruc_in_subject: true, valid_now: true,
};

function version(overrides: Record<string, unknown> = {}) {
  return {
    id: 11, environment: 'beta', version: 2, status: 'draft', status_label: 'Borrador', provider: '', ruc: RUC,
    sol_user: 'US••••••',
    secrets: {
      sol_password: { configured: true }, certificate_p12: { configured: true }, certificate_password: { configured: false },
    },
    certificate: { fingerprint: 'abcdef0123456789', not_before: null, not_after: '2027-11-30T00:00:00Z',
      self_signed: false, ruc_in_subject: true },
    validated: true, last_verified_at: null, last_verified_status: 'ok', last_verified_message: 'Vigente.',
    row_version: 1, created_at: null, created_by: 'master', activated_at: null, activated_by: '', ended_at: null,
    ended_by: '', end_reason: '',
    ...overrides,
  };
}

function environment(name: 'beta' | 'production', overrides: Partial<OverviewEnvironment> = {}): OverviewEnvironment {
  const production = name === 'production';
  return {
    environment: name, label: production ? 'Producción' : 'Pruebas',
    own_active: null, own_draft: null,
    import: {
      environment: name, found: true, origin: 'consola de integraciones', source_environment: 'beta', owner: true,
      sol_user: 'US••••••', certificate: CERT, problems: [], state: 'pending',
      label: 'Pendiente: se pueden copiar a un borrador de esta empresa sin volver a escribirlas.',
      confirm_word: production ? `MIGRAR PRODUCCION ${RUC}` : `MIGRAR ${RUC}`,
    },
    issuing_source: 'installation',
    series: production ? [] : [
      { document_type: '01', document_label: 'Factura', series: 'F001', next_number: 15, is_active: true, branch: null },
    ],
    preflight: { verdict: 'GO', checks: [{ level: 'GO', area: 'Credenciales', detail: 'Configuradas.' }] },
    ...overrides,
  } as OverviewEnvironment;
}

function overview(overrides: Partial<FiscalOverview> = {}): FiscalOverview {
  return {
    company: { id: 3, name: 'Taller', slug: 'taller', ruc: RUC, has_valid_ruc: true, installation_owner: true },
    console: {
      state: 'ACTIVE', source: 'panel', configured: true, has_draft: false, enabled: true, paused: false,
      environment: 'beta', draft_environment: null, ruc: RUC, sol_user: 'US••••••',
      last_tested_at: '2026-12-01T10:00:00Z', last_test_status: 'ok', last_test_message: 'SUNAT respondió.',
    },
    switches: { production_enabled: false, consult_enabled: false, company_credentials_enabled: false },
    effective: { environment: 'beta', problem: '' },
    environments: [environment('beta'), environment('production')],
    ...overrides,
  };
}

const SUNAT_INTEGRATION = {
  id: 'sunat', label: 'SUNAT · Facturación electrónica', category: 'fiscal', scope: 'platform',
  description: 'La Clave SOL y el certificado de la instalación.', supported_modes: [],
  state: 'ACTIVE', source: 'panel', company: null,
  active: {
    public: { ruc: RUC, sol_user: 'USUARIO1', environment: 'beta' },
    secrets: { sol_password: { configured: true }, certificate_p12: { configured: true } },
    enabled: true, paused: false, validated: true, version: 1, last_tested_at: null, last_test_status: '',
    last_test_message: '', updated_at: null, updated_by: 'master', mode: '', activation_confirmation: null,
  },
  draft: null, env: null, interruption: null, store_available: true,
  fields: [
    { name: 'ruc', label: 'RUC', kind: 'text', required: true, secret: false, help: '' },
    { name: 'sol_password', label: 'Clave SOL', kind: 'text', required: true, secret: true, help: '' },
  ],
  test_fields: [],
};

const CREDENTIALS = {
  company: { id: 3, name: 'Taller', has_valid_ruc: true },
  switch_enabled: false, installation_owner: true, production_allowed: false, can_manage: true,
  can_manage_production: true,
  environments: ['beta', 'production'].map((name) => ({
    environment: name, label: name, active: null, draft: null, history: [], activation_word: 'ACTIVAR',
    revoke_word: 'REVOCAR', master_only: name === 'production',
  })),
};

let current: FiscalOverview;
let calls: { method: string; url: string; body: Record<string, unknown> | null }[];
let importAnswer: (() => Response) | null;

const json = (status: number, body: unknown) => {
  const copy = JSON.parse(JSON.stringify(body));
  return { ok: status < 400, status, json: async () => copy } as Response;
};

beforeEach(() => {
  current = overview();
  calls = [];
  importAnswer = null;
  send.mockReset();
  send.mockImplementation(async (input: RequestInfo | URL, init: RequestInit = {}) => {
    const url = String(input);
    const method = init.method ?? 'GET';
    calls.push({ method, url, body: init.body ? JSON.parse(String(init.body)) : null });
    if (url.includes('/admin/fiscal-overview/')) return json(200, current);
    if (url.includes('/import/')) {
      return importAnswer ? importAnswer() : json(200, { outcome: 'created', review: current.environments[0].import });
    }
    if (url.includes('/admin/fiscal-credentials/')) return json(200, CREDENTIALS);
    if (url.includes('/admin/integrations/sunat/')) return json(200, SUNAT_INTEGRATION);
    if (url.includes('/admin/fiscal-series/')) {
      return json(200, { companies: [], company: null, series: [], branches: [], document_types: [], environments: [] });
    }
    return json(404, { detail: 'no' });
  });
});

const requests = (method: string, fragment: string) => calls.filter((c) => c.method === method && c.url.includes(fragment));

async function openAsMaster() {
  (globalThis as { __ctx?: InternalContext }).__ctx = master();
  render(<SunatPage />);
  return screen.findByRole('group', { name: 'Ambiente' });
}

// -- who ------------------------------------------------------------------------------------

test.each([
  ['el administrador de una empresa, con todas sus capacidades',
    context({ is_platform_admin: false, capabilities: ['company.manage', 'sales.fiscal.credentials.manage'] })],
  ['el operador antiguo, sin empresa', context(null)],
])('%s no ve nada y no se pide nada al servidor', (_who, ctx) => {
  (globalThis as { __ctx?: InternalContext }).__ctx = ctx;
  render(<SunatPage />);

  expect(screen.getByText('Esta sección no está disponible para tu cuenta.')).toBeInTheDocument();
  expect(screen.queryByRole('region', { name: 'Estado de SUNAT' })).toBeNull();
  expect(send).not.toHaveBeenCalled();
});

// -- the screen -----------------------------------------------------------------------------

test('el master ve las ocho secciones, en orden, con su índice, para la empresa elegida en el panel', async () => {
  await openAsMaster();

  expect(screen.getByRole('heading', { level: 1, name: 'Integración SUNAT' })).toBeInTheDocument();
  expect(screen.getByText('Configuración · Integraciones')).toBeInTheDocument();
  const regions = SECTIONS.map((name) => screen.getByRole('region', { name }));
  for (let i = 1; i < regions.length; i += 1) {
    expect(regions[i - 1].compareDocumentPosition(regions[i]) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  }
  const nav = screen.getByRole('navigation', { name: 'Secciones de SUNAT' });
  for (const name of SECTIONS) {
    const link = within(nav).getByRole('link', { name });
    const target = link.getAttribute('href')!.slice(1);
    expect(document.getElementById(target)).toBe(screen.getByRole('region', { name }));
  }
  expect(requests('GET', '/admin/fiscal-overview/').map((c) => c.url)).toEqual([
    expect.stringMatching(/\/admin\/fiscal-overview\/\?company=3$/),
  ]);
  // The G6 panel and the console editor are the existing ones, named for the same company / the installation.
  await waitFor(() => expect(requests('GET', '/admin/fiscal-credentials/?company=3')).toHaveLength(1));
  await waitFor(() => expect(requests('GET', '/admin/integrations/sunat/')).toHaveLength(1));
  expect(requests('GET', '/admin/integrations/sunat/')[0].url).not.toContain('company=');
});

test('a draft is «Preparada (borrador)», never «Activa»', async () => {
  current = overview({
    environments: [
      environment('beta', {
        own_draft: version() as never,
        import: { ...environment('beta').import, state: 'prepared',
          label: 'Preparada: un borrador de esta empresa ya tiene exactamente esas credenciales.' },
      }),
      environment('production'),
    ],
  });
  await openAsMaster();

  const g6 = screen.getByRole('group', { name: 'Migración G6 · BETA' });
  expect(within(g6).getByText('Preparada (borrador)')).toBeInTheDocument();
  expect(within(g6).queryByText('Activa')).toBeNull();
  const card = screen.getByRole('article', { name: 'Credenciales de Integraciones BETA' });
  expect(within(card).getByText(/Versión 2 \(borrador, sin activar\)/)).toBeInTheDocument();
  expect(within(card).getByText('Versión propia activa').nextSibling).toHaveTextContent('Ninguna');
  // Nothing to copy again: the draft already holds them.
  expect(within(card).queryByRole('button', { name: /Copiar desde Integraciones/ })).toBeNull();
});

test('BETA is BETA', async () => {
  await openAsMaster();
  const env = screen.getByRole('group', { name: 'Ambiente' });
  expect(within(env).getByText('BETA')).toBeInTheDocument();
  expect(within(env).queryByText('PRODUCCIÓN')).toBeNull();
});

test('PRODUCCIÓN is PRODUCCIÓN', async () => {
  current = overview({
    effective: { environment: 'production', problem: '' },
    console: { ...overview().console, environment: 'production' },
  });
  await openAsMaster();
  const env = screen.getByRole('group', { name: 'Ambiente' });
  expect(within(env).getByText('PRODUCCIÓN')).toBeInTheDocument();
  expect(within(env).queryByText('BETA')).toBeNull();
});

test('when the server would refuse to issue, that is the state: never «BETA» in its place', async () => {
  const problem = 'SUNAT PRODUCCIÓN está activa para otro contribuyente: esta empresa no emite con esas credenciales, ni en producción ni en BETA.';
  current = overview({ effective: { environment: null, problem } });
  await openAsMaster();

  const env = screen.getByRole('group', { name: 'Ambiente' });
  expect(within(env).getByText('Bloqueado: no se emite')).toBeInTheDocument();
  expect(within(env).getByText(problem)).toBeInTheDocument();
  expect(within(env).queryByText('BETA')).toBeNull();
  expect(within(env).queryByText('PRODUCCIÓN')).toBeNull();
  const section = screen.getByRole('region', { name: 'Ambiente BETA / PRODUCCIÓN' });
  expect(within(section).getByText(`Bloqueado: ${problem}`)).toBeInTheDocument();
});

// -- the import -----------------------------------------------------------------------------

test('copying the console credentials needs the exact word, is sent once and refreshes everything', async () => {
  await openAsMaster();
  await waitFor(() => expect(requests('GET', '/admin/fiscal-credentials/?company=3')).toHaveLength(1));
  const card = screen.getByRole('article', { name: 'Credenciales de Integraciones BETA' });
  fireEvent.click(within(card).getByRole('button', { name: 'Copiar desde Integraciones (sin volver a escribirlas)' }));

  const form = within(card).getByRole('form', { name: 'Copiar credenciales BETA' });
  expect(within(form).getByText(/Crea un BORRADOR de esta empresa .* no activa nada\./)).toBeInTheDocument();
  const submit = within(form).getByRole('button', { name: 'Copiar a un borrador' });
  const word = within(form).getByLabelText(`Escribe MIGRAR ${RUC} para confirmar`);
  expect(submit).toBeDisabled();
  fireEvent.change(word, { target: { value: 'MIGRAR' } });
  expect(submit).toBeDisabled();
  fireEvent.submit(form);
  expect(requests('POST', '/import/')).toHaveLength(0);

  // After the import the server says the draft holds them.
  const afterwards = overview({
    environments: [
      environment('beta', {
        own_draft: version() as never,
        import: { ...environment('beta').import, state: 'prepared', label: 'Preparada: ya hay un borrador.' },
      }),
      environment('production'),
    ],
  });
  importAnswer = () => {
    current = afterwards;
    return json(200, { outcome: 'created', verified: { ok: true, status: 'ok', message: 'Certificado vigente.', row_version: 1 },
      review: afterwards.environments[0].import });
  };
  fireEvent.change(word, { target: { value: `MIGRAR ${RUC}` } });
  expect(submit).toBeEnabled();
  fireEvent.click(submit);
  fireEvent.click(submit);

  expect(await within(card).findByRole('status')).toHaveTextContent(/Borrador creado .* No se activó nada\./);
  const posted = requests('POST', '/import/');
  expect(posted).toHaveLength(1);
  expect(posted[0].url).toMatch(/\/admin\/fiscal-credentials\/beta\/import\/\?company=3$/);
  expect(posted[0].body).toEqual({ confirm: `MIGRAR ${RUC}` });
  await waitFor(() => expect(within(screen.getByRole('group', { name: 'Migración G6 · BETA' }))
    .getByText('Preparada (borrador)')).toBeInTheDocument());
  expect(requests('GET', '/admin/fiscal-overview/')).toHaveLength(2);
  await waitFor(() => expect(requests('GET', '/admin/fiscal-credentials/?company=3')).toHaveLength(2));
});

test('production asks for its own word and says activating needs the owner\'s GO', async () => {
  await openAsMaster();
  const card = screen.getByRole('article', { name: 'Credenciales de Integraciones PRODUCCIÓN' });
  fireEvent.click(within(card).getByRole('button', { name: /Copiar desde Integraciones/ }));
  const form = within(card).getByRole('form', { name: 'Copiar credenciales PRODUCCIÓN' });
  expect(within(form).getByText(/Activarlo requiere el GO del propietario/)).toBeInTheDocument();
  // The BETA word does not open a production draft.
  fireEvent.change(within(form).getByLabelText(`Escribe MIGRAR PRODUCCION ${RUC} para confirmar`), {
    target: { value: `MIGRAR ${RUC}` },
  });
  expect(within(form).getByRole('button', { name: 'Copiar a un borrador' })).toBeDisabled();
});

test('a refused import shows the server\'s words and reloads the state as it is now', async () => {
  importAnswer = () => json(409, { detail: 'Hay otro borrador abierto con credenciales distintas: descártalo antes de copiar.' });
  await openAsMaster();
  const card = screen.getByRole('article', { name: 'Credenciales de Integraciones BETA' });
  fireEvent.click(within(card).getByRole('button', { name: /Copiar desde Integraciones/ }));
  fireEvent.change(within(card).getByLabelText(`Escribe MIGRAR ${RUC} para confirmar`), { target: { value: `MIGRAR ${RUC}` } });
  fireEvent.click(within(card).getByRole('button', { name: 'Copiar a un borrador' }));
  expect(await within(card).findByRole('alert')).toHaveTextContent('Hay otro borrador abierto');
  await waitFor(() => expect(requests('GET', '/admin/fiscal-overview/')).toHaveLength(2));
  expect(requests('POST', '/import/')).toHaveLength(1);
});

test('with issuing switched off the environment is never shown as issuing', async () => {
  current = overview();
  (current.effective as Record<string, unknown>).issuing_enabled = false;
  await openAsMaster();
  expect((await screen.findAllByText('BETA · emisión apagada')).length).toBeGreaterThan(0);
});

// -- secrets and diagnosis ------------------------------------------------------------------

test('no secret reaches the screen, even one the server should never have sent', async () => {
  current = overview();
  (current.console as Record<string, unknown>).sol_password = SECRET;
  (current.environments[0].import as Record<string, unknown>).certificate_password = SECRET;
  await openAsMaster();
  await screen.findByRole('heading', { name: 'SUNAT · Facturación electrónica' });

  expect(document.body.textContent).not.toContain(SECRET);
  for (const input of Array.from(document.querySelectorAll('input'))) {
    expect((input as HTMLInputElement).value).not.toContain(SECRET);
    if ((input as HTMLInputElement).type === 'password') expect((input as HTMLInputElement).value).toBe('');
  }
  // The SOL user is the server's masked one.
  const card = screen.getByRole('article', { name: 'Credenciales de Integraciones BETA' });
  expect(within(card).getByText('US••••••')).toBeInTheDocument();
});

test('a NO-GO preflight is shown as NO-GO, with its checks', async () => {
  current = overview({
    environments: [
      environment('beta'),
      environment('production', {
        preflight: { verdict: 'NO-GO', checks: [
          { level: 'NO-GO', area: 'Interruptor', detail: 'FISCAL_PRODUCTION_ENABLED está apagado.' },
          { level: 'AVISO', area: 'Certificado', detail: 'Vence en 45 días.' },
        ] },
      }),
    ],
  });
  await openAsMaster();

  const summary = screen.getByRole('group', { name: 'Preflight PRODUCCIÓN' });
  expect(within(summary).getByText('NO-GO')).toBeInTheDocument();
  expect(within(summary).getByText('1 bloqueo · 1 aviso')).toBeInTheDocument();
  expect(within(screen.getByRole('group', { name: 'Preflight BETA' })).getByText('GO')).toBeInTheDocument();
  const checks = screen.getByRole('list', { name: 'Comprobaciones PRODUCCIÓN' });
  expect(within(checks).getByText('FISCAL_PRODUCTION_ENABLED está apagado.')).toBeInTheDocument();
  expect(within(checks).getAllByText('NO-GO')).toHaveLength(1);
});

test('the server switches are facts, with no button to change them', async () => {
  await openAsMaster();
  const section = screen.getByRole('region', { name: 'Ambiente BETA / PRODUCCIÓN' });
  expect(within(section).getByText('FISCAL_PRODUCTION_ENABLED')).toBeInTheDocument();
  expect(within(section).getByText('FISCAL_CONSULT_ENABLED')).toBeInTheDocument();
  expect(within(section).getByText('FISCAL_COMPANY_CREDENTIALS_ENABLED')).toBeInTheDocument();
  expect(within(section).getByText(/Los cambia sólo el operador, con el GO del propietario/)).toBeInTheDocument();
  expect(within(section).queryByRole('button')).toBeNull();
  const activation = screen.getByRole('region', { name: 'Activación y pausa' });
  expect(within(activation).getByText(/Activar PRODUCCIÓN requiere el GO del propietario/)).toBeInTheDocument();
});

// -- the series and the older pages ---------------------------------------------------------

test('the series editor opens on demand, for the company on screen, with no company selector', async () => {
  await openAsMaster();
  const section = screen.getByRole('region', { name: 'Series fiscales' });
  expect(within(section).getByRole('table', { name: 'Series BETA' })).toHaveTextContent('F001');
  expect(within(section).getByText('Sin series en PRODUCCIÓN.')).toBeInTheDocument();
  expect(requests('GET', '/admin/fiscal-series/')).toHaveLength(0);

  const details = section.querySelector('details')!;
  details.open = true;
  fireEvent(details, new Event('toggle'));
  await waitFor(() => expect(requests('GET', '/admin/fiscal-series/')).toHaveLength(1));
  expect(requests('GET', '/admin/fiscal-series/')[0].url).toMatch(/\?company=3$/);
  expect(within(section).queryByRole('combobox', { name: 'Empresa' })).toBeNull();
});

test('Series fiscales tells the master where SUNAT lives now', async () => {
  const FiscalSeriesPage = require('@/app/admin/settings/fiscal-series/page').default;
  (globalThis as { __ctx?: InternalContext }).__ctx = master();
  render(<FiscalSeriesPage />);
  expect(screen.getByRole('link', { name: 'Integración SUNAT' })).toHaveAttribute('href', '/admin/settings/integrations/sunat');
  await waitFor(() => expect(requests('GET', '/admin/fiscal-series/')).toHaveLength(1));
});
