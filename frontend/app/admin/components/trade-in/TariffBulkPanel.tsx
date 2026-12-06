"use client";

/**
 * TRADE-IN V2 · slice D1 — operations on several devices of the tariff at once (docs/adr-trade-in-v2-cotizador.md
 * §3.1). Base prices are per company: every branch reads the same tariff.
 *
 *   * «Cambiar por %»: on an EXPLICIT basis (the price in force today, or the latest approved), of the amounts named,
 *     rounded as chosen. The server stages it like an Excel file; nothing changes until it is applied, and a rise
 *     above the company's tolerance still waits for an approver.
 *   * «Duplicar con nueva vigencia»: the same amounts from a new date, staged the same way.
 *   * «Desactivar»: devices the company no longer buys leave the tariff together, with one reason.
 *
 * Every amount shown is the server's: nothing is calculated here.
 */
import { useId, useState } from "react";
import {
  APPROVAL_REASON_LABELS,
  applyTariffImport,
  deactivateTariffEntries,
  errorField,
  errorMessage,
  formatAmount,
  previewTariffBulk,
  previewTariffDuplicate,
  type BulkInput,
  type TariffImportBatch,
} from "../../lib/trade-in-api";
import { OutdatedPreviewNotice, outdatedPreview, type OutdatedPreview } from "../ImportWizard";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { resultSentence } from "./TariffImportPanel";
import { Badge, ErrorNotice, SuccessNotice, fieldClass, labelClass } from "./trade-in-ui";

type Mode = "bulk" | "copy" | "deactivate";

const ACTION_LABEL: Record<string, { label: string; tone: "info" | "success" | "muted" | "danger" }> = {
  create: { label: "Nuevo", tone: "info" },
  update: { label: "Cambio", tone: "success" },
  unchanged: { label: "Sin cambios", tone: "muted" },
  error: { label: "Con error", tone: "danger" },
};

