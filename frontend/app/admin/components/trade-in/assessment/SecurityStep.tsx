"use client";

/**
 * Paso 2 · Procedencia y seguridad (docs/adr-trade-in-valuation.md §3.3, §5.2, §8 punto 4.2).
 *
 *   · el cliente, si la política de la empresa lo exige (y la búsqueda, sólo a quien puede buscar clientes);
 *   · los bloqueos, uno por uno: «sin problema», «bloqueado» o «sin verificar». Los que decide el sistema (IMEI
 *     inválido o duplicado) se muestran, no se responden. Un bloqueo marcado termina el flujo en NO APTO PARA RECEPCIÓN, sin
 *     importes: un bloqueo nunca se compensa con un valor menor;
 *   · la verificación asistida de cada identificador (IMEI 1, IMEI 2 si existe, o la serie): se abre la fuente oficial
 *     de la empresa en una pestaña nueva, se consulta a mano y se registra lo que se vio, con fecha y hora. No hay
 *     integración ni lectura automática, y no se guarda evidencia: las fotos con identificadores esperan D6.
 */
import { useEffect, useMemo, useState } from "react";
import { fetchCustomers, type CustomerRow } from "../../../lib/internal-api";
import { explainError, type Explained } from "../../../lib/trade-in-assessment-flow";
import {
  answerBlocker,
  closeCheck,
  fetchSources,
  recordIdentity,
  updateAssessment,
  type ActiveSource,
  type Assessment,
  type AssessmentContext,
  type CheckBlocker,
  type DeviceCheck,
  type IdentifierSlot,
  type RecordResult,
} from "../../../lib/trade-in-assessment-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { Badge, DecisionForm, fieldClass, labelClass } from "../trade-in-ui";
import { ExplainedNotice } from "./assessment-ui";

const ANSWERS: { value: "clear" | "blocked" | "not_verified"; label: string }[] = [
  { value: "clear", label: "Sin problema" },
  { value: "blocked", label: "Bloqueado" },
  { value: "not_verified", label: "Sin verificar" },
];

const STATE_TEXT: Record<string, string> = {
  clear: "Sin problema", blocked: "Bloqueado", not_verified: "Sin verificar", unanswered: "Sin responder",
};

const SLOT_TEXT: Record<IdentifierSlot, string> = { imei: "IMEI 1", imei2: "IMEI 2", serial: "Número de serie" };

const RESULT_TEXT: Record<RecordResult, string> = {
  no_report: "Sin reporte",
  reported: "Reportado (robo o pérdida)",
  invalid: "Identificador inválido",
  not_found: "No encontrado",
  unavailable: "Fuente no disponible",
  declared_clear: "Declaro el equipo sin bloqueos (encendido y revisado)",
};

const IDENTIFIER_STATE: Record<string, string> = {
  missing: "Sin verificar", expired: "Verificación vencida: vuelve a consultar",
  ...RESULT_TEXT,
};

function stateTone(state: string) {
  if (state === "clear") return "success" as const;
  if (state === "blocked") return "danger" as const;
  return "warning" as const;
}

