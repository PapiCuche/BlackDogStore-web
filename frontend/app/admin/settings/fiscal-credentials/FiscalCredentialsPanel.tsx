"use client";

/**
 * G6 — Configuración › Credenciales SUNAT: the company's own SOL credentials and certificate.
 * Every rule is the server's (`backend/store/fiscal_credential_views.py`); this only shows them.
 *
 * Secrets are write-only: the inputs start empty, what is typed is sent once, and the screen
 * only ever learns whether each one is configured. «Probar conexión con SUNAT» is disabled on
 * purpose: nothing in this phase talks to SUNAT.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { internalButtonClass, internalInputClass, internalPrimaryButtonClass } from "../../components/internal-ui";
import {
  FiscalCredentialsError, activateCredentialDraft, discardCredentialDraft, fetchFiscalCredentials,
  revokeCredential, saveCredentialDraft, verifyCredentialDraft,
  type CredentialVersion, type EnvironmentState, type FiscalCredentialsState,
} from "../../../lib/fiscal-credentials";

const SECRET_LABEL: Record<string, string> = {
  sol_password: "Clave SOL",
  certificate_p12: "Certificado (.p12)",
  certificate_password: "Contraseña del certificado",
};

function message(error: unknown): string {
  if (error instanceof FiscalCredentialsError) {
    const fields = Object.values(error.fields);
    return fields.length ? fields.join(" ") : error.message;
  }
  return error instanceof Error ? error.message : "No se pudo completar la acción.";
}

function date(value: string | null): string {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? "—" : parsed.toLocaleDateString("es-PE");
}

/** The file as the base64 a JSON body carries. Read here; it never touches a URL. */
function asBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error("No se pudo leer el archivo."));
    reader.onload = () => resolve(String(reader.result).split(",")[1] ?? "");
    reader.readAsDataURL(file);
  });
}

function VersionSummary({ version }: { version: CredentialVersion }) {
  return (
    <dl className="grid gap-x-4 gap-y-1 text-xs text-muted sm:grid-cols-2">
      <div><dt className="inline">Versión: </dt><dd className="inline text-foreground">{version.version}</dd></div>
      <div><dt className="inline">RUC: </dt><dd className="inline text-foreground">{version.ruc}</dd></div>
      <div><dt className="inline">Usuario SOL: </dt><dd className="inline text-foreground">{version.sol_user}</dd></div>
      <div>
        <dt className="inline">Certificado: </dt>
        <dd className="inline text-foreground">
          {version.certificate
            ? `huella ${version.certificate.fingerprint}…, vence el ${date(version.certificate.not_after)}`
            : "sin cargar"}
        </dd>
      </div>
      {Object.entries(version.secrets).map(([name, state]) => (
        <div key={name}>
          <dt className="inline">{`${SECRET_LABEL[name] ?? name}: `}</dt>
          <dd className="inline text-foreground">
            {state.configured ? `configurado${state.updated_by ? ` por ${state.updated_by}` : ""}` : "no configurado"}
          </dd>
        </div>
      ))}
    </dl>
  );
}

