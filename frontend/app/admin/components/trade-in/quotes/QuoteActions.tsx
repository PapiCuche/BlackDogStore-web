"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — lo que se hace con una revisión de la cotización de recepción
 * (docs/adr-trade-in-valuation.md §5.3, §9). Cada botón sale de las `actions` del servidor, que vuelve a decidir:
 *
 *   aprobar / no aprobar (`approve`, `reject`), emitir (`issue`), respuesta del cliente (`decide`), anular
 *   (`cancel`), revisar (`revise`: una revisión nueva con lo que está en vigor hoy; la anterior queda reemplazada).
 *
 * Imprimir y descargar sólo una revisión emitida (`issued_at`), siempre la revisión EXACTA: la reimpresión lee su
 * instantánea y nunca recalcula. Cada pedido de impresión lleva su `Idempotency-Key`: un doble clic imprime una vez;
 * una reimpresión es una clave nueva. Aceptar no recibe el equipo, no paga y no acredita (01B / 01C, D1–D12).
 */
import { useRef, useState } from "react";
import { TradeInApiError, saveBlob } from "../../../lib/trade-in-api";
import { explainError, type Explained } from "../../../lib/trade-in-assessment-flow";
import {
  downloadTradeInQuotePdf,
  newPrintKey,
  printTradeInQuote,
  tradeInQuoteAction,
  type Quote,
  type QuoteAction,
} from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { DecisionForm, SuccessNotice } from "../trade-in-ui";
import { ExplainedNotice } from "../assessment/assessment-ui";

type Pending = { action: QuoteAction; confirm: string; note: string; required: boolean; danger?: boolean } | null;

export function QuoteActions({ quote, onChange }: { quote: Quote; onChange: (quote: Quote) => void }) {
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [explained, setExplained] = useState<Explained | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const printKey = useRef(newPrintKey());
  const actions = quote.actions;
  const printable = quote.issued_at !== null;

  async function run(action: QuoteAction, body: Record<string, string> = {}) {
    setExplained(null);
    setMessage(null);
    setBusy(action);
    try {
      const next = await tradeInQuoteAction(quote.id, action, body);
      setPending(null);
      onChange(next);
    } catch (err) {
      // Shown below with what to do about it (a stale snapshot, an expired quote…); the form stays open.
      setExplained(explainError(err));
    } finally {
      setBusy(null);
    }
  }

  async function print() {
    setBusy("print");
    setExplained(null);
    setMessage(null);
    try {
      const job = await printTradeInQuote(quote.id, printKey.current);
      setMessage(`Ticket enviado a ${job.printer_name}.`);
      printKey.current = newPrintKey();     // the next press is a reprint: a new key
    } catch (err) {
      // The same key on a retry: never printed twice. A 409 says the key belongs to another quote or printer: that
      // key is spent, the next press is a new one.
      if (err instanceof TradeInApiError && err.status === 409) printKey.current = newPrintKey();
      setExplained(explainError(err));
    } finally {
      setBusy(null);
    }
  }

  async function download(format: "a4" | "ticket80") {
    setBusy(format);
    setExplained(null);
    try {
      const { blob, filename } = await downloadTradeInQuotePdf(quote.id, format);
      saveBlob(blob, filename);
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(null);
    }
  }

  const ask = (next: NonNullable<Pending>) => { setExplained(null); setPending(next); };
  const revisionNeedsReason = quote.status === "accepted";

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        {actions.approve ? (
          <button type="button" className={internalPrimaryButtonClass} disabled={busy !== null}
            onClick={() => ask({ action: "approve", confirm: "Aprobar", note: "Nota (obligatoria si participaste en la valorización)", required: false })}>
            Aprobar
          </button>
        ) : null}
        {actions.reject ? (
          <button type="button" className={`${internalButtonClass} border-danger-border text-danger`} disabled={busy !== null}
            onClick={() => ask({ action: "reject", confirm: "No aprobar", note: "Motivo", required: true, danger: true })}>
            No aprobar
          </button>
        ) : null}
        {actions.issue ? (
          <button type="button" className={internalPrimaryButtonClass} disabled={busy !== null} onClick={() => void run("issue")}>
            Emitir
          </button>
        ) : null}
        {actions.decide ? (
          <>
            <button type="button" className={internalButtonClass} disabled={busy !== null}
              onClick={() => ask({ action: "accept", confirm: "Registrar que acepta", note: "Nota (opcional)", required: false })}>
              El cliente acepta
            </button>
            <button type="button" className={internalButtonClass} disabled={busy !== null}
              onClick={() => ask({ action: "decline", confirm: "Registrar que no acepta", note: "Nota (opcional)", required: false })}>
              El cliente no acepta
            </button>
          </>
        ) : null}
        {actions.revise ? (
          <button type="button" className={internalButtonClass} disabled={busy !== null}
            onClick={() => ask({ action: "revise", confirm: "Crear la revisión", note: revisionNeedsReason ? "Motivo de la revisión" : "Motivo de la revisión (opcional)", required: revisionNeedsReason })}>
            Revisar
          </button>
        ) : null}
        {actions.cancel ? (
          <button type="button" className={`${internalButtonClass} border-danger-border text-danger`} disabled={busy !== null}
            onClick={() => ask({ action: "cancel", confirm: "Anular la cotización", note: "Motivo (anula también su evaluación)", required: true, danger: true })}>
            Anular
          </button>
        ) : null}
        {printable ? (
          <>
            <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void print()}>
              {quote.status === "superseded" ? "Reimprimir esta revisión (ticket)" : "Imprimir ticket"}
            </button>
            <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("a4")}>PDF A4</button>
            <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("ticket80")}>PDF 80 mm</button>
          </>
        ) : null}
      </div>
      {actions.decide ? (
        <p className="text-xs text-muted">Aceptar sólo registra la respuesta del cliente: no recibe el equipo, no paga y no acredita.</p>
      ) : null}
      {pending ? (
        <DecisionForm
          key={pending.action}
          confirmLabel={pending.confirm}
          noteLabel={pending.note}
          required={pending.required}
          danger={pending.danger}
          onSubmit={async (note) => {
            const field = pending.action === "cancel" ? "reason" : pending.action === "revise" ? "revision_reason" : "note";
            await run(pending.action, note ? { [field]: note } : {});
          }}
          onCancel={() => setPending(null)}
        />
      ) : null}
      <SuccessNotice message={message} />
      <ExplainedNotice explained={explained} />
    </div>
  );
}
