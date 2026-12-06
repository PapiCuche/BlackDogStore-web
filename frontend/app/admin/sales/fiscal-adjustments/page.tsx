"use client";

/**
 * FISCAL-ANNUL-01 · PR-3 — «Facturación › Anulaciones y ajustes SUNAT» (docs/adr-fiscal-anulaciones-ajustes.md §9).
 *
 * Se abre con `sales.fiscal.view`, la misma capacidad que la lista y el detalle en el servidor. Pedir, consultar y
 * retirar exigen además `sales.fiscal.annul`, una concesión explícita que ningún rol trae por defecto. Sin puente
 * legacy: la autoridad fiscal es de una empresa.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { AnnulmentsScreen } from "../../components/fiscal-annulments/AnnulmentsScreen";

export default function FiscalAdjustmentsPage() {
  return (
    <AccessGuard
      capability="sales.fiscal.view"
      legacyRoles={[]}
      deniedMessage="Esta sección necesita el permiso «sales.fiscal.view» en tu empresa. Pídelo a quien administra los roles."
    >
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Ventas · Facturación"
              title="Anulaciones y ajustes SUNAT"
              description="Anular o ajustar un comprobante electrónico ya emitido. El sistema decide el mecanismo válido ante SUNAT (comunicación de baja o nota de crédito) o explica por qué no hay una ruta automática. Nada se devuelve, se repone ni se cancela solo."
            />
            <AnnulmentsScreen canAnnul={access.can("sales.fiscal.annul")} />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
