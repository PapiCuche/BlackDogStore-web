/**
 * FISCAL-ANNUL-01 · PR-3 — «Facturación › Anulaciones y ajustes SUNAT», desde el navegador.
 *
 * NADA FISCAL SE CALCULA AQUÍ. El mecanismo (comunicación de baja, nota de crédito o bloqueo), su motivo, lo que
 * se emitirá, las consecuencias, el estado del comprobante ante SUNAT y qué acciones se aceptan los decide el
 * servidor (`backend/store/fiscal_annulment_*.py`). Este módulo sólo transporta y pone nombre a los estados.
 *
 * NUNCA «ANULADO» ANTES DE TIEMPO. Sólo `aceptada` (SUNAT aceptó el documento enlazado) se nombra como baja o
 * anulación; cualquier otro estado dice en qué punto está.
 */

import { API_BASE } from "./api";
import { fetchWithAuth } from "./auth";

export type AnnulmentMechanism = "ra" | "rc_void" | "credit_note" | "blocked";

/** Lo que la persona dice que pasó. En esta versión, sólo las tres reversiones totales. */
export type AnnulmentIntent = "anular_operacion" | "error_ruc" | "devolucion_total";

export const ANNULMENT_INTENTS: { value: AnnulmentIntent; label: string; hint: string }[] = [
  {
    value: "anular_operacion",
    label: "Anular la operación",
    hint: "Se emitió por error o la venta no se realizó.",
  },
  {
    value: "error_ruc",
    label: "El RUC del cliente está equivocado",
    hint: "La factura salió a nombre de otro RUC.",
  },
  {
    value: "devolucion_total",
    label: "El cliente devolvió todo",
    hint: "Devolución total de lo vendido.",
  },
];

export const ANNULMENT_STATUSES = [
  "solicitada",
  "validacion_pendiente",
  "lista_para_envio",
  "enviada",
  "pendiente_respuesta",
  "aceptada",
  "rechazada",
  "incierta",
  "requiere_intervencion",
  "descartada",
] as const;

export type AnnulmentStatus = (typeof ANNULMENT_STATUSES)[number];

export const MECHANISM_LABELS: Record<AnnulmentMechanism, string> = {
  ra: "Comunicación de baja",
  rc_void: "Baja por resumen diario",
  credit_note: "Nota de crédito",
  blocked: "Sin ruta automática",
};

/** El motivo, como lo acepta el servidor (3–100 caracteres, sin espacios de sobra). */
export const REASON_MIN = 3;
export const REASON_MAX = 100;

export function normaliseReason(text: string): string {
  return text.split(/\s+/).filter(Boolean).join(" ");
}

export type AnnulmentConsequence = { code: string; label: string; detail: string };

export type AnnulmentPreview = {
  document_id: number;
  identifier: string;
  environment: string;
  intent: string;
  mechanism: AnnulmentMechanism;
  /** The server's name for it; a boleta's credit note says it goes by the daily summary (PR-6). */
  mechanism_label?: string;
  /** PR-6: a boleta's credit note — informed to SUNAT in the daily summary, never sent alone. */
  via_summary?: boolean;
  rule: string;
  note_reason_code: string;
  blocker_code: string;
  detail: string;
  emits: string;
  void_deadline: string | null;
  /**
   * The ONLY thing between this document and a comunicación de baja is the «no otorgado» attestation. Never true with
   * delivery evidence. The screen offers the attestation as a separate step and then asks for the preview again.
   */
  void_if_attested?: boolean;
  /** Whether `not-granted/` would accept THIS caller (issue, plus annul in production). The endpoint still decides. */
  can_attest?: boolean;
  consequences: AnnulmentConsequence[];
  never: string[];
  email_copy: string;
  /** Lo que la persona debe escribir para confirmar. */
  confirm_with: string;
  matrix_version: string;
};

