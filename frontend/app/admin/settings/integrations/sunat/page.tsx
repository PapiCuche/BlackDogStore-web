"use client";

/**
 * Configuración › Integraciones › SUNAT (SUNAT-UNIFY-01) — the one administrative entry for SUNAT.
 *
 * SÓLO EL MASTER, como la consola de Integraciones: el resumen (`/api/admin/fiscal-overview/`), la consola SUNAT y
 * la copia de sus credenciales a una empresa responden 403 a cualquier otra cuenta. Aquí, además, el panel ni se
 * monta para los demás, así que no se hace ninguna petición.
 *
 * La empresa es la elegida en el panel (`ctx.dashboard.company`); cambiarla vuelve a montar el panel entero, de
 * modo que nada de una empresa queda en pantalla bajo el nombre de otra.
 */

import Link from "next/link";
import { AdminShell } from "../../../components/AdminShell";
import { InternalControlGuard, type InternalContext } from "../../../components/InternalControlGuard";
import { PageHeader } from "../../../components/internal-ui";
import { SunatIntegrationPanel } from "./SunatIntegrationPanel";

function SunatIntegrationContent({ ctx }: { ctx: InternalContext }) {
  const isMaster = Boolean(ctx.dashboard?.access.is_platform_admin);
  const companyId = ctx.dashboard?.company?.id ?? null;

  return (
    <AdminShell user={ctx.user} dashboard={ctx.dashboard} onSelectCompany={ctx.selectCompany}>
      <div className="space-y-6">
        <PageHeader
          eyebrow="Configuración · Integraciones"
          title="Integración SUNAT"
          description="Estado, credenciales, series, ambiente, pruebas y activación de la facturación electrónica de la empresa elegida en el panel, en un solo lugar."
        />
        <Link href="/admin/settings/integrations" className="text-sm text-muted underline">Volver a Integraciones</Link>
        {isMaster ? (
          <SunatIntegrationPanel key={companyId ?? "none"} companyId={companyId} />
        ) : (
          <p className="text-sm text-muted">Esta sección no está disponible para tu cuenta.</p>
        )}
      </div>
    </AdminShell>
  );
}

export default function SunatIntegrationPage() {
  return (
    <InternalControlGuard>
      {(ctx) => <SunatIntegrationContent ctx={ctx} />}
    </InternalControlGuard>
  );
}
