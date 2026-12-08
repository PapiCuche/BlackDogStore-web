"use client";

// MEDIA-OPT-01 · E — the figures of Administración › Almacenamiento (docs/adr-media-retention.md §5). Read-only.

import type { StorageReport } from "../lib/internal-api";

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(0)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

const ACTION_LABELS: Record<string, string> = {
  compacted: "compactadas", thumbnail: "miniaturas de historial", purged: "eliminadas",
};

function Stat({ label, value, hint }: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-xl border border-bd-border p-4">
      <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">{label}</p>
      <p className="mt-1 text-xl font-semibold text-foreground">{value}</p>
      {hint ? <p className="mt-1 text-xs text-muted">{hint}</p> : null}
    </div>
  );
}

export function StorageView({ report }: { report: StorageReport }) {
  const { storage, optimised, policy, simulation, last_run: last, recent_errors: errors } = report;
  const evidenceBytes = storage.evidence.service.bytes + storage.evidence.trade_in.bytes;
  const evidenceCount = storage.evidence.service.count + storage.evidence.trade_in.count;
  const term = policy.retention_months
    ? `${Math.max(policy.retention_months, policy.legal_retention_months ?? 0)} meses desde la entrega`
    : "sin plazo: no se elimina nada";
  return (
    <div className="space-y-6">
      <section aria-labelledby="storage-space" className="space-y-3">
        <h2 id="storage-space" className="text-sm font-semibold text-foreground">Espacio</h2>
        <div className="grid gap-3 sm:grid-cols-3">
          <Stat label="Imágenes comerciales" value={formatBytes(storage.commercial.bytes)}
            hint={`${storage.commercial.count} archivo(s) públicos de la tienda`} />
          <Stat label="Evidencias" value={formatBytes(evidenceBytes)}
            hint={`${evidenceCount} foto(s) de servicio técnico y parte de pago; esta política no las toca`} />
          <Stat label="Ahorro conseguido" value={formatBytes(optimised.bytes_saved)}
            hint={`${optimised.photos} foto(s) de seminuevos vendidos optimizadas`} />
        </div>
      </section>

      <section aria-labelledby="storage-policy" className="space-y-2">
        <h2 id="storage-policy" className="text-sm font-semibold text-foreground">Política de fotos de seminuevos vendidos</h2>
        <ul className="list-disc space-y-1 pl-5 text-sm text-muted">
          <li>Compactar tras la venta: {policy.compact_after_sale ? "sí" : "no"}.</li>
          <li>Eliminación: {term}.</li>
          <li>Garantía de seminuevos: {policy.used_warranty_days === null
            ? "sin plazo definido (bloquea la eliminación)" : `${policy.used_warranty_days} días`}.</li>
        </ul>
        <p className="text-xs text-muted">Se cambia en Configuración › Imágenes y Políticas. Las fotos de defecto, las evidencias y los comprobantes nunca se eliminan por esta política.</p>
      </section>

      <section aria-labelledby="storage-simulation" className="space-y-3">
        <h2 id="storage-simulation" className="text-sm font-semibold text-foreground">Simulación: qué haría ahora</h2>
        <div className="grid gap-3 sm:grid-cols-4">
          <Stat label="Compactar" value={String(simulation.compact)} />
          <Stat label="Miniatura" value={String(simulation.thumbnail)} />
          <Stat label="Eliminar" value={String(simulation.purge)} />
          <Stat label="Conservar" value={String(simulation.kept)} />
        </div>
        {simulation.kept_by_reason.length ? (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Fotos que se conservan, por motivo</caption>
              <thead><tr className="text-muted"><th scope="col" className="py-1.5 pr-3 font-medium">Se conserva porque</th>
                <th scope="col" className="py-1.5 font-medium">Fotos</th></tr></thead>
              <tbody>
                {simulation.kept_by_reason.map((row) => (
                  <tr key={row.code} className="border-t border-bd-border">
                    <td className="py-1.5 pr-3">{row.label}</td><td className="py-1.5">{row.count}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </section>

      <section aria-labelledby="storage-last" className="space-y-2">
        <h2 id="storage-last" className="text-sm font-semibold text-foreground">Última ejecución</h2>
        {last ? (
          <p className="text-sm text-muted">
            {new Date(last.started_at).toLocaleString("es-PE")}:{" "}
            {Object.entries(last.done).map(([action, n]) => `${n} ${ACTION_LABELS[action] ?? action}`).join(", ") || "nada que hacer"}
            {`; ${formatBytes(last.bytes_freed)} liberados`}
            {last.errors ? `; ${last.errors} con error` : ""}.
          </p>
        ) : (
          <p className="text-sm text-muted">Todavía no se ha ejecutado.</p>
        )}
        {errors.length ? (
          <ul role="list" aria-label="Errores recientes" className="space-y-1 text-sm text-danger">
            {errors.map((row) => (
              <li key={`${row.at}-${row.photo_id}`}>
                {new Date(row.at).toLocaleString("es-PE")} · foto {row.photo_id}: {row.detail || "error"}
              </li>
            ))}
          </ul>
        ) : null}
      </section>
    </div>
  );
}
