"use client";

/**
 * Administración › Almacenamiento (MEDIA-OPT-01 · E, docs/adr-media-retention.md §5).
 *
 * What the company's pictures take, what the sold used-device photo policy saved, what it would do now (a
 * simulation: the server writes nothing to answer) and its last pass. `company.manage`, which the server enforces;
 * only the company of the panel.
 */

import { useEffect, useState } from "react";
import { AdminShell } from "../../components/AdminShell";
import { InternalControlGuard, type InternalContext } from "../../components/InternalControlGuard";
import { PageHeader } from "../../components/internal-ui";
import { StorageView } from "../../components/StorageView";
import { fetchStorageReport, type StorageReport } from "../../lib/internal-api";

function StorageContent({ user, ctx }: { user: InternalContext["user"]; ctx: InternalContext }) {
  const companyId = ctx.dashboard?.company?.id ?? null;
  const [report, setReport] = useState<StorageReport | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchStorageReport(companyId)
      .then((data) => { if (!cancelled) setReport(data); })
      .catch((err) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo cargar."); });
    return () => { cancelled = true; };
  }, [companyId]);

  return (
    <AdminShell user={user}>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Administración"
          title="Almacenamiento"
          description="Lo que ocupan las imágenes de la tienda y qué haría la limpieza de fotos de seminuevos vendidos."
        />
        {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
        {!error && report === null ? <p className="text-sm text-muted">Cargando…</p> : null}
        {report ? <StorageView report={report} /> : null}
      </div>
    </AdminShell>
  );
}

export default function StoragePage() {
  return (
    <InternalControlGuard>
      {(ctx) => <StorageContent user={ctx.user} ctx={ctx} />}
    </InternalControlGuard>
  );
}
