import { storageSet, storageSweep } from '@/app/lib/browser-storage';
import { browserPosPrefill, POS_PREFILL_TTL_MS, sweepPosPrefill } from '@/app/lib/pos-prefill';
import { markEnded, sessionStarted } from '@/app/lib/session-state';

/** POS-QUICK-ITEM-01 — a «Guardar para futuras ventas» handoff nobody opened never stays in the browser. */
describe('pos prefill handoff cleanup', () => {
  beforeEach(() => window.localStorage.clear());

  it('sweeps the stale and unreadable handoffs and keeps a fresh one', () => {
    const now = 1_000_000_000;
    browserPosPrefill.set('fresh', JSON.stringify({ name: 'Cargador', at: now - 1000 }));
    browserPosPrefill.set('stale', JSON.stringify({ name: 'Equipo 356938035643809', at: now - POS_PREFILL_TTL_MS - 1 }));
    browserPosPrefill.set('broken', 'no es json');
    window.localStorage.setItem('ui-theme', 'dark');
    expect(sweepPosPrefill({ now })).toBe(2);
    expect(browserPosPrefill.get('fresh')).not.toBeNull();
    expect(browserPosPrefill.get('stale')).toBeNull();
    expect(window.localStorage.getItem('ui-theme')).toBe('dark');
  });

  it('the end of a session and a new sign-in forget every handoff', () => {
    browserPosPrefill.set('a', JSON.stringify({ name: 'x', at: Date.now() }));
    markEnded('logout');
    expect(browserPosPrefill.get('a')).toBeNull();
    browserPosPrefill.set('b', JSON.stringify({ name: 'y', at: Date.now() }));
    sessionStarted();
    expect(browserPosPrefill.get('b')).toBeNull();
  });

  it('a sweep only reaches a listed prefix', () => {
    storageSet('local', 'ui-theme', 'dark');
    expect(() => storageSweep('local', 'ui-')).toThrow(/not a listed/);
    expect(() => storageSweep('session', 'bds-pos-prefill:')).toThrow(/not a listed/);
  });
});
