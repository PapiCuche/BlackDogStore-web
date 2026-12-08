/**
 * TRADE-IN VALUATION PRO · fase 7 — la evaluación guiada y las cotizaciones de recepción
 * (`/api/admin/trade-in/{assessments,checks,quotes,tariff/match,tariff/choices}/…`, docs/adr-trade-in-valuation.md
 * §5, §6, §7 y §8 puntos 4–5).
 *
 * Valorizar no es comprar: nada de esto recibe un equipo, paga, acredita ni toca el stock. Lo que se puede hacer lo
 * dice el servidor (`actions`, `can`) y lo vuelve a decidir en cada escritura. El IMEI y la serie viajan sólo al
 * registrar la comprobación: ninguna respuesta los devuelve completos (últimos 4) y aquí no se guardan.
 */
import { fetchWithAuth } from "../../lib/auth";
import { BASE, failure, json, query, send } from "./trade-in-api";

// -- context and identification ---------------------------------------------------

export type AssessmentContext = {
  branches: { id: number; name: string }[];
  default_branch: number | null;
  require_identified_customer: boolean;
  quote_validity_hours: number;
  can: {
    view: boolean;
    value: boolean;
    approve: boolean;
    search_customers: boolean;
    use_catalog: boolean;
    manage_tariff: boolean;
    choose_target: boolean;
  };
};

export type TariffChoice = {
  id: number;
  brand: string;
  model_name: string;
  capacity: string;
  sim: string;
  region: string;
};

export function fetchAssessmentContext(): Promise<AssessmentContext> {
  return json(`${BASE}assessments/context/`, undefined, "No se pudo abrir la evaluación.");
}

export function searchTariffChoices(params: { q?: string; ids?: number[] }): Promise<{ results: TariffChoice[] }> {
  return json(`${BASE}tariff/choices/${query({ q: params.q, ids: params.ids?.join(",") })}`, undefined,
    "No se pudo buscar en el tarifario.");
}

/** §8.1 — the selector's choice (colour never counts) as ONE tariff entry, or `tariff_ambiguous` / `tariff_missing`. */
export function matchTariff(params: { product_model: number; capacity: string; sim: string; region: string }):
  Promise<TariffChoice> {
  return json(`${BASE}tariff/match/${query(params)}`, undefined, "No se pudo buscar el equipo en el tarifario.");
}

// -- the device check (phase 3) -----------------------------------------------------

export type BlockerState = "clear" | "blocked" | "not_verified" | "unanswered";
export type IdentifierSlot = "imei" | "imei2" | "serial";
export type RecordResult = "no_report" | "reported" | "invalid" | "not_found" | "unavailable" | "declared_clear";

export type CheckBlocker = {
  code: string;
  label: string;
  mandatory: boolean;
  state: BlockerState;
  source: "answer" | "computed" | "identity_record" | null;
  detail?: string | null;
  /** What can be done about it (the server's words). */
  action?: string;
};

export type IdentityRecord = {
  id: number;
  slot: IdentifierSlot;
  source: number | null;
  source_name: string;
  result: RecordResult;
  result_label: string;
  checked_at: string;
  valid_until: string;
  note: string;
  recorded_by: string | null;
  recorded_at: string;
};

export type DeviceCheck = {
  id: number;
  branch: number;
  branch_name: string;
  status: "open" | "closed";
  description: string;
  has_imei: boolean;
  imei: string;
  imei2: string;
  serial: string;
  created_by: string | null;
  created_at: string;
  closed_at: string | null;
  close_reason: string;
  records: IdentityRecord[];
  answers: { code: string; answer: string; note: string; answered_by: string | null; answered_at: string }[];
  eligibility: "eligible" | "pending_verification" | "not_eligible";
  label: string;
  blocked: string[];
  unverified: string[];
  unchecked_identifiers: IdentifierSlot[];
  blockers: CheckBlocker[];
  identifiers: { slot: IdentifierSlot; state: string; record: number | null; valid_until: string | null }[];
  known_to_company: boolean;
  /** NO APTO PARA RECEPCIÓN: each blocking cause with what can be done about it. */
  blocking?: PreviewReason[];
  actions: { answer: boolean; record: boolean; close: boolean };
};

