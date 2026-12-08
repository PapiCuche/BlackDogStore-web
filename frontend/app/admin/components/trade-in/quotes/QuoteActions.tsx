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
 *
 * TRADE-IN-TICKET-01: tres grupos que no se confunden — la cotización (aprobar, emitir, revisar, anular), la respuesta
 * del cliente (aceptar exige el canal) y la impresión (ticket y PDF). Al emitir, el servidor encola UN ticket en la
 * impresora predeterminada del local; aquí se dice qué pasó y se sigue el trabajo cada 2 s hasta 30 s. No existe
 * «Aprobar recepción»: la recepción espera las decisiones del propietario.
 */
import { useEffect, useRef, useState } from "react";
import { TradeInApiError, saveBlob } from "../../../lib/trade-in-api";
import { explainError, type Explained } from "../../../lib/trade-in-assessment-flow";
import {
  DECISION_CHANNELS,
  downloadTradeInQuotePdf,
  fetchTradeInQuote,
  newPrintKey,
  printTradeInQuote,
  tradeInQuoteAction,
  type IssuePrint,
  type PrintState,
  type Quote,
  type QuoteAction,
} from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { DecisionForm, SuccessNotice } from "../trade-in-ui";
import { ExplainedNotice } from "../assessment/assessment-ui";

type Pending = { action: QuoteAction; confirm: string; note: string; required: boolean; danger?: boolean } | null;

/** How often, and how many times, the automatic ticket's job is read after issuing (2 s, up to 30 s). */
export const PRINT_POLL_MS = 2000;
export const PRINT_POLL_TIMES = 15;

/** What the panel says about the automatic ticket. */
export const AUTO_PRINT_TEXT: Record<PrintState | "no_printer", string> = {
  printed: "Impreso",
  pending: "En cola",
  failed: "Falló — usar Imprimir ticket",
  no_printer: "Sin impresora predeterminada",
};

type AutoPrint = { state: PrintState | "no_printer"; jobId: number | null; printer: string } | null;

function autoPrintOf(print: IssuePrint | undefined): AutoPrint {
  if (!print) return null;
  if (print.status === "none") {
    // Nobody may print, or nothing was issued: nothing to say. No default printer: said, with the manual button.
    return print.reason === "no_printer" ? { state: "no_printer", jobId: null, printer: "" } : null;
  }
  return { state: print.status, jobId: print.job_id, printer: print.printer_name };
}

function AutoPrintNotice({ auto }: { auto: AutoPrint }) {
  if (!auto) return null;
  const tone = auto.state === "printed" ? "border-success-border bg-success-surface"
    : auto.state === "pending" ? "border-bd-border bg-background" : "border-warning-border bg-warning-surface";
  return (
    <p role="status" aria-live="polite" className={`rounded-lg border px-4 py-3 text-sm text-foreground ${tone}`}>
      {`Ticket automático${auto.printer ? ` (${auto.printer})` : ""}: `}
      <strong>{AUTO_PRINT_TEXT[auto.state]}</strong>
    </p>
  );
}

export function QuoteActions({ quote, onChange }: { quote: Quote; onChange: (quote: Quote) => void }) {
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [explained, setExplained] = useState<Explained | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [auto, setAuto] = useState<AutoPrint>(null);
  const printKey = useRef(newPrintKey());
  const actions = quote.actions;
  const printable = quote.issued_at !== null;
  const following = auto?.state === "pending" && auto.jobId !== null ? auto.jobId : null;

  // TRADE-IN-TICKET-01: follow the automatic ticket briefly; it stops at a final state or after PRINT_POLL_TIMES reads.
  useEffect(() => {
    if (following === null) return undefined;
    let cancelled = false;
    let reads = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      reads += 1;
      let done = false;
      try {
        const latest = (await fetchTradeInQuote(quote.id)).latest_print_job;
        if (!cancelled && latest && latest.id === following && latest.state !== "pending") {
          setAuto((current) => (current ? { ...current, state: latest.state } : current));
          done = true;
        }
      } catch {
        // A failed read is just another try: the manual button stays.
      }
      if (!cancelled && !done && reads < PRINT_POLL_TIMES) timer = setTimeout(() => void tick(), PRINT_POLL_MS);
    };
    timer = setTimeout(() => void tick(), PRINT_POLL_MS);
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
  }, [following, quote.id]);

  async function run(action: QuoteAction, body: Record<string, string> = {}) {
    setExplained(null);
    setMessage(null);
    setBusy(action);
    try {
      const next = await tradeInQuoteAction(quote.id, action, body);
      setPending(null);
      if (action === "issue") setAuto(autoPrintOf(next.print));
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
  const quoteGroup = actions.approve || actions.reject || actions.issue || actions.revise || actions.cancel;
  const groupClass = "flex flex-wrap items-center gap-2";
  const groupTitle = "w-full text-xs font-semibold uppercase tracking-widest text-muted";

  return (
    <div className="space-y-3">
      {quoteGroup ? (
        <div role="group" aria-label="Cotización" className={groupClass}>
          <span aria-hidden="true" className={groupTitle}>Cotización</span>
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
              Emitir cotización
            </button>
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
        </div>
      ) : null}
      {actions.decide ? (
        <div role="group" aria-label="Respuesta del cliente" className={groupClass}>
          <span aria-hidden="true" className={groupTitle}>Respuesta del cliente</span>
          <button type="button" className={internalButtonClass} disabled={busy !== null}
            onClick={() => ask({ action: "accept", confirm: "Registrar que acepta", note: "Nota (opcional)", required: false })}>
            El cliente acepta
          </button>
          <button type="button" className={internalButtonClass} disabled={busy !== null}
            onClick={() => ask({ action: "decline", confirm: "Registrar que no acepta", note: "Nota (opcional)", required: false })}>
            El cliente no acepta
          </button>
        </div>
      ) : null}
      {printable ? (
        <div role="group" aria-label="Impresión" className={groupClass}>
          <span aria-hidden="true" className={groupTitle}>Impresión</span>
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void print()}>
            {quote.status === "superseded" ? "Reimprimir esta revisión (ticket)" : "Imprimir ticket"}
          </button>
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("a4")}>Descargar PDF A4</button>
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("ticket80")}>Descargar PDF 80 mm</button>
        </div>
      ) : null}
      <AutoPrintNotice auto={auto} />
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
          choice={pending.action === "accept" || pending.action === "decline" ? {
            label: "Canal de la respuesta",
            placeholder: "Elige el canal",
            options: DECISION_CHANNELS,
            required: pending.action === "accept",
            requiredMessage: "Indica el canal.",
          } : undefined}
          onSubmit={async (note, channel) => {
            const field = pending.action === "cancel" ? "reason" : pending.action === "revise" ? "revision_reason" : "note";
            await run(pending.action, {
              ...(note ? { [field]: note } : {}),
              ...(channel ? { decision_channel: channel } : {}),
            });
          }}
          onCancel={() => setPending(null)}
        />
      ) : null}
      <SuccessNotice message={message} />
      <ExplainedNotice explained={explained} />
    </div>
  );
}
