"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — la política de parte de pago de la empresa (`policy/`, §3.1, §3.3, §8.3).
 *
 * Se lee con ver el tarifario o aprobarlo; se cambia sólo si el servidor dice `can.edit` (aprobar el tarifario). Los
 * bloqueos del mínimo obligatorio los fija el código y no se pueden marcar como no aplicables; los propios de la
 * empresa se añaden con código y texto. Todo lo demás (vigencias, tolerancia, condiciones) es dato de la empresa.
 */
import { useEffect, useId, useState } from "react";
import { formatAdminDate } from "../../../lib/admin";
import {
  errorField,
  errorMessage,
  fetchTradeInPolicy,
  saveTradeInPolicy,
  type ExtraBlocker,
  type PolicyInput,
  type TradeInPolicy,
} from "../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { ErrorNotice, SuccessNotice, fieldClass, labelClass } from "./trade-in-ui";

type Draft = {
  tariff_approval_mode: string;
  tariff_increase_tolerance_percent: string;
  identity_check_validity_hours: string;
  quote_validity_hours: string;
  require_identified_customer: boolean;
  quote_conditions: string;
  optional_blockers: string[];
  extra_blockers: ExtraBlocker[];
  value_rounding_step: string;
  require_condition_photos: boolean;
};

function draftOf(policy: TradeInPolicy): Draft {
  return {
    tariff_approval_mode: policy.tariff_approval_mode,
    tariff_increase_tolerance_percent: policy.tariff_increase_tolerance_percent,
    identity_check_validity_hours: String(policy.identity_check_validity_hours),
    quote_validity_hours: String(policy.quote_validity_hours),
    require_identified_customer: policy.require_identified_customer,
    quote_conditions: policy.quote_conditions,
    optional_blockers: [...policy.optional_blockers],
    extra_blockers: policy.extra_blockers.map((b) => ({ ...b })),
    value_rounding_step: policy.value_rounding_step ?? "",
    require_condition_photos: Boolean(policy.require_condition_photos),
  };
}

/** Hours travel as numbers when they are whole numbers; anything else goes as typed, for the server to refuse. */
function hours(text: string): number | string {
  const trimmed = text.trim();
  return /^\d+$/.test(trimmed) ? Number(trimmed) : trimmed;
}

export function bodyOf(draft: Draft): PolicyInput {
  return {
    tariff_approval_mode: draft.tariff_approval_mode,
    tariff_increase_tolerance_percent: draft.tariff_increase_tolerance_percent.trim(),
    identity_check_validity_hours: hours(draft.identity_check_validity_hours) as number,
    quote_validity_hours: hours(draft.quote_validity_hours) as number,
    require_identified_customer: draft.require_identified_customer,
    quote_conditions: draft.quote_conditions.trim(),
    optional_blockers: draft.optional_blockers,
    extra_blockers: draft.extra_blockers
      .map((b) => ({ code: b.code.trim(), label: b.label.trim(), ...((b.action ?? "").trim() ? { action: (b.action ?? "").trim() } : {}) }))
      .filter((b) => b.code || b.label),
    value_rounding_step: draft.value_rounding_step.trim() || null,
    require_condition_photos: draft.require_condition_photos,
  };
}

