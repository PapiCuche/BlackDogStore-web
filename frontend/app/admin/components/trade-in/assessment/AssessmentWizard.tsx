"use client";

/**
 * TRADE-IN V2 · PR C — la evaluación guiada de un equipo usado en diez pasos (docs/adr-trade-in-v2-cotizador.md §6):
 * Equipo, Configuración, Estado exterior, Pantalla y batería, Pruebas funcionales, Seguridad y procedencia,
 * Accesorios, Fotografías, Valorización y Confirmación. Pensada para el teléfono, la tableta y el escritorio.
 *
 *   * Borradores: las respuestas viven aquí mientras se pasa de un paso a otro (volver atrás no pierde nada) y se
 *     guardan en el servidor al cambiar de paso y antes de calcular (`PUT answers/`, el mismo de siempre).
 *   * Impacto inmediato: cada cambio pide al servidor, con una espera de ~400 ms, la vista previa del valor
 *     (`POST preview/`, que no escribe nada) con las respuestas aún sin guardar. «Provisional» mientras falte algo;
 *     NO APTO PARA RECEPCIÓN muestra cada causa con lo que se puede hacer, y ningún importe. Aquí no se calcula ningún precio.
 *   * Cada botón sale de las `actions` del servidor; sin permiso de edición todo se ve y nada se cambia.
 *
 * `?assessment=<id>` retoma una evaluación en curso. Valorizar no es comprar: nada de esto recibe un equipo, paga,
 * acredita ni mueve stock.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  QUESTION_STEPS,
  STEPS,
  explainError,
  questionsOfStep,
  reachableSteps,
  resolveStep,
  stepIndex,
  type Explained,
  type StepId,
} from "../../../lib/trade-in-assessment-flow";
import {
  calculateAssessment,
  fetchAssessment,
  fetchAssessmentContext,
  fetchAssessments,
  fetchCheck,
  fetchChecks,
  fetchQuestions,
  fetchTradeInQuote,
  previewAssessment,
  saveAnswers,
  type Assessment,
  type AssessmentContext,
  type AssessmentPreview,
  type AssessmentRow,
  type CheckRow,
  type DeviceCheck,
  type Question,
  type Quote,
} from "../../../lib/trade-in-assessment-api";
import { TradeInApiError, errorMessage, formatMoney } from "../../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { Badge } from "../trade-in-ui";
import { ConfigurationStep } from "./ConfigurationStep";
import { EligibilityBadge, ExplainedNotice } from "./assessment-ui";
import { IdentifyStep } from "./IdentifyStep";
import { ImpactPanel } from "./ImpactPanel";
import { PhotosStep } from "./PhotosStep";
import { QuestionStep } from "./QuestionStep";
import { ReviewStep } from "./ReviewStep";
import { SecurityStep } from "./SecurityStep";
import { ValuationStep } from "./ValuationStep";

/** How long the wizard waits after the last change before asking the server for the preview. */
export const PREVIEW_DELAY_MS = 400;

