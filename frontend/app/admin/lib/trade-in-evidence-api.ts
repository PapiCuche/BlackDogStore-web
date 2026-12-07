/**
 * TRADE-IN PHOTO RETENTION (owner, 2026-12-07; docs/politica-conservacion-fotos-parte-de-pago.md) — the evidence
 * holds of trade-in assessments (`/api/admin/trade-in/evidence-holds/`).
 *
 * Every endpoint asks `sales.tradein.evidence_hold`, an explicit grant: the screen opens with exactly that. A hold
 * keeps the assessment's photos out of every purge and withdrawal until it is released. The server refuses a reason
 * with an IMEI, a serial, an e-mail or a phone, and says why.
 */
import { BASE, json } from "./trade-in-api";

export const CAP_EVIDENCE_HOLD = "sales.tradein.evidence_hold";

export type HoldState = "active" | "released" | "all";

export const HOLD_STATES: { value: HoldState; label: string }[] = [
  { value: "active", label: "Retenidas" },
  { value: "released", label: "Liberadas" },
  { value: "all", label: "Todas" },
];

export type HoldKind = { value: string; label: string };

export type EvidenceHold = {
  id: number;
  number: string;
  status: string;
  status_label: string;
  branch_name: string;
  device: string;
  held: boolean;
  kind: string;
  kind_label: string;
  reason: string;
  held_by: string | null;
  held_at: string | null;
  release_reason: string;
  released_by: string | null;
  released_at: string | null;
  photos_stored: number;
};

export type HoldList = { count: number; results: EvidenceHold[]; kinds: HoldKind[] };

const URL = `${BASE}evidence-holds/`;

export function fetchEvidenceHolds(state: HoldState): Promise<HoldList> {
  return json<HoldList>(`${URL}?state=${encodeURIComponent(state)}`, undefined, "No se pudieron cargar las retenciones.");
}

export function placeEvidenceHold(data: { assessment: string; kind: string; reason: string }): Promise<EvidenceHold> {
  return json<EvidenceHold>(URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  }, "No se pudo retener la evidencia.");
}

export function releaseEvidenceHold(id: number, reason: string): Promise<EvidenceHold> {
  return json<EvidenceHold>(`${URL}${id}/release/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  }, "No se pudo liberar la retención.");
}
