/**
 * TRADE-IN VALUATION PRO · 5c — el estado público de una cotización de recepción.
 *
 * El QR del papel abre `/cotizacion-equipo/<token>`. El token ES la credencial y sólo
 * de esa revisión, así que las cookies NO viajan (`credentials: "omit"`): una sesión
 * abierta en el mismo navegador no añade nada.
 *
 * El servidor manda una lista cerrada: el nombre público de la empresa, el número y la
 * revisión, el estado y la vigencia. Esta capa no calcula estados ni fechas.
 */

import { API_BASE } from "./api";

export type TradeInPublicStatus = "valid" | "expired" | "superseded" | "accepted" | "declined";

export type TradeInQuoteStatus = {
  company: { name: string };
  quote: {
    number: string;
    status: TradeInPublicStatus;
    status_label: string;
    /** El instante exacto (ISO 8601). */
    valid_until: string;
    /** El mismo instante como lo lee la empresa, en su zona («01/12/2026 18:30»). */
    valid_until_display: string;
  };
};

export class TradeInStatusError extends Error {
  readonly status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "TradeInStatusError";
    this.status = status;
  }

  /** El token no abre nada. No se sabe —ni se dice— por qué. */
  get isNotFound(): boolean {
    return this.status === 404;
  }
}

function isStatus(body: unknown): body is TradeInQuoteStatus {
  if (!body || typeof body !== "object") return false;
  const { company, quote } = body as Partial<TradeInQuoteStatus>;
  return (
    typeof company?.name === "string"
    && typeof quote?.number === "string"
    && typeof quote.status === "string"
    && typeof quote.status_label === "string"
    && typeof quote.valid_until === "string"
    && typeof quote.valid_until_display === "string"
  );
}

export async function fetchTradeInStatus(token: string): Promise<TradeInQuoteStatus> {
  const res = await fetch(`${API_BASE}/trade-in/status/${encodeURIComponent(token)}/`, {
    credentials: "omit",
    cache: "no-store",
    headers: { Accept: "application/json" },
  });
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new TradeInStatusError("No se pudo consultar la cotización.", res.status);
  if (!isStatus(body)) throw new TradeInStatusError("No se pudo consultar la cotización.", 0);
  return body;
}
