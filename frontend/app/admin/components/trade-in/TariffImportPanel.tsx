"use client";

/**
 * TRADE-IN VALUATION PRO · fase 6 — cargar el tarifario desde Excel (§3.1): primero una vista previa por filas
 * (no escribe nada), después aplicar todo o nada. La plantilla es la propia exportación.
 *
 * Lo que puede salir mal tiene su salida:
 *   · `file_too_large` (413, también el del proxy, sin cuerpo): el archivo no se sube; se dice el límite.
 *   · filas con error: no se ofrece aplicar (el servidor respondería `preview_has_errors`).
 *   · `preview_stale` / `preview_expired` (409): el tarifario cambió o la vista previa caducó; nada se aplicó y la
 *     única salida es subir el archivo otra vez (IMPORT-STALE-01).
 */
import { useId, useRef, useState } from "react";
import {
  APPROVAL_REASON_LABELS,
  MAX_TARIFF_UPLOAD_BYTES,
  TOO_LARGE_MESSAGE,
  applyTariffImport,
  errorMessage,
  formatAmount,
  previewTariffImport,
  type ImportAction,
  type ImportResult,
  type TariffImportBatch,
} from "../../lib/trade-in-api";
import { OutdatedPreviewNotice, outdatedPreview, type OutdatedPreview } from "../ImportWizard";
import { internalButtonClass, internalPrimaryButtonClass } from "../internal-ui";
import { Badge, ErrorNotice, SuccessNotice, fieldClass, labelClass, type BadgeTone } from "./trade-in-ui";

const ACTION: Record<ImportAction, { label: string; tone: BadgeTone }> = {
  create: { label: "Nuevo", tone: "info" },
  update: { label: "Cambio de precio", tone: "warning" },
  unchanged: { label: "Sin cambios", tone: "muted" },
  error: { label: "Error", tone: "danger" },
};

function plural(count: number, one: string, many: string) {
  return `${count} ${count === 1 ? one : many}`;
}

export function resultSentence(result: ImportResult): string {
  const pending = result.pending === 1 ? "1 queda pendiente de aprobación" : `${result.pending} quedan pendientes de aprobación`;
  return `Carga aplicada: ${plural(result.created, "equipo nuevo", "equipos nuevos")}, `
    + `${plural(result.updated, "cambio de precio", "cambios de precio")}; ${pending} y `
    + `${plural(result.approved_by_policy, "aprobado", "aprobados")} por la política de la empresa.`;
}

