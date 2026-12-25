/**
 * POS-QUICK-ITEM-01 · B — the one door to the «Guardar para futuras ventas» handoff in this browser.
 *
 * The till leaves an article's typed name and price under a one-use key; «Registrar artículo» reads it once and
 * removes it (`registration.draftFromPos`), so the text never travels in a URL or a server log.
 */
import { storageGet, storageRemove, storageSet, storageSweep } from "./browser-storage";

const POS_PREFILL_PREFIX = "bds-pos-prefill:";
export const POS_PREFILL_TTL_MS = 10 * 60 * 1000;

export type PosPrefillStore = {
  get: (token: string) => string | null;
  set: (token: string, value: string) => void;
  remove: (token: string) => void;
};

export const browserPosPrefill: PosPrefillStore = {
  get: (token) => storageGet("local", POS_PREFILL_PREFIX + token),
  set: (token, value) => storageSet("local", POS_PREFILL_PREFIX + token, value),
  remove: (token) => storageRemove("local", POS_PREFILL_PREFIX + token),
};

/**
 * Forget the handoffs: every one (`all`, at sign-in and at the end of a session), or those that can no longer be read
 * (stale, unreadable). A handoff nobody opened — a blocked tab, a closed one — never outlives ten minutes of use of
 * this browser, nor the session that wrote it. Storage errors are swallowed: forgetting is best effort.
 */
export function sweepPosPrefill({ all = false, now = Date.now() }: { all?: boolean; now?: number } = {}): number {
  try {
    return storageSweep("local", POS_PREFILL_PREFIX, (_key, value) => {
      if (all || !value) return true;
      try {
        const at = (JSON.parse(value) as { at?: unknown }).at;
        return typeof at !== "number" || now - at > POS_PREFILL_TTL_MS || now < at;
      } catch {
        return true;
      }
    });
  } catch {
    return 0;
  }
}
