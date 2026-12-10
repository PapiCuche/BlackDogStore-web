/**
 * UNIT-HOLD-01 — la retención de fotos de UN equipo (`UnitEvidenceHold`, MEDIA-OPT-01; docs/adr-media-retention.md §4).
 * Mientras está activa, la política de fotos de seminuevos vendidos no compacta ni elimina ninguna foto del equipo.
 *
 *   GET  /api/admin/inventory/units/<id>/evidence-holds/           las del equipo (activa primero, luego historial)
 *   POST /api/admin/inventory/units/<id>/evidence-holds/           retener: {kind, reason}
 *   POST /api/admin/inventory/units/<id>/evidence-holds/release/   liberar la activa: {reason}
 *   GET  /api/admin/inventory/evidence-holds/?state=…              las de la empresa (la pantalla)
 *
 * Leer las de un equipo es de quien ve el equipo (`inventory.view`); retener, liberar y la lista de la empresa piden
 * `inventory.units.evidence_hold`, un permiso explícito. El servidor dice `can_manage` y vuelve a comprobarlo todo.
 * Ninguna respuesta trae el IMEI completo: sólo sus 4 últimos dígitos.
 */
import { API_BASE } from "../../lib/api";
import { json, send } from "./trade-in-api";

export const CAP_UNIT_EVIDENCE_HOLD = "inventory.units.evidence_hold";

export type UnitHoldState = "active" | "released" | "all";

export const UNIT_HOLD_STATES: { value: UnitHoldState; label: string }[] = [
  { value: "active", label: "Activas" },
  { value: "released", label: "Liberadas" },
  { value: "all", label: "Todas" },
];

export type UnitHoldKind = { value: string; label: string };

export type UnitHold = {
  id: number;
  kind: string;
  kind_label: string;
  reason: string;
  active: boolean;
  placed_by: string | null;
  placed_at: string;
  release_reason: string;
  released_by: string | null;
  released_at: string | null;
};

export type UnitHoldDevice = {
  id: number;
  product_id: number;
  product_name: string;
  condition_line: string;
  branch_name: string;
  status: string;
  status_label: string;
  label_code: string;
  imei_last4: string;
  /** false when its branch was deactivated after the hold: the hold stays listed and releasable from the list. */
  branch_active?: boolean;
};

export type UnitHoldDetail = {
  unit: UnitHoldDevice;
  can_manage: boolean;
  active: UnitHold | null;
  results: UnitHold[];
  kinds: UnitHoldKind[];
};

export type UnitHoldRow = UnitHold & { unit: UnitHoldDevice };

export type UnitHoldList = { count: number; results: UnitHoldRow[]; kinds: UnitHoldKind[] };

const UNITS = `${API_BASE}/admin/inventory/units/`;
const LIST = `${API_BASE}/admin/inventory/evidence-holds/`;

export function fetchUnitHolds(unitId: number): Promise<UnitHoldDetail> {
  return json<UnitHoldDetail>(`${UNITS}${unitId}/evidence-holds/`, undefined, "No se pudo cargar la retención de fotos.");
}

export function placeUnitHold(unitId: number, data: { kind: string; reason: string }): Promise<UnitHold> {
  return json<UnitHold>(`${UNITS}${unitId}/evidence-holds/`, send("POST", data), "No se pudo retener las fotos.");
}

export function releaseUnitHold(unitId: number, reason: string): Promise<UnitHold> {
  return json<UnitHold>(`${UNITS}${unitId}/evidence-holds/release/`, send("POST", { reason }),
    "No se pudo liberar la retención.");
}

export function fetchCompanyUnitHolds(state: UnitHoldState): Promise<UnitHoldList> {
  return json<UnitHoldList>(`${LIST}?state=${encodeURIComponent(state)}`, undefined,
    "No se pudieron cargar las retenciones.");
}

/** Cómo se nombra el equipo en pantalla: su artículo, su código interno y los 4 últimos dígitos del IMEI. */
export function unitHoldDeviceName(unit: UnitHoldDevice): string {
  return [unit.product_name, unit.label_code, unit.imei_last4 ? `IMEI …${unit.imei_last4}` : ""].filter(Boolean).join(" · ");
}

/** Dónde se abre su ficha: un seminuevo en «Equipos seminuevos» (abierto en él), uno nuevo en «Equipos». */
export function unitHoldHref(unit: UnitHoldDevice): string {
  return unit.condition_line === "used"
    ? `/admin/inventory/used?product=${unit.product_id}&unit=${unit.id}`
    : `/admin/inventory/units?product=${unit.product_id}`;
}
