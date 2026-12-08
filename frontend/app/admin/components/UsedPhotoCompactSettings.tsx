"use client";

// MEDIA-OPT-01 · C+D — whether the commercial photos of a used device are compacted once its sale concluded
// (docs/adr-media-retention.md §4). OFF as created: the company turns it on. «Defecto» photos, held devices and
// devices with an open case are never compacted; the nightly pass does it (its own GO in production).
//
// Saved on its own, with only its field. Whether THIS person may change it is
// the server's answer (`canEdit`), and the server checks again on the save.

import { useState } from "react";
import { updateCompanyConfiguration, type CompanyConfiguration } from "../lib/internal-api";
import { internalButtonClass } from "./internal-ui";

type Props = {
  companyId: number | null;
  compact: boolean;
  canEdit: boolean;
  /** Given the configuration the server answered with after a save. */
  onSaved: (config: CompanyConfiguration) => void;
};

export function UsedPhotoCompactSettings({ companyId, compact, canEdit, onSaved }: Props) {
  const [draft, setDraft] = useState(compact);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setSaving(true);
    setSaved(false);
    setError(null);
    try {
      const updated = await updateCompanyConfiguration(companyId, { used_photo_compact_after_sale: draft });
      onSaved(updated);
      setDraft(Boolean(updated.settings.used_photo_compact_after_sale));
      setSaved(true);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo guardar.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="space-y-4">
      <p className="text-xs leading-5 text-muted">
        Cuando la venta de un seminuevo concluye (pagada, entregada y sin devolución abierta), sus fotos comerciales
        pueden guardarse en una copia más liviana de 1600 px. La tienda ya no las publica; quedan para el historial.
      </p>
      <div>
        <label className="inline-flex cursor-pointer select-none items-start gap-2 text-sm text-foreground/85">
          <input
            type="checkbox"
            className="mt-0.5 accent-warning"
            checked={draft}
            disabled={!canEdit || saving}
            onChange={(e) => { setDraft(e.target.checked); setSaved(false); }}
          />
          Compactar las fotos de seminuevos vendidos
        </label>
        <p className="mt-1.5 text-[11px] text-muted">
          Nunca se compactan las fotos de defecto, las de un equipo retenido o con un caso abierto. El plazo de
          eliminación se define en «Imágenes». Configuración › Almacenamiento muestra qué haría antes de hacerlo.
        </p>
      </div>
      {canEdit ? (
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" onClick={() => void save()} disabled={saving} className={internalButtonClass}>
            {saving ? "Guardando…" : "Guardar fotos de seminuevos"}
          </button>
          {saved ? <span role="status" className="text-sm text-muted">Cambios guardados.</span> : null}
        </div>
      ) : null}
      {error ? <p role="alert" className="text-xs text-danger">{error}</p> : null}
    </div>
  );
}
