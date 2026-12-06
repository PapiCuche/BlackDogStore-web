"use client";

/**
 * TRADE-IN V2 · paso 2 · Configuración (docs/adr-trade-in-v2-cotizador.md §6; E1).
 *
 * The device's configuration, drawn with the till's own chips (`ConfiguratorStep`) on the palette of the tariff
 * entry's catalogue model (`GET assessments/<id>/configuration/`): what the tariff's words fix (capacity, SIM,
 * region) is locked; the colour (and anything the tariff does not say) is chosen here and SAVED
 * (`PATCH device_options`), so the step can be left and taken up again. Only combinations that exist can be chosen.
 *
 * The picture is the licence-verified one of THAT model and colour (the counter may face a customer); without one,
 * the neutral «Imagen pendiente» — never another colour's photo. The colour never changes the reception value.
 * An entry without a catalogue model shows its words only.
 */
import { useEffect, useMemo, useState } from "react";
import { ImagePending } from "@/app/components/ImagePending";
import { ProductImage } from "@/app/components/ProductImage";
import { ConfiguratorStep } from "../../DeviceConfigurator";
import { isColourAttribute, matchingCombinations, type ConfiguratorSpace, type Picked } from "../../../lib/device-configurator";
import {
  fetchAssessmentConfiguration,
  searchTariffChoices,
  updateAssessment,
  type Assessment,
  type AssessmentConfiguration,
  type TariffChoice,
} from "../../../lib/trade-in-assessment-api";
import { errorMessage } from "../../../lib/trade-in-api";
import { internalPrimaryButtonClass } from "../../internal-ui";

const ROLES: { key: keyof Omit<TariffChoice, "id">; name: string }[] = [
  { key: "brand", name: "Marca" },
  { key: "model_name", name: "Modelo" },
  { key: "capacity", name: "Capacidad" },
  { key: "sim", name: "SIM" },
  { key: "region", name: "Región" },
];

/** The saved choice and the tariff's fixed options, by attribute. */
function pickedOf(configuration: AssessmentConfiguration): Picked {
  const byOption = new Map<number, number>();
  for (const attribute of configuration.attributes) for (const option of attribute.options) byOption.set(option.id, attribute.id);
  const picked: Picked = {};
  for (const id of configuration.chosen) {
    const attribute = byOption.get(id);
    if (attribute !== undefined) picked[attribute] = id;
  }
  for (const [attribute, option] of Object.entries(configuration.fixed)) picked[Number(attribute)] = option;
  return picked;
}

function WordsOnly({ assessment }: { assessment: Assessment }) {
  const [choice, setChoice] = useState<TariffChoice | null>(null);
  useEffect(() => {
    let cancelled = false;
    searchTariffChoices({ ids: [assessment.tariff_entry] })
      .then((data) => { if (!cancelled) setChoice(data.results[0] ?? null); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [assessment.tariff_entry]);
  if (!choice) return <p className="text-sm text-foreground">{assessment.device}</p>;
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {ROLES.filter((role) => choice[role.key]).map((role, index) => (
        <ConfiguratorStep key={role.key} name={`tradein-config-${role.key}`} disabled
          attribute={{ id: index + 1, name: role.name, role: role.key, kind: "", varies: false,
            options: [{ id: 1, label: String(choice[role.key]), swatch_hex: "" }] }}
          isChecked={() => true} stateOf={() => ({ possible: true })} onToggle={() => undefined} />
      ))}
    </div>
  );
}

export function ConfigurationStep({ assessment, onAssessment, onContinue }: {
  assessment: Assessment;
  onAssessment?: (assessment: Assessment) => void;
  onContinue: () => void;
}) {
  const [configuration, setConfiguration] = useState<AssessmentConfiguration | null>(null);
  const [picked, setPicked] = useState<Picked>({});
  const [failed, setFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const editable = assessment.actions.edit;

  useEffect(() => {
    let cancelled = false;
    fetchAssessmentConfiguration(assessment.id)
      .then((data) => { if (!cancelled) { setConfiguration(data); setPicked(pickedOf(data)); } })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [assessment.id]);

  const space: ConfiguratorSpace | null = useMemo(() => configuration && configuration.attributes.length ? {
    attributes: configuration.attributes.map((attribute) => ({ ...attribute, varies: attribute.options.length > 1,
      options: attribute.options.map((option) => ({ ...option, thumbnail: option.thumbnail })) })),
    combinations: configuration.combinations,
  } : null, [configuration]);

  async function choose(attributeId: number, optionId: number) {
    if (!configuration || !space) return;
    const next = { ...picked, [attributeId]: optionId };
    setPicked(next);
    setSaving(true);
    setError(null);
    try {
      const saved = await updateAssessment(assessment.id, { device_options: Object.values(next) });
      onAssessment?.(saved);
    } catch (err) {
      setPicked(picked);
      setError(errorMessage(err, "No se pudo guardar la configuración."));
    } finally {
      setSaving(false);
    }
  }

  const colour = space?.attributes.find((attribute) => isColourAttribute(attribute)) ?? null;
  const chosenColour = colour ? colour.options.find((option) => option.id === picked[colour.id]) ?? null : null;
  const fixed = new Set(Object.keys(configuration?.fixed ?? {}).map(Number));
  const fixedPicks: Picked = Object.fromEntries(Object.entries(configuration?.fixed ?? {}).map(([k, v]) => [Number(k), v]));

  return (
    <div className="space-y-5">
      {configuration && !space ? <WordsOnly assessment={assessment} /> : null}
      {failed ? <WordsOnly assessment={assessment} /> : null}
      {space ? (
        <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_14rem]">
          <div className="space-y-4">
            {space.attributes.map((attribute) => (
              <ConfiguratorStep key={attribute.id} attribute={attribute} name={`tradein-config-${attribute.id}`}
                disabled={!editable || saving || fixed.has(attribute.id)}
                lockedText={fixed.has(attribute.id) ? "Lo fija el tarifario." : undefined}
                isChecked={(optionId) => picked[attribute.id] === optionId}
                // Possible = some combination of the model holds it with what the tariff fixes (exclusions included).
                stateOf={(optionId) => ({ possible: matchingCombinations(space, { ...fixedPicks, [attribute.id]: optionId }).length > 0 })}
                onToggle={(optionId) => void choose(attribute.id, optionId)} />
            ))}
          </div>
          <figure className="space-y-2">
            <div className="relative aspect-square overflow-hidden rounded-xl border border-bd-border bg-background text-muted"
              data-testid="tradein-config-picture">
              {chosenColour?.thumbnail ? (
                <ProductImage src={chosenColour.thumbnail} alt={`${assessment.device} · ${chosenColour.label}`}
                  sizes="224px" className="object-contain" />
              ) : <ImagePending />}
            </div>
            <figcaption className="text-xs text-muted">{chosenColour ? chosenColour.label : "Elige el color del equipo."}</figcaption>
          </figure>
        </div>
      ) : null}
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}
      <p className="text-xs text-muted">
        El color no cambia el valor de recepción. Para valorizar otra capacidad, SIM o región, empieza una evaluación nueva.
      </p>
      <button type="button" className={internalPrimaryButtonClass} disabled={saving} onClick={onContinue}>Continuar</button>
    </div>
  );
}
