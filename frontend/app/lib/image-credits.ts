/**
 * R25 · IMAGE-CREDITS-01 (D-PRC-9) — the public credit of a picture whose licence requires attribution (CC BY and
 * CC BY-SA, versions 2.0–4.0). The server builds it (`backend/store/image_credits.py`) only for a picture the shop
 * already shows (licence verified by a person); `null` means none is needed. The licence address comes from the
 * server's allowlist, never from what staff typed; this side checks the kind of address again before linking it.
 */
import { API_BASE } from "./api";

export type ImageCredit = {
  /** The attribution as the shop wrote it (author, and the adaptation it made). */
  author_text: string;
  /** «CC BY-SA 4.0». */
  license_name: string;
  /** https://creativecommons.org/licenses/by-sa/4.0/ */
  license_url: string;
  /** The page the picture came from (http/https), or null. */
  source_url: string | null;
  /** BY-SA: the adaptation is shared under the same licence. */
  share_alike: boolean;
};

/** One row of «Créditos de imágenes» (`GET /api/storefront/image-credits/`). `colour` is '' for a model's cover. */
export type PublicImageCredit = {
  /** The model's name; for a variant of an unpublished model, the variant's (the only name the shop shows). */
  model_name: string;
  /** Its model page, or null when the model is not published (the row is then not a link). */
  model_slug: string | null;
  colour: string;
  url: string;
  credit: ImageCredit;
};

export const IMAGE_CREDITS_PATH = "/creditos-imagenes";
export const SHARE_ALIKE_NOTICE = "La adaptación se comparte bajo la misma licencia.";
/** Every external link of a credit: a new tab, without passing this page or its referrer along. */
export const CREDIT_LINK_REL = "noopener noreferrer nofollow";

const LICENCE_ADDRESS = /^https:\/\/creativecommons\.org\/licenses\/by(?:-sa)?\/(?:2\.0|2\.5|3\.0|4\.0)\/$/;

/** The licence address, only when it is one of the allowlisted Creative Commons deeds. */
export function licenceHref(credit: ImageCredit): string | null {
  return LICENCE_ADDRESS.test(credit.license_url) ? credit.license_url : null;
}

/** The source address, only when it is a web page (http or https). */
export function sourceHref(credit: ImageCredit): string | null {
  const address = credit.source_url?.trim();
  if (!address) return null;
  try {
    const url = new URL(address);
    return url.protocol === "http:" || url.protocol === "https:" ? address : null;
  } catch {
    return null;
  }
}

const CC_MODIFIER = "(?:share ?alike|non ?commercial|no ?derivs?|no ?derivatives|compartir ?igual|no ?comercial|sin ?obra ?derivada|sa|nc|nd)";
/** An explicit attribution mention (mirrors `_STRONG` in `backend/store/image_credits.py`). */
const CC_STRONG = new RegExp(
  "\\bcc ?(?:by|attribution|atribucion|reconocimiento)\\b|creativecommons\\.org licenses by\\b|"
  + "(?:^|[,;:(] ?|\\bcc )by(?: (?:sa|nc|nd))* v?\\d\\.\\d\\b|"
  + `\\b(?:attribution|atribucion|reconocimiento) (?:${CC_MODIFIER}\\b|v?\\d\\.\\d\\b)`,
);
/** Only «Creative Commons»: the CC0 / public-domain veto applies to this alone (mirrors `_WEAK`). */
const CC_WEAK = /\bcreative ?commons\b|creativecommons\.org/;
const CC_NO_ATTRIBUTION = /\bcc0\b|\bcc ?zero\b|creative ?commons ?zero|publicdomain|public ?domain|dominio ?publico/;

/**
 * For the panel's hint only (the server decides, `image_credits.is_creative_commons_attribution`): whether a licence
 * text speaks of a Creative Commons licence that requires attribution. An explicit attribution mention always counts
 * («Public domain / CC BY-SA 4.0» too); a bare «Creative Commons» counts unless it is CC0 or a public-domain mark.
 * «cc» alone (a copy line), «by 2/2026» or «reconocimiento de marca … 2.0» do not.
 */
export function looksLikeCcAttribution(license: string): boolean {
  const text = license.normalize("NFKD").replace(/[\u0300-\u036f]/g, "").replace(/[\u2010-\u2015\u2212]/g, "-")
    .toLowerCase().replace(/[\s_/-]+/g, " ").trim();
  if (!text) return false;
  return CC_STRONG.test(text) || (CC_WEAK.test(text) && !CC_NO_ATTRIBUTION.test(text));
}

/** What the panel says next to «verify» when a CC BY / CC BY-SA picture still lacks its credit (the server refuses). */
export const CREDIT_MISSING_NOTICE =
  "Licencia CC BY o CC BY-SA: completa el autor (Atribución) y la dirección de origen en «Editar procedencia» antes de verificarla.";

/** For the panel's hint only: a CC attribution licence whose author or source address is still empty. */
export function creditMissing(source: { license: string; attribution: string; url: string }): boolean {
  return looksLikeCcAttribution(source.license) && (!source.attribution.trim() || !source.url.trim());
}

const SERVER_READ_TIMEOUT_MS = 5000;

/**
 * The credits of THIS storefront's company, read on the server: the backend resolves the company from the request,
 * never from anything the page sends. `null` = the read failed (the page says so instead of «none»).
 */
export async function fetchImageCredits(): Promise<PublicImageCredit[] | null> {
  try {
    const res = await fetch(`${API_BASE}/storefront/image-credits/`, {
      cache: "no-store",
      signal: AbortSignal.timeout(SERVER_READ_TIMEOUT_MS),
    });
    if (!res.ok) return null;
    const data = (await res.json()) as { credits?: unknown };
    return Array.isArray(data?.credits) ? (data.credits as PublicImageCredit[]) : null;
  } catch {
    return null;
  }
}
