"use client";

/**
 * Parte de pago · Retención de evidencia (owner, 2026-12-07; docs/politica-conservacion-fotos-parte-de-pago.md).
 * Abre sólo con `sales.tradein.evidence_hold`, la misma capacidad que exigen listar, retener y liberar
 * (`/api/admin/trade-in/evidence-holds/`). Sin vista de sólo lectura: los motivos son el registro de un caso.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { EvidenceHoldsScreen } from "../../components/trade-in/evidence/EvidenceHoldsScreen";

export default function TradeInEvidencePage() {
  return (
    <AccessGuard capability="sales.tradein.evidence_hold" legacyRoles={[]}
      deniedMessage="Para retener o liberar evidencia de parte de pago necesitas el permiso «Retener evidencia de parte de pago». Lo concede el MASTER o quien ya lo tenga.">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Retención de evidencia"
              description="Mientras una evaluación tiene la evidencia retenida (equipo recibido, disputa, obligación legal o contractual, o retención administrativa), sus fotos no se purgan ni se retiran, sea cual sea el plazo de conservación."
            />
            <EvidenceHoldsScreen />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
