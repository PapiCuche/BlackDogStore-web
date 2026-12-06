/**
 * TRADE-IN VALUATION PRO · fase 7 — la lógica pura de la evaluación guiada (docs/adr-trade-in-valuation.md §5, §6,
 * §8 punto 4). Sin red ni React.
 *
 *   * qué pasos se abren con lo que el servidor ya tiene (una comprobación con un bloqueo termina en NO APTO PARA RECEPCIÓN:
 *     no hay checklist ni importes);
 *   * el resumen del cálculo tal como lo congeló el servidor: deducciones aplicadas, las que no se cuentan dos veces
 *     y por qué, y los topes de grupo;
 *   * qué le dice a quien evalúa cada código de error, y a qué paso lo lleva.
 *
 * Nada de esto decide un valor, una elegibilidad ni un permiso: sólo explica lo que el servidor respondió.
 */
import { TradeInApiError, formatMoney, outcomeLabel, type FactorInput } from "./trade-in-api";
import type { Assessment, Calculation, DeviceCheck, Eligibility, Question, QuoteStatus } from "./trade-in-assessment-api";

/**
 * The ten steps (docs/adr-trade-in-v2-cotizador.md §6). The ids of the five first-generation steps stay
 * (`identify`, `security`, `summary`, `review`): links, hints and tests keep naming them. `checklist` is the old
 * single checklist; it is still a valid target (a hint that sends there) and resolves to the first question step.
 */
export type StepId =
  | "identify" | "configuration" | "exterior" | "screen_battery" | "functional" | "security" | "accessories"
  | "photos" | "summary" | "review" | "checklist";

export const STEPS: { id: StepId; label: string }[] = [
  { id: "identify", label: "Equipo" },
  { id: "configuration", label: "Configuración" },
  { id: "exterior", label: "Estado exterior" },
  { id: "screen_battery", label: "Pantalla y batería" },
  { id: "functional", label: "Pruebas funcionales" },
  { id: "security", label: "Seguridad y procedencia" },
  { id: "accessories", label: "Accesorios" },
  { id: "photos", label: "Fotografías" },
  { id: "summary", label: "Valorización" },
  { id: "review", label: "Confirmación" },
];

/** The steps that ask the company's questions, in order. */
export const QUESTION_STEPS: StepId[] = ["exterior", "screen_battery", "functional", "accessories"];

/**
 * Where each question goes: by its group's CLOSED kind (never by the name the company gave the group). Repairs and
 * replaced parts are technical history, asked with the functional tests; «other» groups go last, with accessories.
 */
const STEP_OF_KIND: Record<string, StepId> = {
  cosmetic: "exterior",
  battery: "screen_battery",
  functional: "functional",
  repairs: "functional",
  accessories: "accessories",
  custom: "accessories",
};

export function stepOfQuestion(question: Pick<Question, "group_kind">): StepId {
  return STEP_OF_KIND[question.group_kind ?? ""] ?? "accessories";
}

export function questionsOfStep(questions: Question[], step: StepId): Question[] {
  return questions.filter((question) => stepOfQuestion(question) === step);
}

/** An old target (`checklist`) as one of the ten. */
export function resolveStep(step: StepId): StepId {
  return step === "checklist" ? "exterior" : step;
}

export function stepIndex(step: StepId): number {
  return STEPS.findIndex((s) => s.id === resolveStep(step));
}

const CALCULATED = new Set(["calculated", "approved", "quoted"]);

/**
 * The steps open now. Without an assessment only «Equipo»; a blocked device stops at its security (NO APTO PARA RECEPCIÓN: no
 * questions, no value); a cancelled one only shows what it was. While it is a draft every question step, the photos
 * and the valuation (where it is calculated) are open; the confirmation waits for a calculation.
 */
