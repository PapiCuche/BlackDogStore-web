"use client";

/**
 * Parte de pago · Cotizaciones de recepción — TRADE-IN VALUATION PRO, fase 7 (docs/adr-trade-in-valuation.md §8
 * punto 5). La lista por estado («Vencida» derivada). Abre con `sales.tradein.view`, como `GET quotes/`.
 */
import { AccessGuard } from "../../components/AccessGuard";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader } from "../../components/internal-ui";
import { TradeInQuotesList } from "../../components/trade-in/quotes/TradeInQuotesList";

export default function TradeInQuotesPage() {
  return (
    <AccessGuard capability="sales.tradein.view" legacyRoles={[]}
      deniedMessage="Para ver las cotizaciones de recepción necesitas el permiso «Ver comprobaciones de parte de pago».">
      {(access) => (
        <AdminShell user={access.user}>
          <div className="space-y-6">
            <PageHeader
              eyebrow="Parte de pago"
              title="Cotizaciones de recepción"
              description="Lo que la empresa ofrece por un equipo usado y hasta cuándo. No es una compra ni un comprobante: aceptar no recibe el equipo ni acredita nada."
            />
            <TradeInQuotesList canValue={access.can("sales.tradein.value")} />
          </div>
        </AdminShell>
      )}
    </AccessGuard>
  );
}
