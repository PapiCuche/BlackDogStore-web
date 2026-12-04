/**
 * SUNAT 1033 — la revisión administrativa, desde el navegador (docs/adr-fiscal-1033-review.md).
 *
 * NO ES UN VEREDICTO FISCAL. Registrar una revisión no acepta ni rechaza el
 * comprobante, no cambia su estado, no lo reenvía y no libera su número. Aquí
 * sólo se transporta: quién puede registrar (`can_record`) lo dice el servidor,
 * que vuelve a comprobarlo.
 */

import { API_BASE } from "./api";
import { fetchWithAuth } from "./auth";

export type AdministrativeReviewOutcome = "other_document" | "same_document" | "inconclusive";

export type AdministrativeReviewEvidence = {
  id: number;
  mime_type: string;
  byte_size: number;
  sha256: string;
};

export type AdministrativeReview = {
  id: number;
  sequence: number;
  outcome: AdministrativeReviewOutcome;
  outcome_label: string;
  accountant_name: string;
  accountant_registration: string;
  portal_result: string;
  notes: string;
  document_status: string;
  document_status_label: string;
  corrects: number | null;
  corrects_sequence: number | null;
  reviewed_by: string;
  created_at: string;
  evidence: AdministrativeReviewEvidence[];
};

/** Lo que ve quien tiene `sales.fiscal.view`: si se revisó, cuándo y con qué resultado. Nada más (P3). */
export type AdministrativeReviewSummary = {
  reviewed: boolean;
  last_reviewed_at: string | null;
  last_outcome: AdministrativeReviewOutcome | "";
  last_outcome_label: string;
  text: string;
};

export type AdministrativeReviewList = {
  identifier: string;
  /** Algún envío recibió 1033 y el comprobante sigue sin veredicto. */
  applies: boolean;
  /** Sólo el MASTER, y sólo si aplica. El servidor lo vuelve a comprobar. */
  can_record: boolean;
  can_download_evidence: boolean;
  notice: string;
  summary: AdministrativeReviewSummary;
  /** Sólo el MASTER: el servidor no los manda a nadie más. */
  outcomes?: { value: AdministrativeReviewOutcome; label: string }[];
  /** Sólo el MASTER. La más reciente primero. */
  reviews?: AdministrativeReview[];
};

export type AdministrativeReviewInput = {
  confirm: string;
  outcome: AdministrativeReviewOutcome | "";
  accountant_name: string;
  accountant_registration: string;
  portal_result: string;
  notes: string;
  corrects: number | null;
  evidence: File[];
};

/** Un rechazo del servidor, con los campos que fallaron (nunca sus valores). */
export class AdministrativeReviewRefused extends Error {
  readonly errors: Record<string, string>;

  constructor(message: string, errors: Record<string, string> = {}) {
    super(message);
    this.name = "AdministrativeReviewRefused";
    this.errors = errors;
  }
}

const base = (documentId: number) => `${API_BASE}/admin/fiscal-documents/${documentId}/administrative-reviews/`;

async function readError(res: Response, fallback: string): Promise<AdministrativeReviewRefused> {
  try {
    const body = await res.json();
    const errors = body && typeof body.errors === "object" && body.errors ? body.errors : {};
    return new AdministrativeReviewRefused(typeof body?.detail === "string" ? body.detail : fallback, errors);
  } catch {
    return new AdministrativeReviewRefused(fallback);
  }
}

export async function fetchAdministrativeReviews(documentId: number): Promise<AdministrativeReviewList> {
  const res = await fetchWithAuth(base(documentId));
  if (!res.ok) throw await readError(res, "No se pudo consultar la revisión administrativa.");
  return res.json();
}

/** Registra UNA revisión. Nada se edita: corregir es registrar otra que nombra a la anterior. */
export async function recordAdministrativeReview(
  documentId: number,
  input: AdministrativeReviewInput,
): Promise<AdministrativeReview> {
  const form = new FormData();
  form.append("confirm", input.confirm);
  form.append("outcome", input.outcome);
  form.append("accountant_name", input.accountant_name);
  form.append("accountant_registration", input.accountant_registration);
  form.append("portal_result", input.portal_result);
  form.append("notes", input.notes);
  if (input.corrects !== null) form.append("corrects", String(input.corrects));
  for (const file of input.evidence) form.append("evidence", file);
  // Con FormData, sin Content-Type: lo pone el navegador con su boundary.
  const res = await fetchWithAuth(base(documentId), { method: "POST", body: form });
  if (!res.ok) throw await readError(res, "No se pudo registrar la revisión administrativa.");
  return (await res.json()).review;
}

/** Descarga una evidencia (sólo el MASTER). El nombre lo pone el servidor. */
export async function downloadReviewEvidence(documentId: number, evidenceId: number): Promise<void> {
  const res = await fetchWithAuth(`${base(documentId)}evidence/${evidenceId}/`);
  if (!res.ok) throw await readError(res, "No se pudo descargar la evidencia.");
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const served = /filename="([^"]+)"/.exec(disposition)?.[1];
  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = served ?? `evidencia-${evidenceId}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}
