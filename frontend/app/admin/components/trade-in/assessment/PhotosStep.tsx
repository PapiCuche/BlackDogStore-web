"use client";

/**
 * TRADE-IN V2 · PR C — paso 8 · Fotografías (docs/adr-trade-in-v2-cotizador.md §3.4, §6).
 *
 * A placeholder on purpose: the server does not store condition photos yet (private storage, metadata stripped,
 * identifier photos refused until D6 — PR F). Nothing is uploaded here and the controls say so; the step is in the
 * flow so the counter learns where photos will go.
 */
import { internalButtonClass, internalPrimaryButtonClass } from "../../internal-ui";

export function PhotosStep({ onContinue }: { onContinue: () => void }) {
  return (
    <div className="space-y-4">
      <p className="rounded-lg border border-dashed border-bd-border bg-background px-4 py-3 text-sm text-muted" data-photos-placeholder>
        Las fotos del estado del equipo llegarán en una próxima versión. Por ahora no se sube ninguna foto desde aquí.
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled className={internalButtonClass} aria-describedby="tradein-photos-later">Tomar foto</button>
        <button type="button" disabled className={internalButtonClass} aria-describedby="tradein-photos-later">Agregar fotos</button>
      </div>
      <p id="tradein-photos-later" className="text-xs text-muted">No disponible todavía.</p>
      <button type="button" className={internalPrimaryButtonClass} onClick={onContinue}>Continuar</button>
    </div>
  );
}
