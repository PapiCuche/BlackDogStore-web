"use client";

/**
 * UNIT-HOLD-01 — «Retención de fotos» en la ficha de un equipo (`UnitEvidenceHold`, MEDIA-OPT-01).
 *
 * Mientras el equipo tiene una retención activa, la política de fotos de seminuevos vendidos no compacta ni elimina
 * ninguna de sus fotos. Lo ve quien ve el equipo; retener y liberar sólo se ofrecen cuando el servidor dice
 * `can_manage` (`inventory.units.evidence_hold`, un permiso explícito), y el servidor lo vuelve a comprobar.
 *
 * Sin estado optimista: tras retener o liberar se vuelve a pedir la retención al servidor y se muestra lo que dice.
 * También tras un rechazo (otra persona pudo retener o liberar antes: 409), para no dejar a la vista un formulario
 * que ya no corresponde. Si esa nueva lectura falla, se pide recargar en lugar de anunciar un éxito junto a lo viejo.
 * Vive dentro del formulario de la ficha: por eso no tiene `<form>` propio y sus botones son `type="button"`.
 */
import { useCallback, useEffect, useId, useRef, useState } from "react";

import {
  fetchUnitHolds, placeUnitHold, releaseUnitHold, type UnitHold, type UnitHoldDetail,
} from "../lib/unit-evidence-api";
import { errorMessage } from "../lib/trade-in-api";
import { formatDateTime } from "./InventoryUi";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "./internal-ui";

const STALE = "No se pudo actualizar la retención que se muestra: recarga la página antes de seguir.";

const NO_PERMISSION =
  "Retener o liberar las fotos de un equipo pide el permiso «Retener fotos de un equipo». Lo concede el MASTER o quien ya lo tenga.";

function Placed({ hold }: { hold: UnitHold }) {
  return (
    <p className="text-xs text-muted">
      Retenida por {hold.placed_by ?? "—"} el {formatDateTime(hold.placed_at)}
    </p>
  );
}

