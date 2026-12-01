"use client";

/**
 * Parte de pago · Evaluar un equipo — TRADE-IN VALUATION PRO, fase 7 (docs/adr-trade-in-valuation.md §8 punto 4).
 *
 * La evaluación guiada en cinco pasos. Valorizar no es comprar: nada de esta pantalla recibe un equipo, paga,
 * acredita ni mueve stock. Abre con `sales.tradein.value`, como sus escrituras (`trade_in_assessment_views`); leer
 * lo escrito pide además `sales.tradein.view`, y la pantalla lo dice si falta.
 */
import { AccessGuard } from "../../../components/AccessGuard";
import { AdminShell } from "../../../components/AdminShell";
import { PageHeader } from "../../../components/internal-ui";
import { AssessmentWizard } from "../../../components/trade-in/assessment/AssessmentWizard";

export default function TradeInAssessmentPage() {
  return (
    <AccessGuard capability="sales.tradein.value" legacyRoles={[]}
      deniedMessage="Para evaluar equipos usados necesitas el permiso «Comprobar y valorizar equipos usados».">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Evaluar un equipo"
              description="Identificación, seguridad, checklist, cálculo y cotización de un equipo usado que ofrece un cliente. Valorizar no es comprar: no se recibe el equipo, no se paga ni se acredita."
            />
            <AssessmentWizard />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
