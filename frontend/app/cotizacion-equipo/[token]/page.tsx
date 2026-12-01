import type { Metadata } from "next";

import { TradeInStatusView } from "./TradeInStatusView";

/**
 * TRADE-IN VALUATION PRO · 5c. El QR de una cotización de recepción abre esta página.
 * El token ES la credencial de esa revisión: no se indexa, no entrega su dirección a otro
 * sitio y no lleva medición (`app/lib/analytics/privacy.ts`).
 */
export const metadata: Metadata = {
  title: "Estado de tu cotización",
  robots: { index: false, follow: false, nocache: true },
  referrer: "no-referrer",
};

export default async function TradeInQuoteStatusPage({ params }: { params: Promise<{ token: string }> }) {
  const { token } = await params;
  return <TradeInStatusView token={token} />;
}