export type AnnulmentArtifact = {
  type: "ra" | "rc_void" | "credit_note";
  id: number;
  identifier: string;
  status: string;
  status_label: string;
  ticket?: string;
  /** Sólo en `rc_void`: la condición de la línea del resumen (siempre «3», baja). */
  condition_code?: string;
  /**
   * Sólo en la nota de una boleta (PR-6): el resumen diario que la lleva, o `null` mientras lo espera. Ausente en
   * la nota de una factura, que se envía sola.
   */
  summary?: AnnulmentCarryingSummary | null;
  has_xml: boolean;
  has_cdr: boolean;
};

export type AnnulmentCarryingSummary = {
  id: number;
  identifier: string;
  status: string;
  status_label: string;
  ticket: string;
};

export type AnnulmentEvent = {
  sequence: number;
  from: string;
  to: string;
  by: string;
  at: string;
  detail: Record<string, unknown>;
};

export type AnnulmentRequest = {
  id: number;
  document_id: number;
  identifier: string;
  document: {
    id: number;
    order_id: number | null;
    identifier: string;
    document_type_label: string;
    customer_legal_name: string;
    currency: string;
    total: string;
    issued_at: string;
    sunat_state: { code: string; label: string };
    has_xml: boolean;
    has_cdr: boolean;
  };
  environment: string;
  intent: string;
  intent_label: string;
  reason: string;
  request_key: string;
  mechanism: AnnulmentMechanism;
  mechanism_label: string;
  rule: string;
  note_reason_code: string;
  blocker_code: string;
  blocker_detail: string;
  intervention_code: string;
  status: AnnulmentStatus;
  status_label: string;
  is_annulled: boolean;
  sunat_code: string;
  sunat_message: string;
  artifact: AnnulmentArtifact | null;
  /** Lo que el servidor aceptaría ahora. La capacidad la vuelve a comprobar cada endpoint. */
  actions: { can_check: boolean; can_withdraw: boolean; can_attest?: boolean };
  requested_by: string;
  created_at: string;
  closed_at: string | null;
  events: AnnulmentEvent[];
  /** Sólo al crear: el paso que no se pudo completar (la solicitud ya existe y se ve su estado). */
  detail?: string;
};

export type AnnulmentFilters = {
  status?: string;
  mechanism?: string;
  q?: string;
  date_from?: string;
  date_to?: string;
};

type StatusInput = Pick<AnnulmentRequest, "status" | "mechanism" | "is_annulled">;

/** Los estados de un Resumen Diario (RC), con los nombres del servidor (`FiscalSummaryStatus`). */
export const SUMMARY_ARTIFACT_STATUS_LABELS: Record<string, string> = {
  generated: "Generado",
  signed: "Firmado",
  submitted: "Enviado (ticket recibido)",
  accepted: "Aceptado por SUNAT",
  accepted_observed: "Aceptado con observaciones",
  rejected: "Rechazado por SUNAT",
  submission_error: "Error de envío (no transmitido)",
  submission_unknown: "Envío con resultado incierto",
};

/**
 * El estado del documento enlazado. Manda la etiqueta del servidor; si no llega, un resumen usa los nombres de
 * `SUMMARY_ARTIFACT_STATUS_LABELS`, y lo demás se muestra tal cual.
 */
export function annulmentArtifactStatusLabel(
  artifact: Pick<AnnulmentArtifact, "type" | "status" | "status_label">,
): string {
  if (artifact.status_label) return artifact.status_label;
  if (artifact.type === "rc_void") return SUMMARY_ARTIFACT_STATUS_LABELS[artifact.status] || artifact.status;
  return artifact.status;
}

/**
 * El nombre de un estado. «Dado de baja» y «Anulado» SÓLO cuando SUNAT aceptó: aunque `is_annulled` llegara
 * cierto con otro estado, no se dice.
 */
