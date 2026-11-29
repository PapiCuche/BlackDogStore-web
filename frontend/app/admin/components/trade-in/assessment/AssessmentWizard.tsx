"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — la evaluación guiada de un equipo usado (docs/adr-trade-in-valuation.md §8
 * punto 4), en cinco pasos pensados para el móvil: identificación, procedencia y seguridad, checklist técnico,
 * resumen del cálculo y revisión.
 *
 * Cada paso guarda en el servidor al avanzar; los pasos se abren con lo que el servidor ya tiene (`reachableSteps`) y
 * cada botón sale de sus `actions`. `?assessment=<id>` retoma una evaluación en curso. Valorizar no es comprar:
 * nada de esto recibe un equipo, paga, acredita ni mueve stock.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { STEPS, reachableSteps, type StepId } from "../../../lib/trade-in-assessment-flow";
import {
  fetchAssessment,
  fetchAssessmentContext,
  fetchAssessments,
  fetchCheck,
  fetchChecks,
  fetchTradeInQuote,
  type Assessment,
  type AssessmentContext,
  type AssessmentRow,
  type CheckRow,
  type DeviceCheck,
  type Quote,
} from "../../../lib/trade-in-assessment-api";
import { errorMessage, formatMoney } from "../../../lib/trade-in-api";
import { internalButtonClass } from "../../internal-ui";
import { ChecklistStep } from "./ChecklistStep";
import { EligibilityBadge } from "./assessment-ui";
import { IdentifyStep } from "./IdentifyStep";
import { ReviewStep } from "./ReviewStep";
import { SecurityStep } from "./SecurityStep";
import { SummaryStep } from "./SummaryStep";

