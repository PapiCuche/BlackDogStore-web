"use client";

/**
 * ¿El comprobante electrónico llegó al cliente? (FISCAL-ANNUL-01 · PR-4, propietario 2026-12-05)
 *
 * IMPRIMIR NO ES ENTREGAR. Que el ticket salió de la impresora lo dice el agente; que llegó a manos del cliente sólo
 * lo ve quien está en el mostrador. Esa entrega es la que cierra la comunicación de baja, así que se confirma aquí,
 * con un toque y sin trabar la venta: «Entregado al cliente» es la opción destacada (la habitual en caja) y
 * «No entregado» queda a la vista. Nada se registra hasta que la persona elige: la falta de una respuesta no es una
 * prueba de nada. NINGÚN BOTÓN TOMA EL FOCO (revisión de #506): el Enter final de un lector de códigos no debe
 * otorgar nada. El servidor sólo lo acepta en ventas de caja y dentro de las 24 horas de la venta.
 */

import { useState } from "react";

import { confirmFiscalDelivery } from "@/app/lib/fiscal";

type Confirm = (orderId: number, delivered: boolean) => Promise<{ delivered: boolean }>;

export function PosDeliveryConfirm({
  orderId, documentNumber, confirm = confirmFiscalDelivery,
}: {
  orderId: number;
  documentNumber: string;
  confirm?: Confirm;
}) {
  const [busy, setBusy] = useState(false);
  const [answer, setAnswer] = useState<boolean | null>(null);
  const [error, setError] = useState<string | null>(null);
  async function choose(delivered: boolean) {
    if (busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await confirm(orderId, delivered);
      setAnswer(result.delivered);
    } catch (err) {
      setError(err instanceof Error ? err.message : "No se pudo registrar la entrega del comprobante.");
    } finally {
      setBusy(false);
    }
  }

  if (answer !== null) {
    return (
      <p role="status" className="rounded-lg border border-bd-border bg-surface-2 px-4 py-3 text-left text-sm text-foreground">
        {answer
          ? `Entrega al cliente registrada: ${documentNumber}.`
          : `Registrado: el comprobante no se entregó (${documentNumber}).`}
      </p>
    );
  }

  return (
    <div className="rounded-lg border border-bd-border px-4 py-3 text-left text-sm">
      <p className="text-foreground">¿Entregaste el comprobante {documentNumber} al cliente?</p>
      {error ? (
        <p role="alert" className="mt-2 text-danger">{error}</p>
      ) : null}
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={() => void choose(true)}
          disabled={busy}
          className="min-h-11 rounded-lg bg-foreground px-4 text-sm font-semibold text-background transition hover:bg-foreground/90 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Entregado al cliente
        </button>
        <button
          type="button"
          onClick={() => void choose(false)}
          disabled={busy}
          className="min-h-11 rounded-lg border border-bd-border px-4 text-sm text-foreground transition hover:bg-surface-2 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 disabled:cursor-not-allowed disabled:opacity-40"
        >
          No entregado
        </button>
      </div>
    </div>
  );
}