export type CheckInput = {
  branch: number;
  has_imei: boolean;
  imei?: string;
  imei2?: string;
  serial?: string;
  description?: string;
};

export function createCheck(input: CheckInput): Promise<DeviceCheck> {
  return json(`${BASE}checks/`, send("POST", input), "No se pudo registrar el equipo.");
}

export type CheckRow = Pick<DeviceCheck, "id" | "branch" | "branch_name" | "status" | "description" | "imei" | "serial" |
  "created_at" | "eligibility">;

export function fetchChecks(status: "open" | "closed" | "all" = "open"): Promise<{ results: CheckRow[] }> {
  return json(`${BASE}checks/${query({ status })}`, undefined, "No se pudieron cargar las comprobaciones.");
}

export function fetchCheck(id: number): Promise<DeviceCheck> {
  return json(`${BASE}checks/${id}/`, undefined, "No se pudo cargar la comprobación del equipo.");
}

export function answerBlocker(id: number, body: { code: string; answer: Exclude<BlockerState, "unanswered">; note?: string }):
  Promise<DeviceCheck> {
  return json(`${BASE}checks/${id}/blockers/`, send("POST", body), "No se pudo guardar la respuesta.");
}

export function recordIdentity(id: number, body: {
  slot: IdentifierSlot; result: RecordResult; source?: number | null; checked_at?: string; note?: string;
}): Promise<DeviceCheck> {
  const payload: Record<string, unknown> = { slot: body.slot, result: body.result };
  if (body.source) payload.source = body.source;
  if (body.checked_at) payload.checked_at = body.checked_at;
  if (body.note) payload.note = body.note;
  return json(`${BASE}checks/${id}/identity-records/`, send("POST", payload), "No se pudo registrar la verificación.");
}

export function closeCheck(id: number, reason: string): Promise<DeviceCheck> {
  return json(`${BASE}checks/${id}/close/`, send("POST", { reason }), "No se pudo cerrar la comprobación.");
}

export type ActiveSource = { id: number; name: string; url: string; identifier: "imei" | "serial"; instructions: string; is_active: boolean };

export function fetchSources(): Promise<{ results: ActiveSource[] }> {
  return json(`${BASE}verification-sources/`, undefined, "No se pudieron cargar las fuentes de verificación.");
}

// -- the assessment (phase 4) ---------------------------------------------------------

export type Eligibility =
  | "eligible" | "eligible_with_deductions" | "requires_approval" | "pending_verification" | "not_eligible";

export type CalculationLine = {
  factor: string;
  group: string;
  component: string;
  outcome: string;
  rule_id: number;
  effect: string;
  amount: string;
  /** The line's share of the base (the rule's own % for a percent rule); null on a zero base or an old snapshot. */
  percent?: string | null;
  /** E1: the rule's cap when it bit (the deduction is the cap). */
  cap?: string | null;
  suppressed_by: string | null;
};

export type Calculation = {
  lines: CalculationLine[];
  status_rules: { factor: string; rule_id: number; effect: string; outcome?: string }[];
  groups: Record<string, string>;
  totals: {
    base: string; maximum: string; deductions: string; computed_value: string | null; offered_value?: string | null;
    /** The company's rounding step and the offer it gave by default (D1). */
    rounding_step?: string | null; offered_default?: string | null;
  };
  flags: string[];
  needs_approval: boolean;
  eligibility: Eligibility;
  eligibility_label: string;
  rules_eligibility?: Eligibility;
  security?: { eligibility: string; blocked: string[]; unverified: string[]; unchecked_identifiers: string[] };
  tariff?: { version: number; number: number; base: string; maximum: string; currency: string };
  rules?: { version: number; number: number };
  ignored_answers?: string[];
  computed_on?: string;
};

/** The owner's eight stages (docs/adr-trade-in-v2-cotizador.md §3.8), derived by the server, never stored. */
export type Stage =
  | "draft" | "pending_inspection" | "valued" | "pending_approval" | "approved" | "rejected" | "expired" | "cancelled";

