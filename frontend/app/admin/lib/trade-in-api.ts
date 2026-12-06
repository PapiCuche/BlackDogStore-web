/**
 * TRADE-IN VALUATION PRO · fase 6 — el tarifario, las reglas y la configuración de parte de pago
 * (`/api/admin/trade-in/…`, docs/adr-trade-in-valuation.md §7–§8).
 *
 * Valorizar no es comprar: nada de esto recibe un equipo, paga, acredita ni toca el stock. Lo que se puede hacer lo
 * dice el servidor en cada respuesta (`actions`, `can`); la interfaz sólo deja de ofrecer lo que se le va a negar.
 * Precios, políticas, preguntas y fuentes son datos de la empresa: aquí no hay ninguno.
 */
import { fetchWithAuth } from "../../lib/auth";
import { API_BASE } from "../../lib/api";

export const BASE = `${API_BASE}/admin/trade-in/`;

/** Every capability of «Parte de pago». Any of them opens the panel entry (§8). */
export const TRADE_IN_CAPABILITIES = [
  "sales.tradein.tariff.view",
  "sales.tradein.tariff.manage",
  "sales.tradein.tariff.approve",
  "sales.tradein.tariff.approve_own",
  "sales.tradein.view",
  "sales.tradein.value",
  "sales.tradein.approve",
  "sales.tradein.approve_own",
] as const;

export const CAP_TARIFF_VIEW = "sales.tradein.tariff.view";
export const CAP_TARIFF_APPROVE = "sales.tradein.tariff.approve";
export const CAP_TRADE_IN_VIEW = "sales.tradein.view";
export const CAP_TRADE_IN_VALUE = "sales.tradein.value";

/** The tariff workbook's own cap (the view refuses more with 413 `file_too_large`). */
export const MAX_TARIFF_UPLOAD_BYTES = 960 * 1024;
export const TOO_LARGE_MESSAGE =
  "El archivo pesa más de 960 KB, el límite del tarifario. Quita hojas o formatos que no sean el tarifario y vuelve a subirlo.";

// -- errors -------------------------------------------------------------------

export class TradeInApiError extends Error {
  status: number;
  code: string;
  field: string;
  body: Record<string, unknown>;
  constructor(message: string, status: number, body: Record<string, unknown>) {
    super(message);
    this.status = status;
    this.code = typeof body.code === "string" ? body.code : "";
    this.field = typeof body.field === "string" ? body.field : "";
    this.body = body;
  }
}

/** The field a refusal names, when it is a `TradeInApiError` that names one. */
export function errorField(error: unknown): string {
  return error instanceof TradeInApiError ? error.field : "";
}

export function errorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message ? error.message : fallback;
}

export async function failure(res: Response, fallback: string): Promise<TradeInApiError> {
  const raw = await res.json().catch(() => null);
  const body = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  let message = typeof body.detail === "string" ? body.detail : "";
  if (res.status === 413) {
    // The proxy answers its own 413 with no body: the meaning is the same.
    if (typeof body.code !== "string") body.code = "file_too_large";
    if (!message) message = TOO_LARGE_MESSAGE;
  }
  if (!message && res.status === 403) message = "No tienes permiso para esta operación.";
  if (!message && res.status === 404) message = "No encontrado.";
  return new TradeInApiError(message || fallback, res.status, body);
}

export async function json<T>(url: string, init: RequestInit | undefined, fallback: string): Promise<T> {
  const res = await fetchWithAuth(url, init);
  if (!res.ok) throw await failure(res, fallback);
  return res.json();
}

export function query(params: Record<string, string | number | boolean | null | undefined>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "" || value === false) continue;
    qs.set(key, String(value));
  }
  const text = qs.toString();
  return text ? `?${text}` : "";
}