export function annulmentStatusLabel({ status, mechanism, is_annulled }: StatusInput): string {
  switch (status) {
    case "solicitada":
      return "Solicitada";
    case "validacion_pendiente":
      return "Validación pendiente";
    case "lista_para_envio":
      return "Lista para envío";
    case "enviada":
      return "Enviada — esperando a SUNAT";
    case "pendiente_respuesta":
      if (mechanism === "ra") return "Baja solicitada — esperando a SUNAT";
      if (mechanism === "rc_void") return "Baja enviada en resumen diario — esperando a SUNAT";
      return "Nota enviada — esperando a SUNAT";
    case "aceptada":
      if (!is_annulled) return "Aceptada por SUNAT";
      if (mechanism === "ra") return "Dado de baja (SUNAT aceptó)";
      if (mechanism === "rc_void") return "Dada de baja por resumen diario (SUNAT aceptó)";
      return "Anulado por nota de crédito (SUNAT aceptó)";
    case "rechazada":
      return "Rechazada por SUNAT";
    case "incierta":
      return "Resultado incierto: se consulta, no se reenvía";
    case "requiere_intervencion":
      return "Requiere intervención";
    case "descartada":
      return "Retirada";
    default:
      return String(status);
  }
}

/** Los nombres del filtro de estado: los del servidor, sin depender del mecanismo de cada fila. */
export const STATUS_FILTER_LABELS: Record<AnnulmentStatus, string> = {
  solicitada: "Solicitada",
  validacion_pendiente: "Validación pendiente",
  lista_para_envio: "Lista para envío",
  enviada: "Enviada",
  pendiente_respuesta: "Esperando a SUNAT",
  aceptada: "Aceptada por SUNAT",
  rechazada: "Rechazada por SUNAT",
  incierta: "Resultado incierto",
  requiere_intervencion: "Requiere intervención",
  descartada: "Retirada",
};

export type StatusTone = "neutral" | "progress" | "success" | "warning" | "danger" | "muted";

export const STATUS_TONE: Record<AnnulmentStatus, StatusTone> = {
  solicitada: "neutral",
  validacion_pendiente: "warning",
  lista_para_envio: "neutral",
  enviada: "progress",
  pendiente_respuesta: "progress",
  aceptada: "success",
  rechazada: "danger",
  incierta: "warning",
  requiere_intervencion: "warning",
  descartada: "muted",
};

/** Qué detuvo una solicitud con mecanismo (`intervention_code`), en palabras. El código se muestra igual. */
export const INTERVENTION_LABELS: Record<string, string> = {
  delivery_evidence: "Hay evidencia de entrega al cliente",
  deadline_passed: "Venció el plazo",
  credentials_refused: "Credenciales de emisión no disponibles",
  state_uncertain: "Estado incierto ante SUNAT",
  attestation_missing: "Falta la atestación de no entregado",
  note_in_flight: "Hay una nota en curso o aceptada",
  service_refused: "El servicio fiscal lo rechazó",
};

/** Una clave por solicitud, generada aquí y reutilizada en cada reintento de ESA solicitud. */
export function newRequestKey(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `annul-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
}

/**
 * 409 `decision_changed`: between the preview and the confirmation the server's decision changed (a deadline passed,
 * an attestation or a delivery was recorded). Nothing was created; `preview` is the fresh decision to confirm again.
 */
export class DecisionChangedError extends Error {
  preview: AnnulmentPreview;

  constructor(message: string, preview: AnnulmentPreview) {
    super(message);
    this.name = "DecisionChangedError";
    this.preview = preview;
  }
}

export class AnnulmentConflictError extends Error {
  existingId: number | null;

  constructor(message: string, existingId: number | null) {
    super(message);
    this.name = "AnnulmentConflictError";
    this.existingId = existingId;
  }
}

async function readBody(res: Response): Promise<Record<string, unknown> | null> {
  try {
    const body = await res.json();
    return body && typeof body === "object" ? body : null;
  } catch {
    return null;
  }
}

async function failure(res: Response, fallback: string): Promise<Error> {
  const body = await readBody(res);
  const detail = typeof body?.detail === "string" ? body.detail : fallback;
  if (res.status === 409 && body?.code === "decision_changed" && body.preview && typeof body.preview === "object") {
    return new DecisionChangedError(detail, body.preview as AnnulmentPreview);
  }
  if (res.status === 409) {
    return new AnnulmentConflictError(detail, typeof body?.existing_id === "number" ? body.existing_id : null);
  }
  return new Error(detail);
}

const BASE = `${API_BASE}/admin/fiscal-annulments/`;

export function buildAnnulmentQuery(filters: AnnulmentFilters): string {
  const params = new URLSearchParams();
  for (const key of ["status", "mechanism", "q", "date_from", "date_to"] as const) {
    const value = (filters[key] ?? "").trim();
    if (value) params.set(key, value);
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

export async function fetchAnnulments(filters: AnnulmentFilters = {}): Promise<{ results: AnnulmentRequest[] }> {
  const res = await fetchWithAuth(`${BASE}${buildAnnulmentQuery(filters)}`);
  if (!res.ok) throw await failure(res, "No se pudieron cargar las solicitudes.");
  return res.json();
}

export async function fetchAnnulment(id: number): Promise<AnnulmentRequest> {
  const res = await fetchWithAuth(`${BASE}${id}/`);
  if (!res.ok) throw await failure(res, "No se pudo cargar la solicitud.");
  return res.json();
}

/** Lo que el servidor haría. No guarda nada. */
export async function previewAnnulment(documentId: number, intent: AnnulmentIntent): Promise<AnnulmentPreview> {
  const res = await fetchWithAuth(`${BASE}preview/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ document_id: documentId, intent }),
  });
  if (!res.ok) throw await failure(res, "No se pudo consultar qué se haría.");
  return res.json();
}

