"use client";

/**
 * TRADE-IN V2 · PR C — paso 2 · Configuración (docs/adr-trade-in-v2-cotizador.md §6).
 *
 * The configuration the assessment is valued as: the tariff entry chosen in «Equipo» (brand, model, capacity, SIM,
 * region), drawn with the till's own chips, fixed. Another configuration is another device: a new assessment. The
 * colour never changes the reception value; it is not stored yet (it arrives with the device's options, PR E1).
 */
import { useEffect, useState } from "react";
import { ConfiguratorStep } from "../../DeviceConfigurator";
import { searchTariffChoices, type Assessment, type TariffChoice } from "../../../lib/trade-in-assessment-api";
import { internalPrimaryButtonClass } from "../../internal-ui";

const ROLES: { key: keyof Omit<TariffChoice, "id">; name: string }[] = [
  { key: "brand", name: "Marca" },
  { key: "model_name", name: "Modelo" },
  { key: "capacity", name: "Capacidad" },
  { key: "sim", name: "SIM" },
  { key: "region", name: "Región" },
];

export function ConfigurationStep({ assessment, onContinue }: { assessment: Assessment; onContinue: () => void }) {
  const [choice, setChoice] = useState<TariffChoice | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    let cancelled = false;
    searchTariffChoices({ ids: [assessment.tariff_entry] })
      .then((data) => { if (!cancelled) setChoice(data.results[0] ?? null); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [assessment.tariff_entry]);

  return (
    <div className="space-y-5">
      {choice ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {ROLES.filter((role) => choice[role.key]).map((role, index) => (
            <ConfiguratorStep key={role.key} name={`tradein-config-${role.key}`}
              attribute={{ id: index + 1, name: role.name, role: role.key, kind: "", varies: false,
                options: [{ id: 1, label: String(choice[role.key]), swatch_hex: "" }] }}
              isChecked={() => true} stateOf={() => ({ possible: true })} onToggle={() => undefined} disabled />
          ))}
        </div>
      ) : (
        <p className="text-sm text-foreground">{assessment.device}</p>
      )}
      {failed ? <p className="text-xs text-muted">No se pudo leer el detalle del tarifario; el equipo es el de arriba.</p> : null}
      <p className="text-xs text-muted">
        El color no cambia el valor de recepción. Para valorizar otra configuración, empieza una evaluación nueva.
      </p>
      <button type="button" className={internalPrimaryButtonClass} onClick={onContinue}>Continuar</button>
    </div>
  );
}