export function send(method: "POST" | "PUT" | "PATCH" | "DELETE", body?: unknown): RequestInit {
  return body === undefined
    ? { method }
    : { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

// -- tariff -------------------------------------------------------------------

export type TariffVersionStatus = "pending" | "approved" | "rejected" | "withdrawn";

export type TariffVersion = {
  id: number;
  number: number;
  status: TariffVersionStatus;
  status_label: string;
  currency: string;
  base_reception_value: string;
  refurbishment_cost: string | null;
  resale_value: string | null;
  target_margin: string | null;
  max_reception_value: string;
  valid_from: string;
  valid_until: string | null;
  reason: string;
  source: "manual" | "import";
  import_id: number | null;
  previous_number: number | null;
  compared_with: { rise_reference: number | null; latest_approved: number | null };
  approval_reasons: { code: string; label: string }[];
  approval_kind: string;
  proposed_by: string | null;
  proposed_at: string | null;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string;
  warnings: string[];
};

export type TariffRow = {
  id: number;
  brand: string;
  model_name: string;
  capacity: string;
  sim: string;
  region: string;
  is_active: boolean;
  product_model: number | null;
  product_model_name: string;
  current: TariffVersion | null;
  pending: TariffVersion | null;
  updated_at: string;
};

export type TariffActions = {
  propose: boolean;
  deactivate: boolean;
  reactivate: boolean;
  link_model: boolean;
  approve: boolean;
  reject: boolean;
  withdraw: boolean;
};

export type TariffDetail = TariffRow & {
  deactivated_at: string | null;
  deactivated_by: string | null;
  deactivation_reason: string;
  created_by: string | null;
  created_at: string;
  versions: TariffVersion[];
  actions: TariffActions;
  today: string;
};

export type TariffList = {
  results: TariffRow[];
  count: number;
  page: number;
  page_size: number;
  pending_count: number;
  brands: string[];
  today: string;
  can: { manage: boolean; approve: boolean };
};

export type TariffFilters = {
  q?: string;
  brand?: string;
  active?: "true" | "false" | "all";
  pending?: boolean;
  page?: number;
  /** Devices nobody assessed in these many days (candidates to stop buying). */
  unassessed_days?: number;
};

export type TariffTerms = {
  base_reception_value: string;
  max_reception_value: string;
  refurbishment_cost: string;
  resale_value: string;
  target_margin: string;
  valid_from: string;
  valid_until: string;
  reason: string;
};

export type TariffIdentity = { brand: string; model_name: string; capacity: string; sim: string; region: string };

/** The reasons a change waits for an approver (a closed vocabulary of the server, §3.1). */
export const APPROVAL_REASON_LABELS: Record<string, string> = {
  new_entry: "Primer precio del equipo",
  base_increase: "Sube el valor base de recepción",
  max_increase: "Sube el valor máximo autorizado",
  validity_extended: "Amplía la vigencia",
  starts_earlier: "Adelanta el inicio o pone precio donde no lo hay",
  policy_all: "La política de la empresa pide aprobar todo cambio",
};

export const WARNING_LABELS: Record<string, string> = {
  margin_below_target: "La reventa menos el reacondicionamiento y el máximo deja menos que el margen buscado.",
};

/** Only what was typed travels: an empty optional amount or date is «not given», never zero or today. */
export function termsBody(terms: TariffTerms): Record<string, string> {
  const out: Record<string, string> = {};
  for (const [key, value] of Object.entries(terms)) {
    const text = value.trim();
    if (text) out[key] = text;
  }
  return out;
}

function tariffQuery(filters: TariffFilters): string {
  return query({
    q: filters.q, brand: filters.brand, active: filters.active, pending: filters.pending ? "true" : undefined,
    page: filters.page && filters.page > 1 ? filters.page : undefined,
    unassessed_days: filters.unassessed_days || undefined,
  });
}

export function fetchTariff(filters: TariffFilters = {}): Promise<TariffList> {
  return json(`${BASE}tariff/${tariffQuery(filters)}`, undefined, "No se pudo cargar el tarifario.");
}

export function fetchTariffEntry(id: number): Promise<TariffDetail> {
  return json(`${BASE}tariff/${id}/`, undefined, "No se pudo cargar el equipo del tarifario.");
}

export function createTariffEntry(identity: TariffIdentity, terms: TariffTerms): Promise<TariffDetail | { id: number }> {
  const body = { ...termsBody(terms) } as Record<string, string>;
  for (const [key, value] of Object.entries(identity)) body[key] = value.trim();
  return json(`${BASE}tariff/`, send("POST", body), "No se pudo añadir el equipo.");
}

export type VersionResult = { version: TariffVersion; entry?: TariffDetail };

export function proposeTariffPrice(entryId: number, terms: TariffTerms): Promise<VersionResult> {
  return json(`${BASE}tariff/${entryId}/versions/`, send("POST", termsBody(terms)), "No se pudo proponer el precio.");
}

export function setTariffEntryActive(entryId: number, active: boolean, reason: string): Promise<TariffDetail | { id: number; is_active: boolean }> {
  const action = active ? "reactivate" : "deactivate";
  return json(`${BASE}tariff/${entryId}/${action}/`, send("POST", { reason }), "No se pudo completar la acción.");
}

export type VersionDecision = "approve" | "reject" | "withdraw";

export function decideTariffVersion(versionId: number, decision: VersionDecision, note: string): Promise<VersionResult> {
  return json(`${BASE}tariff/versions/${versionId}/${decision}/`, send("POST", note ? { note } : {}),
    "No se pudo completar la acción.");
}

export async function downloadTariffExport(filters: TariffFilters): Promise<{ blob: Blob; filename: string }> {
  const res = await fetchWithAuth(`${BASE}tariff/export/${tariffQuery({ ...filters, page: undefined })}`);
  if (!res.ok) throw await failure(res, "No se pudo exportar el tarifario.");
  const disposition = res.headers.get("Content-Disposition") ?? "";
  const match = /filename="([^"]+)"/.exec(disposition);
  return { blob: await res.blob(), filename: match?.[1] ?? "tarifario-parte-de-pago.xlsx" };
}

