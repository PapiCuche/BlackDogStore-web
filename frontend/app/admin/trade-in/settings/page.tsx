"use client";

/**
 * Parte de pago · Configuración — TRADE-IN VALUATION PRO, fase 6 (docs/adr-trade-in-valuation.md §8.3).
 *
 * La política (aprobación, tolerancia, vigencias, bloqueos, condiciones) y las fuentes de verificación. Abre con
 * cualquier permiso de parte de pago, y cada parte se pide sólo a quien su endpoint le contesta:
 *   · política: `sales.tradein.tariff.view` o `…tariff.approve` (`GET policy/`);
 *   · fuentes: `sales.tradein.tariff.view`, `sales.tradein.view` o `sales.tradein.value` (`GET verification-sources/`).
 * Cambiar cada cosa lo dice el servidor (`can`) y lo vuelve a decidir al guardar.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { TradeInPolicyForm } from "../../components/trade-in/TradeInPolicyForm";
import { VerificationSources } from "../../components/trade-in/VerificationSources";
import type { InternalAccess } from "../../lib/internal-access";
import {
  CAP_TARIFF_APPROVE,
  CAP_TARIFF_VIEW,
  CAP_TRADE_IN_VALUE,
  CAP_TRADE_IN_VIEW,
  TRADE_IN_CAPABILITIES,
} from "../../lib/trade-in-api";

const OTHER_CAPABILITIES = TRADE_IN_CAPABILITIES.filter((code) => code !== CAP_TARIFF_VIEW);

function SettingsScreen({ access }: { access: InternalAccess }) {
  const policy = access.can(CAP_TARIFF_VIEW) || access.can(CAP_TARIFF_APPROVE);
  const sources = access.can(CAP_TARIFF_VIEW) || access.can(CAP_TRADE_IN_VIEW) || access.can(CAP_TRADE_IN_VALUE);
  if (!policy && !sources) {
    return (
      <p className="rounded-xl border border-bd-border bg-surface px-5 py-8 text-sm text-muted">
        Tu cuenta no puede consultar la política ni las fuentes de verificación de parte de pago. Pide a quien
        administra la empresa el permiso «Ver tarifario de parte de pago».
      </p>
    );
  }
  return (
    <div className="space-y-10">
      {policy ? <TradeInPolicyForm /> : null}
      {sources ? <VerificationSources /> : null}
    </div>
  );
}

export default function TradeInSettingsPage() {
  return (
    <AccessGuard capability="sales.tradein.tariff.view" legacyRoles={[]} anyCapabilities={OTHER_CAPABILITIES}>
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Configuración"
              description="La política de la empresa para valorizar equipos usados y las fuentes oficiales donde se verifica su identidad."
            />
            <SettingsScreen access={access} />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
