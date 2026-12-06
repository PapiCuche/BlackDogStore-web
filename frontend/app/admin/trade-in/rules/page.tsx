"use client";

/**
 * Parte de pago · Reglas de valorización — TRADE-IN VALUATION PRO, fase 6 (docs/adr-trade-in-valuation.md §8.2).
 *
 * Las preguntas de la evaluación y lo que descuenta cada respuesta, en versiones que otra persona aprueba. Abre con
 * `sales.tradein.tariff.view`, como `GET /api/admin/trade-in/rules/…`.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { RulesWorkspace } from "../../components/trade-in/RulesWorkspace";

export default function TradeInRulesPage() {
  return (
    <AccessGuard capability="sales.tradein.tariff.view" legacyRoles={[]}
      deniedMessage="Para ver las reglas de valorización necesitas el permiso «Ver tarifario de parte de pago».">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Reglas de valorización"
              description="Qué se pregunta al evaluar un equipo y cuánto descuenta cada respuesta. Un bloqueo de seguridad nunca es un descuento: deja el equipo no apto para recepción."
            />
            <RulesWorkspace />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
