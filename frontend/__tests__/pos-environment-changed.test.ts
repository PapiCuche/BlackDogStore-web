/**
 * C3b — the till's answer to 409 `environment_changed`: nothing was charged (the in-flight mark is
 * forgotten like any refusal), the key stays for the same basket, and the new environment travels
 * with the error so the screen can show it before charging again.
 */
import { isDefinitiveRefusal, keyAfterFailure } from '@/app/admin/lib/pos-in-flight';
import { fiscalBadge, withEnvironment } from '@/app/admin/sales/pos/PosReceiptSelector';

const { posSale, PosConflictError, PosEnvironmentChangedError } =
  jest.requireActual('@/app/admin/lib/internal-api') as typeof import('@/app/admin/lib/internal-api');

it('is a PosEnvironmentChangedError (a conflict) carrying the environment the server operates now', async () => {
  document.cookie = 'csrftoken=csrf';
  global.fetch = jest.fn(async () => ({
    status: 409, ok: false, headers: { get: () => null }, clone() { return this; },
    json: () => Promise.resolve({ detail: 'El ambiente de SUNAT cambió…', code: 'environment_changed', environment: 'production' }),
  })) as unknown as typeof fetch;
  const failure = await posSale(3, { idempotency_key: 'clave-0001', expected_environment: 'beta' } as never)
    .catch((e: unknown) => e);
  expect(failure).toBeInstanceOf(PosEnvironmentChangedError);
  expect(failure).toBeInstanceOf(PosConflictError);
  expect((failure as InstanceType<typeof PosEnvironmentChangedError>).environment).toBe('production');
  expect(keyAfterFailure(failure, 'clave-0001')).toBe('clave-0001');
  expect(isDefinitiveRefusal(failure)).toBe(false);   // forgotten because it is a PosConflictError
});

it('the till shows the new environment instead of «Pedido existente»', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { readFileSync } = require('fs') as typeof import('fs');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { join } = require('path') as typeof import('path');
  const page = readFileSync(join(__dirname, '..', 'app', 'admin', 'sales', 'pos', 'page.tsx'), 'utf8');
  const environment = page.indexOf('err instanceof PosEnvironmentChangedError');
  const conflict = page.indexOf('} else if (err instanceof PosConflictError)');
  expect(environment).toBeGreaterThan(0);
  expect(environment).toBeLessThan(conflict);
  expect(page).toContain('err instanceof PosStockError || err instanceof PosConflictError');
});

it('relabels fiscal options for the environment the server operates now; the internal note is untouched', () => {
  const boleta = { value: 'boleta', label: 'Boleta electrónica · BETA', branches: [1], environment: 'beta' };
  const note = { value: 'sales_note', label: 'Nota de venta interna', branches: [1] };
  const production = withEnvironment(boleta, 'production');
  expect(production).toMatchObject({ label: 'Boleta electrónica', environment: 'production' });
  expect(fiscalBadge(production.environment)).toBe('Comprobante electrónico · SUNAT');
  expect(withEnvironment(production, 'beta')).toMatchObject({ label: 'Boleta electrónica · BETA', environment: 'beta' });
  expect(withEnvironment(note, 'production')).toBe(note);
  const unavailable = { ...boleta, label: 'Boleta electrónica · Producción elegida, no disponible' };
  expect(withEnvironment(unavailable, 'production').label).toBe('Boleta electrónica');
});

it('the till relabels from the 409 itself and does not reload the context unguarded', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { readFileSync } = require('fs') as typeof import('fs');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { join } = require('path') as typeof import('path');
  const page = readFileSync(join(__dirname, '..', 'app', 'admin', 'sales', 'pos', 'page.tsx'), 'utf8');
  const start = page.indexOf('err instanceof PosEnvironmentChangedError');
  const branch = page.slice(start, page.indexOf('} else if (err instanceof PosStockError)', start));
  expect(branch).toContain('withEnvironment(option, environment)');
  expect(branch).not.toContain('fetchPosContext');
});
