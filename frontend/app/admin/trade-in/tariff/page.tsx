"use client";

/**
 * Parte de pago · Tarifario — TRADE-IN VALUATION PRO, fase 6 (docs/adr-trade-in-valuation.md §8.1).
 *
 * Cuánto paga la empresa por cada equipo usado en buen estado. Valorizar no es comprar: nada de esta pantalla
 * recibe un equipo, paga ni acredita. Abre con `sales.tradein.tariff.view`, como `GET /api/admin/trade-in/tariff/`.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { TariffWorkspace } from "../../components/trade-in/TariffWorkspace";

export default function TradeInTariffPage() {
  return (
    <AccessGuard capability="sales.tradein.tariff.view" legacyRoles={[]}
      deniedMessage="Para ver el tarifario de parte de pago necesitas el permiso «Ver tarifario de parte de pago».">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Tarifario"
              description="Lo que la empresa paga por cada equipo usado en buen estado, antes de las reglas de valorización. Cada precio es una versión: nada se reescribe, y los cambios relevantes esperan aprobación."
            />
            <TariffWorkspace />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