export function TariffImportPanel({ onApplied }: { onApplied: () => void }) {
  const id = useId();
  const input = useRef<HTMLInputElement | null>(null);
  /** «Subir el archivo otra vez» unmounts nothing it can focus yet: the picker takes focus when it is back. */
  const focusPicker = useRef(false);
  const [file, setFile] = useState<File | null>(null);
  const [batch, setBatch] = useState<TariffImportBatch | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [outdated, setOutdated] = useState<OutdatedPreview | null>(null);
  const [done, setDone] = useState<string | null>(null);

  function reset() {
    setFile(null);
    setBatch(null);
    setError(null);
    setOutdated(null);
    setDone(null);
    if (input.current) {
      input.current.value = "";
      input.current.focus();
    } else {
      focusPicker.current = true;
    }
  }

  async function preview(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setOutdated(null);
    setDone(null);
    setBatch(null);
    if (!file) {
      setError("Elige el archivo .xlsx del tarifario.");
      return;
    }
    if (file.size > MAX_TARIFF_UPLOAD_BYTES) {
      // A courtesy before the upload: the server refuses it the same way (413 `file_too_large`).
      setError(TOO_LARGE_MESSAGE);
      return;
    }
    setBusy(true);
    try {
      setBatch(await previewTariffImport(file));
    } catch (err) {
      setError(errorMessage(err, "No se pudo leer el archivo."));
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
      setFile(null);
      if (input.current) input.current.value = "";
      onApplied();
    } catch (err) {
      const stale = outdatedPreview(err);
      if (stale) setOutdated(stale);
      else setError(errorMessage(err, "No se pudo aplicar la carga."));
    } finally {
      setBusy(false);
    }
  }

  const summary = batch?.summary;
  const writes = summary ? summary.create + summary.update : 0;

  return (
    <section aria-labelledby={`${id}-title`} className="space-y-4 rounded-xl border border-bd-border bg-surface p-4 sm:p-6">
      <div>
        <h2 id={`${id}-title`} className="text-sm font-semibold text-foreground">Importar desde Excel</h2>
        <p className="mt-1 text-xs text-muted">
          Usa como plantilla la exportación del tarifario. Primero se revisa cada fila; nada cambia hasta aplicar, y los
          cambios relevantes quedan pendientes de aprobación. Máximo 960 KB.
        </p>
      </div>

      <SuccessNotice message={done} />
      {outdated ? <OutdatedPreviewNotice outdated={outdated} onUploadAgain={reset} subject="El tarifario" /> : null}

      {!outdated ? (
        <form onSubmit={preview} noValidate className="flex flex-col gap-3 sm:flex-row sm:items-end">
          <div className="min-w-0 flex-1">
            <label htmlFor={`${id}-file`} className={labelClass}>Archivo del tarifario (.xlsx)</label>
            <input
              id={`${id}-file`}
              ref={(element) => {
                input.current = element;
                if (element && focusPicker.current) {
                  focusPicker.current = false;
                  element.focus();
                }
              }}
              type="file"
              accept=".xlsx,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
              onChange={(event) => { setFile(event.target.files?.[0] ?? null); setBatch(null); setError(null); setDone(null); }}
              className={fieldClass}
            />
          </div>
          <button type="submit" disabled={busy} className={internalButtonClass}>Revisar archivo</button>
        </form>
      ) : null}

      <ErrorNotice message={error} />

      {batch && summary && !outdated ? (
        <div className="space-y-3">
          <p className="text-sm text-foreground">
            {batch.original_filename}: {plural(summary.create, "nuevo", "nuevos")}, {plural(summary.update, "cambio", "cambios")},{" "}
            {plural(summary.unchanged, "sin cambios", "sin cambios")}, {plural(summary.error, "con error", "con error")} ·{" "}
            {summary.needs_approval === 1 ? "1 necesita aprobación" : `${summary.needs_approval} necesitan aprobación`}.
          </p>
          <div className="overflow-x-auto rounded-xl border border-bd-border bg-surface">
            <table className="w-full min-w-[760px] text-left text-sm">
              <caption className="sr-only">Vista previa de la carga</caption>
              <thead className="border-b border-bd-border text-[11px] uppercase tracking-widest text-muted">
                <tr>
                  <th scope="col" className="px-3 py-2">Fila</th>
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
                    <td className="px-3 py-2 tabular-nums">{row.row}</td>
                    <td className="px-3 py-2">
                      {row.identity ? (
                        <>
                          <span className="block text-xs text-muted">{row.identity.brand}</span>
                          <span>{row.identity.model_name}</span>
                          <span className="block text-xs text-muted">
                            {[row.identity.capacity, row.identity.sim, row.identity.region].filter(Boolean).join(" · ")}
                          </span>
                        </>
                      ) : "—"}
                    </td>
                    <td className="px-3 py-2"><Badge tone={ACTION[row.action]?.tone}>{ACTION[row.action]?.label ?? row.action}</Badge></td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatAmount(row.terms?.base_reception_value ?? null)}</td>
                    <td className="px-3 py-2 text-right tabular-nums">{formatAmount(row.terms?.max_reception_value ?? null)}</td>
                    <td className="px-3 py-2 text-xs">
                      {row.action === "error" ? <span className="text-danger">{row.error}</span> : null}
                      {(row.reasons ?? []).map((code) => (
                        <span key={code} className="block text-muted">{APPROVAL_REASON_LABELS[code] ?? code}</span>
                      ))}
                      {row.terms && row.terms.valid_from === "" && row.action !== "unchanged" ? (
                        <span className="block text-muted">Vigente desde el día en que se aplique</span>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {summary.error > 0 ? (
            <p className="text-sm text-danger">Corrige las filas con error en el archivo y súbelo otra vez: la carga se aplica entera o no se aplica.</p>
          ) : null}
          <div className="flex flex-wrap gap-2">
            <button type="button" onClick={apply} disabled={busy || summary.error > 0 || writes === 0}
              className={internalPrimaryButtonClass}>Aplicar carga</button>
            <button type="button" onClick={reset} className={internalButtonClass}>Descartar</button>
          </div>
        </div>
      ) : null}
    </section>
  );
}
