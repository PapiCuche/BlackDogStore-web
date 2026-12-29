/**
 * El comprobante electrónico, desde el navegador.
 *
 * Ninguna de estas funciones decide si un documento es fiscalmente válido: eso
 * lo dice el backend en `status`. Aquí sólo se transporta.
 */

import { API_BASE } from "./api";
import { fetchWithAuth } from "./auth";

export type FiscalDocument = {
  id: number;
  order_id: number;
  document_type: string;
  document_type_label: string;
  /** `F001-1`, tal como va en el XML y en el nombre del archivo. */
  identifier: string;
  series: string;
  number: number;
  environment: string;
  environment_label: string;
  status: string;
  status_label: string;
  issued_at: string;
  currency: string;
  /** Cadenas, no números: un importe que pasa por `number` deja de ser exacto. */
  taxable_amount: string;
  tax_amount: string;
  total: string;
  customer_doc_number: string;
  customer_legal_name: string;
  response_code: string;
  response_message: string;
  is_accepted: boolean;
  has_xml: boolean;
  has_cdr: boolean;
  attempts: number;
  /** Pistas para la interfaz. El backend las vuelve a comprobar. */
  can_submit: boolean;
  can_retry: boolean;
  can_download_pdf: boolean;
  /** Se consulta su constancia (`getStatusCdr`): un envío incierto o con error. */
  can_reconcile?: boolean;
  /** El último envío pudo llegar a SUNAT: nunca se reenvía, se consulta su constancia. */
  submission_uncertain?: boolean;
  /**
   * SUNAT contestó 1033: tiene este número registrado con OTROS datos. Ningún
   * veredicto se aplica solo; lo revisa una persona.
   */
  registered_with_other_data?: boolean;
  /** Sólo en la respuesta de `reconcileFiscalDocument`: qué contestó la consulta. */
  reconcile_action?: string;
  /**
   * FISCAL-BOLETA-STATE. Una boleta queda «Firmado» para siempre: SUNAT la conoce por el Resumen Diario que la
   * lleva. El último resumen que la informa, o `null` si todavía no está en ninguno. Nulo en una factura.
   */
  daily_summary?: FiscalDailySummaryRef | null;
  /** Dónde está la boleta ante SUNAT, en una frase del backend. Nulos en una factura (se envía sola). */
  sunat_state?: string | null;
  sunat_state_label?: string | null;
  sunat_state_tone?: FiscalSunatTone | null;
};

export type FiscalSunatTone = "ok" | "info" | "warn";

export type FiscalDailySummaryRef = {
  /** `RC-yyyyMMdd-N`. */
  identifier: string;
  status: string;
  status_label: string;
  /** La fecha de emisión de las boletas que informa (ISO). */
  reference_date: string;
};

async function readDetail(res: Response, fallback: string): Promise<string> {
  try {
    const body = await res.json();
    return typeof body?.detail === "string" ? body.detail : fallback;
  } catch {
    return fallback;
  }
}

/** El comprobante de esta venta, o `null` si todavía no existe. */
export async function fetchFiscalDocument(
  orderId: number,
): Promise<FiscalDocument | null> {
  const res = await fetchWithAuth(
    `${API_BASE}/admin/orders/${orderId}/fiscal-document/`,
  );
  if (res.status === 404) return null;
  if (!res.ok) throw new Error(await readDetail(res, "No se pudo consultar el comprobante."));
  return res.json();
}

/**
 * SUNAT C3b · D1 — lo que sería «Preparar» ANTES de hacerlo: empresa y RUC, ambiente, tipo, serie y si se puede
 * emitir ahora. Sólo lectura: no reserva número ni devuelve secretos. El servidor vuelve a decidir al emitir.
 */
export type FiscalIssueContext = {
  /** `legal_name`: la razón social, el emisor ante SUNAT; `name`, el nombre comercial. */
  company: { name: string; legal_name: string; tax_id: string };
  /** `beta` · `production` · `production_unavailable` · vacío. */
  environment: string;
  environment_label: string;
  environment_notice: string;
  document_type: string;
  document_label: string;
  series: string | null;
  can_issue: boolean;
  /** En PRODUCCIÓN: la emisión real se confirma expresamente. */
  requires_confirmation: boolean;
  problems: string[];
  document: { id: number; identifier: string; environment: string } | null;
};

export async function fetchFiscalIssueContext(orderId: number): Promise<FiscalIssueContext> {
  const res = await fetchWithAuth(`${API_BASE}/admin/orders/${orderId}/fiscal-document/context/`);
  if (!res.ok) throw new Error(await readDetail(res, "No se pudo consultar qué se emitiría."));
  return res.json();
}

/**
 * Un 409 al preparar: `environment_changed` (el ambiente no es el que se mostró), `environment_missing` (no se
 * indicó: desde el 2026-11-30 nunca se lee como BETA) o `production_confirmation_required`. No se emitió nada;
 * `environment` es el que opera el servidor ahora.
 */
export class FiscalIssueRefused extends Error {
  code: string;
  environment: string;
  /** C3b: the sale already has a document of ANOTHER environment (its identifier and environment), if that is why. */
  document: { id: number; identifier: string; environment: string } | null;
  constructor(message: string, code: string, environment: string,
    document: { id: number; identifier: string; environment: string } | null = null) {
    super(message);
    this.name = "FiscalIssueRefused";
    this.code = code;
    this.environment = environment;
    this.document = document;
  }
}