export type StageFields = { stage?: Stage; stage_label?: string; stage_detail?: string };

/** E1: asked vs calculated vs the tariff's maximum vs the final offer (all the server's, as text). */
export type Negotiation = { customer_asking?: string | null; computed: string | null; maximum: string | null; offered: string | null };

export type AssessmentActions = { edit: boolean; calculate: boolean; approve: boolean; cancel: boolean; quote: boolean };

export type AssessmentRow = {
  id: number;
  number: string;
  status: "draft" | "calculated" | "approved" | "quoted" | "cancelled";
  status_label: string;
  purpose: "valuation_only" | "trade_towards";
  branch: number;
  branch_name: string;
  device_check: number;
  device: string;
  imei: string;
  serial: string;
  tariff_entry: number;
  customer: number | null;
  eligibility: Eligibility | "";
  eligibility_label: string;
  computed_value: string | null;
  offered_value: string | null;
  needs_approval: boolean;
  created_at: string;
} & StageFields;

export type Assessment = AssessmentRow & {
  /** How many of the questions this device must answer are answered (`total` null: no rules in force). */
  progress?: { answered: number; total: number | null };
  target_product: number | null;
  target_sales_quote: number | null;
  target_price: string | null;
  difference: string | null;
  adjustment_reason: string;
  answers: Record<string, string>;
  calculation: Calculation | null;
  calculated_by: string | null;
  calculated_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  approval_note: string;
  created_by: string | null;
  cancel_reason: string;
  /** NO APTO PARA RECEPCIÓN: each cause with what can be done about it (empty otherwise). */
  blocking?: PreviewReason[];
  /** E1 (only to whoever values): what the customer asks, and the negotiation frozen with the calculation. */
  customer_asking_price?: string | null;
  negotiation?: Negotiation;
  /** F: the live condition photos and the shots still missing. */
  photos?: AssessmentPhoto[];
  photos_required?: PhotoRequirements;
  /** E1: the catalogue model of the tariff entry and the palette options chosen in «Configuración». */
  product_model?: number | null;
  device_options?: number[];
  /** A quoted assessment's quote (its latest revision); null otherwise. */
  quote: number | null;
  actions: AssessmentActions;
};

export type Question = {
  code: string;
  label: string;
  input: "check" | "percent" | "choice" | "boolean" | "number";
  options: string[];
  group: string;
  /** E1: a number question's unit and its own maximum (as frozen in the rule set). */
  unit?: string;
  number_max?: string | null;
  /** The group's closed kind (battery, cosmetic, functional, repairs, accessories, custom): it decides the step. */
  group_kind?: string;
  requires_photo: boolean;
  sort_order: number;
};

export type AssessmentInput = {
  device_check: number;
  tariff_entry: number;
  purpose: "valuation_only" | "trade_towards";
  customer?: number | null;
  target_product?: number | null;
};

export function fetchAssessments(status?: string): Promise<{ results: AssessmentRow[] }> {
  return json(`${BASE}assessments/${query({ status })}`, undefined, "No se pudieron cargar las evaluaciones.");
}

export function createAssessment(input: AssessmentInput): Promise<Assessment> {
  const body: Record<string, unknown> = { device_check: input.device_check, tariff_entry: input.tariff_entry,
    purpose: input.purpose };
  if (input.customer) body.customer = input.customer;
  if (input.purpose === "trade_towards" && input.target_product) body.target_product = input.target_product;
  return json(`${BASE}assessments/`, send("POST", body), "No se pudo abrir la evaluación.");
}

export function fetchAssessment(id: number): Promise<Assessment> {
  return json(`${BASE}assessments/${id}/`, undefined, "No se pudo cargar la evaluación.");
}

export function updateAssessment(id: number, body: {
  customer?: number | null; purpose?: string; target_product?: number | null;
  customer_asking_price?: string; device_options?: number[];
}):
  Promise<Assessment> {
  return json(`${BASE}assessments/${id}/`, send("PATCH", body), "No se pudo guardar la evaluación.");
}