export function TradeInPolicyForm() {
  const id = useId();
  const [policy, setPolicy] = useState<TradeInPolicy | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");
  const [saved, setSaved] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    fetchTradeInPolicy()
      .then((data) => { if (!cancelled) { setPolicy(data); setDraft(draftOf(data)); } })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudo cargar la política.")); });
    return () => { cancelled = true; };
  }, []);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!draft) return;
    setBusy(true);
    setError(null);
    setField("");
    setSaved(null);
    try {
      const updated = await saveTradeInPolicy(bodyOf(draft));
      setPolicy(updated);
      setDraft(draftOf(updated));
      setSaved("Política guardada.");
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar la política."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  const heading = <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">Política</h2>;
  if (!policy || !draft) {
    return (
      <section aria-labelledby={`${id}-title`} className="space-y-3">
        {heading}
        {error ? <ErrorNotice message={error} /> : <p className="text-sm text-muted">Cargando la política…</p>}
      </section>
    );
  }

  const editable = policy.can?.edit === true;
  const invalid = (key: string) => (field === key ? "true" : undefined);
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch });
  const toggleBlocker = (code: string, applies: boolean) => set({
    optional_blockers: applies ? draft.optional_blockers.filter((c) => c !== code) : [...draft.optional_blockers, code].sort(),
  });
  const setExtra = (at: number, patch: Partial<ExtraBlocker>) =>
    set({ extra_blockers: draft.extra_blockers.map((b, i) => (i === at ? { ...b, ...patch } : b)) });

  return (
    <section aria-labelledby={`${id}-title`} className="space-y-4">
      <div>
        {heading}
        <p className="mt-0.5 text-xs text-muted">
          {editable ? "Lo que decide la empresa sobre aprobaciones, vigencias y bloqueos." : "Sólo lectura: cambiarla es de quien aprueba el tarifario."}
          {policy.updated_at ? ` Último cambio: ${formatAdminDate(policy.updated_at)}${policy.updated_by ? ` · ${policy.updated_by}` : ""}.` : ""}
        </p>
      </div>
      <form onSubmit={submit} noValidate className="space-y-5 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
        <fieldset disabled={!editable || busy} className="space-y-5">
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor={`${id}-mode`} className={labelClass}>Qué cambios del tarifario piden aprobación</label>
              <select id={`${id}-mode`} value={draft.tariff_approval_mode} onChange={(e) => set({ tariff_approval_mode: e.target.value })}
                aria-invalid={invalid("tariff_approval_mode")} className={fieldClass}>
                {policy.modes.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
              </select>
            </div>
            <div>
              <label htmlFor={`${id}-tolerance`} className={labelClass}>Tolerancia de subida sin aprobación (%)</label>
              <input id={`${id}-tolerance`} inputMode="decimal" value={draft.tariff_increase_tolerance_percent}
                onChange={(e) => set({ tariff_increase_tolerance_percent: e.target.value })}
                aria-invalid={invalid("tariff_increase_tolerance_percent")} aria-describedby={`${id}-tolerance-hint`} className={fieldClass} />
              <p id={`${id}-tolerance-hint`} className="mt-1 text-[11px] text-muted">0: cualquier subida pide aprobación.</p>
            </div>
            <div>
              <label htmlFor={`${id}-quote`} className={labelClass}>Vigencia de una cotización (horas)</label>
              <input id={`${id}-quote`} inputMode="numeric" value={draft.quote_validity_hours}
                onChange={(e) => set({ quote_validity_hours: e.target.value })}
                aria-invalid={invalid("quote_validity_hours")} className={fieldClass} />
            </div>
            <div>
              <label htmlFor={`${id}-identity`} className={labelClass}>Vigencia de una verificación de identidad (horas)</label>
              <input id={`${id}-identity`} inputMode="numeric" value={draft.identity_check_validity_hours}
                onChange={(e) => set({ identity_check_validity_hours: e.target.value })}
                aria-invalid={invalid("identity_check_validity_hours")} className={fieldClass} />
            </div>
            <div>
              <label htmlFor={`${id}-rounding`} className={labelClass}>Redondeo del valor ofrecido (múltiplo de)</label>
              <input id={`${id}-rounding`} inputMode="decimal" value={draft.value_rounding_step} placeholder="Sin redondeo"
                onChange={(e) => set({ value_rounding_step: e.target.value })}
                aria-invalid={invalid("value_rounding_step")} aria-describedby={`${id}-rounding-hint`} className={fieldClass} />
              <p id={`${id}-rounding-hint`} className="mt-1 text-[11px] text-muted">Siempre hacia abajo; nunca cambia un valor ajustado a mano.</p>
            </div>
            <label className="flex min-h-11 items-center gap-2 text-sm text-foreground sm:col-span-2">
              <input type="checkbox" checked={draft.require_identified_customer}
                onChange={(e) => set({ require_identified_customer: e.target.checked })} />
              Exigir cliente identificado en cada evaluación
            </label>
            <label className="flex min-h-11 items-center gap-2 text-sm text-foreground sm:col-span-2">
              <input type="checkbox" checked={draft.require_condition_photos}
                onChange={(e) => set({ require_condition_photos: e.target.checked })} />
              Exigir las fotos del estado del equipo para calcular (frente, posterior, bordes, pantalla encendida y daños)
            </label>
          </div>

          <fieldset aria-invalid={invalid("optional_blockers")} className="space-y-2">
            <legend className="text-xs font-semibold text-muted">Bloqueos que se verifican (un bloqueo deja el equipo NO APTO PARA RECEPCIÓN, nunca es un descuento)</legend>
            <ul className="grid gap-2 sm:grid-cols-2">
              {policy.blockers.map((b) => {
                const applies = b.mandatory || !draft.optional_blockers.includes(b.code);
                return (
                  <li key={b.code}>
                    <label className="flex min-h-11 items-center gap-2 text-sm text-foreground">
                      <input type="checkbox" checked={applies} disabled={b.mandatory}
                        onChange={(e) => toggleBlocker(b.code, e.target.checked)} />
                      <span>{b.label}</span>
                      {b.mandatory ? <span className="text-[11px] text-muted">· Obligatorio</span> : null}
                      {b.computed ? <span className="text-[11px] text-muted">· Lo calcula el sistema</span> : null}
                    </label>
                  </li>
                );
              })}
            </ul>
          </fieldset>

          <fieldset aria-invalid={invalid("extra_blockers")} className="space-y-2">
            <legend className="text-xs font-semibold text-muted">Bloqueos propios de la empresa</legend>
            {draft.extra_blockers.length === 0 ? <p className="text-sm text-muted">Ninguno.</p> : null}
            {draft.extra_blockers.map((b, at) => (
              <div key={at} className="grid gap-2 sm:grid-cols-[minmax(0,12rem)_minmax(0,1fr)_auto] sm:items-end">
                <div>
                  <label htmlFor={`${id}-extra-code-${at}`} className={labelClass}>Código del bloqueo {at + 1}</label>
                  <input id={`${id}-extra-code-${at}`} value={b.code} maxLength={41} onChange={(e) => setExtra(at, { code: e.target.value })}
                    className={fieldClass} />
                </div>
                <div>
                  <label htmlFor={`${id}-extra-label-${at}`} className={labelClass}>Texto del bloqueo {at + 1}</label>
                  <input id={`${id}-extra-label-${at}`} value={b.label} maxLength={120} onChange={(e) => setExtra(at, { label: e.target.value })}
                    className={fieldClass} />
                </div>
                <div className="sm:col-span-3 sm:row-start-2">
                  <label htmlFor={`${id}-extra-action-${at}`} className={labelClass}>Qué hacer si bloquea {at + 1} (opcional)</label>
                  <input id={`${id}-extra-action-${at}`} value={b.action ?? ""} maxLength={300} onChange={(e) => setExtra(at, { action: e.target.value })}
                    className={fieldClass} />
                </div>
                <button type="button" className={internalButtonClass}
                  onClick={() => set({ extra_blockers: draft.extra_blockers.filter((_, i) => i !== at) })}>
                  Quitar<span className="sr-only"> el bloqueo {at + 1}</span>
                </button>
              </div>
            ))}
            <p className="text-[11px] text-muted">Código en minúsculas, números y guion bajo.</p>
            <button type="button" className={internalButtonClass}
              onClick={() => set({ extra_blockers: [...draft.extra_blockers, { code: "", label: "" }] })}>
              Añadir bloqueo propio
            </button>
          </fieldset>

          <div>
            <label htmlFor={`${id}-conditions`} className={labelClass}>Condiciones de la cotización</label>
            <textarea id={`${id}-conditions`} value={draft.quote_conditions} rows={4} maxLength={2000}
              onChange={(e) => set({ quote_conditions: e.target.value })}
              aria-invalid={invalid("quote_conditions")} aria-describedby={`${id}-conditions-hint`} className={fieldClass} />
            <p id={`${id}-conditions-hint`} className="mt-1 text-[11px] text-muted">Texto de la empresa que se copia en cada cotización de recepción.</p>
          </div>
        </fieldset>
        <ErrorNotice message={error} />
        <SuccessNotice message={saved} />
        {editable ? <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar política</button> : null}
      </form>
    </section>
  );
}