/**
 * Prepara (numera) y firma. NO habla con SUNAT: eso es `submitFiscalDocument`.
 *
 * `confirm`: para un documento NUEVO, el ambiente que se mostró y, en producción, la confirmación expresa de la
 * emisión real. Para firmar uno que ya existe no hace falta: conserva su ambiente y su número.
 */
export async function issueFiscalDocument(
  orderId: number,
  confirm?: { expected_environment: string; confirm_real_emission?: boolean },
): Promise<FiscalDocument> {
  const res = await fetchWithAuth(
    `${API_BASE}/admin/orders/${orderId}/fiscal-document/`,
    confirm ? { method: "POST", body: JSON.stringify(confirm) } : { method: "POST" },
  );
  if (res.status === 409) {
    const body = await res.json().catch(() => null) as {
      detail?: unknown; code?: unknown; environment?: unknown;
      document?: { id: number; identifier: string; environment: string } | null;
    } | null;
    if (body && typeof body.code === "string") {
      throw new FiscalIssueRefused(
        typeof body.detail === "string" ? body.detail : "No se emitió nada.", body.code, String(body.environment ?? ""),
        body.document && typeof body.document.identifier === "string" ? body.document : null);
    }
    throw new Error(typeof body?.detail === "string" ? body.detail : "No se pudo emitir la factura.");
  }
  if (!res.ok) throw new Error(await readDetail(res, "No se pudo emitir la factura."));
  return res.json();
}

/**
 * Envía o reintenta. Siempre el MISMO documento: misma serie, mismo correlativo
 * y mismo XML firmado. Un reintento no emite nada nuevo.
 */
export async function submitFiscalDocument(
  documentId: number,
): Promise<FiscalDocument> {
  const res = await fetchWithAuth(
    `${API_BASE}/admin/fiscal-documents/${documentId}/submit/`,
    { method: "POST" },
  );
  if (!res.ok) {
    // 409 significa que ya hay un envío en curso, no que algo haya fallado.
    throw new Error(await readDetail(res, "No se pudo enviar el comprobante."));
  }
  return res.json();
}

/**
 * Consulta en SUNAT la constancia (CDR) del MISMO comprobante, ya emitido. No
 * reenvía, no reserva otro correlativo: si SUNAT tiene un veredicto, el backend lo
 * aplica; si no, el comprobante sigue igual y `reconcile_action` dice por qué.
 */
export async function reconcileFiscalDocument(
  documentId: number,
): Promise<FiscalDocument> {
  const res = await fetchWithAuth(
    `${API_BASE}/admin/fiscal-documents/${documentId}/reconcile/`,
    { method: "POST" },
  );
  if (!res.ok) {
    throw new Error(await readDetail(res, "No se pudo consultar la constancia en SUNAT."));
  }
  return res.json();
}

const ARTIFACT_PATH: Record<string, string> = {
  pdf: "pdf/",
  ticket: "pdf/?formato=ticket80",
  xml: "xml/",
  cdr: "cdr/",
};

/**
 * Descarga un artefacto y deja que el navegador lo guarde.
 *
 * EL NOMBRE LO PONE EL SERVIDOR. Componerlo aquí acabaría produciendo un nombre
 * distinto del que SUNAT espera, que es exactamente el defecto que ya apareció
 * una vez con la nota interna.
 */
export async function downloadFiscalArtifact(
  documentId: number,
  kind: "pdf" | "ticket" | "xml" | "cdr",
): Promise<void> {
  const res = await fetchWithAuth(
    `${API_BASE}/admin/fiscal-documents/${documentId}/${ARTIFACT_PATH[kind]}`,
  );
  if (!res.ok) throw new Error(await readDetail(res, "No se pudo descargar el archivo."));

  const disposition = res.headers.get("Content-Disposition") ?? "";
  const served = /filename="([^"]+)"/.exec(disposition)?.[1];

  const url = URL.createObjectURL(await res.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = served ?? `comprobante-${documentId}.${kind === "ticket" ? "pdf" : kind}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

/**
 * FISCAL-ANNUL-01 · PR-4 — la caja dice si el comprobante de esta venta se entregó al cliente.
 *
 * `true` registra la ENTREGA (el otorgamiento, que cierra la comunicación de baja); `false` registra que NO se
 * entregó, sin ser la atestación firmada de una baja. Imprimir no es entregar: sólo esto lo registra. El servidor
 * resuelve el comprobante del pedido y comprueba empresa, sucursal y permiso de caja.
 */
export type FiscalDeliveryResult = {
  document_id: number;
  identifier: string;
  delivered: boolean;
  granted_at: string | null;
  granted_method: string;
};

export async function confirmFiscalDelivery(orderId: number, delivered: boolean): Promise<FiscalDeliveryResult> {
  const res = await fetchWithAuth(`${API_BASE}/admin/orders/${orderId}/fiscal-document/delivery/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ delivered }),
  });
  if (!res.ok) throw new Error(await readDetail(res, "No se pudo registrar la entrega del comprobante."));
  return res.json();
}