/**
 * E1 — what «Configuración» draws: the palette of the entry's catalogue model, the options the tariff's words fix,
 * the choice so far. Pictures are licence-verified ones only (null: none; never another colour's).
 */
export type AssessmentConfiguration = {
  product_model: number | null;
  attributes: { id: number; name: string; role: string; kind: string;
    options: { id: number; label: string; swatch_hex: string; thumbnail: string | null }[] }[];
  combinations: { key: string; option_ids: number[] }[];
  /** attribute id (as text) → the option the tariff's words fix. */
  fixed: Record<string, number>;
  chosen: number[];
};

export function fetchAssessmentConfiguration(id: number): Promise<AssessmentConfiguration> {
  return json(`${BASE}assessments/${id}/configuration/`, undefined, "No se pudo cargar la configuración del equipo.");
}

/** F — a private condition photo (its address is this API's, served only to staff who may read the assessment). */
export type PhotoView = "front" | "back" | "edges" | "screen_on" | "damage" | "identity";

export type AssessmentPhoto = {
  id: number;
  view: PhotoView;
  view_label: string;
  factor: string;
  note: string;
  mime_type: string;
  width: number;
  height: number;
  byte_size: number;
  sha256: string;
  uploaded_by: string | null;
  uploaded_at: string;
  url: string;
};

export type PhotoRequirements = { required: PhotoView[]; missing: PhotoView[] };

export type AssessmentPhotos = {
  results: AssessmentPhoto[];
  required: PhotoRequirements;
  max_upload_bytes: number;
  max_photos: number;
};

export function fetchAssessmentPhotos(id: number): Promise<AssessmentPhotos> {
  return json(`${BASE}assessments/${id}/photos/`, undefined, "No se pudieron cargar las fotos.");
}

/** Multipart, without a Content-Type of our own (the browser writes the boundary). */
export function uploadAssessmentPhoto(id: number, file: File, view: PhotoView, note = ""): Promise<AssessmentPhoto> {
  const form = new FormData();
  form.append("file", file);
  form.append("view", view);
  if (note.trim()) form.append("note", note.trim());
  return json(`${BASE}assessments/${id}/photos/`, { method: "POST", body: form }, "No se pudo subir la foto.");
}

export function removeAssessmentPhoto(id: number, photoId: number, reason: string): Promise<{ id: number; removed: boolean }> {
  return json(`${BASE}assessments/${id}/photos/${photoId}/`, send("DELETE", { reason }), "No se pudo retirar la foto.");
}

export function fetchQuestions(id: number): Promise<{ results: Question[] }> {
  return json(`${BASE}assessments/${id}/questions/`, undefined, "No se pudieron cargar las preguntas.");
}

export function saveAnswers(id: number, answers: Record<string, string>): Promise<Assessment> {
  return json(`${BASE}assessments/${id}/answers/`, send("PUT", { answers }), "No se pudieron guardar las respuestas.");
}

export function calculateAssessment(id: number, adjustment: { offered_value?: string; adjustment_reason?: string } = {}):
  Promise<Assessment> {
  const body: Record<string, string> = {};
  if (adjustment.offered_value?.trim()) {
    body.offered_value = adjustment.offered_value.trim();
    body.adjustment_reason = (adjustment.adjustment_reason ?? "").trim();
  }
  return json(`${BASE}assessments/${id}/calculate/`, send("POST", body), "No se pudo calcular.");
}

/** Why a device is NOT ELIGIBLE, or what is still to verify: named by the server. */
export type PreviewReason = { source: "security" | "rule" | "identifier"; code: string; label: string; action?: string };

/**
 * What «calcular» would freeze NOW (`POST assessments/<id>/preview/`): written nowhere. `provisional` while a question,
 * the customer or a saved answer is missing; NOT ELIGIBLE has no amounts (null), never zero.
 */
