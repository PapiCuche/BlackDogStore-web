"use client";

/**
 * Paso 5 · Revisión (docs/adr-trade-in-valuation.md §5.1, §5.3, §8 punto 4.5).
 *
 * Todo lo escrito ya está guardado en el servidor (cada paso guarda): «Guardar borrador» sólo vuelve a la lista
 * (TRADE-IN-TICKET-01: el nombre no se confunde con «Emitir cotización», «Imprimir» ni con una recepción, que aquí
 * no existe).
 * Desde aquí, según las `actions` del servidor: aprobar la valorización (quien no participó en ella, o con
 * `approve_own` y motivo), generar la cotización (si requiere aprobación, sale «pendiente de aprobación»: eso es
 * solicitarla), anular la evaluación. Con la cotización generada: aprobar / no aprobar, emitir e imprimir.
 */
import Link from "next/link";
import { useState } from "react";
import { explainError, type Explained, type StepId } from "../../../lib/trade-in-assessment-flow";
import {
  approveAssessment,
  cancelAssessment,
  closeCheck,
  generateTradeInQuote,
  type Assessment,
  type DeviceCheck,
  type Quote,
  type Question,
} from "../../../lib/trade-in-assessment-api";
import { formatMoney } from "../../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { DecisionForm } from "../trade-in-ui";
import { QuoteActions } from "../quotes/QuoteActions";
import { EligibilityBadge, ExplainedNotice, Fact, QuoteStatusBadge } from "./assessment-ui";
import { CalculationSummary } from "./SummaryStep";

