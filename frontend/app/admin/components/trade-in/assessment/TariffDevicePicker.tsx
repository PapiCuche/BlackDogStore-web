"use client";

/**
 * TRADE-IN VALUATION PRO · fase 7 — de qué equipo se trata (docs/adr-trade-in-valuation.md §8 punto 4.1 y §8.1).
 *
 * Dos caminos, cada uno con la puerta de su endpoint (la dice el servidor en `context.can`):
 *   · el selector de equipos (`ConfiguratorStep`, el de la caja) sobre la paleta del modelo, con `products.view`:
 *     se elige modelo → capacidad → SIM → región (el color NO cuenta) y `tariff/match/` dice la entrada del
 *     tarifario, o por qué no: `tariff_ambiguous` lista las candidatas para elegir una (nunca se elige en silencio) y
 *     `tariff_missing` dice a quién pedir el precio;
 *   · la búsqueda en el tarifario (`tariff/choices/`, con `sales.tradein.value`): sólo las palabras del equipo, sin
 *     precios.
 */
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import {
  autoFill,
  isColourAttribute,
  optionState,
  pickOption,
  stepsToAsk,
  effectivePick,
  type Picked,
} from "../../../lib/device-configurator";
import { spaceFromPalette } from "../../../lib/device-configurator-palette";
import { fetchAdminCatalogModelPage, fetchModelPalette, type AdminCatalogModel } from "../../../lib/internal-api";
import { TradeInApiError } from "../../../lib/trade-in-api";
import { matchTariff, searchTariffChoices, type TariffChoice } from "../../../lib/trade-in-assessment-api";
import { ConfiguratorStep } from "../../DeviceConfigurator";
import { internalButtonClass } from "../../internal-ui";
import { fieldClass, labelClass } from "../trade-in-ui";

export function choiceWords(choice: TariffChoice): string {
  return [choice.brand, choice.model_name, choice.capacity, choice.sim, choice.region].filter(Boolean).join(" · ");
}

function ChoiceList({ choices, name, chosen, onChoose, legend }: {
  choices: TariffChoice[];
  name: string;
  chosen: TariffChoice | null;
  onChoose: (choice: TariffChoice) => void;
  legend: string;
}) {
  return (
    <fieldset>
      <legend className={labelClass}>{legend}</legend>
      <ul className="mt-1 divide-y divide-bd-border rounded-lg border border-bd-border bg-background">
        {choices.map((choice) => (
          <li key={choice.id}>
            <label className="flex min-h-11 cursor-pointer items-center gap-3 px-3 py-2 text-sm has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-foreground/30">
              <input type="radio" name={name} value={choice.id} checked={chosen?.id === choice.id}
                onChange={() => onChoose(choice)} />
              <span className="break-words">{choiceWords(choice)}</span>
            </label>
          </li>
        ))}
      </ul>
    </fieldset>
  );
}

