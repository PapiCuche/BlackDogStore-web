/**
 * INV-TEXT-REVIEW-01 — the review state of each row of a pasted list, and what the confirmation will write.
 *
 * Pure functions over what `receive-list` already decided (buckets, issues, catalogue answers): nothing here is a new
 * rule, a new block or a state in the database. They name, for the person, what each row still needs:
 *
 *   CONFLICTO             two things disagree: several variants fit, an identifier is twice in the reception, the
 *                         article chosen cannot take this row, or the text gives several amounts for one field;
 *   INCOMPLETO            a required datum is missing or unreadable (the article, the serial, the IMEI, the quantity…);
 *   POR CONFIRMAR         the list proposes something a person says yes to (a suggested article, a datum it filled on
 *                         its own, an amount without label, «Sumar»/«Reemplazar»);
 *   RECONOCIDO            ready to enter, but something the list filled on its own was never confirmed;
 *   LISTO PARA REGISTRAR  ready, nothing left to look at.
 *
 * RECONOCIDO and LISTO enter the receipt («Agregar … a la recepción» takes exactly the `ready` bucket), and so does a
 * POR CONFIRMAR whose only reason is a notice that never blocks (`Review.enters`). A cost read from the text is a
 * blocking doubt until a person confirms it: never authoritative by itself.
 * `kardexPreview` reads the receipt's lines as the server will write them (one entry movement per line, in the
 * receipt's branch) — computed here, written by nobody until «Confirmar recepción».
 */

import { classify, type MatchKind, type RowEvaluation } from "./receive-list";
import type { MatchResult } from "./inventory-text-match";
import { costIsValid, countsByUnit, unitsInUse, type DraftLine } from "./inventory-receipts";

export type ReviewState = "conflict" | "incomplete" | "to_confirm" | "recognized" | "ready";

export const REVIEW_LABEL: Record<ReviewState, string> = {
  conflict: "Conflicto", incomplete: "Incompleto", to_confirm: "Por confirmar", recognized: "Reconocido",
  ready: "Listo para registrar",
};

/** The order the states are shown and counted in: what needs a person most, first. */
export const REVIEW_ORDER: ReviewState[] = ["conflict", "incomplete", "to_confirm", "recognized", "ready"];

/** The fields of a row as a person names them («Falta: serie, IMEI»). */
const FIELD_NAME: Record<string, string> = {
  product: "artículo del catálogo", serial: "serie", imei: "IMEI", imei2: "IMEI 2", quantity: "cantidad",
  battery: "batería", cost: "costo", price: "precio de venta", notes: "observaciones", publicNotes: "detalles",
  line: "línea", amount: "importe", merge: "cantidad en la recepción",
};

export type Review = {
  state: ReviewState;
  /** What is missing or wrong, by name (INCOMPLETO): «serie», «IMEI», «capacidad»… */
  missing: string[];
  /** Why it is a conflict, in a sentence each (CONFLICTO). */
  conflicts: string[];
  /** What waits for a «sí» (POR CONFIRMAR / RECONOCIDO). */
  confirm: string[];
  /**
   * Whether «Agregar … a la recepción» takes the row now (its bucket is `ready`). Always true for RECONOCIDO and LISTO;
   * also true for a POR CONFIRMAR whose only reason is a notice that never blocks (an article of the other line).
   */
  enters: boolean;
};

const unique = (values: string[]) => [...new Set(values)];

/** The review of one row. `match` is the catalogue's answer for its combination (undefined: not asked yet). */
export function reviewRow(item: RowEvaluation, match: MatchResult | MatchKind | undefined): Review {
  const { row, issues } = item;
  const kind: MatchKind = typeof match === "string" ? match : classify(match);
  const conflicts: string[] = [];
  const missing: string[] = [];
  const confirm: string[] = [];

  if (!row.product) {
    if (kind === "ambiguous") conflicts.push("Varias variantes del catálogo coinciden: elige una.");
    else if (kind === "missing") {
      missing.push(FIELD_NAME.product);
      // What the catalogue could not tell without: said by name, never guessed.
      if (!row.model.trim()) missing.push("modelo");
      if (row.kind === "device" && row.capacityGb === null) missing.push("capacidad");
      if (row.kind === "device" && !row.colour.trim()) missing.push("color");
    } else confirm.push(kind === "suggested" ? "Artículo sugerido por el catálogo" : "Búsqueda en el catálogo");
  }
  for (const issue of issues) {
    if (issue.kind === "catalog" || issue.kind === "warn") continue;
    if (issue.code === "repeated") conflicts.push(issue.text);
    else if (issue.field === "product") conflicts.push(issue.text); // the article chosen cannot take this row
    else if (issue.code === "doubt" || issue.field === "merge") confirm.push(FIELD_NAME[issue.field] ?? issue.field);
    else if (issue.field === "amount") {
      if ((row.amounts ?? []).length > 1) {
        conflicts.push(`El texto trae importes distintos (${(row.amounts ?? []).length}): indica cuál es el costo o el precio, o no los uses.`);
      } else confirm.push(FIELD_NAME.amount);
    } else missing.push(FIELD_NAME[issue.field] ?? issue.field);
  }
  // An article of the other line (new article, used row) is a notice that never blocks (owner's rule: said, never
  // forced) — but it is not green: it waits for a look, with its reason.
  for (const issue of issues) if (issue.kind === "warn" && issue.field === "product") confirm.push(issue.text);
  const unconfirmed = issues.some((i) => i.kind === "warn" && i.code === "doubt");
  const state: ReviewState = conflicts.length ? "conflict"
    : missing.length ? "incomplete"
      : confirm.length || item.bucket !== "ready" ? "to_confirm"
        : unconfirmed ? "recognized" : "ready";
  if (state === "recognized") {
    confirm.push(...issues.filter((i) => i.kind === "warn" && i.code === "doubt").map((i) => FIELD_NAME[i.field] ?? i.field));
  }
  return { state, missing: unique(missing), conflicts: unique(conflicts), confirm: unique(confirm), enters: item.bucket === "ready" };
}

