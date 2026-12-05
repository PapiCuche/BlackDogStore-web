"use client";

/**
 * Configuración › Credenciales SUNAT (G6, docs/adr-g6-fiscal-credentials-per-company.md).
 *
 * La Clave SOL y el certificado PROPIOS de la empresa elegida en el panel. Abre con
 * `sales.fiscal.credentials.view` o `.manage` (concesión explícita: al inicio sólo el MASTER),
 * como su endpoint; el servidor vuelve a decidir cada petición y PRODUCCIÓN es sólo del MASTER.
 */

import Link from "next/link";
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { FiscalCredentialsPanel } from "./FiscalCredentialsPanel";

export default function FiscalCredentialsPage() {
  return (
    <AccessGuard
      capability="sales.fiscal.credentials.view" anyCapabilities={["sales.fiscal.credentials.manage"]} legacyRoles={[]}
      deniedMessage="Para ver las credenciales SUNAT de la empresa necesitas el permiso «Ver credenciales SUNAT»."
    >
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Configuración · SUNAT"
              title="Credenciales SUNAT"
              description="La Clave SOL y el certificado con que esta empresa firma y envía sus comprobantes, en BETA y en PRODUCCIÓN. Las claves se escriben y no se vuelven a mostrar."
            />
            <Link href="/admin/settings" className="text-sm text-muted underline">Volver a Configuración</Link>
            {access.isPlatformAdmin ? (
              <p role="note" className="rounded-lg border border-bd-border px-3 py-2 text-sm text-muted">
                Como MASTER tienes todo SUNAT en un solo lugar —credenciales, series, ambiente, pruebas y activación—:{" "}
                <Link href="/admin/settings/integrations/sunat" className="font-medium text-foreground underline">
                  Integración SUNAT
                </Link>
                .
              </p>
            ) : null}
            <FiscalCredentialsPanel />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
