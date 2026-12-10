"use client";

/**
 * UNIT-HOLD-01 — «Retenciones de fotos de equipos»: las retenciones de fotos de los equipos de la empresa
 * (`/api/admin/inventory/evidence-holds/`). Mientras una está activa, la política de fotos de seminuevos vendidos no
 * compacta ni elimina las fotos de ese equipo. La pantalla entera es de quien tiene `inventory.units.evidence_hold`
 * (su página la guarda con esa capacidad, como el endpoint). Retener se hace en la ficha de cada equipo; liberar, en
 * la ficha o aquí mismo (con motivo y confirmación): así se libera también la de un equipo cuya sucursal se desactivó
 * y que ya no aparece en «Equipos seminuevos». La fila enlaza con la ficha sólo si quien mira puede abrirla
 * (`canOpenUnits`). Nunca se muestra el IMEI completo, sólo sus 4 últimos dígitos. Tras liberar se vuelve a pedir la
 * lista al servidor, también cuando el servidor rechaza la liberación (otra persona ya la liberó).
 */
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import { errorMessage } from "../lib/trade-in-api";
import {
  UNIT_HOLD_STATES, fetchCompanyUnitHolds, releaseUnitHold, unitHoldDeviceName, unitHoldHref,
  type UnitHoldRow, type UnitHoldState,
} from "../lib/unit-evidence-api";
import { formatDateTime } from "./InventoryUi";
import { internalButtonClass, internalPrimaryButtonClass } from "./internal-ui";
import { Badge, ErrorNotice, SuccessNotice, fieldClass, labelClass } from "./trade-in/trade-in-ui";

function ReleaseForm({ row, onDone, onRefused, onCancel }: {
  row: UnitHoldRow; onDone: () => void; onRefused: (message: string) => void; onCancel: () => void;
}) {
  const ids = useId();
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function confirm() {
    setBusy(true);
    try {
      await releaseUnitHold(row.unit.id, reason);
      onDone();
    } catch (err) {
      // The server refused (somebody else may have released it already): say why and let the list re-read it.
      onRefused(errorMessage(err, "No se pudo liberar la retención."));
    }
  }

  return (
    <div className="space-y-2">
      <label htmlFor={`${ids}-r`} className={labelClass}>Motivo de la liberación</label>
      <textarea id={`${ids}-r`} value={reason} onChange={(e) => setReason(e.target.value)} maxLength={300} rows={2}
        className={fieldClass} autoFocus />
      <div className="flex flex-wrap gap-2">
        <button type="button" onClick={confirm} disabled={busy || reason.trim() === ""} className={internalPrimaryButtonClass}>
          Confirmar liberación
        </button>
        <button type="button" onClick={onCancel} disabled={busy} className={internalButtonClass}>Cancelar</button>
      </div>
    </div>
  );
}

export function UnitEvidenceHoldsScreen({ canOpenUnits = false }: {
  /** Whether the caller may open the device's page (`inventory.view`, as «Equipos seminuevos» asks). */
  canOpenUnits?: boolean;
}) {
  const [state, setState] = useState<UnitHoldState>("active");
  const [rows, setRows] = useState<UnitHoldRow[] | null>(null);
  const [count, setCount] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [releasing, setReleasing] = useState<number | null>(null);
  // Only the latest request may write the list: a late answer for another filter is dropped.
  const latest = useRef(0);

  const load = useCallback((next: UnitHoldState) => {
    const ticket = ++latest.current;
    fetchCompanyUnitHolds(next)
      .then((data) => {
        if (ticket !== latest.current) return;
        setRows(data.results);
        setCount(data.count);
        setError(null);
      })
      .catch((err: unknown) => {
        if (ticket === latest.current) setError(errorMessage(err, "No se pudieron cargar las retenciones."));
      });
  }, []);

  useEffect(() => { load(state); }, [load, state]);

  return (
    <div className="space-y-6">
      <div className="w-full sm:w-60">
        <label htmlFor="unit-hold-state" className={labelClass}>Mostrar</label>
        <select id="unit-hold-state" value={state} className={fieldClass}
          onChange={(e) => { setRows(null); setReleasing(null); setNotice(null); setRefusal(null); setState(e.target.value as UnitHoldState); }}>
          {UNIT_HOLD_STATES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </select>
      </div>
      <ErrorNotice message={error} />
      <ErrorNotice message={refusal} />
      <SuccessNotice message={notice} />
      {rows === null && !error ? <p className="text-sm text-muted">Cargando…</p> : null}
      {rows && rows.length === 0 ? <p className="text-sm text-muted">No hay retenciones con ese estado.</p> : null}
      {rows && rows.length > 0 && count > rows.length ? (
        <p className="text-sm text-muted">{`Se muestran ${rows.length} de ${count}.`}</p>
      ) : null}
      {rows && rows.length > 0 ? (
        <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
          <table className="w-full min-w-[760px] text-left text-sm">
            <caption className="sr-only">Retenciones de fotos de equipos</caption>
            <thead className="text-xs uppercase tracking-wide text-muted">
              <tr>
                <th scope="col" className="px-4 py-3">Equipo</th>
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
                    <span className="block break-words font-semibold">{unitHoldDeviceName(row.unit)}</span>
                    <span className="block text-xs text-muted">
                      {row.unit.branch_name}{row.unit.branch_active === false ? " (sucursal desactivada)" : ""} · {row.unit.status_label}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <Badge tone={row.active ? "warning" : "muted"}>{row.kind_label || "—"}</Badge>
                    <p className="mt-1 break-words">{row.reason}</p>
                  </td>
                  <td className="px-4 py-3 text-xs">
                    <span className="block">{row.placed_by ?? "—"}</span>
                    <span className="block text-muted">{formatDateTime(row.placed_at)}</span>
                  </td>
                  <td className="px-4 py-3 text-xs">
                    {row.released_at ? (
                      <>
                        <span className="block">{row.released_by ?? "—"} · {formatDateTime(row.released_at)}</span>
                        <span className="block break-words text-muted">{row.release_reason}</span>
                      </>
                    ) : <span className="text-muted">Vigente</span>}
                  </td>
                  <td className="space-y-2 px-4 py-3">
                    {canOpenUnits ? (
                      <Link href={unitHoldHref(row.unit)} className="block font-semibold text-foreground underline"
                        aria-label={`Abrir el equipo ${unitHoldDeviceName(row.unit)}`}>
                        Ver equipo
                      </Link>
                    ) : null}
                    {row.active && releasing !== row.id ? (
                      <button type="button" className={internalButtonClass}
                        aria-label={`Liberar ${unitHoldDeviceName(row.unit)}`}
                        onClick={() => { setNotice(null); setRefusal(null); setReleasing(row.id); }}>
                        Liberar
                      </button>
                    ) : null}
                    {row.active && releasing === row.id ? (
                      <ReleaseForm row={row} onCancel={() => setReleasing(null)}
                        onDone={() => {
                          setReleasing(null);
                          setRows(null);
                          setNotice(`Retención liberada: ${unitHoldDeviceName(row.unit)}.`);
                          load(state);
                        }}
                        onRefused={(message) => {
                          setReleasing(null);
                          setRows(null);
                          setRefusal(message);
                          load(state);
                        }} />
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