/** «Buscar en el tarifario»: every word in the device's words, active entries only, no prices. */
export function TariffSearch({ chosen, onChoose }: { chosen: TariffChoice | null; onChoose: (choice: TariffChoice) => void }) {
  const [term, setTerm] = useState("");
  const [results, setResults] = useState<TariffChoice[]>([]);
  const [error, setError] = useState<string | null>(null);
  const searching = term.trim().length >= 2;

  useEffect(() => {
    if (!searching) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      searchTariffChoices({ q: term.trim() })
        .then((data) => { if (!cancelled) { setResults(data.results); setError(null); } })
        .catch((err: unknown) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo buscar."); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [term, searching]);

  const shown = searching ? results : [];
  return (
    <div className="space-y-3">
      <div>
        <label htmlFor="tradein-tariff-search" className={labelClass}>Buscar en el tarifario</label>
        <input id="tradein-tariff-search" type="search" value={term} onChange={(event) => setTerm(event.target.value)}
          placeholder="Marca, modelo o capacidad" autoComplete="off" className={fieldClass} />
      </div>
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
      {searching && !error && shown.length === 0 ? (
        <p className="text-sm text-muted">Ningún equipo activo del tarifario coincide con esa búsqueda.</p>
      ) : null}
      {shown.length ? <ChoiceList choices={shown} name="tradein-search-choice" chosen={chosen} onChoose={onChoose}
        legend="Equipos del tarifario" /> : null}
    </div>
  );
}

type MatchState =
  | { kind: "idle" }
  | { kind: "missing"; message: string }
  | { kind: "ambiguous"; message: string; choices: TariffChoice[] }
  | { kind: "error"; message: string };

/** «Selector de equipos»: the model's palette, without the colour step (the colour never counts, §8.1). */
export function TariffDevicePicker({
  chosen, onChoose, canManageTariff,
}: {
  chosen: TariffChoice | null;
  onChoose: (choice: TariffChoice | null) => void;
  canManageTariff: boolean;
}) {
  const [term, setTerm] = useState("");
  const [models, setModels] = useState<AdminCatalogModel[]>([]);
  const [model, setModel] = useState<AdminCatalogModel | null>(null);
  const [palette, setPalette] = useState<Awaited<ReturnType<typeof fetchModelPalette>> | null>(null);
  const [picked, setPicked] = useState<Picked>({});
  const [match, setMatch] = useState<MatchState>({ kind: "idle" });
  const [error, setError] = useState<string | null>(null);
  const searching = !model && term.trim().length >= 2;

  useEffect(() => {
    if (!searching) return;
    let cancelled = false;
    const timer = window.setTimeout(() => {
      fetchAdminCatalogModelPage({ search: term.trim(), pageSize: 8, page: 1 })
        .then((page) => { if (!cancelled) { setModels(page.results); setError(null); } })
        .catch((err: unknown) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo buscar."); });
    }, 250);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [term, searching]);

  useEffect(() => {
    if (!model) return;
    let cancelled = false;
    fetchModelPalette(model.id)
      .then((answer) => { if (!cancelled) setPalette(answer); })
      .catch((err: unknown) => { if (!cancelled) setError(err instanceof Error ? err.message : "No se pudo leer el modelo."); });
    return () => { cancelled = true; };
  }, [model]);

  /** The palette's steps that count for the tariff: every role but the colour. */
  const space = useMemo(() => {
    if (!palette) return null;
    const full = spaceFromPalette(palette, "used");
    if (!full) return null;
    return { ...full, attributes: full.attributes.filter((attribute) => !isColourAttribute(attribute)) };
  }, [palette]);

  const steps = space ? stepsToAsk(space) : [];
  const complete = Boolean(space) && steps.every((attribute) => picked[attribute.id] !== undefined);

  useEffect(() => {
    if (!space || !model || !complete) return;
    const full = effectivePick(space, picked);
    const word = (role: string) => {
      const attribute = space.attributes.find((a) => a.role === role);
      return attribute?.options.find((option) => option.id === full[attribute.id])?.label ?? "";
    };
    let cancelled = false;
    matchTariff({ product_model: model.id, capacity: word("capacity"), sim: word("sim"), region: word("region") })
      .then((entry) => { if (!cancelled) { setMatch({ kind: "idle" }); onChoose(entry); } })
      .catch(async (err: unknown) => {
        if (cancelled) return;
        onChoose(null);
        if (err instanceof TradeInApiError && err.code === "tariff_ambiguous") {
          const ids = Array.isArray(err.body.entries) ? (err.body.entries as number[]) : [];
          try {
            const data = await searchTariffChoices({ ids });
            if (!cancelled) setMatch({ kind: "ambiguous", message: err.message, choices: data.results });
          } catch {
            if (!cancelled) setMatch({ kind: "ambiguous", message: err.message, choices: [] });
          }
        } else if (err instanceof TradeInApiError && err.code === "tariff_missing") {
          setMatch({ kind: "missing", message: err.message });
        } else {
          setMatch({ kind: "error", message: err instanceof Error ? err.message : "No se pudo buscar el equipo." });
        }
      });
    return () => { cancelled = true; };
    // `onChoose` is the parent's setter: a new identity must not search again.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [space, model, complete, picked]);

  function reset() {
    setModel(null);
    setPalette(null);
    setPicked({});
    setMatch({ kind: "idle" });
    onChoose(null);
  }

  if (!model) {
    return (
      <div className="space-y-3">
        <div>
          <label htmlFor="tradein-model-search" className={labelClass}>Modelo del equipo</label>
          <input id="tradein-model-search" type="search" value={term} onChange={(event) => setTerm(event.target.value)}
            placeholder="Escribe el modelo" autoComplete="off" className={fieldClass} />
        </div>
        {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
        {searching && models.length ? (
          <ul className="divide-y divide-bd-border rounded-lg border border-bd-border bg-background" aria-label="Modelos">
            {models.map((hit) => (
              <li key={hit.id}>
                <button type="button" onClick={() => { setModel(hit); setModels([]); }}
                  className="flex min-h-11 w-full items-center px-3 py-2 text-left text-sm hover:bg-foreground/[0.04] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-foreground/30">
                  {hit.name}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {searching && !error && models.length === 0 ? <p className="text-sm text-muted">Ningún modelo coincide.</p> : null}
      </div>
    );
  }

  return (
    <div role="group" aria-label="Configuración del equipo" className="space-y-4 rounded-lg border border-bd-border bg-background p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-semibold text-foreground">{model.name}</p>
        <button type="button" className={internalButtonClass} onClick={reset}>Cambiar de modelo</button>
      </div>
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
      {palette && !space ? (
        <p className="text-sm text-warning">Este modelo no tiene paleta: búscalo en el tarifario.</p>
      ) : null}
      {space ? steps.map((attribute) => (
        <ConfiguratorStep
          key={attribute.id}
          name={`tradein-config-${attribute.id}`}
          attribute={attribute}
          isChecked={(optionId) => picked[attribute.id] === optionId}
          stateOf={(optionId) => optionState(space, picked, attribute.id, optionId)}
          onToggle={(optionId) => {
            // Whatever was matched belonged to the previous choice: forgotten at once, so an incomplete choice, or a
            // quick submit while the new match is on its way, never opens on the old entry.
            onChoose(null);
            setMatch({ kind: "idle" });
            setPicked(autoFill(space, pickOption(space, picked, attribute.id, optionId)));
          }}
          unavailableText="no existe con lo elegido antes"
        />
      )) : null}
      {space && !complete ? (
        <p className="text-xs text-muted">El color no cambia el precio de recepción: no se pregunta.</p>
      ) : null}
      <div role="status" className="text-sm">
        {chosen && match.kind === "idle" ? <p className="text-success">{`En el tarifario: ${choiceWords(chosen)}`}</p> : null}
        {match.kind === "missing" ? (
          <div className="space-y-1 text-warning">
            <p>{match.message}</p>
            {canManageTariff ? (
              <Link href="/admin/trade-in/tariff" className="underline underline-offset-2">Añadir su precio en el tarifario</Link>
            ) : <p className="text-muted">Pide a quien administra el tarifario que añada su precio.</p>}
          </div>
        ) : null}
        {match.kind === "error" ? <p className="text-danger">{match.message}</p> : null}
      </div>
      {match.kind === "ambiguous" ? (
        <div className="space-y-2">
          <p className="text-sm text-warning">{match.message}</p>
          <ChoiceList choices={match.choices} name="tradein-ambiguous-choice" chosen={chosen} onChoose={onChoose}
            legend="Elige el equipo exacto" />
        </div>
      ) : null}
    </div>
  );
}