export function reachableSteps(state: {
  check: Pick<DeviceCheck, "eligibility"> | null;
  assessment: Pick<Assessment, "status"> | null;
}): StepId[] {
  if (!state.check || !state.assessment) return ["identify"];
  if (state.check.eligibility === "not_eligible") return ["identify", "configuration", "security"];
  if (state.assessment.status === "cancelled") return ["identify", "configuration", "security", "review"];
  const steps: StepId[] = ["identify", "configuration", "exterior", "screen_battery", "functional", "security",
    "accessories", "photos", "summary"];
  if (CALCULATED.has(state.assessment.status)) steps.push("review");
  return steps;
}

// -- tones -----------------------------------------------------------------------

export type Tone = "neutral" | "info" | "success" | "warning" | "danger" | "muted";

export const ELIGIBILITY_TONE: Record<Eligibility, Tone> = {
  eligible: "success",
  eligible_with_deductions: "success",
  requires_approval: "warning",
  pending_verification: "warning",
  not_eligible: "danger",
};

export const QUOTE_STATUS_TONE: Record<QuoteStatus, Tone> = {
  pending_approval: "warning",
  approved: "info",
  issued: "success",
  accepted: "success",
  declined: "muted",
  expired: "danger",
  rejected: "danger",
  cancelled: "muted",
  superseded: "muted",
};

// -- the checklist ---------------------------------------------------------------

export function groupQuestions(questions: Question[]): { group: string; questions: Question[] }[] {
  const out: { group: string; questions: Question[] }[] = [];
  for (const question of questions) {
    const last = out.find((entry) => entry.group === question.group);
    if (last) last.questions.push(question);
    else out.push({ group: question.group, questions: [question] });
  }
  return out;
}

/** The questions still without an answer (a question unanswered is never «no deduction», §6.4). */
export function missingAnswers(questions: Question[], answers: Record<string, string>): Question[] {
  return questions.filter((question) => (answers[question.code] ?? "").trim() === "");
}

// -- the summary -------------------------------------------------------------------

export type SummaryLine = {
  factor: string;
  label: string;
  group: string;
  outcome: string;
  amount: string;
  /** The server's share of the base («10.00»), or null (an old snapshot, a zero base). */
  percent: string | null;
  /** E1: the rule's cap, when it bit. */
  cap: string | null;
  reason?: string;
};

export type Summary = {
  applied: SummaryLine[];
  suppressed: SummaryLine[];
  caps: { group: string; counted: string; sum: string }[];
  statusRules: { label: string; effect: string; outcome: string }[];
};

const STATUS_EFFECT_TEXT: Record<string, string> = {
  requires_approval: "Pide aprobación",
  pending_verification: "Deja pendiente de verificación",
  not_eligible: "Deja el equipo NO APTO PARA RECEPCIÓN",
};

/** «Tarifa v3 · Reglas v7»: the versions a value was calculated with (the snapshot's own words). */
export function versionsText(calculation: Pick<Calculation, "tariff" | "rules"> | null | undefined): string {
  if (!calculation?.tariff && !calculation?.rules) return "";
  return [calculation.tariff ? `Tarifa v${calculation.tariff.number}` : "", calculation.rules ? `Reglas v${calculation.rules.number}` : ""]
    .filter(Boolean).join(" · ");
}

/** «(10 %)» after an amount, when the server said the share. */
export function percentText(percent: string | null | undefined): string {
  if (percent === null || percent === undefined || percent === "") return "";
  const value = Number(percent);
  return Number.isFinite(value) ? ` (${value.toLocaleString("es-PE", { maximumFractionDigits: 2 })} %)` : "";
}

