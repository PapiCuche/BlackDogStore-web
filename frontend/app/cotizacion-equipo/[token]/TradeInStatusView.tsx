"use client";

/**
 * Lo que ve quien escanea el QR de una cotización de recepción de equipo usado.
 *
 * Dibuja lo que el servidor manda y nada más: la empresa, el número y la revisión, el
 * estado (VENCIDA la deriva el servidor) y la vigencia exacta en la zona de la empresa.
 * Ni un importe, ni el equipo, ni un identificador: un enlace reenviado no los reparte.
 */

import { useCallback, useEffect, useRef, useState } from "react";

import {
  fetchTradeInStatus,
  TradeInStatusError,
  type TradeInPublicStatus,
  type TradeInQuoteStatus,
} from "@/app/lib/trade-in-status";

const TONES: Record<TradeInPublicStatus, string> = {
  valid: "border-success-border bg-success-surface text-success",
  accepted: "border-success-border bg-success-surface text-success",
  expired: "border-warning-border bg-warning-surface text-warning",
  superseded: "border-info-border bg-info-surface text-info",
  declined: "border-bd-border bg-surface text-muted",
};

const MEANINGS: Record<TradeInPublicStatus, string> = {
  valid: "Puedes presentarla en la tienda hasta la fecha y hora indicadas.",
  expired: "Esta cotización venció. Pide en la tienda una nueva evaluación de tu equipo.",
  superseded: "Esta cotización fue reemplazada por una revisión y ya no vale. Consulta su situación en la tienda.",
  accepted: "Aceptaste esta cotización. La tienda hará la verificación final del equipo al recibirlo.",
  declined: "Esta cotización no fue aceptada.",
};

const NOTE =
  "Cotización referencial, sujeta a la verificación final del estado, identidad y procedencia del equipo. "
  + "No es un comprobante de pago ni una constancia de compra.";

type State =
  | { kind: "loading" }
  | { kind: "missing" }
  | { kind: "failed" }
  | { kind: "ready"; data: TradeInQuoteStatus };

function Shell({ children }: { children: React.ReactNode }) {
  return <main className="mx-auto w-full max-w-xl px-4 py-10 sm:py-16">{children}</main>;
}

export function TradeInStatusView({ token }: { token: string }) {
  const [state, setState] = useState<State>({ kind: "loading" });
  // A reply that arrives after the page left (or after another token) is not drawn.
  const live = useRef<string | null>(token);

  const settle = useCallback((result: TradeInQuoteStatus | unknown) => {
    if (result instanceof TradeInStatusError && result.isNotFound) setState({ kind: "missing" });
    else if (result instanceof Error) setState({ kind: "failed" });
    else setState({ kind: "ready", data: result as TradeInQuoteStatus });
  }, []);

  const ask = useCallback((asked: string) => {
    const done = (result: unknown) => { if (live.current === asked) settle(result); };
    fetchTradeInStatus(asked).then(done, done);
  }, [settle]);

  useEffect(() => {
    live.current = token;
    ask(token);
    return () => { live.current = null; };
  }, [token, ask]);

  const retry = () => {
    setState({ kind: "loading" });
    ask(token);
  };

  if (state.kind === "loading") {
    return (
      <Shell>
        <h1 className="sr-only">Estado de tu cotización</h1>
        <p className="text-center text-sm text-muted" role="status">Consultando la cotización…</p>
      </Shell>
    );
  }

  if (state.kind === "missing") {
    return (
      <Shell>
        <div className="text-center">
          <h1 className="text-xl font-semibold text-foreground">Esta cotización no está disponible</h1>
          <p className="mt-3 text-sm text-muted">
            El código puede estar incompleto o la cotización ya no tiene consulta pública. Pide a la tienda que la
            revise con el papel en la mano.
          </p>
        </div>
      </Shell>
    );
  }

  if (state.kind === "failed") {
    return (
      <Shell>
        <div className="text-center">
          <h1 className="sr-only">Estado de tu cotización</h1>
          <p role="alert" className="rounded-xl border border-danger-border bg-danger-surface px-4 py-3 text-sm text-danger">
            No pudimos consultar la cotización. Inténtalo de nuevo en unos minutos.
          </p>
          <button
            type="button"
            onClick={retry}
            className="mt-4 inline-flex min-h-11 items-center rounded-full border border-bd-border px-5 text-sm font-semibold text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
          >
            Volver a intentar
          </button>
        </div>
      </Shell>
    );
  }

  const { company, quote } = state.data;
  const tone = TONES[quote.status] ?? TONES.declined;
  const meaning = MEANINGS[quote.status] ?? "";

  return (
    <Shell>
      <article className="rounded-2xl border border-bd-border bg-surface p-5 sm:p-8">
        <p className="break-words text-xs font-semibold uppercase tracking-wide text-muted">{company.name}</p>
        <p className="mt-4 text-sm text-muted">Cotización de recepción de equipo usado</p>
        <h1 className="mt-1 break-words text-xl font-semibold tracking-tight text-foreground tabular-nums sm:text-3xl">
          {quote.number}
        </h1>
        <p className="mt-4">
          <span className={`inline-flex rounded-full border px-3 py-1 text-sm font-semibold ${tone}`}>
            {quote.status_label}
          </span>
        </p>
        {meaning ? <p className="mt-3 text-sm text-foreground">{meaning}</p> : null}
        <dl className="mt-6 border-t border-bd-border pt-4 text-sm">
          <dt className="text-muted">Válida hasta</dt>
          <dd className="mt-1 text-base font-semibold text-foreground tabular-nums">
            <time dateTime={quote.valid_until}>{quote.valid_until_display}</time>
          </dd>
        </dl>
        <p className="mt-6 text-xs text-muted">{NOTE}</p>
      </article>
    </Shell>
  );
}
