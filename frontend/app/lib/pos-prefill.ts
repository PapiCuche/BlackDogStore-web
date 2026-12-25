/**
 * POS-QUICK-ITEM-01 · B — the one door to the «Guardar para futuras ventas» handoff in this browser.
 *
 * The till leaves an article's typed name and price under a one-use key; «Registrar artículo» reads it once and
 * removes it (`registration.draftFromPos`), so the text never travels in a URL or a server log.
 */
import { storageGet, storageRemove, storageSet } from "./browser-storage";

const POS_PREFILL_PREFIX = "bds-pos-prefill:";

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