export function summaryOf(calculation: Calculation, questions: Question[]): Summary {
  const byCode = new Map(questions.map((question) => [question.code, question]));
  const label = (code: string) => byCode.get(code)?.label ?? code;
  const outcome = (code: string, value: string) => {
    const question = byCode.get(code);
    if (question?.input === "number") return question.unit ? `${value} ${question.unit}` : value;
    return question ? outcomeLabel(question.input as FactorInput, value) : value;
  };
  const line = (raw: Calculation["lines"][number]): SummaryLine => ({
    factor: raw.factor, label: label(raw.factor), group: byCode.get(raw.factor)?.group ?? "",
    outcome: outcome(raw.factor, raw.outcome), amount: raw.amount, percent: raw.percent ?? null, cap: raw.cap ?? null,
  });
  const applied = calculation.lines.filter((raw) => !raw.suppressed_by && Number(raw.amount) > 0).map(line);
  const suppressed = calculation.lines.filter((raw) => raw.suppressed_by).map((raw) => ({
    ...line(raw),
    reason: raw.suppressed_by === "@cap"
      ? "No suma: el grupo ya alcanzó su tope."
      : `No se cuenta dos veces: ya se descontó por «${label(raw.suppressed_by as string)}».`,
  }));
  const caps: Summary["caps"] = [];
  for (const [key, counted] of Object.entries(calculation.groups ?? {})) {
    const lines = calculation.lines.filter((raw) => raw.group === key && !raw.suppressed_by);
    const sum = lines.reduce((total, raw) => total + Number(raw.amount), 0);
    if (lines.length && sum > Number(counted) + 0.001) {
      caps.push({ group: byCode.get(lines[0].factor)?.group ?? key, counted, sum: sum.toFixed(2) });
    }
  }
  const statusRules = (calculation.status_rules ?? []).map((rule) => ({
    label: label(rule.factor),
    effect: STATUS_EFFECT_TEXT[rule.effect] ?? rule.effect,
    outcome: rule.outcome ? outcome(rule.factor, rule.outcome) : "",
  }));
  return { applied, suppressed, caps, statusRules };
}

/** Why the verdict is what it is, in words. NOT ELIGIBLE names its blockers and never an amount. */
export function eligibilityExplanation(
  assessment: Pick<Assessment, "eligibility" | "calculation">,
  blockerLabels: Record<string, string> = {},
): string {
  const calculation = assessment.calculation;
  switch (assessment.eligibility) {
    case "not_eligible": {
      const blocked = calculation?.security?.blocked ?? [];
      if (blocked.length) {
        return `NO APTO PARA RECEPCIÓN por: ${blocked.map((code) => blockerLabels[code] ?? code).join(", ")}. Un bloqueo nunca se compensa con un valor menor: no hay importes ni cotización.`;
      }
      return "NO APTO PARA RECEPCIÓN por una regla de valorización de la empresa: no hay importes ni cotización.";
    }
    case "pending_verification":
      return "PENDIENTE DE VERIFICACIÓN: falta responder un bloqueo o registrar una verificación de identidad vigente. El valor es provisional y no se cotiza.";
    case "requires_approval":
      return "REQUIERE APROBACIÓN: una regla de la empresa lo pide o el valor ofrecido supera el calculado. Lo decide otra persona con permiso de aprobación.";
    case "eligible_with_deductions":
      return "APTO CON DESCUENTOS: el valor base menos las deducciones aplicadas.";
    case "eligible":
      return "APTO: sin deducciones sobre el valor base.";
    default:
      return "";
  }
}

/**
 * Trading towards another device: the difference is informative — never a discount, never IGV, never a credit. An
 * offer above the price shows «sin diferencia» and no balance in favour (D4 pending, §6.6).
 */
export function differenceText(targetPrice: string | null, difference: string | null, offered: string | null,
  currency: string): string {
  if (targetPrice === null || difference === null || offered === null) return "";
  if (Number(difference) === 0 && Number(offered) >= Number(targetPrice)) {
    return "Sin diferencia a pagar (no hay saldo a favor)";
  }
  return `${formatMoney(difference, currency)} — no es un descuento`;
}

// -- errors -------------------------------------------------------------------------

export type Explained = { message: string; code: string; step?: StepId; hint?: string };

const STALE_REASONS: Record<string, string> = {
  tariff: "la tarifa",
  rules: "las reglas de valorización",
  security: "la comprobación del equipo",
  target_price: "el precio del equipo que compra",
};

