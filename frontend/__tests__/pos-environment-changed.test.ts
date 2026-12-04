/**
 * C3b — the till's answer to 409 `environment_changed`: nothing was charged (the in-flight mark is
 * forgotten like any refusal), the key stays for the same basket, and the new environment travels
 * with the error so the screen can show it before charging again.
 */
import { isDefinitiveRefusal, keyAfterFailure } from '@/app/admin/lib/pos-in-flight';
import {
  fiscalBadge, needsRealEmissionConfirmation, realEmissionText, withEnvironment,
} from '@/app/admin/sales/pos/PosReceiptSelector';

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

it('the till relabels from the 409 at once, then reads the fresh options only through the guarded helper', () => {
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { readFileSync } = require('fs') as typeof import('fs');
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  const { join } = require('path') as typeof import('path');
  const page = readFileSync(join(__dirname, '..', 'app', 'admin', 'sales', 'pos', 'page.tsx'), 'utf8');
  const start = page.indexOf('err instanceof PosEnvironmentChangedError');
  const branch = page.slice(start, page.indexOf('} else if (err instanceof PosStockError)', start));
  expect(branch).toContain('relabelledOptions(current.receipt_options, environment)');
  expect(branch).toContain('freshReceiptOptions(askedFor, fetchPosContext, () => companyRef.current)');
  expect(branch.match(/fetchPosContext\(/g)).toBeNull();     // never called directly, unguarded
});

describe('C3b — owner decisions 2026-11-30: the environment is explicit and a real emission is confirmed', () => {
  function answer(body: Record<string, unknown>) {
    document.cookie = 'csrftoken=csrf';
    global.fetch = jest.fn(async () => ({
      status: 409, ok: false, headers: { get: () => null }, clone() { return this; },
      json: () => Promise.resolve(body),
    })) as unknown as typeof fetch;
  }

  it.each(['environment_missing', 'production_confirmation_required'])(
    '409 %s is an environment refusal carrying its code and the environment operated now', async (code) => {
      answer({ detail: 'No se cobró nada.', code, environment: 'production' });
      const failure = await posSale(3, { idempotency_key: 'clave-0002' } as never).catch((e: unknown) => e);
      expect(failure).toBeInstanceOf(PosEnvironmentChangedError);
      expect(failure).toMatchObject({ code, environment: 'production' });
      expect(keyAfterFailure(failure, 'clave-0002')).toBe('clave-0002');   // nothing written: the same key again
    });

  it('only a fiscal option in PRODUCCIÓN needs the confirmation', () => {
    expect(needsRealEmissionConfirmation({ value: 'boleta', environment: 'production' })).toBe(true);
    expect(needsRealEmissionConfirmation({ value: 'boleta', environment: 'beta' })).toBe(false);
    expect(needsRealEmissionConfirmation({ value: 'boleta', environment: 'production_unavailable' })).toBe(false);
    expect(needsRealEmissionConfirmation({ value: 'sales_note', environment: 'production' })).toBe(false);
    expect(needsRealEmissionConfirmation(null)).toBe(false);
  });

  it('the confirmation names the document, its series in the selling branch, PRODUCCIÓN and the issuer', () => {
    const option = { label: 'Factura electrónica', issuer: { legal_name: 'EMPRESA SAC', tax_id: '20100066603' },
      series: { '4': 'F001', '9': 'F002' } };
    const text = realEmissionText(option, 9);
    expect(text).toContain('REAL ante SUNAT (PRODUCCIÓN)');
    expect(text).toContain('factura electrónica, serie F002, a nombre de EMPRESA SAC, RUC 20100066603');
    expect(realEmissionText(option, null)).not.toContain('serie');
  });

  it('the till sends the confirmation, blocks «Cobrar» without it and asks again after any environment refusal', () => {
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { readFileSync } = require('fs') as typeof import('fs');
    // eslint-disable-next-line @typescript-eslint/no-require-imports
    const { join } = require('path') as typeof import('path');
    const page = readFileSync(join(__dirname, '..', 'app', 'admin', 'sales', 'pos', 'page.tsx'), 'utf8');
    expect(page).toContain('...(needsRealConfirmation ? { confirm_real_emission: realConfirmedNow } : {})');
    expect(page).toContain('(needsRealConfirmation && !realConfirmedNow) ||');
    const start = page.indexOf('err instanceof PosEnvironmentChangedError');
    const branch = page.slice(start, page.indexOf('} else if (err instanceof PosStockError)', start));
    expect(branch).toContain('setRealConfirmed(false)');
    expect(branch).toContain('environmentRefusalText(err.code, environment)');
  });
});

describe('C3b — re-review of #476: nothing of the old environment survives a 409', () => {
  it('another environment drops the issuer and the series read for the old one; the same keeps them', () => {
    const boleta = { value: 'boleta', label: 'Boleta electrónica', branches: [4], environment: 'production',
      issuer: { legal_name: 'EMPRESA SAC', tax_id: '20100066603' }, series: { '4': 'B001' } };
    const beta = withEnvironment(boleta, 'beta');
    expect(beta).not.toHaveProperty('issuer');
    expect(beta).not.toHaveProperty('series');
    expect(withEnvironment(boleta, 'production')).toMatchObject({ issuer: boleta.issuer, series: boleta.series });
  });

  it('a 409 for a document of another environment carries that document', async () => {
    const { issueFiscalDocument, FiscalIssueRefused } =
      jest.requireActual('@/app/lib/fiscal') as typeof import('@/app/lib/fiscal');
    document.cookie = 'csrftoken=csrf';
    global.fetch = jest.fn(async () => ({
      status: 409, ok: false, headers: { get: () => null }, clone() { return this; },
      json: () => Promise.resolve({ detail: 'Esta venta ya tiene el comprobante F001-1 de PRODUCCIÓN', code: 'environment_changed',
        environment: 'beta', document_environment: 'production',
        document: { id: 9, identifier: 'F001-1', environment: 'production' } }),
    })) as unknown as typeof fetch;
    const failure = await issueFiscalDocument(5, { expected_environment: 'beta' }).catch((e: unknown) => e);
    expect(failure).toBeInstanceOf(FiscalIssueRefused);
    expect(failure).toMatchObject({ code: 'environment_changed', environment: 'beta',
      document: { identifier: 'F001-1', environment: 'production' } });
  });
});
