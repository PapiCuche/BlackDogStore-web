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
 * impresora predeterminada del local; aquí se dice qué pasó y se sigue ESE trabajo (por su id) cada 2 s hasta 30 s.
 * Al abrir la cotización se muestra su último ticket (o «Sin impresión registrada»), así el estado sobrevive a una
 * recarga o a otro equipo. Con un ticket en cola, «Imprimir ticket» pide confirmación. El estado se anuncia en una
 * región `aria-live` siempre montada. No existe «Aprobar recepción»: la recepción espera las decisiones del
 * propietario.
 */
import { useEffect, useRef, useState } from "react";
import { TradeInApiError, saveBlob } from "../../../lib/trade-in-api";
import { explainError, type Explained } from "../../../lib/trade-in-assessment-flow";
import {
  DECISION_CHANNELS,
  downloadTradeInQuotePdf,
  fetchTradeInQuotePrintJob,
  newPrintKey,
  printTradeInQuote,
  tradeInQuoteAction,
  type IssuePrint,
  type PrintState,
  type Quote,
  type QuoteAction,
  type QuotePrintJob,
} from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { DecisionForm, SuccessNotice } from "../trade-in-ui";
import { ExplainedNotice } from "../assessment/assessment-ui";

type Pending = { action: QuoteAction; confirm: string; note: string; required: boolean; danger?: boolean } | null;

/** How often, and how many times, a ticket's job is read while it is in the queue (2 s, up to 30 s). */
export const PRINT_POLL_MS = 2000;
export const PRINT_POLL_TIMES = 15;
export const REPRINT_CONFIRM = "Ya hay un ticket en cola. ¿Imprimir otro?";

type TicketState = PrintState | "no_printer" | "none";

/** What the panel says about the revision's ticket. */
export const TICKET_TEXT: Record<TicketState, string> = {
  printed: "Impreso",
  pending: "En cola",
  failed: "Falló — usar Imprimir ticket",
  no_printer: "Sin impresora predeterminada",
  none: "Sin impresión registrada",
};

const TICKET_TONE: Record<TicketState, string> = {
  printed: "border-success-border bg-success-surface",
  pending: "border-bd-border bg-background",
  none: "border-bd-border bg-background",
  failed: "border-warning-border bg-warning-surface",
  no_printer: "border-warning-border bg-warning-surface",
};

/** The ticket the panel follows: its job (when there is one), its state, its printer, and whether it was automatic. */
type Ticket = { state: TicketState; jobId: number | null; printer: string; auto: boolean } | null;

function ticketOfJob(job: QuotePrintJob | null | undefined): Ticket {
  if (job === undefined) return null;     // the server did not say (an older payload): nothing to show
  if (job === null) return { state: "none", jobId: null, printer: "", auto: false };
  return { state: job.state, jobId: job.id, printer: job.printer_name, auto: job.auto };
}

function ticketOfIssue(next: Quote): Ticket {
  const print: IssuePrint | undefined = next.print;
  if (!print) return ticketOfJob(next.latest_print_job);
  if (print.status === "none") {
    // No default printer: said, with the manual button. Nobody may print: the revision's last ticket, if any.
    return print.reason === "no_printer"
      ? { state: "no_printer", jobId: null, printer: "", auto: true }
      : ticketOfJob(next.latest_print_job);
  }
  return { state: print.status, jobId: print.job_id, printer: print.printer_name, auto: true };
}

function TicketText({ ticket }: { ticket: Ticket }) {
  if (!ticket) return null;
  const label = ticket.auto ? "Ticket automático" : "Ticket";
  return (
    <>
      {`${label}${ticket.printer ? ` (${ticket.printer})` : ""}: `}
      <strong>{TICKET_TEXT[ticket.state]}</strong>
    </>
  );
}

export function QuoteActions({ quote, onChange }: { quote: Quote; onChange: (quote: Quote) => void }) {
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [explained, setExplained] = useState<Explained | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  // The revision's last ticket from the server on mount (it survives a reload or another device), then what we did.
  const [ticket, setTicket] = useState<Ticket>(() => (quote.issued_at !== null ? ticketOfJob(quote.latest_print_job) : null));
  const [confirmReprint, setConfirmReprint] = useState(false);
  const printKey = useRef(newPrintKey());
  const actions = quote.actions;
  const printable = quote.issued_at !== null;
  const following = ticket?.state === "pending" && ticket.jobId !== null ? ticket.jobId : null;

  // TRADE-IN-TICKET-01: follow THIS job by its id (not whichever is newer); it stops at a final state or after
  // PRINT_POLL_TIMES reads. A newer print replaces `following`, which cancels the previous follow.
  useEffect(() => {
    if (following === null) return undefined;
    let cancelled = false;
    let reads = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      reads += 1;
      let done = false;
      try {
        const job = await fetchTradeInQuotePrintJob(quote.id, following);
        if (!cancelled && job.state !== "pending") {
          setTicket((current) => (current && current.jobId === following ? { ...current, state: job.state } : current));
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
      if (action === "issue") setTicket(ticketOfIssue(next));
      onChange(next);
    } catch (err) {
      // Shown below with what to do about it (a stale snapshot, an expired quote…); the form stays open.
      setExplained(explainError(err));
    } finally {
      setBusy(null);
    }
  }

  function askToPrint() {
    // A ticket still in the queue: another press is confirmed first (it would print a second paper).
    if (ticket?.state === "pending") setConfirmReprint(true);
    else void print();
  }

  async function print() {
    setConfirmReprint(false);
    setBusy("print");
    setExplained(null);
    setMessage(null);
    try {
      const job = await printTradeInQuote(quote.id, printKey.current);
      setMessage(`Ticket enviado a ${job.printer_name}.`);
      const state: PrintState = job.state
        ?? (job.status === "printed" ? "printed" : job.status === "pending" || job.status === "printing" ? "pending" : "failed");
      setTicket({ state, jobId: job.id, printer: job.printer_name, auto: false });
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
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={askToPrint}>
            {quote.status === "superseded" ? "Reimprimir esta revisión (ticket)" : "Imprimir ticket"}
          </button>
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("a4")}>Descargar PDF A4</button>
          <button type="button" className={internalButtonClass} disabled={busy !== null} onClick={() => void download("ticket80")}>Descargar PDF 80 mm</button>
        </div>
      ) : null}
      {confirmReprint ? (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warning-border bg-warning-surface p-3 text-sm">
          <p className="w-full sm:w-auto">{REPRINT_CONFIRM}</p>
          <button type="button" className={internalPrimaryButtonClass} disabled={busy !== null} onClick={() => void print()}>
            Imprimir otro
          </button>
          <button type="button" className={internalButtonClass} onClick={() => setConfirmReprint(false)}>Cancelar</button>
        </div>
      ) : null}
      {/* Always mounted (empty until there is something to say): the first announcement is read too. */}
      <p role="status" aria-live="polite" data-testid="ticket-status"
        className={ticket ? `rounded-lg border px-4 py-3 text-sm text-foreground ${TICKET_TONE[ticket.state]}` : "sr-only"}>
        <TicketText ticket={ticket} />
      </p>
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