export function ReviewStep({ assessment, check, onCheck, quote, onAssessment, onQuote, onGoTo, onExit, questions = [] }: {
  onExit: () => void;
  /** To name each line of the breakdown by its question. */
  questions?: Question[];
  assessment: Assessment;
  check: DeviceCheck | null;
  onCheck: (check: DeviceCheck) => void;
  quote: Quote | null;
  onAssessment: (assessment: Assessment) => void;
  onQuote: (quote: Quote) => void;
  onGoTo: (step: StepId) => void;
}) {
  const [asking, setAsking] = useState<"approve" | "cancel" | "close" | null>(null);
  const [busy, setBusy] = useState(false);
  const [explained, setExplained] = useState<Explained | null>(null);
  const actions = assessment.actions;
  const currency = assessment.calculation?.tariff?.currency ?? "PEN";

  async function generate() {
    setBusy(true);
    setExplained(null);
    try {
      onQuote(await generateTradeInQuote(assessment.id));
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  async function decide(kind: "approve" | "cancel", note: string) {
    setExplained(null);
    try {
      onAssessment(kind === "approve" ? await approveAssessment(assessment.id, note) : await cancelAssessment(assessment.id, note));
      setAsking(null);
    } catch (err) {
      setExplained(explainError(err));
    }
  }

  const needsApproval = assessment.eligibility === "requires_approval" && assessment.status === "calculated";
  return (
    <div className="space-y-6">
      <dl className="grid gap-4 sm:grid-cols-3">
        <Fact term="Evaluación">{`${assessment.number} · ${assessment.status_label}`}</Fact>
        <Fact term="Equipo">{assessment.device}</Fact>
        <Fact term="Identificador">{assessment.imei || assessment.serial || "—"}</Fact>
        <Fact term="Elegibilidad"><EligibilityBadge eligibility={assessment.eligibility} label={assessment.eligibility_label} /></Fact>
        {assessment.eligibility !== "not_eligible" ? (
          <Fact term="Valor ofrecido">{formatMoney(assessment.offered_value, currency)}</Fact>
        ) : null}
        {assessment.approved_by ? <Fact term="Aprobada por">{assessment.approved_by}</Fact> : null}
      </dl>
      {assessment.calculation ? (
        <details className="rounded-lg border border-bd-border bg-background p-4">
          <summary className="min-h-11 cursor-pointer text-sm font-semibold text-foreground">Desglose del valor</summary>
          <div className="mt-3"><CalculationSummary assessment={assessment} questions={questions} /></div>
        </details>
      ) : null}

      {quote ? (
        <section aria-labelledby="tradein-quote" className="space-y-3 rounded-xl border border-bd-border bg-background p-4">
          <h3 id="tradein-quote" className="flex flex-wrap items-center gap-2 text-sm font-semibold text-foreground">
            {`Cotización ${quote.number}`}
            <QuoteStatusBadge status={quote.status} label={quote.status_label} />
          </h3>
          {quote.valid_until_display ? <p className="text-sm">{`Válida hasta el ${quote.valid_until_display}`}</p> : null}
          {/* One print key per revision: a revise mounts a new one (the old key belongs to the old revision). */}
          <QuoteActions key={quote.id} quote={quote} onChange={onQuote} />
          <Link href={`/admin/trade-in/quotes/${quote.id}`} className="inline-flex min-h-11 items-center text-sm underline underline-offset-2">
            Ver el detalle de la cotización
          </Link>
        </section>
      ) : (
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2">
            {actions.quote ? (
              <button type="button" className={internalPrimaryButtonClass} disabled={busy} onClick={() => void generate()}>
                {needsApproval ? "Solicitar aprobación (generar la cotización)" : "Generar la cotización"}
              </button>
            ) : null}
            {actions.approve ? (
              <button type="button" className={internalButtonClass} onClick={() => setAsking("approve")}>Aprobar la valorización</button>
            ) : null}
            {actions.calculate ? (
              <button type="button" className={internalButtonClass} onClick={() => onGoTo("checklist")}>Volver a calcular</button>
            ) : null}
            {actions.cancel ? (
              <button type="button" className={`${internalButtonClass} border-danger-border text-danger`} onClick={() => setAsking("cancel")}>
                Anular la evaluación
              </button>
            ) : null}
            <button type="button" className={internalButtonClass} onClick={onExit}>Guardar borrador</button>
          </div>
          {needsApproval && actions.quote ? (
            <p className="text-xs text-muted">Requiere aprobación: la cotización queda pendiente hasta que otra persona con permiso la apruebe.</p>
          ) : null}
          {assessment.eligibility === "pending_verification" ? (
            <p className="text-sm text-warning">Pendiente de verificación: completa la seguridad y vuelve a calcular para poder cotizar.</p>
          ) : null}
          {asking === "approve" || asking === "cancel" ? (
            <DecisionForm
              key={asking}
              confirmLabel={asking === "approve" ? "Aprobar" : "Anular"}
              noteLabel={asking === "approve" ? "Nota (obligatoria si participaste en la valorización)" : "Motivo de la anulación"}
              required={asking === "cancel"}
              danger={asking === "cancel"}
              onSubmit={(note) => decide(asking as "approve" | "cancel", note)}
              onCancel={() => setAsking(null)}
            />
          ) : null}
        </div>
      )}
      {assessment.status === "cancelled" && check?.status === "open" && check.actions.close ? (
        <div className="space-y-2 rounded-lg border border-bd-border bg-background p-4 text-sm">
          <p>
            La evaluación está anulada, pero la comprobación del equipo sigue abierta: mientras lo esté, el mismo IMEI o
            serie vuelve a salir como duplicado. Ciérrala si el cliente no sigue.
          </p>
          {asking !== "close" ? (
            <button type="button" className={internalButtonClass} onClick={() => setAsking("close")}>
              Cerrar la comprobación del equipo
            </button>
          ) : null}
        </div>
      ) : null}
      {asking === "close" && check ? (
        <DecisionForm key="close" confirmLabel="Cerrar la comprobación" noteLabel="Motivo del cierre (sin identificadores)" required danger
          onSubmit={async (reason) => {
            setExplained(null);
            try {
              onCheck(await closeCheck(check.id, reason));
              setAsking(null);
            } catch (err) {
              setExplained(explainError(err));
            }
          }}
          onCancel={() => setAsking(null)} />
      ) : null}
      <ExplainedNotice explained={explained} onGoTo={onGoTo} />
    </div>
  );
}