export function TariffBulkPanel({ entries, onApplied, onClose }: {
  /** The devices chosen in the table. */
  entries: number[];
  onApplied: () => void;
  onClose: () => void;
}) {
  const id = useId();
  const [mode, setMode] = useState<Mode>("bulk");
  const [form, setForm] = useState<Omit<BulkInput, "entries">>({
    basis: "in_force", fields: ["base", "max"], percent: "", rounding_step: "", rounding_mode: "half_up",
    valid_from: "", valid_until: "", reason: "",
  });
  const [batch, setBatch] = useState<TariffImportBatch | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");
  const [done, setDone] = useState<string | null>(null);
  const [outdated, setOutdated] = useState<OutdatedPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (patch: Partial<typeof form>) => { setForm({ ...form, ...patch }); setBatch(null); };
  const invalid = (name: string) => (field === name ? "true" : undefined);

  function toggleField(name: "base" | "max", on: boolean) {
    set({ fields: on ? [...new Set([...form.fields, name])] : form.fields.filter((f) => f !== name) });
  }

  async function run(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    setDone(null);
    setOutdated(null);
    try {
      if (mode === "deactivate") {
        const result = await deactivateTariffEntries(entries, form.reason);
        setDone(`${result.deactivated} ${result.deactivated === 1 ? "equipo desactivado" : "equipos desactivados"}.`);
        onApplied();
      } else if (mode === "bulk") {
        setBatch(await previewTariffBulk({ ...form, entries }));
      } else {
        setBatch(await previewTariffDuplicate({ entries, basis: form.basis, valid_from: form.valid_from,
          valid_until: form.valid_until, reason: form.reason }));
      }
    } catch (err) {
      setError(errorMessage(err, "No se pudo completar la operación."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  async function apply() {
    if (!batch) return;
    setBusy(true);
    setError(null);
    try {
      const { result } = await applyTariffImport(batch.id);
      setDone(resultSentence(result));
      setBatch(null);
      onApplied();
    } catch (err) {
      const stale = outdatedPreview(err);
      if (stale) setOutdated(stale);
      else setError(errorMessage(err, "No se pudo aplicar."));
    } finally {
      setBusy(false);
    }
  }

  const summary = batch?.summary;
  const writes = summary ? summary.create + summary.update : 0;
  return (
    <section aria-labelledby={`${id}-title`} className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">{`Operaciones en bloque · ${entries.length} ${entries.length === 1 ? "equipo" : "equipos"}`}</h2>
          <p className="mt-1 text-xs text-muted">Se revisa primero; nada cambia hasta aplicar, y las subidas relevantes esperan aprobación.</p>
        </div>
        <button type="button" className={internalButtonClass} onClick={onClose}>Cerrar</button>
      </div>

      <div role="radiogroup" aria-label="Operación" className="flex flex-wrap gap-2">
        {([["bulk", "Cambiar por %"], ["copy", "Duplicar con nueva vigencia"], ["deactivate", "Desactivar (ya no se compran)"]] as const).map(([value, label]) => (
          <label key={value} className={`inline-flex min-h-11 cursor-pointer items-center rounded-lg border px-3 py-2 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-foreground/30 ${
            mode === value ? "border-foreground bg-foreground/[0.06] font-semibold" : "border-bd-border bg-surface"}`}>
            <input type="radio" className="sr-only" name={`${id}-mode`} checked={mode === value}
              onChange={() => { setMode(value); setBatch(null); setError(null); setDone(null); }} />
            {label}
          </label>
        ))}
      </div>

      <SuccessNotice message={done} />
      {outdated ? <OutdatedPreviewNotice outdated={outdated} onUploadAgain={() => { setOutdated(null); setBatch(null); }} subject="El tarifario" /> : null}

      <form onSubmit={run} noValidate className="space-y-4">
        {mode !== "deactivate" ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <label htmlFor={`${id}-basis`} className={labelClass}>Sobre qué precio</label>
              <select id={`${id}-basis`} value={form.basis} aria-invalid={invalid("basis")}
                onChange={(e) => set({ basis: e.target.value as BulkInput["basis"] })} className={fieldClass}>
                <option value="in_force">El vigente hoy</option>
                <option value="latest_approved">El último aprobado (aunque empiece después)</option>
              </select>
            </div>
            {mode === "bulk" ? (
              <>
                <div>
                  <label htmlFor={`${id}-percent`} className={labelClass}>Porcentaje (negativo para bajar)</label>
                  <input id={`${id}-percent`} inputMode="decimal" value={form.percent} aria-invalid={invalid("percent")}
                    onChange={(e) => set({ percent: e.target.value })} className={fieldClass} />
                </div>
                <fieldset className="sm:col-span-2" aria-invalid={invalid("fields")}>
                  <legend className={labelClass}>Qué cambia</legend>
                  <div className="mt-1 flex flex-wrap gap-4">
                    <label className="flex min-h-11 items-center gap-2 text-sm">
                      <input type="checkbox" checked={form.fields.includes("base")} onChange={(e) => toggleField("base", e.target.checked)} />
                      Valor base de recepción
                    </label>
                    <label className="flex min-h-11 items-center gap-2 text-sm">
                      <input type="checkbox" checked={form.fields.includes("max")} onChange={(e) => toggleField("max", e.target.checked)} />
                      Máximo autorizado
                    </label>
                  </div>
                </fieldset>
                <div>
                  <label htmlFor={`${id}-step`} className={labelClass}>Redondear a múltiplos de</label>
                  <input id={`${id}-step`} inputMode="decimal" placeholder="0.01" value={form.rounding_step}
                    aria-invalid={invalid("rounding_step")} onChange={(e) => set({ rounding_step: e.target.value })} className={fieldClass} />
                </div>
                <div>
                  <label htmlFor={`${id}-mode`} className={labelClass}>Cómo redondear</label>
                  <select id={`${id}-mode`} value={form.rounding_mode} aria-invalid={invalid("rounding_mode")}
                    onChange={(e) => set({ rounding_mode: e.target.value as BulkInput["rounding_mode"] })} className={fieldClass}>
                    <option value="half_up">Al más cercano</option>
                    <option value="down">Hacia abajo</option>
                    <option value="up">Hacia arriba</option>
                  </select>
                </div>
              </>
            ) : null}
            <div>
              <label htmlFor={`${id}-from`} className={labelClass}>{mode === "copy" ? "Vigente desde *" : "Vigente desde (vacío: al aplicar)"}</label>
              <input id={`${id}-from`} type="date" value={form.valid_from} aria-invalid={invalid("valid_from")}
                onChange={(e) => set({ valid_from: e.target.value })} className={fieldClass} />
            </div>
            <div>
              <label htmlFor={`${id}-until`} className={labelClass}>Vigente hasta (opcional)</label>
              <input id={`${id}-until`} type="date" value={form.valid_until} aria-invalid={invalid("valid_until")}
                onChange={(e) => set({ valid_until: e.target.value })} className={fieldClass} />
            </div>
          </div>
        ) : (
          <p className="text-sm text-foreground">Los equipos elegidos dejan de valorizarse; un cambio pendiente se retira. Volver a activarlos es de quien aprueba.</p>
        )}
        <div>
          <label htmlFor={`${id}-reason`} className={labelClass}>Motivo *</label>
          <input id={`${id}-reason`} value={form.reason} maxLength={300} aria-invalid={invalid("reason")}
            onChange={(e) => set({ reason: e.target.value })} className={fieldClass} />
        </div>
        <ErrorNotice message={error} />
        <button type="submit" disabled={busy || entries.length === 0}
          className={mode === "deactivate" ? internalPrimaryButtonClass : internalButtonClass}>
          {mode === "deactivate" ? "Desactivar los equipos elegidos" : "Revisar el cambio"}
        </button>
      </form>

      {batch && summary ? (
        <div className="space-y-3">
          <p className="text-sm text-foreground">
            {`${summary.update} con cambio · ${summary.unchanged} sin cambios · ${summary.error} con error · ${summary.needs_approval} necesitan aprobación.`}
          </p>
          <div className="overflow-x-auto rounded-xl border border-bd-border">
            <table className="w-full min-w-[640px] text-left text-sm">
              <caption className="sr-only">Vista previa de la operación</caption>
              <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2">Equipo</th>
                  <th scope="col" className="px-3 py-2">Acción</th>
                  <th scope="col" className="px-3 py-2 text-right">Base</th>
                  <th scope="col" className="px-3 py-2 text-right">Máximo</th>
                  <th scope="col" className="px-3 py-2">Detalle</th>
                </tr>
              </thead>
              <tbody>
                {batch.rows.map((row) => (
                  <tr key={row.row} className="border-b border-bd-border/60 align-top last:border-0">
                    <td className="px-3 py-2">{row.device ?? "—"}</td>
                    <td className="px-3 py-2"><Badge tone={ACTION_LABEL[row.action]?.tone}>{ACTION_LABEL[row.action]?.label ?? row.action}</Badge></td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatAmount(row.terms?.base_reception_value ?? null)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatAmount(row.terms?.max_reception_value ?? null)}</td>
                    <td className="px-3 py-2 text-xs">
                      {row.action === "error" ? <span className="text-danger">{row.error}</span> : null}
                      {(row.reasons ?? []).map((code) => <span key={code} className="block text-muted">{APPROVAL_REASON_LABELS[code] ?? code}</span>)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {summary.error > 0 ? <p className="text-sm text-danger">Hay filas con error: corrígelas (o quita esos equipos) y vuelve a revisar. Se aplica todo o nada.</p> : null}
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={apply} disabled={busy || summary.error > 0 || writes === 0} className={internalPrimaryButtonClass}>
              Aplicar
            </button>
            <button type="button" onClick={() => setBatch(null)} className={internalButtonClass}>Descartar</button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