export type AssessmentPreview = {
  assessment: number;
  complete: boolean;
  provisional: boolean;
  unsaved_changes: boolean;
  unanswered: string[];
  customer_missing: boolean;
  /** F: required shots still missing, when the company's policy asks for them. */
  photos_missing?: PhotoView[];
  blocking: PreviewReason[];
  pending: PreviewReason[];
  eligibility: Eligibility;
  eligibility_label: string;
  computed_value: string | null;
  offered_value: string | null;
  needs_approval: boolean;
  target_price: string | null;
  difference: string | null;
  calculation: Calculation;
};

export function previewAssessment(id: number, answers: Record<string, string> = {}): Promise<AssessmentPreview> {
  const body = Object.keys(answers).length ? { answers } : {};
  return json(`${BASE}assessments/${id}/preview/`, send("POST", body), "No se pudo calcular la vista previa.");
}

export function approveAssessment(id: number, note: string): Promise<Assessment> {
  return json(`${BASE}assessments/${id}/approve/`, send("POST", note ? { note } : {}), "No se pudo aprobar.");
}

export function cancelAssessment(id: number, reason: string): Promise<Assessment> {
  return json(`${BASE}assessments/${id}/cancel/`, send("POST", { reason }), "No se pudo anular.");
}

// -- the trade-in quote (phase 5) -------------------------------------------------------

export type QuoteStatus =
  | "pending_approval" | "approved" | "issued" | "accepted" | "declined" | "expired" | "rejected" | "cancelled"
  | "superseded";

export type QuoteRow = {
  id: number;
  number: string;
  revision: number;
  status: QuoteStatus;
  stored_status: QuoteStatus;
  status_label: string;
  branch: number;
  assessment: number;
  device: string;
  imei: string;
  serial: string;
  eligibility: Eligibility;
  eligibility_label: string;
  printable_eligibility: Eligibility;
  needs_approval: boolean;
  offered_value: string | null;
  currency: string;
  issued_at: string | null;
  valid_until: string | null;
  valid_until_display: string;
  created_at: string;
} & StageFields;

/** TRADE-IN-TICKET-01 — how the customer answered (staff only: never printed, never public). */
export type DecisionChannel = "presencial" | "whatsapp" | "telefono" | "correo" | "otro";

export const DECISION_CHANNELS: { value: DecisionChannel; label: string }[] = [
  { value: "presencial", label: "Presencial" },
  { value: "whatsapp", label: "WhatsApp" },
  { value: "telefono", label: "Teléfono" },
  { value: "correo", label: "Correo" },
  { value: "otro", label: "Otro" },
];

/** TRADE-IN-TICKET-01 — a ticket as the panel follows it: en cola, impreso o falló. */
export type PrintState = "pending" | "printed" | "failed";

export type QuotePrintJob = {
  id: number;
  status: string;
  status_label: string;
  state: PrintState;
  auto: boolean;
  printer_name: string;
  created_at: string;
  printed_at: string | null;
};

/** What issuing did with the automatic ticket (`none`: no default printer, or nobody may print). */
export type IssuePrint = {
  status: "none" | PrintState;
  job_id: number | null;
  reason: "" | "no_printer" | "no_permission" | "not_issued" | "agent_offline" | "enqueue_error";
  printer_name: string;
};

export type QuoteActions = { approve: boolean; reject: boolean; issue: boolean; decide: boolean; cancel: boolean; revise: boolean };

export type Quote = QuoteRow & {
  /** E1 (only to whoever values): asked vs calculated vs maximum vs final, from this revision. */
  negotiation?: Negotiation;
  computed_value: string | null;
  adjustment_reason: string;
  max_reception_value: string | null;
  target_price: string | null;
  difference: string | null;
  conditions: string;
  calculation: Calculation | null;
  revision_reason: string;
  source_quote: number | null;
  approval_kind: string;
  approved_by: string | null;
  approved_at: string | null;
  issued_by: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string;
  /** TRADE-IN-TICKET-01: '' when nothing was recorded (declined without it, or before the field existed). */
  decision_channel?: DecisionChannel | "";
  decision_channel_label?: string;
  /** TRADE-IN-TICKET-01: the newest ticket of this revision, automatic or manual. */
  latest_print_job?: QuotePrintJob | null;
  /** Only in the answer of «issue»: what the automatic ticket did. */
  print?: IssuePrint;
  created_by: string | null;
  revisions: { id: number; revision: number; status: QuoteStatus }[];
  public_url: string | null;
  actions: QuoteActions;
  internal?: { refurbishment_cost: string | null; resale_value: string | null; target_margin: string | null };
};

