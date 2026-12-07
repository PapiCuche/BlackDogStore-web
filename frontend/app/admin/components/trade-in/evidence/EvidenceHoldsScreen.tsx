"use client";

/**
 * TRADE-IN PHOTO RETENTION (owner, 2026-12-07) — «Retención de evidencia».
 *
 * Lista, pone y libera la retención de evidencia de una evaluación de parte de pago: mientras está puesta, sus fotos no
 * se purgan ni se retiran, sea cual sea el plazo de conservación. La pantalla entera es de quien tiene
 * `sales.tradein.evidence_hold` (su página la guarda con esa capacidad, como cada endpoint). El servidor decide y dice
 * por qué rechaza un motivo (IMEI, serie, correo o teléfono); aquí sólo se muestra junto al campo.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";
import { errorField, errorMessage } from "../../../lib/trade-in-api";
import {
  HOLD_STATES,
  fetchEvidenceHolds,
  placeEvidenceHold,
  releaseEvidenceHold,
  type EvidenceHold,
  type HoldKind,
  type HoldState,
} from "../../../lib/trade-in-evidence-api";
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";
import { Badge, ErrorNotice, SuccessNotice, fieldClass, labelClass } from "../trade-in-ui";

function when(value: string | null): string {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("es-PE", { dateStyle: "short", timeStyle: "short" });
}

function PlaceForm({ kinds, onPlaced }: { kinds: HoldKind[]; onPlaced: (hold: EvidenceHold) => void }) {
  const ids = useId();
  const [assessment, setAssessment] = useState("");
  const [kind, setKind] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ message: string; field: string } | null>(null);
  const ready = assessment.trim() !== "" && kind !== "" && reason.trim() !== "" && !busy;

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setError(null);
    try {
      const hold = await placeEvidenceHold({ assessment: assessment.trim(), kind, reason });
      setAssessment("");
      setKind("");
      setReason("");
      onPlaced(hold);
    } catch (err) {
      setError({ message: errorMessage(err, "No se pudo retener la evidencia."), field: errorField(err) });
    } finally {
      setBusy(false);
    }
  }

  const invalid = (field: string) => (error?.field === field ? true : undefined);
  const errorId = `${ids}-e`;
  const describedBy = (field: string, ...others: string[]) =>
    [...others, error?.field === field ? errorId : ""].filter(Boolean).join(" ") || undefined;
  return (
    <form onSubmit={submit} className="space-y-3 rounded-xl border border-bd-border bg-surface p-4" aria-labelledby={`${ids}-t`}>
      <h2 id={`${ids}-t`} className="text-sm font-semibold">Retener la evidencia de una evaluación</h2>
      <div className="grid gap-3 sm:grid-cols-3">
        <div>
          <label htmlFor={`${ids}-a`} className={labelClass}>Evaluación</label>
          <input id={`${ids}-a`} value={assessment} onChange={(e) => setAssessment(e.target.value)} placeholder="EVA-000123"
            aria-invalid={invalid("assessment")} aria-describedby={describedBy("assessment")} className={fieldClass}
            autoComplete="off" />
        </div>
        <div>
          <label htmlFor={`${ids}-k`} className={labelClass}>Tipo</label>
          <select id={`${ids}-k`} value={kind} onChange={(e) => setKind(e.target.value)} aria-invalid={invalid("kind")}
            aria-describedby={describedBy("kind")} className={fieldClass}>
            <option value="">Elige…</option>
            {kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
          </select>
        </div>
        <div className="sm:col-span-3">
          <label htmlFor={`${ids}-r`} className={labelClass}>Motivo</label>
          <textarea id={`${ids}-r`} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} rows={2}
            aria-invalid={invalid("reason")} aria-describedby={describedBy("reason", `${ids}-h`)} className={fieldClass} />
          <p id={`${ids}-h`} className="mt-1 text-xs text-muted">
            Describe el caso, no a la persona: sin IMEI, serie, correos ni teléfonos.
          </p>
        </div>
      </div>
      <div id={errorId}><ErrorNotice message={error?.message ?? null} /></div>
      <button type="submit" disabled={!ready} aria-describedby={ready ? undefined : `${ids}-need`} className={internalPrimaryButtonClass}>
        {busy ? "Reteniendo…" : "Retener evidencia"}
      </button>
      {!ready && !busy ? (
        <p id={`${ids}-need`} className="text-xs text-muted">Completa la evaluación, el tipo y el motivo.</p>
      ) : null}
    </form>
  );
}

function ReleaseForm({ hold, onDone, onCancel }: {
  hold: EvidenceHold; onDone: (hold: EvidenceHold) => void; onCancel: () => void;
}) {
  const ids = useId();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function confirm() {
    setBusy(true);
    setError(null);
    try {
      onDone(await releaseEvidenceHold(hold.id, reason));
    } catch (err) {
      setError(errorMessage(err, "No se pudo liberar la retención."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="space-y-2">
      <label htmlFor={`${ids}-r`} className={labelClass}>Motivo de la liberación</label>
      <textarea id={`${ids}-r`} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} rows={2}
        aria-invalid={error ? true : undefined} aria-describedby={error ? `${ids}-e` : undefined} className={fieldClass}
        autoFocus />
      <div id={`${ids}-e`}><ErrorNotice message={error} /></div>
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={confirm} disabled={busy || reason.trim() === ""} className={internalPrimaryButtonClass}>
          Confirmar liberación
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={internalButtonClass}>Cancelar</button>
      </div>
    </div>
  );
}

export function EvidenceHoldsScreen() {
  const [state, setState] = useState<HoldState>("active");
  const [rows, setRows] = useState<EvidenceHold[] | null>(null);
  const [kinds, setKinds] = useState<HoldKind[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [releasing, setReleasing] = useState<number | null>(null);
  const [count, setCount] = useState(0);
  // Only the latest request may write the list: a late answer for another filter (or an older reload) is dropped.
  const latest = useRef(0);
  const returnFocus = useRef<number | null>(null);

  const load = useCallback((next: HoldState) => {
    const ticket = ++latest.current;
    fetchEvidenceHolds(next)
      .then((data) => {
        if (ticket !== latest.current) return;
        setRows(data.results);
        setCount(data.count);
        setKinds(data.kinds);
        setError(null);
      })
      .catch((err: unknown) => {
        if (ticket === latest.current) setError(errorMessage(err, "No se pudieron cargar las retenciones."));
      });
  }, []);

  useEffect(() => { load(state); }, [load, state]);

  useEffect(() => {
    if (releasing !== null || returnFocus.current === null) return;
    const id = returnFocus.current;
    returnFocus.current = null;
    document.querySelector<HTMLButtonElement>(`[data-release-for="${id}"]`)?.focus();
  }, [releasing]);

  const placed = (hold: EvidenceHold) => {
    setNotice(`${hold.number}: evidencia retenida.`);
    load(state);
  };
  const released = (hold: EvidenceHold) => {
    setReleasing(null);
    setNotice(`${hold.number}: evidencia liberada.`);
    load(state);
  };

  return (
    <div className="space-y-6">
      <PlaceForm kinds={kinds} onPlaced={placed} />
      <SuccessNotice message={notice} />
      <div className="w-full sm:w-60">
        <label htmlFor="evidence-hold-state" className={labelClass}>Mostrar</label>
        <select id="evidence-hold-state" value={state} className={fieldClass}
          onChange={(e) => { setRows(null); setReleasing(null); setState(e.target.value as HoldState); }}>
          {HOLD_STATES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
      </div>
      <ErrorNotice message={error} />
      {rows === null && !error ? <p className="text-sm text-muted">Cargando…</p> : null}
      {rows && rows.length === 0 ? <p className="text-sm text-muted">No hay retenciones con ese estado.</p> : null}
      {rows && rows.length && count > rows.length ? (
        <p className="text-sm text-muted">{`Se muestran ${rows.length} de ${count}.`}</p>
      ) : null}
      {rows && rows.length ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[760px] text-left text-sm">
            <caption className="sr-only">Retenciones de evidencia</caption>
            <thead className="text-xs uppercase tracking-wide text-muted">
              <tr>
                <th scope="col" className="px-4 py-3">Evaluación</th>
                <th scope="col" className="px-4 py-3">Tipo y motivo</th>
                <th scope="col" className="px-4 py-3">Retenida</th>
                <th scope="col" className="px-4 py-3">Liberación</th>
                <th scope="col" className="px-4 py-3"><span className="sr-only">Acciones</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-bd-border">
              {rows.map((row) => (
                <tr key={row.id} className="align-top">
                  <td className="px-4 py-3">
                    <span className="block font-semibold">{row.number}</span>
                    <span className="block text-xs text-muted">{row.device} · {row.branch_name} · {row.status_label}</span>
                    <span className="block text-xs text-muted">{row.photos_stored} foto(s) guardada(s)</span>
                  </td>
                  <td className="px-4 py-3">
                    <Badge tone={row.held ? "warning" : "muted"}>{row.kind_label || "—"}</Badge>
                    <p className="mt-1 break-words">{row.reason}</p>
                  </td>
                  <td className="px-4 py-3 text-xs">
                    <span className="block">{row.held_by ?? "—"}</span>
                    <span className="block text-muted">{when(row.held_at)}</span>
                  </td>
                  <td className="px-4 py-3 text-xs">
                    {row.released_at ? (
                      <>
                        <span className="block">{row.released_by ?? "—"} · {when(row.released_at)}</span>
                        <span className="block break-words text-muted">{row.release_reason}</span>
                      </>
                    ) : <span className="text-muted">Vigente</span>}
                  </td>
                  <td className="px-4 py-3">
                    {row.held && releasing !== row.id ? (
                      <button type="button" onClick={() => { setNotice(null); setReleasing(row.id); }}
                        data-release-for={row.id} aria-label={`Liberar ${row.number}`} className={internalButtonClass}>
                        Liberar
                      </button>
                    ) : null}
                    {row.held && releasing === row.id ? (
                      <ReleaseForm hold={row} onDone={released}
                        onCancel={() => { returnFocus.current = row.id; setReleasing(null); }} />
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
    </div>
  );
}