export function UnitEvidenceHoldPanel({ unitId }: { unitId: number }) {
  const ids = useId();
  const [detail, setDetail] = useState<UnitHoldDetail | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [kind, setKind] = useState("");
  const [reason, setReason] = useState("");
  const [releasing, setReleasing] = useState(false);
  const [releaseReason, setReleaseReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const releaseButton = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef(false);
  // Only the latest request may write: a late answer (an older reload) is dropped.
  const latest = useRef(0);

  /** Reads the hold again. `false` when that read failed (then the panel says to reload, never shows old data as new). */
  const load = useCallback((after = false): Promise<boolean> => {
    const ticket = ++latest.current;
    return fetchUnitHolds(unitId).then(
      (data) => {
        if (ticket === latest.current) { setDetail(data); setLoadError(null); }
        return true;
      },
      (err: unknown) => {
        if (ticket === latest.current) {
          setLoadError(after ? STALE : errorMessage(err, "No se pudo cargar la retención de fotos."));
          if (after) setDetail(null);
        }
        return false;
      },
    );
  }, [unitId]);

  useEffect(() => { void load(); }, [load]);

  useEffect(() => {
    if (releasing || !returnFocus.current) return;
    returnFocus.current = false;
    releaseButton.current?.focus();
  }, [releasing]);

  async function place() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await placeUnitHold(unitId, { kind, reason });
      setKind("");
      setReason("");
      if (await load(true)) setNotice("Fotos retenidas: no se compactan ni se eliminan mientras dure la retención.");
    } catch (err) {
      setError(errorMessage(err, "No se pudo retener las fotos."));
      await load(true);
    } finally {
      setBusy(false);
    }
  }

  async function release() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await releaseUnitHold(unitId, releaseReason);
      setReleasing(false);
      setReleaseReason("");
      if (await load(true)) setNotice("Retención liberada: las fotos vuelven a seguir la política de la empresa.");
    } catch (err) {
      setError(errorMessage(err, "No se pudo liberar la retención."));
      setReleasing(false);
      await load(true);
    } finally {
      setBusy(false);
    }
  }

  const active = detail?.active ?? null;
  const canManage = detail?.can_manage === true;
  const history = (detail?.results ?? []).filter((row) => row && row.released_at);
  const kinds = detail?.kinds ?? [];
  const placeReady = kind !== "" && reason.trim() !== "" && !busy;
  const errorId = `${ids}-e`;

  return (
    <section aria-labelledby={`${ids}-t`} className="space-y-3 rounded-lg border border-bd-border p-3 sm:p-4">
      <h3 id={`${ids}-t`} className="text-xs font-semibold uppercase tracking-widest text-muted">Retención de fotos</h3>
      <p className="text-xs text-muted">
        Mientras el equipo tiene una retención activa (disputa, obligación legal, garantía o decisión administrativa),
        sus fotos se conservan completas aunque se haya vendido.
      </p>

      {loadError ? <p role="alert" className="text-sm text-danger">{loadError}</p> : null}
      {detail === null && !loadError ? <p className="text-xs text-muted">Cargando la retención…</p> : null}

      {detail ? (
        active ? (
          <div className="space-y-1 rounded-lg border border-warning-border bg-warning-surface p-3 text-sm text-foreground">
            <p className="font-semibold">Retención activa · {active.kind_label}</p>
            <p className="break-words">{active.reason}</p>
            <Placed hold={active} />
          </div>
        ) : (
          <p className="text-sm text-foreground">Sin retención</p>
        )
      ) : null}

      {detail && canManage && !active ? (
        <div role="group" aria-labelledby={`${ids}-pt`} className="grid gap-3 sm:grid-cols-2">
          <p id={`${ids}-pt`} className="sr-only">Retener las fotos de este equipo</p>
          <label className="block text-xs text-muted">
            Tipo de retención
            <select value={kind} disabled={busy} onChange={(e) => setKind(e.target.value)} className={`mt-1.5 ${internalInputClass}`}>
              <option value="">Elige…</option>
              {kinds.map((k) => <option key={k.value} value={k.value}>{k.label}</option>)}
            </select>
          </label>
          <label className="block text-xs text-muted sm:col-span-2">
            Motivo de la retención
            <textarea
              value={reason}
              disabled={busy}
              maxLength={300}
              rows={2}
              required
              onChange={(e) => setReason(e.target.value)}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? errorId : undefined}
              className={`mt-1.5 ${internalInputClass}`}
            />
          </label>
          <div className="sm:col-span-2">
            <button type="button" className={internalPrimaryButtonClass} disabled={!placeReady} onClick={() => void place()}>
              {busy ? "Reteniendo…" : "Retener fotos"}
            </button>
            {!placeReady && !busy ? <p className="mt-1 text-xs text-muted">Elige el tipo y escribe el motivo.</p> : null}
          </div>
        </div>
      ) : null}

      {detail && canManage && active && !releasing ? (
        <button
          ref={releaseButton}
          type="button"
          className={internalButtonClass}
          disabled={busy}
          onClick={() => { setNotice(null); setError(null); setReleasing(true); }}
        >
          Liberar retención
        </button>
      ) : null}

      {detail && canManage && active && releasing ? (
        <div role="group" aria-labelledby={`${ids}-rt`} className="space-y-2 rounded-lg border border-bd-border p-3">
          <p id={`${ids}-rt`} className="text-sm text-foreground">
            ¿Liberar la retención? Las fotos volverán a seguir la política de la empresa y podrían compactarse o
            eliminarse cuando corresponda.
          </p>
          <label className="block text-xs text-muted">
            Motivo de la liberación
            <textarea
              value={releaseReason}
              disabled={busy}
              maxLength={300}
              rows={2}
              required
              autoFocus
              onChange={(e) => setReleaseReason(e.target.value)}
              aria-invalid={error ? true : undefined}
              aria-describedby={error ? errorId : undefined}
              className={`mt-1.5 ${internalInputClass}`}
            />
          </label>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={internalPrimaryButtonClass}
              disabled={busy || releaseReason.trim() === ""}
              onClick={() => void release()}
            >
              {busy ? "Liberando…" : "Confirmar liberación"}
            </button>
            <button
              type="button"
              className={internalButtonClass}
              disabled={busy}
              onClick={() => { returnFocus.current = true; setReleasing(false); setReleaseReason(""); setError(null); }}
            >
              Cancelar
            </button>
          </div>
        </div>
      ) : null}

      {detail && !canManage ? <p className="text-xs text-muted">{NO_PERMISSION}</p> : null}

      {error ? <p id={errorId} role="alert" className="text-sm text-danger">{error}</p> : null}
      {notice ? <p role="status" aria-live="polite" className="text-xs text-success">{notice}</p> : null}

      {history.length > 0 ? (
        <details className="text-xs text-muted">
          <summary className="cursor-pointer">Historial ({history.length})</summary>
          <ul className="mt-2 space-y-2">
            {history.map((row) => (
              <li key={row.id} className="rounded-lg border border-bd-border/60 p-2">
                <p className="text-foreground">{row.kind_label} · <span className="break-words">{row.reason}</span></p>
                <Placed hold={row} />
                <p>
                  Liberada por {row.released_by ?? "—"} el {formatDateTime(row.released_at!)}
                  {row.release_reason ? <> · <span className="break-words">{row.release_reason}</span></> : null}
                </p>
              </li>
            ))}
          </ul>
        </details>
      ) : null}
    </section>
  );
}
