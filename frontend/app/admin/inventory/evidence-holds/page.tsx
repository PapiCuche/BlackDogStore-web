"use client";

/**
 * Inventario · Retenciones de fotos de equipos (UNIT-HOLD-01; MEDIA-OPT-01 `UnitEvidenceHold`).
 * Abre sólo con `inventory.units.evidence_hold`, la misma capacidad que pide su lista
 * (`/api/admin/inventory/evidence-holds/`). Retener se hace en la ficha de cada equipo; liberar, allí o aquí.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { UnitEvidenceHoldsScreen } from "../../components/UnitEvidenceHoldsScreen";

export default function UnitEvidenceHoldsPage() {
  return (
    <AccessGuard capability="inventory.units.evidence_hold" legacyRoles={[]}
      deniedMessage="Para ver las retenciones de fotos de equipos necesitas el permiso «Retener fotos de un equipo». Lo concede el MASTER o quien ya lo tenga.">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Inventario"
              title="Retenciones de fotos de equipos"
              description="Mientras un equipo tiene una retención activa (disputa, obligación legal, garantía o decisión administrativa), sus fotos se conservan completas aunque se haya vendido. Para retener, abre la ficha del equipo; para liberar, desde su ficha o desde esta lista."
            />
            {/* The row links to the device only for whoever may open «Equipos seminuevos» (its guard). */}
            <UnitEvidenceHoldsScreen canOpenUnits={access.can("inventory.view", ["inventory", "admin", "superadmin"])} />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