/** A state that still waits for a person: «Sólo pendientes» shows these (por confirmar, incompletos y conflictos). */
export const needsAttention = (state: ReviewState): boolean => state === "conflict" || state === "incomplete" || state === "to_confirm";

export type ReviewProgress = {
  total: number;
  /** The rows «Agregar a la recepción» takes now (`enters`). */
  ready: number;
  byState: Record<ReviewState, number>;
  /** Missing or wrong fields plus conflicts, summed over the rows: «7 datos pendientes». */
  pendingFields: number;
};

export function reviewProgress(reviews: Review[]): ReviewProgress {
  const byState: Record<ReviewState, number> = { conflict: 0, incomplete: 0, to_confirm: 0, recognized: 0, ready: 0 };
  let pendingFields = 0;
  let ready = 0;
  for (const review of reviews) {
    byState[review.state] += 1;
    if (review.enters) ready += 1;
    if (review.state !== "recognized" && review.state !== "ready") {
      pendingFields += review.missing.length + review.conflicts.length + review.confirm.length;
    }
  }
  return { total: reviews.length, ready, byState, pendingFields };
}

// ── What «Confirmar recepción» will write ─────────────────────────────────

/** An amount as cents, or null when it is not a valid amount (empty, a comma, three decimals…). */
export function cents(raw: string): number | null {
  const value = raw.trim();
  if (!value || !costIsValid(value)) return null;
  const [whole, decimals = ""] = value.split(".");
  return Number(whole) * 100 + Number(decimals.padEnd(2, "0"));
}

export const soles = (amount: number): string => `S/ ${(amount / 100).toFixed(2)}`;

export type KardexLine = {
  productId: number; name: string; kind: "units" | "quantity"; units: number;
  /** The line's cost in cents; null when no unit of it states one (or costs are not shown). */
  cost: number | null;
  /** Units of the line without a cost. */
  uncosted: number;
};
export type KardexPreview = {
  /** Units that enter: devices plus units by quantity. */
  units: number;
  devices: number;
  quantityUnits: number;
  /** Entry movements: one per line of the receipt (the server writes one per line, in the receipt's branch). */
  movements: number;
  lines: KardexLine[];
  /** Cents; null without `costs.view` or when no unit states a cost. */
  totalCost: number | null;
  uncosted: number;
};

/**
 * INV-TEXT-REVIEW-01 · what the Kardex will show after «Confirmar recepción», computed from the lines on screen (no
 * request, nothing written). Without `costs` no amount is read at all.
 */
export function kardexPreview(lines: DraftLine[], options: { costs: boolean }): KardexPreview {
  const out: KardexLine[] = [];
  for (const line of lines) {
    if (countsByUnit(line)) {
      const units = unitsInUse(line);
      if (!units.length) continue;
      const known = options.costs ? units.map((u) => cents(u.cost)).filter((c): c is number => c !== null) : [];
      out.push({
        productId: line.product.id, name: line.product.name, kind: "units", units: units.length,
        cost: known.length ? known.reduce((a, b) => a + b, 0) : null, uncosted: units.length - known.length,
      });
    } else {
      const quantity = Number(line.quantity.trim());
      if (!Number.isInteger(quantity) || quantity < 1) continue;
      const each = options.costs ? cents(line.unitCost) : null;
      out.push({
        productId: line.product.id, name: line.product.name, kind: "quantity", units: quantity,
        cost: each === null ? null : each * quantity, uncosted: each === null ? quantity : 0,
      });
    }
  }
  const devices = out.filter((l) => l.kind === "units").reduce((n, l) => n + l.units, 0);
  const quantityUnits = out.filter((l) => l.kind === "quantity").reduce((n, l) => n + l.units, 0);
  const costed = out.filter((l) => l.cost !== null);
  return {
    units: devices + quantityUnits, devices, quantityUnits, movements: out.length, lines: out,
    totalCost: options.costs && costed.length ? costed.reduce((n, l) => n + (l.cost ?? 0), 0) : null,
    uncosted: out.reduce((n, l) => n + l.uncosted, 0),
  };
}