export type CreateAnnulmentInput = {
  document_id: number;
  intent: AnnulmentIntent;
  reason: string;
  request_key: string;
  /** El número del comprobante, escrito por la persona. */
  confirm: string;
  /** Lo que la persona vio en la vista previa. Si el servidor ahora decide otra cosa: `DecisionChangedError`. */
  expected: { mechanism: AnnulmentMechanism; rule: string; matrix_version: string };
};

/**
 * Confirma la solicitud. Con la MISMA clave, un reintento devuelve la misma solicitud (200) en lugar de crear otra.
 * 409: la clave se usó para otra cosa, o el comprobante ya tiene una solicitud abierta (`existingId`); o la decisión
 * cambió desde la vista previa (`DecisionChangedError`, sin crear nada).
 */
export async function createAnnulment(input: CreateAnnulmentInput): Promise<AnnulmentRequest> {
  const res = await fetchWithAuth(BASE, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  if (!res.ok) throw await failure(res, "No se pudo registrar la solicitud.");
  return res.json();
}

/** Retoma un paso seguro o pregunta a SUNAT. Nunca reenvía a ciegas. */
export async function checkAnnulment(id: number): Promise<AnnulmentRequest> {
  const res = await fetchWithAuth(`${BASE}${id}/check/`, { method: "POST" });
  if (!res.ok) throw await failure(res, "No se pudo consultar la solicitud.");
  return res.json();
}

/** Retira lo que nunca llegó a SUNAT, con un motivo. */
export async function withdrawAnnulment(id: number, reason: string): Promise<AnnulmentRequest> {
  const res = await fetchWithAuth(`${BASE}${id}/withdraw/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  if (!res.ok) throw await failure(res, "No se pudo retirar la solicitud.");
  return res.json();
}

/** El enlace al detalle de una solicitud. */
export function annulmentHref(id: number): string {
  return `/admin/sales/fiscal-adjustments?id=${id}`;
}

/** The attestation keeps at most this much of its reason (`not_granted_reason`). */
export const ATTESTATION_REASON_MAX = 200;

export type NotGrantedResult = {
  identifier: string;
  not_granted_at: string | null;
  not_granted_reason?: string;
  void_deadline?: string | null;
};

/**
 * «El comprobante NO fue entregado al cliente»: la declaración firmada y auditada que exige una comunicación de baja,
 * por el endpoint de siempre (`not-granted/`). El servidor la niega si hay cualquier evidencia de entrega, envío o
 * acceso del cliente; en producción exige además `sales.fiscal.annul`.
 */
export async function attestNotGranted(documentId: number, reason: string): Promise<NotGrantedResult> {
  const res = await fetchWithAuth(`${API_BASE}/admin/fiscal-documents/${documentId}/not-granted/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  if (!res.ok) throw await failure(res, "No se pudo registrar la declaración.");
  return res.json();
}