/** The server's own labels of a stored status (a revision in the list of its siblings carries only its code). */
export const QUOTE_STATUS_LABELS: Record<QuoteStatus, string> = {
  pending_approval: "Pendiente de aprobación",
  approved: "Aprobada",
  issued: "Emitida",
  accepted: "Aceptada",
  declined: "Rechazada por el cliente",
  expired: "Vencida",
  rejected: "No aprobada",
  cancelled: "Anulada",
  superseded: "Reemplazada",
};

/** The filters of the list, as the server reads `?status=` («current» by default; «expired» is derived). */
export const QUOTE_FILTERS: { value: string; label: string }[] = [
  { value: "current", label: "Todas menos las reemplazadas" },
  { value: "pending_approval", label: "Pendientes de aprobación" },
  { value: "approved", label: "Aprobadas sin emitir" },
  { value: "issued", label: "Emitidas" },
  { value: "expired", label: "Vencidas" },
  { value: "accepted", label: "Aceptadas" },
  { value: "declined", label: "Rechazadas por el cliente" },
  { value: "rejected", label: "No aprobadas" },
  { value: "cancelled", label: "Anuladas" },
  { value: "all", label: "Todas, con revisiones reemplazadas" },
];

export function fetchTradeInQuotes(status = "current"): Promise<{ results: QuoteRow[] }> {
  return json(`${BASE}quotes/${query({ status })}`, undefined, "No se pudieron cargar las cotizaciones de recepción.");
}

export function fetchTradeInQuote(id: number): Promise<Quote> {
  return json(`${BASE}quotes/${id}/`, undefined, "No se pudo cargar la cotización de recepción.");
}

export function generateTradeInQuote(assessment: number): Promise<Quote> {
  return json(`${BASE}quotes/`, send("POST", { assessment }), "No se pudo generar la cotización.");
}

export type QuoteAction = "approve" | "reject" | "issue" | "accept" | "decline" | "cancel" | "revise";

export function tradeInQuoteAction(id: number, action: QuoteAction, body: Record<string, string> = {}): Promise<Quote> {
  return json(`${BASE}quotes/${id}/${action}/`, send("POST", body), "No se pudo completar la acción.");
}

/** A new key per print request: a double click prints once (same key), a reprint is a new key (§9, 5b). */
export function newPrintKey(): string {
  const random = typeof crypto !== "undefined" && "randomUUID" in crypto
    ? crypto.randomUUID().replace(/-/g, "")
    : `${Date.now().toString(36)}${Math.random().toString(36).slice(2)}`;
  return `cre-${random}`.slice(0, 64);
}

/** TRADE-IN-TICKET-01 — ONE ticket of this revision, by its id (the panel follows the job it asked for). */
export function fetchTradeInQuotePrintJob(id: number, jobId: number): Promise<QuotePrintJob> {
  return json(`${BASE}quotes/${id}/print-jobs/${jobId}/`, undefined, "No se pudo consultar el ticket.");
}

export function printTradeInQuote(id: number, key: string): Promise<{ id: number; status: string; state?: PrintState; printer_name: string }> {
  return json(`${BASE}quotes/${id}/print/`, {
    method: "POST", headers: { "Content-Type": "application/json", "Idempotency-Key": key }, body: "{}",
  }, "No se pudo enviar a la impresora.");
}

export async function downloadTradeInQuotePdf(id: number, format: "a4" | "ticket80"): Promise<{ blob: Blob; filename: string }> {
  const res = await fetchWithAuth(`${BASE}quotes/${id}/pdf/${query({ format })}`);
  if (!res.ok) throw await failure(res, "No se pudo generar el PDF.");
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  return { blob: await res.blob(), filename: match?.[1] ?? `cotizacion-recepcion-${id}.pdf` };
}