function EnvironmentCard({
  state, data, onChanged,
}: { state: EnvironmentState; data: FiscalCredentialsState; onChanged: () => Promise<void> }) {
  const [solUser, setSolUser] = useState("");
  const [solPassword, setSolPassword] = useState("");
  const [certificate, setCertificate] = useState<File | null>(null);
  const [certificatePassword, setCertificatePassword] = useState("");
  const [noCertificatePassword, setNoCertificatePassword] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const production = state.environment === "production";
  const canWrite = data.can_manage;
  const canDecide = data.can_manage && (!state.master_only || data.can_manage_production);
  const prefix = production ? "PRODUCCIÓN" : "BETA";
  const companyId = data.company.id;

  const run = async (action: () => Promise<string | null>) => {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const done = await action();
      if (done) setNotice(done);
      // The buttons stay busy until the fresh state is in: every write names the row_version it read, and acting on
      // the one before this action would be refused as «changed since you opened it».
      await onChanged();
    } catch (err) {
      setError(message(err));
    } finally {
      setBusy(false);
    }
  };

  const save = () => run(async () => {
    const secrets: Record<string, string | null> = {};
    if (solPassword) secrets.sol_password = solPassword;
    // `null` clears it: a new draft starts from the active version, password included.
    if (noCertificatePassword) secrets.certificate_password = null;
    else if (certificatePassword) secrets.certificate_password = certificatePassword;
    if (certificate) secrets.certificate_p12 = await asBase64(certificate);
    await saveCredentialDraft(companyId, state.environment, {
      ...(solUser.trim() ? { sol_user: solUser.trim() } : {}),
      secrets,
      version: state.draft?.row_version ?? null,
    });
    setSolPassword("");
    setCertificatePassword("");
    setCertificate(null);
    setNoCertificatePassword(false);
    setSolUser("");
    return "Borrador guardado. Compruébalo antes de activarlo.";
  });

  const verify = () => run(async () => {
    if (!state.draft) return null;
    return (await verifyCredentialDraft(companyId, state.environment, state.draft)).message;
  });

  const activate = () => run(async () => {
    if (!state.draft) return null;
    const typed = window.prompt(
      `${production ? "Vas a activar credenciales de PRODUCCIÓN: cada comprobante tendrá validez tributaria. " : ""}`
      + `Escribe ${state.activation_word} para confirmarlo.`,
    );
    if (typed === null) return null;
    await activateCredentialDraft(companyId, state.environment, state.draft, typed.trim());
    return "Credenciales activadas. La versión anterior, si había, quedó reemplazada y sin secretos.";
  });

  const discard = () => run(async () => {
    if (!state.draft) return null;
    await discardCredentialDraft(companyId, state.environment, state.draft);
    return "Borrador descartado.";
  });

  const revoke = () => run(async () => {
    if (!state.active) return null;
    const active = state.active;
    const typed = window.prompt(
      `Revocar deja a la empresa sin estas credenciales y borra sus secretos. Escribe ${state.revoke_word} para confirmarlo.`,
    );
    if (typed === null) return null;
    await revokeCredential(companyId, state.environment, active, typed.trim());
    return "Credenciales revocadas.";
  });

  return (
    <section aria-label={`Credenciales ${prefix}`} className="space-y-4 rounded-xl border border-bd-border p-4">
      <header className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold text-foreground">{prefix}</h2>
        <span className="text-xs text-muted">{state.active ? `Activa · versión ${state.active.version}` : "Sin credenciales activas"}</span>
      </header>
      {production ? (
        <p role="note" className="rounded-lg border border-warning-border bg-warning-surface px-3 py-2 text-xs text-warning">
          PRODUCCIÓN: activarlas o revocarlas es sólo del administrador de la plataforma, con FISCAL_PRODUCTION_ENABLED
          encendido en el servidor. Activarlas no enciende la emisión en producción.
        </p>
      ) : null}

      {state.active ? (
        <div className="space-y-2">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted">En uso</h3>
          <VersionSummary version={state.active} />
          {canDecide ? (
            <button type="button" className={internalButtonClass} disabled={busy} onClick={() => void revoke()}>
              {`Revocar ${prefix}`}
            </button>
          ) : null}
        </div>
      ) : null}

      {state.draft ? (
        <div className="space-y-2">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Borrador</h3>
          <VersionSummary version={state.draft} />
          <p className="text-xs text-muted">
            {state.draft.last_verified_status
              ? `Última comprobación: ${state.draft.last_verified_message}`
              : "Todavía sin comprobar."}
          </p>
        </div>
      ) : null}

      {canWrite ? (
        <form
          aria-label={`Borrador ${prefix}`}
          className="grid gap-3 md:grid-cols-2"
          onSubmit={(event) => { event.preventDefault(); void save(); }}
        >
          <label className="text-xs text-muted">{`Usuario SOL (${prefix})`}
            <input
              className={internalInputClass} value={solUser} autoComplete="off" maxLength={64}
              placeholder={state.draft || state.active ? "Sin cambios" : ""} onChange={(e) => setSolUser(e.target.value)}
            />
          </label>
          <label className="text-xs text-muted">{`Clave SOL (${prefix})`}
            <input
              className={internalInputClass} type="password" value={solPassword} autoComplete="new-password"
              placeholder={state.draft?.secrets.sol_password.configured ? "Configurada · escribe para cambiarla" : ""}
              onChange={(e) => setSolPassword(e.target.value)}
            />
          </label>
          <label className="text-xs text-muted">{`Certificado .p12 (${prefix})`}
            <input
              className={internalInputClass} type="file" accept=".p12,.pfx,application/x-pkcs12"
              onChange={(e) => setCertificate(e.target.files?.[0] ?? null)}
            />
          </label>
          <label className="text-xs text-muted">{`Contraseña del certificado (${prefix})`}
            <input
              className={internalInputClass} type="password" value={certificatePassword} autoComplete="new-password"
              disabled={noCertificatePassword} onChange={(e) => setCertificatePassword(e.target.value)}
            />
          </label>
          <label className="flex items-center gap-2 text-xs text-muted md:col-span-2">
            <input
              type="checkbox" checked={noCertificatePassword}
              onChange={(e) => { setNoCertificatePassword(e.target.checked); setCertificatePassword(""); }}
            />
            {`El certificado no tiene contraseña (${prefix})`}
          </label>
          <div className="flex flex-wrap gap-2 md:col-span-2">
            <button type="submit" className={internalPrimaryButtonClass} disabled={busy}>Guardar borrador</button>
            {state.draft ? (
              <>
                <button type="button" className={internalButtonClass} disabled={busy} onClick={() => void verify()}>
                  Comprobar (sin conectar con SUNAT)
                </button>
                {canDecide ? (
                  <button
                    type="button" className={internalButtonClass} disabled={busy || !state.draft.validated}
                    onClick={() => void activate()}
                  >
                    {`Activar ${prefix}`}
                  </button>
                ) : null}
                {canDecide ? (
                  <button type="button" className={internalButtonClass} disabled={busy} onClick={() => void discard()}>
                    Descartar borrador
                  </button>
                ) : null}
              </>
            ) : null}
            <button
              type="button" className={internalButtonClass} disabled aria-describedby={`no-test-${state.environment}`}
            >
              Probar conexión con SUNAT
            </button>
          </div>
          <p id={`no-test-${state.environment}`} className="text-xs text-muted md:col-span-2">
            La prueba de conexión está deshabilitada: en esta fase no se llama a SUNAT. La Clave SOL la comprueba SUNAT
            con el primer envío.
          </p>
        </form>
      ) : null}

      {notice ? <p role="status" className="text-sm text-foreground">{notice}</p> : null}
      {error ? <p role="alert" className="text-sm text-danger">{error}</p> : null}

      {state.history.length ? (
        <div className="space-y-1">
          <h3 className="text-xs font-medium uppercase tracking-wide text-muted">Historial</h3>
          <ul className="space-y-1 text-xs text-muted">
            {state.history.map((row) => (
              <li key={row.id}>
                {`Versión ${row.version} · ${row.status_label} el ${date(row.ended_at)}${row.ended_by ? ` por ${row.ended_by}` : ""}`
                  + (row.certificate ? ` · certificado ${row.certificate.fingerprint}…` : "")}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </section>
  );
}

/**
 * `companyId`: the company a host screen already shows (Integraciones › SUNAT), named from the first request on.
 * Without it the first load takes the company selected in the panel. `onChanged`: told after every action this
 * panel completed (and reloaded), so a host screen can refresh what it shows about the same versions.
 */
export function FiscalCredentialsPanel({
  companyId = null, onChanged,
}: { companyId?: number | null; onChanged?: () => void } = {}) {
  const [data, setData] = useState<FiscalCredentialsState | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Once loaded, every reload names the company on screen (never whatever the panel selects meanwhile).
  const shown = useRef<number | null>(companyId);
  const load = useCallback(async () => {
    try {
      const next = await fetchFiscalCredentials(shown.current);
      shown.current = next.company.id;
      setData(next);
      setError(null);
    } catch (err) {
      setError(message(err));
    }
  }, []);

  const afterAction = useCallback(async () => {
    await load();
    onChanged?.();
  }, [load, onChanged]);

  useEffect(() => { void load(); }, [load]);

  if (error && !data) return <p role="alert" className="text-sm text-danger">{error}</p>;
  if (!data) return <p className="text-sm text-muted">Cargando…</p>;

  return (
    <div className="space-y-4">
      <p className="text-sm text-muted">{`Empresa: ${data.company.name}`}</p>
      {!data.switch_enabled ? (
        <p role="note" className="rounded-lg border border-bd-border px-3 py-2 text-xs text-muted">
          Esta instalación todavía no usa credenciales por empresa: se emite con las de la instalación, y sólo la empresa
          de su RUC{data.installation_owner ? " (esta empresa)" : ""}. Lo que prepares aquí se usará cuando el operador
          encienda el interruptor, con su GO.
        </p>
      ) : !data.installation_owner ? null : (
        <p role="note" className="rounded-lg border border-bd-border px-3 py-2 text-xs text-muted">
          Sin credenciales propias activas, esta empresa sigue emitiendo con las de la instalación (es la empresa de su RUC).
        </p>
      )}
      {!data.company.has_valid_ruc ? (
        <p role="alert" className="text-sm text-danger">
          La empresa no tiene un RUC válido en su ficha: complétalo en Configuración antes de cargar credenciales.
        </p>
      ) : null}
      {data.environments.map((state) => (
        <EnvironmentCard key={state.environment} state={state} data={data} onChanged={afterAction} />
      ))}
    </div>
  );
}