export type ImportAction = "create" | "update" | "unchanged" | "error";

export type ImportRow = {
  row: number;
  /** A bulk change or a duplicate: the device it is about, and its words. */
  entry?: number | null;
  device?: string;
  action: ImportAction;
  identity?: TariffIdentity;
  terms?: Record<string, string | null>;
  reasons?: string[];
  error?: string;
  field?: string | null;
  code?: string;
};

export type TariffImportBatch = {
  id: number;
  status: string;
  original_filename: string;
  file_sha256: string;
  summary: { create: number; update: number; unchanged: number; error: number; needs_approval: number };
  rows: ImportRow[];
  /** `excel`, `bulk` (a % change) or `copy` (the tariff duplicated with a new validity). */
  kind?: "excel" | "bulk" | "copy";
  params?: Record<string, unknown>;
  created_at: string;
  created_by: string | null;
  applied_at: string | null;
  applied_by: string | null;
};

export type ImportResult = { created: number; updated: number; approved_by_policy: number; pending: number };

export function previewTariffImport(file: File): Promise<TariffImportBatch> {
  const form = new FormData();
  form.append("file", file);
  return json(`${BASE}tariff/import/preview/`, { method: "POST", body: form }, "No se pudo leer el archivo.");
}

/** D1 — a % change on an explicit basis, staged like a file: nothing changes until it is applied (and approved). */
export type BulkInput = {
  entries: number[];
  basis: "in_force" | "latest_approved";
  fields: ("base" | "max")[];
  percent: string;
  rounding_step: string;
  rounding_mode: "half_up" | "down" | "up";
  valid_from: string;
  valid_until: string;
  reason: string;
};

export function previewTariffBulk(input: BulkInput): Promise<TariffImportBatch> {
  return json(`${BASE}tariff/bulk/preview/`, send("POST", input), "No se pudo preparar el cambio.");
}

export type DuplicateInput = Pick<BulkInput, "entries" | "basis" | "valid_from" | "valid_until" | "reason">;

export function previewTariffDuplicate(input: DuplicateInput): Promise<TariffImportBatch> {
  return json(`${BASE}tariff/duplicate/preview/`, send("POST", input), "No se pudo preparar el duplicado.");
}

export function deactivateTariffEntries(entries: number[], reason: string): Promise<{ deactivated: number }> {
  return json(`${BASE}tariff/bulk-deactivate/`, send("POST", { entries, reason }), "No se pudieron desactivar.");
}

