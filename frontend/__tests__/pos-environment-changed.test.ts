/**
 * C3b — the till's answer to 409 `environment_changed`: nothing was charged (the in-flight mark is
 * forgotten like any refusal), the key stays for the same basket, and the new environment travels
 * with the error so the screen can show it before charging again.
 */
import { isDefinitiveRefusal, keyAfterFailure } from '@/app/admin/lib/pos-in-flight';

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
