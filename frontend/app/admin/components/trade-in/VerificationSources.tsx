"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — las fuentes de verificación de la empresa (`verification-sources/`, §3.3).
 *
 * Una fuente es la página oficial donde alguien consulta un IMEI o una serie y registra lo que vio: no hay API ni
 * lectura automática. Las fuentes son datos de la empresa (la del piloto se da de alta aquí, no en el código). Se
 * crean, editan y desactivan sólo si el servidor dice `can.manage`; nunca se borran.
 */
import { useEffect, useId, useState } from "react";
import {
  IDENTIFIER_LABELS,
  SOURCE_CHECK_LABELS,
  createVerificationSource,
  errorField,
  errorMessage,
  fetchVerificationSources,
  updateVerificationSource,
  type SourceInput,
  type VerificationSource,
} from "../../lib/trade-in-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { Badge, ErrorNotice, fieldClass, labelClass } from "./trade-in-ui";

function SourceForm({ source, checks, onSaved, onCancel }: {
  source: VerificationSource | null;
  checks: string[];
  onSaved: (source: VerificationSource) => void;
  onCancel: () => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState<SourceInput>(() => ({
    name: source?.name ?? "", url: source?.url ?? "", identifier: source?.identifier ?? "imei",
    checks: [...(source?.checks ?? [])], instructions: source?.instructions ?? "",
  }));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [field, setField] = useState("");

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    setField("");
    const body: SourceInput = {
      name: draft.name.trim(), url: draft.url.trim(), identifier: draft.identifier, checks: draft.checks,
      instructions: draft.instructions.trim(),
    };
    try {
      onSaved(source ? await updateVerificationSource(source.id, body) : await createVerificationSource(body));
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar la fuente."));
      setField(errorField(err));
    } finally {
      setBusy(false);
    }
  }

  const invalid = (key: string) => (field === key ? "true" : undefined);
  const toggle = (code: string, on: boolean) =>
    setDraft({ ...draft, checks: on ? [...draft.checks, code].sort() : draft.checks.filter((c) => c !== code) });

  return (
    <form aria-label="Fuente de verificación" onSubmit={submit} noValidate
      className="space-y-3 rounded-lg border border-bd-border bg-background p-4">
      <div className="grid gap-3 sm:grid-cols-2">
        <div>
          <label htmlFor={`${id}-name`} className={labelClass}>Nombre</label>
          <input id={`${id}-name`} value={draft.name} maxLength={120} onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            aria-invalid={invalid("name")} className={fieldClass} />
        </div>
        <div>
          <label htmlFor={`${id}-url`} className={labelClass}>Dirección (https://…)</label>
          <input id={`${id}-url`} type="url" inputMode="url" value={draft.url} maxLength={300}
            onChange={(e) => setDraft({ ...draft, url: e.target.value })} aria-invalid={invalid("url")} className={fieldClass} />
        </div>
        <div>
          <label htmlFor={`${id}-identifier`} className={labelClass}>Se consulta con</label>
          <select id={`${id}-identifier`} value={draft.identifier}
            onChange={(e) => setDraft({ ...draft, identifier: e.target.value as SourceInput["identifier"] })}
            aria-invalid={invalid("identifier")} className={fieldClass}>
            {Object.entries(IDENTIFIER_LABELS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </div>
        <fieldset className="space-y-1">
          <legend className={labelClass}>Qué comprueba</legend>
          {checks.map((code) => (
            <label key={code} className="flex min-h-11 items-center gap-2 text-sm text-foreground">
              <input type="checkbox" checked={draft.checks.includes(code)} onChange={(e) => toggle(code, e.target.checked)} />
              {SOURCE_CHECK_LABELS[code] ?? code}
            </label>
          ))}
        </fieldset>
        <div className="sm:col-span-2">
          <label htmlFor={`${id}-instructions`} className={labelClass}>Instrucciones</label>
          <textarea id={`${id}-instructions`} value={draft.instructions} rows={3} maxLength={1000}
            onChange={(e) => setDraft({ ...draft, instructions: e.target.value })} aria-invalid={invalid("instructions")} className={fieldClass} />
        </div>
      </div>
      <ErrorNotice message={error} />
      <div className="flex flex-wrap gap-2">
        <button type="submit" disabled={busy} className={internalPrimaryButtonClass}>Guardar fuente</button>
        <button type="button" onClick={onCancel} className={internalButtonClass}>Cancelar</button>
      </div>
    </form>
  );
}

export function VerificationSources() {
  const id = useId();
  const [rows, setRows] = useState<VerificationSource[] | null>(null);
  const [checks, setChecks] = useState<string[]>([]);
  const [manage, setManage] = useState(false);
  const [editing, setEditing] = useState<VerificationSource | "new" | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchVerificationSources()
      .then((data) => {
        if (cancelled) return;
        setRows(data.results);
        setChecks(data.checks);
        setManage(data.can?.manage === true);
      })
      .catch((err) => { if (!cancelled) setError(errorMessage(err, "No se pudieron cargar las fuentes de verificación.")); });
    return () => { cancelled = true; };
  }, []);

  function replace(source: VerificationSource) {
    setRows((current) => {
      const list = current ?? [];
      return list.some((s) => s.id === source.id) ? list.map((s) => (s.id === source.id ? source : s)) : [...list, source];
    });
  }

  async function setActive(source: VerificationSource, active: boolean) {
    setError(null);
    try {
      replace(await updateVerificationSource(source.id, { is_active: active }));
    } catch (err) {
      setError(errorMessage(err, "No se pudo guardar la fuente."));
    }
  }

  return (
    <section aria-labelledby={`${id}-title`} className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">Fuentes de verificación</h2>
          <p className="mt-0.5 text-xs text-muted">
            Páginas oficiales donde se consulta el IMEI o la serie. Quien evalúa abre la fuente, consulta y registra lo que vio.
          </p>
        </div>
        {manage ? (
          <button type="button" className={internalButtonClass} aria-expanded={editing === "new"} onClick={() => setEditing("new")}>
            Nueva fuente
          </button>
        ) : null}
      </div>

      {editing ? (
        <SourceForm key={editing === "new" ? "new" : editing.id} source={editing === "new" ? null : editing} checks={checks}
          onSaved={(source) => { replace(source); setEditing(null); }} onCancel={() => setEditing(null)} />
      ) : null}

      <ErrorNotice message={error} />
      {rows === null && !error ? <p className="text-sm text-muted">Cargando las fuentes…</p> : null}
      {rows && rows.length === 0 ? <p className="text-sm text-muted">La empresa todavía no tiene fuentes de verificación.</p> : null}
      {rows && rows.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[720px] text-left text-sm">
            <caption className="sr-only">Fuentes de verificación</caption>
            <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
              <tr>
                <th scope="col" className="px-3 py-2">Fuente</th>
                <th scope="col" className="px-3 py-2">Se consulta con</th>
                <th scope="col" className="px-3 py-2">Comprueba</th>
                <th scope="col" className="px-3 py-2">Estado</th>
                {manage ? <th scope="col" className="px-3 py-2"><span className="sr-only">Acciones</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.id} className="border-b border-bd-border/60 align-top last:border-0">
                  <td className="px-3 py-2">
                    <a href={s.url} target="_blank" rel="noopener noreferrer" className="font-semibold underline underline-offset-2">
                      <span>{s.name}</span><span className="sr-only"> (se abre en una pestaña nueva)</span>
                    </a>
                    {s.instructions ? <span className="block text-xs text-muted">{s.instructions}</span> : null}
                  </td>
                  <td className="px-3 py-2">{IDENTIFIER_LABELS[s.identifier] ?? s.identifier}</td>
                  <td className="px-3 py-2 text-xs">{s.checks.map((c) => SOURCE_CHECK_LABELS[c] ?? c).join(" · ") || "—"}</td>
                  <td className="px-3 py-2">{s.is_active ? <Badge tone="success">Activa</Badge> : <Badge tone="muted">Desactivada</Badge>}</td>
                  {manage ? (
                    <td className="px-3 py-2 text-right">
                      <div className="flex flex-wrap justify-end gap-2">
                        <button type="button" className={internalButtonClass} onClick={() => setEditing(s)}>
                          Editar<span className="sr-only"> {s.name}</span>
                        </button>
                        <button type="button" className={internalButtonClass} onClick={() => void setActive(s, !s.is_active)}>
                          {s.is_active ? "Desactivar" : "Reactivar"}<span className="sr-only"> {s.name}</span>
                        </button>
                      </div>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </section>
  );
}
