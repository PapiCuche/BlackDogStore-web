/**
 * USED-INTAKE-01 — la inspección de UN equipo seminuevo, parte por parte (pantalla, Face ID / Touch ID, cámaras,
 * reparaciones), con las palabras de la evaluación de parte de pago: un equipo revisado en el mostrador y uno revisado
 * en la recepción dicen lo mismo.
 *
 * Lógica pura, sin red ni React. Nada de esto inspecciona, aprueba ni publica: la inspección aprobada y la publicación
 * tienen su propia puerta (`used_unit_services`). Una parte sin leer es «Por inspeccionar», nunca un bloqueo: lo único
 * que el servidor exige para vender un seminuevo sigue siendo su precio, la inspección aprobada y, en línea, una foto
 * real y la publicación.
 *
 * Cada equipo se lee por sí mismo: «3 unidades» de una línea no comparten pantalla, batería ni reparaciones, y nada de
 * aquí copia la lectura de un equipo en otro.
 */
import { OUTCOME_LABELS } from "./trade-in-api";

/** The closed vocabulary of a technical check (the trade-in's `CHECK_OUTCOMES`, same order). */
export type CheckOutcome = "works" | "detail" | "not_working" | "replaced" | "not_verified" | "not_applicable";
export type RepairHistory = "none" | "repaired" | "not_verified";
export type FunctionalStateValue = "full" | "with_faults";

export const CHECK_OUTCOMES: CheckOutcome[] = ["works", "detail", "not_working", "replaced", "not_verified", "not_applicable"];

export type Choice<T extends string> = { value: T; label: string };

/** The six results, in the trade-in's own words («Funciona», «Con detalle», «No funciona»…). */
export const CHECK_OPTIONS: Choice<CheckOutcome>[] = CHECK_OUTCOMES.map((value) => ({ value, label: OUTCOME_LABELS[value] }));

export const REPAIR_OPTIONS: Choice<RepairHistory>[] = [
  { value: "none", label: "Sin reparaciones" },
  { value: "repaired", label: "Con reparaciones" },
  { value: "not_verified", label: "Sin verificar" },
];

export const FUNCTIONAL_OPTIONS: Choice<FunctionalStateValue>[] = [
  { value: "full", label: "Sin fallas declaradas" },
  { value: "with_faults", label: "Con fallas declaradas" },
];

/** The parts read with the check's vocabulary, as the server names them. */
export type PartField = "screen_state" | "biometrics_state" | "cameras_state";
export const INSPECTION_PARTS: { field: PartField; label: string }[] = [
  { field: "screen_state", label: "Pantalla" },
  { field: "biometrics_state", label: "Face ID / Touch ID" },
  { field: "cameras_state", label: "Cámaras" },
];

export const TO_INSPECT = "Por inspeccionar";

/** The server's limits (`stock_unit_services`). */
export const DEFECTS_MAX = 500;
export const ACCESSORIES_MAX = 300;
export const REPAIRS_DETAIL_MAX = 300;
export const WARRANTY_MAX_DAYS = 3650;

/** What one device says of itself, as the server names it ("" = not stated). */
export type InspectionReading = {
  functional_state?: string | null;
  screen_state?: string | null;
  biometrics_state?: string | null;
  cameras_state?: string | null;
  repairs?: string | null;
  repairs_detail?: string | null;
};

const labelOf = (options: Choice<string>[], value: string | null | undefined): string =>
  options.find((option) => option.value === value)?.label ?? "";

export const checkLabel = (value: string | null | undefined): string => labelOf(CHECK_OPTIONS, value);
export const repairLabel = (value: string | null | undefined): string => labelOf(REPAIR_OPTIONS, value);
export const functionalLabel = (value: string | null | undefined): string => labelOf(FUNCTIONAL_OPTIONS, value);

/**
 * The parts of THIS device nobody has read yet, by name — shown as «Por inspeccionar», never a block (the server does
 * not ask for them to sell or publish).
 */
export function partsToInspect(reading: InspectionReading): string[] {
  const out = INSPECTION_PARTS.filter((part) => !checkLabel(reading[part.field])).map((part) => part.label);
  if (!repairLabel(reading.repairs)) out.push("Reparaciones");
  if (!functionalLabel(reading.functional_state)) out.push("Estado funcional");
  return out;
}

/** «Pantalla: Funciona · Cámaras: Con detalle · Reparaciones: Con reparaciones», only what was read. */
export function inspectionSummary(reading: InspectionReading): string {
  const parts = INSPECTION_PARTS
    .filter((part) => checkLabel(reading[part.field]))
    .map((part) => `${part.label}: ${checkLabel(reading[part.field])}`);
  if (repairLabel(reading.repairs)) parts.push(`Reparaciones: ${repairLabel(reading.repairs)}`);
  if (functionalLabel(reading.functional_state)) parts.push(functionalLabel(reading.functional_state));
  return parts.join(" · ");
}

/** Days of warranty as the server reads them: empty (the company's policy) or 0–3650. */
export const warrantyIsValid = (raw: string): boolean =>
  !raw.trim() || (/^\d{1,4}$/.test(raw.trim()) && Number(raw.trim()) <= WARRANTY_MAX_DAYS);