const HINTS: Record<string, { step?: StepId; hint: string }> = {
  // No step: with an assessment open the entry is fixed, and the way out is a price, not a step.
  tariff_missing: { hint: "Ese equipo no tiene precio en vigor en el tarifario. Pide su precio a quien administra el tarifario." },
  tariff_ambiguous: { step: "identify", hint: "Varios equipos del tarifario podrían ser éste: elige el exacto en la lista." },
  rules_missing: { step: "exterior", hint: "No hay reglas de valorización en vigor hoy: pide a quien las administra que apruebe una versión." },
  customer_required: { step: "security", hint: "La empresa pide identificar al cliente: elígelo en «Seguridad y procedencia»." },
  unanswered: { step: "exterior", hint: "Responde todas las preguntas: una sin responder no es «sin deducción»." },
  invalid_answer: { step: "exterior", hint: "Revisa la respuesta marcada." },
  not_eligible: { step: "security", hint: "El equipo es NO APTO PARA RECEPCIÓN: no tiene valor que ajustar y no se cotiza." },
  pending_verification: { step: "security", hint: "Completa los bloqueos y las verificaciones de identidad pendientes, y vuelve a calcular." },
  reason_required: { hint: "Escribe el motivo." },
  own_change: { hint: "Participaste en esta valorización: la aprueba otra persona con permiso de aprobación." },
  expired: { hint: "La cotización venció: revísala para ofrecer otra con lo que está en vigor hoy." },
  not_issued: { hint: "Sólo se imprime y se responde una cotización emitida." },
  check_closed: { step: "identify", hint: "La comprobación del equipo está cerrada: empieza una evaluación nueva." },
  closed: { hint: "La comprobación del equipo está cerrada: empieza una evaluación nueva." },
  check_in_use: { step: "identify", hint: "Ese equipo ya tiene una evaluación en curso: retómala desde la lista." },
  not_editable: { hint: "La evaluación ya no se modifica: está cotizada o anulada." },
  identifier_in_text: { hint: "Quita el IMEI, la serie u otros identificadores del texto: van en sus campos." },
  declaration_not_allowed: { step: "security", hint: "Ese identificador se verifica en una fuente oficial de la empresa." },
  too_old: { step: "security", hint: "Esa consulta es anterior a la comprobación: vuelve a consultar la fuente." },
  target_unit_unsupported: { step: "identify", hint: "Elige un producto con precio propio." },
  product_inactive: { step: "identify", hint: "Elige otro producto: ése está desactivado." },
  not_needed: { hint: "Esta valorización no necesita aprobación." },
};

export function explainError(error: unknown): Explained {
  if (!(error instanceof TradeInApiError)) {
    return { message: error instanceof Error && error.message ? error.message : "No se pudo completar la acción.", code: "" };
  }
  const base: Explained = { message: error.message, code: error.code };
  if (error.code === "calculation_stale") {
    const reasons = Array.isArray(error.body.reasons) ? (error.body.reasons as string[]) : [];
    const words = reasons.map((reason) => STALE_REASONS[reason] ?? reason);
    return {
      ...base, step: "summary",
      hint: `${words.length ? `Cambió desde el cálculo: ${words.join(", ")}. ` : ""}Vuelve a calcular la evaluación, o revisa la cotización para que tome lo que está en vigor hoy.`,
    };
  }
  if (error.code === "above_maximum") {
    const maximum = typeof error.body.maximum === "string" ? error.body.maximum : "";
    return { ...base, step: "summary", hint: maximum ? `El máximo autorizado para este equipo es ${formatMoney(maximum, typeof error.body.currency === "string" ? error.body.currency : "PEN")}.` : undefined };
  }
  const known = HINTS[error.code];
  if (!known || known.hint === error.message) return known ? { ...base, step: known.step } : base;
  return { ...base, ...known };
}