/** One device into another configuration: a new entry whose copied price waits for an approver. */
export function copyTariffEntry(id: number, body: Partial<TariffIdentity> & { reason: string }):
  Promise<TariffDetail | { id: number }> {
  return json(`${BASE}tariff/${id}/copy/`, send("POST", body), "No se pudo duplicar el equipo.");
}

export function applyTariffImport(id: number): Promise<{ import: TariffImportBatch; result: ImportResult }> {
  return json(`${BASE}tariff/import/${id}/apply/`, send("POST", {}), "No se pudo aplicar la carga.");
}

// -- policy and verification sources --------------------------------------------

export type BlockerInfo = { code: string; label: string; mandatory: boolean; computed: boolean };
export type ExtraBlocker = { code: string; label: string; action?: string };

export type TradeInPolicy = {
  tariff_approval_mode: string;
  tariff_increase_tolerance_percent: string;
  updated_at: string | null;
  updated_by: string | null;
  modes: { value: string; label: string }[];
  identity_check_validity_hours: number;
  optional_blockers: string[];
  extra_blockers: ExtraBlocker[];
  require_identified_customer: boolean;
  quote_validity_hours: number;
  quote_conditions: string;
  /** The offered value by default is rounded DOWN to this step; null = no rounding. */
  value_rounding_step: string | null;
  /** F: a calculation needs the required condition photos. */
  require_condition_photos?: boolean;
  blockers: BlockerInfo[];
  can: { edit: boolean };
};

export type PolicyInput = Pick<TradeInPolicy,
  "tariff_approval_mode" | "tariff_increase_tolerance_percent" | "identity_check_validity_hours" |
  "quote_validity_hours" | "require_identified_customer" | "quote_conditions" | "optional_blockers" |
  "extra_blockers" | "value_rounding_step"> & Partial<Pick<TradeInPolicy, "require_condition_photos">>;

export function fetchTradeInPolicy(): Promise<TradeInPolicy> {
  return json(`${BASE}policy/`, undefined, "No se pudo cargar la política.");
}

export function saveTradeInPolicy(input: PolicyInput): Promise<TradeInPolicy> {
  return json(`${BASE}policy/`, send("PUT", input), "No se pudo guardar la política.");
}

export type VerificationSource = {
  id: number;
  name: string;
  url: string;
  identifier: "imei" | "serial";
  checks: string[];
  instructions: string;
  is_active: boolean;
};

export type SourceInput = Pick<VerificationSource, "name" | "url" | "identifier" | "checks" | "instructions">;

export const SOURCE_CHECK_LABELS: Record<string, string> = {
  theft_report: "Reporte de robo o pérdida",
  activation_lock: "Bloqueo de activación",
  previous_account: "Cuenta anterior vinculada",
  mdm: "Administración remota (MDM)",
};

export const IDENTIFIER_LABELS: Record<VerificationSource["identifier"], string> = {
  imei: "IMEI",
  serial: "Número de serie",
};

export function fetchVerificationSources(): Promise<{ results: VerificationSource[]; checks: string[]; can: { manage: boolean } }> {
  return json(`${BASE}verification-sources/`, undefined, "No se pudieron cargar las fuentes de verificación.");
}

export function createVerificationSource(input: SourceInput): Promise<VerificationSource> {
  return json(`${BASE}verification-sources/`, send("POST", input), "No se pudo guardar la fuente.");
}

export function updateVerificationSource(id: number, input: Partial<SourceInput> & { is_active?: boolean }): Promise<VerificationSource> {
  return json(`${BASE}verification-sources/${id}/`, send("PATCH", input), "No se pudo guardar la fuente.");
}

// -- rules ----------------------------------------------------------------------

export type FactorGroup = {
  id: number;
  kind: string;
  kind_label: string;
  name: string;
  combine: "max" | "sum";
  group_cap_percent: string | null;
  sort_order: number;
  is_active: boolean;
};

export type FactorInput = "check" | "percent" | "choice" | "boolean" | "number";

export type Factor = {
  id: number;
  code: string;
  group: number;
  label: string;
  input: FactorInput;
  options: string[];
  component: string;
  applies_brand: string;
  applies_model_name: string;
  applies_product_model: number | null;
  requires_photo: boolean;
  sort_order: number;
  is_active: boolean;
  /** E1: a number question's unit («ciclos») and its own maximum. */
  unit?: string;
  number_max?: string | null;
};