function Stepper({ current, reachable, onGoTo, disabled = false }: {
  current: StepId;
  reachable: StepId[];
  onGoTo: (step: StepId) => void;
  /** A save in flight: no step changes until it lands. */
  disabled?: boolean;
}) {
  return (
    <nav aria-label="Pasos de la evaluación">
      <ol className="flex gap-2 overflow-x-auto pb-1">
        {STEPS.map((step, index) => {
          const open = reachable.includes(step.id);
          const active = step.id === current;
          return (
            <li key={step.id} className="shrink-0">
              <button type="button" disabled={!open || disabled} aria-current={active ? "step" : undefined} onClick={() => onGoTo(step.id)}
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

/** Where the person is: the step out of ten, and how many of the device's questions are answered. */
function ProgressBar({ step, answered, total }: { step: StepId; answered: number; total: number }) {
  const at = stepIndex(step) + 1;
  const percent = Math.round((at / STEPS.length) * 100);
  return (
    <div className="space-y-1">
      <div role="progressbar" aria-label="Avance de la evaluación" aria-valuemin={1} aria-valuemax={STEPS.length}
        aria-valuenow={at} aria-valuetext={`Paso ${at} de ${STEPS.length}`}
        className="h-2 w-full overflow-hidden rounded-full bg-foreground/10">
        <div className="h-full rounded-full bg-foreground transition-[width] motion-reduce:transition-none" style={{ width: `${percent}%` }} />
      </div>
      <p className="flex flex-wrap justify-between gap-2 text-xs text-muted">
        <span>{`Paso ${at} de ${STEPS.length}`}</span>
        {total ? <span>{`${answered} de ${total} preguntas respondidas`}</span> : null}
      </p>
    </div>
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
  if (assessment.status === "cancelled" || assessment.status === "quoted") return "review";
  if (assessment.status === "draft") return "exterior";
  return "summary";
}

const STEP_HEADING_ID = "tradein-step-title";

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
  // -- the draft: the questions, the answers as typed, and which ones are not saved yet --------------------------
  const [questions, setQuestions] = useState<Question[] | null>(null);
  const [questionsError, setQuestionsError] = useState<Explained | null>(null);
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [dirty, setDirty] = useState<Set<string>>(new Set());
  const [problems, setProblems] = useState<Record<string, string>>({});
  const [showMissing, setShowMissing] = useState(false);
  const [explained, setExplained] = useState<Explained | null>(null);
  const [busy, setBusy] = useState(false);
  // A save in flight: nothing navigates or calculates until it lands (an answer given meanwhile stays unsaved).
  const [saving, setSaving] = useState(false);
  const savingNow = useRef(false);
  // -- the live value -----------------------------------------------------------------------------------------
  const [preview, setPreview] = useState<AssessmentPreview | null>(null);
  const [previewBusy, setPreviewBusy] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const timer = useRef<number | null>(null);
  const asked = useRef(0);
  // The latest answers and unsaved codes, for the timer and the save that run after a render. Written only where
  // they change (an answer, a save, another assessment), never during a render.
  const latest = useRef<{ answers: Record<string, string>; dirty: Set<string> }>({ answers: {}, dirty: new Set() });

  const assessmentId = assessment?.id ?? null;
  const editable = Boolean(assessment?.actions.edit);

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

  /** The server's preview with the answers not saved yet; a late answer never overwrites a newer one. */
  const askPreview = useCallback(async (id: number) => {
    const ticket = ++asked.current;
    const { answers: typed, dirty: unsaved } = latest.current;
    const tentative = Object.fromEntries([...unsaved].map((code) => [code, (typed[code] ?? "").trim()]));
    setPreviewBusy(true);
    try {
      const next = await previewAssessment(id, tentative);
      if (ticket !== asked.current) return;
      setPreview(next);
      setPreviewError(null);
      setProblems({});
    } catch (err) {
      if (ticket !== asked.current) return;
      if (err instanceof TradeInApiError && err.code === "invalid_answer" && err.field) {
        setProblems({ [err.field]: err.message });
      } else {
        setPreviewError(errorMessage(err, "No se pudo calcular la vista previa."));
      }
    } finally {
      if (ticket === asked.current) setPreviewBusy(false);
    }
  }, []);

  const schedulePreview = useCallback((id: number) => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => {
      timer.current = null;
      void askPreview(id);
    }, PREVIEW_DELAY_MS);
  }, [askPreview]);

  useEffect(() => () => { if (timer.current !== null) window.clearTimeout(timer.current); }, []);

  /** No preview of the assessment that leaves the screen: its timer stops and any answer in flight is ignored. */
  const stopPreview = useCallback(() => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
    asked.current += 1;
    setPreviewBusy(false);
  }, []);

  // The questions of the assessment on screen (set by `adopt` when another one opens).
  useEffect(() => {
    if (assessmentId === null) return;
    let cancelled = false;
    fetchQuestions(assessmentId)
      .then((data) => { if (!cancelled) setQuestions(data.results); })
      .catch((err: unknown) => { if (!cancelled) setQuestionsError(explainError(err)); });
    return () => { cancelled = true; };
  }, [assessmentId]);

  /** ANOTHER assessment on screen: its saved answers, nothing unsaved, and a first preview. A save or a calculation
   *  of the same one goes through `setAssessment` and keeps what is on screen. */
  const adopt = useCallback((next: Assessment) => {
    stopPreview();
    latest.current = { answers: next.answers ?? {}, dirty: new Set() };
    setAnswers(next.answers ?? {});
    setDirty(new Set());
    setProblems({});
    setShowMissing(false);
    setPreview(null);
    setPreviewError(null);
    setQuestions(null);
    setQuestionsError(null);
    setExplained(null);
    setAssessment(next);
    if (next.actions.edit) void askPreview(next.id);
  }, [askPreview, stopPreview]);

  const answer = useCallback((code: string, value: string) => {
    if (!assessment || !assessment.actions.edit) return;
    setAnswers((current) => ({ ...current, [code]: value }));
    setDirty((current) => new Set(current).add(code));
    latest.current = { answers: { ...latest.current.answers, [code]: value },
      dirty: new Set(latest.current.dirty).add(code) };
    schedulePreview(assessment.id);
  }, [assessment, schedulePreview]);

  /**
   * Save what is not saved yet (the existing `PUT answers/`). False when the server refused it: stay. An answer given
   * while the save is in flight is NOT marked saved: only the codes sent that still hold the value sent leave the
   * unsaved set, merged into the CURRENT answers (never into the copy taken before the wait).
   */
  const saveDraft = useCallback(async (): Promise<boolean> => {
    const { answers: typed, dirty: unsaved } = latest.current;
    if (!assessment || !unsaved.size || !assessment.actions.edit) return true;
    if (savingNow.current) return false;
    const sent = Object.fromEntries([...unsaved].map((code) => [code, (typed[code] ?? "").trim()]));
    savingNow.current = true;
    setSaving(true);
    try {
      const saved = await saveAnswers(assessment.id, sent);
      const now = latest.current;
      const still = new Set([...now.dirty].filter((code) =>
        !(code in sent) || (now.answers[code] ?? "").trim() !== sent[code]));
      latest.current = { answers: now.answers, dirty: still };
      setDirty(still);
      setAssessment(saved);
      setExplained(null);
      void askPreview(saved.id);
      return true;
    } catch (err) {
      const why = explainError(err);
      if (err instanceof TradeInApiError && err.field && err.field !== "answers") setProblems({ [err.field]: err.message });
      setExplained(why);
      return false;
    } finally {
      savingNow.current = false;
      setSaving(false);
    }
  }, [assessment, askPreview]);

  /** Save until nothing is left unsaved (an answer given during a save goes in the next one). */
  const saveAll = useCallback(async (): Promise<boolean> => {
    for (let round = 0; round < 3; round++) {
      if (!(await saveDraft())) return false;
      if (!latest.current.dirty.size) return true;
    }
    return !latest.current.dirty.size;
  }, [saveDraft]);

  // Closing or reloading the tab with unsaved answers asks first. Navigating away INSIDE the app (a menu link) is
  // out of scope here: the Next router has no reliable hook for it; leaving a step saves, so little is at risk.
  useEffect(() => {
    if (!dirty.size) return;
    const warn = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  /** An open check without an assessment: back to «Equipo» with it (open the assessment, or close it). */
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
    adopt(found);
    setCheck(foundCheck);
    setQuote(foundQuote);
    setStep(resumeStep(foundCheck, found));
    window.history.replaceState(null, "", `/admin/trade-in/assessments/new?assessment=${id}`);
  }, [adopt]);

  /** Back to a blank start (everything saved is already on the server). */
  const startOver = useCallback(() => {
    stopPreview();
    latest.current = { answers: {}, dirty: new Set() };
    setDirty(new Set());
    setAssessment(null);
    setCheck(null);
    setQuote(null);
    setResumeError(null);
    setExplained(null);
    setStep("identify");
    window.history.replaceState(null, "", "/admin/trade-in/assessments/new");
    void loadInProgress();
  }, [loadInProgress, stopPreview]);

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

  const showStep = useCallback((next: StepId) => {
    setStep(resolveStep(next));
    // The new step's title takes the focus: a keyboard or screen-reader user starts where the step starts.
    window.setTimeout(() => heading.current?.focus(), 0);
  }, []);

  /** Leaving a step saves its answers first (going back never loses them); a refusal keeps the person here. */
  const goTo = useCallback(async (next: StepId) => {
    if (savingNow.current) return;          // the buttons are off meanwhile; a key press must not slip through
    if (await saveDraft()) showStep(next);
  }, [saveDraft, showStep]);

  const goNext = useCallback((from: StepId) => {
    const order = STEPS.map((s) => s.id).filter((id) => reachable.includes(id));
    const at = order.indexOf(from);
    const next = order[at + 1];
    if (next) void goTo(next);
  }, [reachable, goTo]);

  /** A blocker marked, or the check closed: the flow ends in security (never a value); the preview is asked again. */
  const onCheck = useCallback((next: DeviceCheck) => {
    setCheck(next);
    if (next.eligibility === "not_eligible") setStep("security");
    if (next.status === "closed" && assessment) {
      fetchAssessment(assessment.id).then(setAssessment).catch(() => undefined);
    } else if (assessment?.actions.edit) schedulePreview(assessment.id);
  }, [assessment, schedulePreview]);

  const onAssessmentChanged = useCallback((next: Assessment) => {
    setAssessment(next);
    if (next.actions.edit) schedulePreview(next.id);
  }, [schedulePreview]);

  /** «Guardar y calcular»: the answers saved, then the server calculates and freezes the valuation. */
  const calculate = useCallback(async () => {
    if (!assessment) return;
    setShowMissing(true);
    setBusy(true);
    setExplained(null);
    try {
      // Everything on screen is saved first, an answer given during a save included: the server freezes THAT.
      if (!(await saveAll())) return;
      const done = await calculateAssessment(assessment.id);
      setAssessment(done);
      void askPreview(done.id);
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }, [assessment, saveAll, askPreview]);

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
  const all = questions ?? [];
  const answeredCount = all.filter((q) => (answers[q.code] ?? "").trim() !== "").length;
  const missing = new Set(showMissing ? all.filter((q) => (answers[q.code] ?? "").trim() === "").map((q) => q.code) : []);
  const showImpact = Boolean(assessment && editable && current !== "identify");

  return (
    <div className="space-y-4">
      <Stepper current={current} reachable={reachable} disabled={saving} onGoTo={(next) => void goTo(next)} />
      <ProgressBar step={current} answered={answeredCount} total={all.length} />
      {assessment ? (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold">{assessment.number}</span>
          <span className="break-words">{assessment.device}</span>
          <span className="font-mono text-muted">{assessment.imei || assessment.serial}</span>
          {assessment.stage_label ? <Badge tone="info">{assessment.stage_label}</Badge> : (
            <span className="text-xs text-muted">{assessment.status_label}</span>
          )}
          {!editable ? <span className="text-xs text-muted">Sólo lectura</span> : null}
        </p>
      ) : null}
      <div className={showImpact ? "grid gap-4 lg:grid-cols-[minmax(0,1fr)_18rem] lg:items-start" : ""}>
        {showImpact ? (
          <div className="lg:sticky lg:top-4 lg:order-2">
            <ImpactPanel preview={preview} busy={previewBusy} error={previewError} questions={questions ?? []} />
          </div>
        ) : null}
        <section aria-labelledby={STEP_HEADING_ID} className="min-w-0 space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6 lg:order-1">
          <h2 id={STEP_HEADING_ID} ref={heading} tabIndex={-1} className="text-lg font-semibold text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
            {label}
          </h2>
          {current === "identify" && !assessment ? (
            <IdentifyStep context={context} check={check} onCheck={setCheck} onClosed={startOver}
              onOpened={(opened) => { adopt(opened); showStep("configuration"); }} />
          ) : null}
          {current === "identify" && assessment ? (
            <div className="space-y-3 text-sm">
              <p>{`El equipo ya está registrado: ${assessment.device} (${assessment.imei || assessment.serial}), en ${assessment.branch_name}.`}</p>
              <p className="text-muted">Para valorizar otro equipo, empieza una evaluación nueva.</p>
              <div className="flex flex-wrap gap-2">
                <button type="button" className={internalPrimaryButtonClass} disabled={saving} onClick={() => goNext("identify")}>Continuar</button>
                <button type="button" className={internalButtonClass} onClick={startOver}>Nueva evaluación</button>
              </div>
            </div>
          ) : null}
          {current === "configuration" && assessment ? (
            <ConfigurationStep assessment={assessment} onAssessment={setAssessment} onContinue={() => goNext("configuration")} />
          ) : null}
          {QUESTION_STEPS.includes(current) && assessment ? (
            questions ? (
              <div className="space-y-4">
                <QuestionStep questions={questionsOfStep(questions, current)} answers={answers} onAnswer={answer}
                  editable={editable} missing={missing} problems={problems} />
                <ExplainedNotice explained={explained} onGoTo={(next) => void goTo(next)} />
                <button type="button" className={internalPrimaryButtonClass} disabled={saving} onClick={() => goNext(current)}>
                  {editable ? "Guardar y continuar" : "Continuar"}
                </button>
              </div>
            ) : questionsError ? <ExplainedNotice explained={questionsError} onGoTo={(next) => void goTo(next)} />
              : <p className="text-sm text-muted">Cargando preguntas…</p>
          ) : null}
          {current === "security" && check && assessment ? (
            <SecurityStep context={context} check={check} assessment={assessment} onCheck={onCheck}
              onAssessment={onAssessmentChanged} onContinue={() => goNext("security")} />
          ) : null}
          {current === "photos" && assessment ? (
            <PhotosStep assessment={assessment} onAssessment={onAssessmentChanged} onContinue={() => goNext("photos")} />
          ) : null}
          {current === "summary" && assessment ? (
            <ValuationStep assessment={assessment} questions={all} answers={answers} dirty={dirty.size > 0} busy={busy || saving}
              explained={explained} blockerLabels={blockerLabels} onCalculate={() => void calculate()}
              onCalculated={onAssessmentChanged} onContinue={() => void goTo("review")} onGoTo={(next) => void goTo(next)} />
          ) : null}
          {current === "review" && assessment ? (
            <ReviewStep assessment={assessment} check={check} onCheck={onCheck} quote={quote} onAssessment={setAssessment} onExit={startOver}
              questions={all}
              onQuote={(next) => { setQuote(next); fetchAssessment(assessment.id).then(setAssessment).catch(() => undefined); }}
              onGoTo={(next) => void goTo(next)} />
          ) : null}
        </section>
      </div>
      {resumeError ? <p role="alert" className="text-sm text-danger">{resumeError}</p> : null}
      {!assessment && !check ? <InProgress rows={inProgress} onResume={(id) => { resume(id).catch((err: unknown) =>
        setResumeError(errorMessage(err, "No se pudo cargar la evaluación."))); }} /> : null}
      {!assessment && !check ? <OpenChecks rows={openChecks} onTake={(id) => void takeCheck(id)} /> : null}
    </div>
  );
}