function CustomerPicker({ assessment, context, onChange }: {
  assessment: Assessment;
  context: AssessmentContext;
  onChange: (assessment: Assessment) => void;
}) {
  const [term, setTerm] = useState("");
  const [hits, setHits] = useState<CustomerRow[]>([]);
  const [label, setLabel] = useState("");
  const [explained, setExplained] = useState<Explained | null>(null);
  const searching = context.can.search_customers && term.trim().length >= 2;

  useEffect(() => {
    if (!searching) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchCustomers(null, { search: term.trim() })
        .then((data) => { if (!cancelled) setHits(data.results); })
        .catch(() => { if (!cancelled) setHits([]); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [term, searching]);

  async function choose(customer: CustomerRow | null) {
    setExplained(null);
    try {
      const saved = await updateAssessment(assessment.id, { customer: customer?.id ?? null });
      setLabel(customer?.display_name ?? "");
      setTerm("");
      onChange(saved);
    } catch (err) {
      setExplained(explainError(err));
    }
  }

  const required = context.require_identified_customer;
  return (
    <section aria-labelledby="tradein-customer" className="space-y-2">
      <h3 id="tradein-customer" className="text-sm font-semibold text-foreground">
        Cliente{required ? " *" : " (opcional)"}
      </h3>
      {assessment.actions.edit && assessment.status !== "draft" ? (
        <p className="text-xs text-muted">Cambiar el cliente descarta el cálculo: la evaluación vuelve a borrador y se calcula otra vez.</p>
      ) : null}
      {assessment.customer ? (
        <p className="flex flex-wrap items-center gap-2 text-sm">
          <span className="font-semibold">{label || `Cliente n.º ${assessment.customer}`}</span>
          {assessment.actions.edit ? (
            <button type="button" className={internalButtonClass} onClick={() => void choose(null)}>Quitar</button>
          ) : null}
        </p>
      ) : context.can.search_customers ? (
        assessment.actions.edit ? (
          <div>
            <label htmlFor="tradein-customer-search" className={labelClass}>Buscar cliente</label>
            <input id="tradein-customer-search" type="search" value={term} onChange={(event) => setTerm(event.target.value)}
              placeholder="Nombre o documento" autoComplete="off" className={fieldClass} aria-controls="tradein-customer-hits" />
            {searching && hits.length ? (
              <ul id="tradein-customer-hits" className="mt-1 divide-y divide-bd-border rounded-lg border border-bd-border bg-background">
                {hits.map((customer) => (
                  <li key={customer.id}>
                    <button type="button" onClick={() => void choose(customer)}
                      className="flex min-h-11 w-full items-center px-3 py-2 text-left text-sm hover:bg-foreground/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
                      {customer.display_name}
                    </button>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        ) : <p className="text-sm text-muted">Sin cliente.</p>
      ) : (
        <p className="text-sm text-muted">
          {required
            ? "La empresa pide identificar al cliente y tu cuenta no puede buscar clientes: pide el permiso «Ver clientes» o que otra persona lo identifique."
            : "Sin cliente identificado."}
        </p>
      )}
      <ExplainedNotice explained={explained} />
    </section>
  );
}

function BlockerWalker({ check, onCheck }: { check: DeviceCheck; onCheck: (check: DeviceCheck) => void }) {
  const answerable = check.blockers.filter((blocker) => blocker.source !== "computed");
  const firstOpen = Math.max(0, answerable.findIndex((blocker) => blocker.state === "unanswered"));
  const [index, setIndex] = useState(firstOpen);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [explained, setExplained] = useState<Explained | null>(null);
  const current: CheckBlocker | undefined = answerable[Math.min(index, answerable.length - 1)];
  const computed = check.blockers.filter((blocker) => blocker.source === "computed");

  async function answer(value: "clear" | "blocked" | "not_verified") {
    if (!current) return;
    setBusy(true);
    setExplained(null);
    try {
      const saved = await answerBlocker(check.id, { code: current.code, answer: value, ...(note.trim() ? { note: note.trim() } : {}) });
      onCheck(saved);
      setNote("");
      const after = saved.blockers.filter((blocker) => blocker.source !== "computed");
      const next = after.findIndex((blocker, at) => at > index && blocker.state === "unanswered");
      if (value !== "blocked" && next >= 0) setIndex(next);
      else if (value !== "blocked" && index < after.length - 1) setIndex(index + 1);
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="tradein-blockers" className="space-y-3">
      <h3 id="tradein-blockers" className="text-sm font-semibold text-foreground">Bloqueos de seguridad</h3>
      {computed.length ? (
        <ul className="space-y-1 text-sm" aria-label="Lo decide el sistema">
          {computed.map((blocker) => (
            <li key={blocker.code} className="flex flex-wrap items-center gap-2">
              <span>{blocker.label}</span>
              <Badge tone={stateTone(blocker.state)}>{`${STATE_TEXT[blocker.state] ?? blocker.state} · lo decide el sistema`}</Badge>
            </li>
          ))}
        </ul>
      ) : null}
      {current ? (
        <div className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
          <p className="text-xs text-muted" aria-live="polite">{`Bloqueo ${index + 1} de ${answerable.length}`}</p>
          <p className="flex flex-wrap items-center gap-2 text-sm font-semibold text-foreground">
            {current.label}
            {current.mandatory ? <Badge tone="info">Obligatorio</Badge> : null}
            <Badge tone={stateTone(current.state)}>{STATE_TEXT[current.state] ?? current.state}</Badge>
          </p>
          {check.actions.answer && check.eligibility !== "not_eligible" && current.source !== "identity_record" ? (
            <>
              <div>
                <label htmlFor="tradein-blocker-note" className={labelClass}>Nota (opcional, sin identificadores)</label>
                <input id="tradein-blocker-note" value={note} onChange={(event) => setNote(event.target.value)} maxLength={300}
                  className={fieldClass} />
              </div>
              <div className="flex flex-wrap gap-2" role="group" aria-label={`Respuesta: ${current.label}`}>
                {ANSWERS.map((option) => (
                  <button key={option.value} type="button" disabled={busy}
                    aria-pressed={current.state === option.value}
                    className={option.value === "blocked" ? `${internalButtonClass} border-danger-border text-danger` : internalButtonClass}
                    onClick={() => void answer(option.value)}>
                    {option.label}
                  </button>
                ))}
              </div>
            </>
          ) : current.source === "identity_record" ? (
            <p className="text-sm text-muted">Lo marcó una verificación de identidad registrada: no se responde a mano.</p>
          ) : check.eligibility === "not_eligible" ? (
            <p className="text-sm text-muted">Con un bloqueo marcado no se cambian respuestas: se cierra la comprobación y, si hace falta, se empieza otra.</p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button type="button" className={internalButtonClass} disabled={index === 0} onClick={() => setIndex(index - 1)}>Anterior</button>
            <button type="button" className={internalButtonClass} disabled={index >= answerable.length - 1} onClick={() => setIndex(index + 1)}>Siguiente</button>
          </div>
        </div>
      ) : null}
      <details className="rounded-lg border border-bd-border px-4 py-2 text-sm">
        <summary className="cursor-pointer py-1 font-semibold">Todos los bloqueos</summary>
        <ul className="mt-2 space-y-1">
          {answerable.map((blocker, at) => (
            <li key={blocker.code}>
              <button type="button" onClick={() => setIndex(at)} className="flex min-h-11 w-full flex-wrap items-center gap-2 text-left focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
                <span>{blocker.label}</span>
                <Badge tone={stateTone(blocker.state)}>{STATE_TEXT[blocker.state] ?? blocker.state}</Badge>
              </button>
            </li>
          ))}
        </ul>
      </details>
      <ExplainedNotice explained={explained} />
    </section>
  );
}

function IdentityVerification({ check, sources, onCheck }: {
  check: DeviceCheck;
  sources: ActiveSource[];
  onCheck: (check: DeviceCheck) => void;
}) {
  const [open, setOpen] = useState<IdentifierSlot | null>(null);
  const [source, setSource] = useState<number | "">("");
  const [result, setResult] = useState<RecordResult | "">("");
  const [date, setDate] = useState("");
  const [time, setTime] = useState("");
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [explained, setExplained] = useState<Explained | null>(null);
  const serialSources = sources.filter((s) => s.is_active && s.identifier === "serial");

  function start(slot: IdentifierSlot) {
    setOpen(slot);
    setSource("");
    setResult("");
    setDate("");
    setTime("");
    setNote("");
    setExplained(null);
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!open || !result) return;
    if (Boolean(date) !== Boolean(time)) {
      setExplained({ code: "checked_at", message: "Indica la fecha y la hora de la consulta, o deja las dos vacías para registrar la de ahora." });
      return;
    }
    setBusy(true);
    setExplained(null);
    try {
      const saved = await recordIdentity(check.id, {
        slot: open, result, source: result === "declared_clear" ? null : (source || null),
        checked_at: date && time ? `${date}T${time}` : undefined, note: note.trim(),
      });
      onCheck(saved);
      setOpen(null);
    } catch (err) {
      setExplained(explainError(err));
    } finally {
      setBusy(false);
    }
  }

  const label = (slot: IdentifierSlot) => {
    const masked = slot === "imei" ? check.imei : slot === "imei2" ? check.imei2 : check.serial;
    return `${SLOT_TEXT[slot]} ${masked}`.trim();
  };

  return (
    <section aria-labelledby="tradein-identity-checks" className="space-y-3">
      <h3 id="tradein-identity-checks" className="text-sm font-semibold text-foreground">Verificación de identidad</h3>
      <p className="text-xs text-muted">
        Se consulta a mano en la fuente oficial de la empresa y se registra lo que se vio. No se guardan capturas ni fotos con identificadores (decisión D6 pendiente).
      </p>
      <ul className="space-y-2">
        {check.identifiers.map((item) => {
          const forSlot = sources.filter((s) => s.is_active && s.identifier === (item.slot === "serial" ? "serial" : "imei"));
          const declarable = item.slot === "serial" && !check.has_imei && serialSources.length === 0;
          return (
            <li key={item.slot} className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
              <p className="flex flex-wrap items-center gap-2 text-sm">
                <span className="font-semibold">{label(item.slot)}</span>
                <Badge tone={item.state === "no_report" || item.state === "declared_clear" ? "success"
                  : item.state === "reported" || item.state === "invalid" ? "danger" : "warning"}>
                  {IDENTIFIER_STATE[item.state] ?? item.state}
                </Badge>
                {item.valid_until && (item.state === "no_report" || item.state === "declared_clear") ? (
                  <span className="text-xs text-muted">{`vigente hasta ${new Date(item.valid_until).toLocaleString("es-PE")}`}</span>
                ) : null}
              </p>
              {check.actions.record && open !== item.slot ? (
                <button type="button" className={internalButtonClass} onClick={() => start(item.slot)}>Registrar verificación</button>
              ) : null}
              {open === item.slot ? (
                <form onSubmit={submit} className="space-y-3">
                  {forSlot.length === 0 && !declarable ? (
                    <p className="text-sm text-warning">La empresa no tiene una fuente activa para este identificador: pide que la den de alta en Configuración.</p>
                  ) : null}
                  {forSlot.length ? (
                    <div>
                      <label htmlFor={`tradein-source-${item.slot}`} className={labelClass}>Fuente oficial consultada</label>
                      <select id={`tradein-source-${item.slot}`} value={source}
                        onChange={(event) => setSource(event.target.value ? Number(event.target.value) : "")} className={fieldClass}>
                        <option value="">Elige la fuente</option>
                        {forSlot.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
                      </select>
                    </div>
                  ) : null}
                  {forSlot.filter((s) => s.id === source).map((s) => (
                    <div key={s.id} className="space-y-1 text-sm">
                      <a href={s.url} target="_blank" rel="noopener noreferrer"
                        className="inline-flex min-h-11 items-center underline underline-offset-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
                        {`Abrir ${s.name} en una pestaña nueva`}
                      </a>
                      {s.instructions ? <p className="whitespace-pre-line text-xs text-muted">{s.instructions}</p> : null}
                    </div>
                  ))}
                  <div>
                    <label htmlFor={`tradein-result-${item.slot}`} className={labelClass}>Resultado *</label>
                    <select id={`tradein-result-${item.slot}`} value={result}
                      onChange={(event) => setResult(event.target.value as RecordResult | "")} className={fieldClass} required>
                      <option value="">Elige lo que dijo la fuente</option>
                      {(Object.keys(RESULT_TEXT) as RecordResult[])
                        .filter((value) => value !== "declared_clear" || declarable)
                        .map((value) => <option key={value} value={value}>{RESULT_TEXT[value]}</option>)}
                    </select>
                  </div>
                  <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                      <label htmlFor={`tradein-date-${item.slot}`} className={labelClass}>Fecha de la consulta</label>
                      <input id={`tradein-date-${item.slot}`} type="date" value={date} onChange={(event) => setDate(event.target.value)} className={fieldClass} />
                    </div>
                    <div>
                      <label htmlFor={`tradein-time-${item.slot}`} className={labelClass}>Hora</label>
                      <input id={`tradein-time-${item.slot}`} type="time" value={time} onChange={(event) => setTime(event.target.value)} className={fieldClass} />
                    </div>
                  </div>
                  <p className="text-xs text-muted">Sin fecha ni hora, se registra la de ahora. La hora es la de la empresa.</p>
                  <div>
                    <label htmlFor={`tradein-record-note-${item.slot}`} className={labelClass}>Nota (opcional, sin identificadores)</label>
                    <input id={`tradein-record-note-${item.slot}`} value={note} onChange={(event) => setNote(event.target.value)} maxLength={300} className={fieldClass} />
                  </div>
                  <ExplainedNotice explained={explained} />
                  <div className="flex flex-wrap gap-2">
                    <button type="submit" disabled={busy || !result || (result !== "declared_clear" && !source)} className={internalPrimaryButtonClass}>
                      Registrar
                    </button>
                    <button type="button" className={internalButtonClass} onClick={() => setOpen(null)}>Cancelar</button>
                  </div>
                </form>
              ) : null}
            </li>
          );
        })}
      </ul>
    </section>
  );
}

/** NO APTO PARA RECEPCIÓN: each cause with what can be done about it (the server's words), and closing the check
 *  (which takes its assessment with it). Never an amount. */
function NotEligiblePanel({ check, onCheck }: { check: DeviceCheck; onCheck: (check: DeviceCheck) => void }) {
  const [closing, setClosing] = useState(false);
  const labels = useMemo(() => new Map(check.blockers.map((b) => [b.code, b.label])), [check.blockers]);
  return (
    <div role="alert" className="space-y-3 rounded-xl border border-danger-border bg-danger-surface p-4">
      <p className="text-lg font-bold text-danger">NO APTO PARA RECEPCIÓN</p>
      <p className="text-sm text-foreground">
        {`Bloqueado por: ${check.blocked.map((code) => labels.get(code) ?? code).join(", ")}. Un bloqueo nunca se compensa con un valor menor ni con una aprobación: no hay importes ni cotización.`}
      </p>
      {check.blocking?.length ? (
        <ul aria-label="Qué se puede hacer" className="space-y-1.5 text-sm text-foreground">
          {check.blocking.map((reason) => (
            <li key={reason.code}><span className="font-semibold">{reason.label}</span>{reason.action ? ` — ${reason.action}` : ""}</li>
          ))}
        </ul>
      ) : null}
      {check.status === "closed" ? (
        <p className="text-sm text-muted">La comprobación está cerrada y su evaluación, anulada.</p>
      ) : check.actions.close ? (
        closing ? (
          <DecisionForm confirmLabel="Cerrar la comprobación" noteLabel="Motivo del cierre (sin identificadores)" required danger
            onSubmit={async (reason) => { onCheck(await closeCheck(check.id, reason)); setClosing(false); }}
            onCancel={() => setClosing(false)} />
        ) : (
          <button type="button" className={internalButtonClass} onClick={() => setClosing(true)}>Cerrar la comprobación</button>
        )
      ) : null}
    </div>
  );
}

export function SecurityStep({
  context, check, assessment, onCheck, onAssessment, onContinue,
}: {
  context: AssessmentContext;
  check: DeviceCheck;
  assessment: Assessment;
  onCheck: (check: DeviceCheck) => void;
  onAssessment: (assessment: Assessment) => void;
  onContinue: () => void;
}) {
  const [sources, setSources] = useState<ActiveSource[]>([]);
  const [sourcesError, setSourcesError] = useState<string | null>(null);
  useEffect(() => {
    fetchSources().then((data) => setSources(data.results)).catch((err: unknown) =>
      setSourcesError(err instanceof Error ? err.message : "No se pudieron cargar las fuentes."));
  }, []);

  const blocked = check.eligibility === "not_eligible";
  return (
    <div className="space-y-6">
      <p className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-semibold">Seguridad del equipo:</span>
        <Badge tone={blocked ? "danger" : check.eligibility === "eligible" ? "success" : "warning"}>{check.label}</Badge>
        {check.known_to_company ? <span className="text-xs text-muted">La empresa ya tuvo este equipo (vendido o dado de baja): sólo se informa.</span> : null}
      </p>
      {blocked ? <NotEligiblePanel check={check} onCheck={onCheck} /> : null}
      {!blocked ? <CustomerPicker assessment={assessment} context={context} onChange={onAssessment} /> : null}
      <BlockerWalker check={check} onCheck={onCheck} />
      {!blocked ? (
        <>
          {sourcesError ? <p role="alert" className="text-sm text-danger">{sourcesError}</p> : null}
          <IdentityVerification check={check} sources={sources} onCheck={onCheck} />
          <div className="space-y-2">
            {check.eligibility === "pending_verification" ? (
              <p className="text-sm text-muted">
                Falta responder bloqueos o verificar identificadores: puedes seguir con el checklist, pero el valor será provisional y no se cotiza hasta completarlo.
              </p>
            ) : null}
            <button type="button" className={internalPrimaryButtonClass} onClick={onContinue}>Continuar</button>
          </div>
        </>
      ) : null}
    </div>
  );
}