export type RuleEffect =
  | "none" | "fixed" | "percent" | "repair_cost" | "requires_approval" | "pending_verification" | "not_eligible";

export type Rule = {
  id: number;
  factor: number;
  factor_code: string;
  when_outcome: string;
  when_percent_gte: string | null;
  when_percent_lt: string | null;
  effect: RuleEffect;
  amount: string | null;
  percent: string | null;
  /** E1: a percentage rule's cap. */
  max_amount?: string | null;
  priority: number;
  owner: number | null;
  owner_name: string | null;
  notes: string;
};

export type RuleSetStatus = "draft" | "pending" | "approved" | "rejected" | "withdrawn";

export type RuleSetActions = { edit: boolean; propose: boolean; approve: boolean; reject: boolean; withdraw: boolean };

export type RuleSet = {
  id: number;
  number: number;
  status: RuleSetStatus;
  status_label: string;
  valid_from: string | null;
  valid_until: string | null;
  reason: string;
  source_version: number | null;
  created_by: string | null;
  created_at: string;
  proposed_by: string | null;
  proposed_at: string | null;
  approval_kind: string;
  decided_by: string | null;
  decided_at: string | null;
  decision_note: string;
  actions: RuleSetActions;
};

export type RuleSetDetail = RuleSet & { rules: Rule[]; snapshot: unknown; dropped_rules?: { rule: number; factor: string }[] };

export const INPUT_LABELS: Record<FactorInput, string> = {
  check: "Resultado de prueba",
  percent: "Porcentaje",
  choice: "Opciones de la empresa",
  boolean: "Sí / No",
  number: "Número",
};

export const COMBINE_LABELS: Record<FactorGroup["combine"], string> = {
  max: "Sólo la mayor deducción del grupo",
  sum: "Suma de las deducciones",
};

/** The six results of a technical check (closed, §5.2). */
export const OUTCOME_LABELS: Record<string, string> = {
  works: "Funciona",
  detail: "Con detalle",
  not_working: "No funciona",
  replaced: "Reemplazado",
  not_verified: "Sin verificar",
  not_applicable: "No aplica",
};

export const EFFECT_LABELS: Record<RuleEffect, string> = {
  none: "Sin penalización",
  fixed: "Importe fijo",
  percent: "Porcentaje del valor base",
  repair_cost: "Costo de reparación",
  requires_approval: "Requiere aprobación",
  pending_verification: "Pendiente de verificación",
  not_eligible: "No apto para recepción",
};

export const MONEY_EFFECTS: RuleEffect[] = ["fixed", "repair_cost"];

export function outcomeLabel(input: FactorInput, outcome: string): string {
  if (input === "boolean") return outcome === "true" ? "Sí" : outcome === "false" ? "No" : outcome;
  if (input === "check") return OUTCOME_LABELS[outcome] ?? outcome;
  return outcome;
}

export type GroupInput = { name: string; kind: string; combine: string; group_cap_percent: string; sort_order: string };
export type FactorDraft = {
  label: string; code: string; group: string; input: FactorInput; options: string; component: string;
  applies_brand: string; applies_model_name: string; requires_photo: boolean; sort_order: string;
};

export function fetchFactorGroups(): Promise<{ results: FactorGroup[]; kinds: { value: string; label: string }[]; can: { manage: boolean } }> {
  return json(`${BASE}rules/groups/`, undefined, "No se pudieron cargar los grupos.");
}

export function createFactorGroup(body: Record<string, unknown>): Promise<FactorGroup> {
  return json(`${BASE}rules/groups/`, send("POST", body), "No se pudo guardar el grupo.");
}

export function updateFactorGroup(id: number, body: Record<string, unknown>): Promise<FactorGroup> {
  return json(`${BASE}rules/groups/${id}/`, send("PATCH", body), "No se pudo guardar el grupo.");
}

export function fetchFactors(): Promise<{ results: Factor[]; check_outcomes: string[]; can: { manage: boolean } }> {
  return json(`${BASE}rules/factors/`, undefined, "No se pudieron cargar las preguntas.");
}