function Stepper({ current, reachable, onGoTo }: { current: StepId; reachable: StepId[]; onGoTo: (step: StepId) => void }) {
  return (
    <nav aria-label="Pasos de la evaluación">
      <ol className="flex gap-2 overflow-x-auto pb-1">
        {STEPS.map((step, index) => {
          const open = reachable.includes(step.id);
          const active = step.id === current;
          return (
            <li key={step.id} className="shrink-0">
              <button type="button" disabled={!open} aria-current={active ? "step" : undefined} onClick={() => onGoTo(step.id)}
                className={`inline-flex min-h-11 items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-semibold transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30 disabled:cursor-not-allowed disabled:opacity-40 ${
                  active ? "border-foreground bg-foreground text-background" : "border-bd-border bg-surface text-foreground"}`}>
                <span aria-hidden="true">{index + 1}</span>
                <span>{step.label}</span>
              </button>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

function InProgress({ rows, onResume }: { rows: AssessmentRow[]; onResume: (id: number) => void }) {
  if (!rows.length) return null;
  return (
    <section aria-labelledby="tradein-in-progress" className="space-y-2">
      <h2 id="tradein-in-progress" className="text-sm font-semibold text-foreground">Evaluaciones en curso</h2>
      <ul className="divide-y divide-bd-border rounded-xl border border-bd-border bg-surface">
        {rows.map((row) => (
          <li key={row.id}>
            <button type="button" onClick={() => onResume(row.id)}
              className="flex min-h-11 w-full flex-wrap items-center justify-between gap-2 px-4 py-2 text-left text-sm hover:bg-foreground/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
              <span className="min-w-0 break-words">{`${row.number} · ${row.device} · ${row.imei || row.serial}`}</span>
              <span className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-muted">{row.status_label}</span>
                <EligibilityBadge eligibility={row.eligibility} label={row.eligibility_label} />
                {row.offered_value && row.eligibility !== "not_eligible" ? <span className="font-mono text-xs">{formatMoney(row.offered_value)}</span> : null}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/**
 * Devices registered whose check is still open but has no live assessment (it failed to open, was cancelled, or its
 * quote was cancelled): while open, the same IMEI or serial comes back as a duplicate. Take it up or close it.
 */
function OpenChecks({ rows, onTake }: { rows: CheckRow[]; onTake: (id: number) => void }) {
  if (!rows.length) return null;
  return (
    <section aria-labelledby="tradein-open-checks" className="space-y-2">
      <h2 id="tradein-open-checks" className="text-sm font-semibold text-foreground">Equipos registrados sin evaluación</h2>
      <p className="text-xs text-muted">Mientras su comprobación siga abierta, el mismo IMEI o serie sale como duplicado: retómala o ciérrala.</p>
      <ul className="divide-y divide-bd-border rounded-xl border border-bd-border bg-surface">
        {rows.map((row) => (
          <li key={row.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2 text-sm">
            <span className="min-w-0 break-words">{`${row.imei || row.serial} · ${row.branch_name}`}</span>
            <button type="button" className={internalButtonClass} onClick={() => onTake(row.id)}>
              Retomar o cerrar<span className="sr-only">{` ${row.imei || row.serial}`}</span>
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function resumeStep(check: DeviceCheck, assessment: Assessment): StepId {
  if (check.eligibility === "not_eligible") return "security";
  if (assessment.status === "cancelled") return "review";
  if (assessment.status === "quoted") return "review";
  if (assessment.status === "draft") return check.eligibility === "eligible" ? "checklist" : "security";
  return "summary";
}

export function AssessmentWizard() {
  const [context, setContext] = useState<AssessmentContext | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [check, setCheck] = useState<DeviceCheck | null>(null);
  const [assessment, setAssessment] = useState<Assessment | null>(null);
  const [quote, setQuote] = useState<Quote | null>(null);
  const [step, setStep] = useState<StepId>("identify");
  const [inProgress, setInProgress] = useState<AssessmentRow[]>([]);
  const [openChecks, setOpenChecks] = useState<CheckRow[]>([]);
  const [resumeError, setResumeError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  const loadInProgress = useCallback(async () => {
    const [rows, checks] = await Promise.all([
      Promise.all(["draft", "calculated", "approved", "quoted"].map((status) =>
        fetchAssessments(status).then((data) => data.results).catch(() => [] as AssessmentRow[]))),
      fetchChecks("open").then((data) => data.results).catch(() => [] as CheckRow[]),
    ]);
    const live = rows.flat();
    setInProgress(live.filter((row) => row.status !== "quoted").slice(0, 20));
    const taken = new Set(live.map((row) => row.device_check));
    setOpenChecks(checks.filter((row) => !taken.has(row.id)).slice(0, 20));
  }, []);

  /** An open check without an assessment: back to Identificación with it (open the assessment, or close it). */
  const takeCheck = useCallback(async (id: number) => {
    setResumeError(null);
    try {
      const found = await fetchCheck(id);
      setAssessment(null);
      setQuote(null);
      setCheck(found);
      setStep("identify");
    } catch (err) {
      setResumeError(errorMessage(err, "No se pudo cargar la comprobación."));
    }
  }, []);

  /** Take up an assessment in progress: its check and the step it was left at. The address says which. */
  const resume = useCallback(async (id: number) => {
    const found = await fetchAssessment(id);
    const foundCheck = await fetchCheck(found.device_check);
    const foundQuote = found.quote ? await fetchTradeInQuote(found.quote).catch(() => null) : null;
    setAssessment(found);
    setCheck(foundCheck);
    setQuote(foundQuote);
    setStep(resumeStep(foundCheck, found));
    window.history.replaceState(null, "", `/admin/trade-in/assessments/new?assessment=${id}`);
  }, []);

  /** Back to a blank start (everything written is already saved on the server). */
  const startOver = useCallback(() => {
    setAssessment(null);
    setCheck(null);
    setQuote(null);
    setResumeError(null);
    setStep("identify");
    window.history.replaceState(null, "", "/admin/trade-in/assessments/new");
    void loadInProgress();
  }, [loadInProgress]);

  useEffect(() => {
    let cancelled = false;
    const wanted = Number.parseInt(new URLSearchParams(window.location.search).get("assessment") ?? "", 10);
    fetchAssessmentContext()
      .then(async (ctx) => {
        if (cancelled) return;
        setContext(ctx);
        if (Number.isFinite(wanted) && wanted > 0) {
          // An address that does not open (another company, cancelled and gone, a typo) is said here, with a way out.
          await resume(wanted).catch((err: unknown) => {
            if (!cancelled) setResumeError(errorMessage(err, "No se pudo abrir esa evaluación."));
          });
        } else await loadInProgress();
      })
      .catch((err: unknown) => { if (!cancelled) setLoadError(err instanceof Error ? err.message : "No se pudo abrir la evaluación."); });
    return () => { cancelled = true; };
  }, [resume, loadInProgress]);

  const reachable = useMemo(() => reachableSteps({ check, assessment }), [check, assessment]);

  const goTo = useCallback((next: StepId) => {
    setStep(next);
    // The new step's title takes the focus: a keyboard or screen-reader user starts where the step starts.
    window.setTimeout(() => heading.current?.focus(), 0);
  }, []);

  /** A blocker marked, or the check closed: the flow ends in security (never a value). */
  const onCheck = useCallback((next: DeviceCheck) => {
    setCheck(next);
    if (next.eligibility === "not_eligible") setStep("security");
    if (next.status === "closed" && assessment) {
      fetchAssessment(assessment.id).then(setAssessment).catch(() => undefined);
    }
  }, [assessment]);

  if (loadError) return <p role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">{loadError}</p>;
  if (!context) return <p className="text-sm text-muted">Cargando…</p>;
  if (!context.can.value || !context.can.view) {
    return (
      <p className="rounded-xl border border-bd-border bg-surface px-5 py-8 text-sm text-muted">
        Para evaluar un equipo usado necesitas los permisos «Ver comprobaciones de parte de pago» y «Comprobar y valorizar equipos usados».
      </p>
    );
  }

  if (resumeError && !assessment && !check) {
    return (
      <div className="space-y-3">
        <p role="alert" className="rounded-lg border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">{resumeError}</p>
        <button type="button" className={internalButtonClass} onClick={startOver}>Empezar una evaluación nueva</button>
      </div>
    );
  }

  const current = reachable.includes(step) ? step : reachable[reachable.length - 1];
  const label = STEPS.find((s) => s.id === current)?.label ?? "";
  const blockerLabels = Object.fromEntries((check?.blockers ?? []).map((b) => [b.code, b.label]));

  return (
    <div className="space-y-6">
      <Stepper current={current} reachable={reachable} onGoTo={goTo} />
      {assessment ? (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold">{assessment.number}</span>
          <span className="break-words">{assessment.device}</span>
          <span className="font-mono text-muted">{assessment.imei || assessment.serial}</span>
          <span className="text-xs text-muted">{assessment.status_label}</span>
        </p>
      ) : null}
      <section aria-labelledby="tradein-step-title" className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
        <h2 id="tradein-step-title" ref={heading} tabIndex={-1} className="text-lg font-semibold text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
          {label}
        </h2>
        {current === "identify" && !assessment ? (
          <IdentifyStep context={context} check={check} onCheck={setCheck} onClosed={startOver}
            onOpened={(opened) => { setAssessment(opened); goTo("security"); }} />
        ) : null}
        {current === "identify" && assessment ? (
          <div className="space-y-3 text-sm">
            <p>{`El equipo ya está registrado: ${assessment.device} (${assessment.imei || assessment.serial}), en ${assessment.branch_name}.`}</p>
            <p className="text-muted">Para valorizar otro equipo, empieza una evaluación nueva.</p>
            <button type="button" className={internalButtonClass} onClick={startOver}>Nueva evaluación</button>
          </div>
        ) : null}
        {current === "security" && check && assessment ? (
          <SecurityStep context={context} check={check} assessment={assessment} onCheck={onCheck}
            onAssessment={setAssessment} onContinue={() => goTo("checklist")} />
        ) : null}
        {current === "checklist" && assessment ? (
          <ChecklistStep assessment={assessment} onAssessment={setAssessment}
            onCalculated={(next) => { setAssessment(next); goTo("summary"); }} onGoTo={goTo} />
        ) : null}
        {current === "summary" && assessment ? (
          <SummaryStep assessment={assessment} blockerLabels={blockerLabels} onCalculated={setAssessment}
            onContinue={() => goTo("review")} onGoTo={goTo} />
        ) : null}
        {current === "review" && assessment ? (
          <ReviewStep assessment={assessment} check={check} onCheck={onCheck} quote={quote} onAssessment={setAssessment} onExit={startOver}
            onQuote={(next) => { setQuote(next); fetchAssessment(assessment.id).then(setAssessment).catch(() => undefined); }}
            onGoTo={goTo} />
        ) : null}
      </section>
      {resumeError ? <p role="alert" className="text-sm text-danger">{resumeError}</p> : null}
      {!assessment && !check ? <InProgress rows={inProgress} onResume={(id) => { resume(id).catch((err: unknown) =>
        setResumeError(errorMessage(err, "No se pudo cargar la evaluación."))); }} /> : null}
      {!assessment && !check ? <OpenChecks rows={openChecks} onTake={(id) => void takeCheck(id)} /> : null}
    </div>
  );
}