export function createFactor(body: Record<string, unknown>): Promise<Factor> {
  return json(`${BASE}rules/factors/`, send("POST", body), "No se pudo guardar la pregunta.");
}

export function updateFactor(id: number, body: Record<string, unknown>): Promise<Factor> {
  return json(`${BASE}rules/factors/${id}/`, send("PATCH", body), "No se pudo guardar la pregunta.");
}

export function fetchRuleSets(): Promise<{ results: RuleSet[]; in_force: number | null; can: { manage: boolean; approve: boolean } }> {
  return json(`${BASE}rules/versions/`, undefined, "No se pudieron cargar las versiones de reglas.");
}

export function fetchRuleSet(id: number): Promise<RuleSetDetail> {
  return json(`${BASE}rules/versions/${id}/`, undefined, "No se pudo cargar la versión de reglas.");
}

export function openRuleDraft(body: { source_version?: number; empty?: boolean } = {}): Promise<RuleSetDetail> {
  return json(`${BASE}rules/versions/`, send("POST", body), "No se pudo abrir el borrador.");
}

export function addRule(versionId: number, body: Record<string, unknown>): Promise<Rule> {
  return json(`${BASE}rules/versions/${versionId}/rules/`, send("POST", body), "No se pudo añadir la regla.");
}

export function updateRule(id: number, body: Record<string, unknown>): Promise<Rule> {
  return json(`${BASE}rules/rules/${id}/`, send("PATCH", body), "No se pudo guardar la regla.");
}

export async function deleteRule(id: number): Promise<void> {
  const res = await fetchWithAuth(`${BASE}rules/rules/${id}/`, send("DELETE"));
  if (!res.ok) throw await failure(res, "No se pudo quitar la regla.");
}

export type RuleSetAction = "propose" | "approve" | "reject" | "withdraw";

export function ruleSetAction(id: number, action: RuleSetAction, body: Record<string, string>): Promise<RuleSetDetail> {
  return json(`${BASE}rules/versions/${id}/${action}/`, send("POST", body), "No se pudo completar la acción.");
}

export type PreviewLine = {
  factor: string; group: string; component: string; outcome: string; rule_id: number; effect: RuleEffect;
  amount: string; suppressed_by: string | null;
};

export type RulesPreview = {
  lines: PreviewLine[];
  status_rules: { factor: string; rule_id: number; effect: RuleEffect; outcome: string }[];
  groups: Record<string, string>;
  totals: { base: string; maximum: string; deductions: string; computed_value: string | null };
  flags: string[];
  needs_approval: boolean;
  eligibility: string;
  eligibility_label: string;
  tariff: { entry: number; version: number; number: number; currency: string };
  rules: { version: number; number: number; status: RuleSetStatus };
};

export function previewRules(body: { tariff_entry: number; rule_set_version?: number; answers: Record<string, string> }):
  Promise<RulesPreview> {
  return json(`${BASE}rules/preview/`, send("POST", body), "No se pudo calcular el caso.");
}

// -- formatting -------------------------------------------------------------------

export function formatMoney(value: string | number | null | undefined, currency = "PEN"): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(amount)) return String(value);
  const symbol = currency === "PEN" ? "S/" : currency;
  return `${symbol} ${amount.toFixed(2)}`;
}

/** An amount with no currency to name (an import row, a rule): two decimals, no symbol invented. */
export function formatAmount(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const amount = typeof value === "number" ? value : Number(value);
  return Number.isFinite(amount) ? amount.toFixed(2) : String(value);
}

export function formatWindow(from: string | null, until: string | null): string {
  if (!from) return "—";
  return until ? `${from} → ${until}` : `desde ${from}`;
}

export function deviceName(device: Pick<TariffRow, "capacity" | "sim" | "region">): string {
  return [device.capacity, device.sim, device.region].filter(Boolean).join(" · ");
}

/** Saves a downloaded file under its name, as the other screens of the panel do. */
export function saveBlob(blob: Blob, filename: string): void {
  if (typeof URL.createObjectURL !== "function") return;
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL?.(href), 1000);
}
