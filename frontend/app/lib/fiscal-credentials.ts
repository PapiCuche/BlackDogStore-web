/**
 * G6 — the company's own SUNAT credentials (docs/adr-g6-fiscal-credentials-per-company.md).
 *
 * The server decides everything: the company (the one selected in the panel, checked against
 * the caller's access), who may (`sales.fiscal.credentials.*`, production only the master), and
 * every rule. Secrets travel ONE way: they are sent when typed and never come back — a version
 * says only that each secret is configured, when and by whom. This file only carries requests.
 */

import { API_BASE } from "./api";
import { fetchWithAuth } from "./auth";

export type CredentialEnvironment = "beta" | "production";

export type SecretState = { configured: boolean; updated_at?: string; updated_by?: string };

export type CredentialVersion = {
  id: number;
  environment: CredentialEnvironment;
  version: number;
  status: "draft" | "active" | "retired" | "revoked";
  status_label: string;
  ruc: string;
  /** Masked by the server. */
  sol_user: string;
  secrets: Record<"sol_password" | "certificate_p12" | "certificate_password", SecretState>;
  certificate: {
    fingerprint: string;
    not_before: string | null;
    not_after: string | null;
    self_signed: boolean | null;
    ruc_in_subject: boolean | null;
  } | null;
  validated: boolean;
  last_verified_at: string | null;
  last_verified_status: string;
  last_verified_message: string;
  row_version: number;
  created_at: string | null;
  created_by: string;
  activated_at: string | null;
  activated_by: string;
  ended_at: string | null;
  ended_by: string;
  end_reason: string;
};

export type EnvironmentState = {
  environment: CredentialEnvironment;
  label: string;
  active: CredentialVersion | null;
  draft: CredentialVersion | null;
  history: CredentialVersion[];
  activation_word: string;
  revoke_word: string;
  master_only: boolean;
};

export type FiscalCredentialsState = {
  company: { id: number; name: string; has_valid_ruc: boolean };
  switch_enabled: boolean;
  installation_owner: boolean;
  production_allowed: boolean;
  can_manage: boolean;
  can_manage_production: boolean;
  environments: EnvironmentState[];
};

export type DraftBody = {
  sol_user?: string;
  secrets: Partial<Record<"sol_password" | "certificate_p12" | "certificate_password", string | null>>;
  version: number | null;
};

export type VerifyOutcome = { ok: boolean; status: string; message: string; row_version: number };

export class FiscalCredentialsError extends Error {
  readonly status: number;
  readonly fields: Record<string, string>;

  constructor(message: string, status: number, fields: Record<string, string> = {}) {
    super(message);
    this.name = "FiscalCredentialsError";
    this.status = status;
    this.fields = fields;
  }
}

const BASE = `${API_BASE}/admin/fiscal-credentials/`;

/**
 * Writes NAME the company the screen shows. Without it the request would take the company
 * selected in the panel at the moment of the click, which another tab may have changed: the
 * secret typed for one company would land in another.
 */
function forCompany(path: string, companyId: number): string {
  return `${BASE}${path}?company=${encodeURIComponent(String(companyId))}`;
}

async function read<T>(res: Response, fallback: string): Promise<T> {
  if (res.status === 204) return undefined as T;
  const body = (await res.json().catch(() => null)) as Record<string, unknown> | null;
  if (res.ok && body) return body as T;
  const fields: Record<string, string> = {};
  if (body && typeof body.errors === "object" && body.errors) {
    for (const [name, message] of Object.entries(body.errors as Record<string, unknown>)) fields[name] = String(message);
  }
  throw new FiscalCredentialsError(body?.detail ? String(body.detail) : fallback, res.status, fields);
}

/**
 * The state of a company. The first load takes the company selected in the panel (`fetchWithAuth` adds it); every
 * reload afterwards NAMES the company the screen already shows (`companyId`), so another tab that changes the
 * selection never swaps the company under an open screen.
 */
export async function fetchFiscalCredentials(companyId?: number | null): Promise<FiscalCredentialsState> {
  const url = companyId ? `${BASE}?company=${encodeURIComponent(String(companyId))}` : BASE;
  return read(await fetchWithAuth(url), "No se pudieron consultar las credenciales SUNAT.");
}

export async function saveCredentialDraft(
  companyId: number, environment: CredentialEnvironment, body: DraftBody,
): Promise<CredentialVersion> {
  return read(
    await fetchWithAuth(forCompany(`${environment}/draft/`, companyId), { method: "PUT", body: JSON.stringify(body) }),
    "No se pudo guardar el borrador.",
  );
}

/**
 * Every decision names the version on screen by its `id` AND its `row_version`: two rows can share a row_version,
 * and the server answers 409 (nothing done) when the one in force is not the one the person saw.
 */
export type SeenVersion = { id: number; row_version: number };

export async function discardCredentialDraft(
  companyId: number, environment: CredentialEnvironment, seen: SeenVersion,
): Promise<void> {
  return read(
    await fetchWithAuth(
      forCompany(`${environment}/draft/`, companyId),
      { method: "DELETE", body: JSON.stringify({ id: seen.id, version: seen.row_version }) },
    ),
    "No se pudo descartar el borrador.",
  );
}

/** `seen`: the draft on screen; another one is a 409, never checked in its place. */
export async function verifyCredentialDraft(
  companyId: number, environment: CredentialEnvironment, seen: SeenVersion,
): Promise<VerifyOutcome> {
  return read(
    await fetchWithAuth(
      forCompany(`${environment}/verify/`, companyId),
      { method: "POST", body: JSON.stringify({ id: seen.id, version: seen.row_version }) },
    ),
    "No se pudo comprobar el borrador.",
  );
}

export async function activateCredentialDraft(
  companyId: number, environment: CredentialEnvironment, seen: SeenVersion, confirm: string,
): Promise<CredentialVersion> {
  return read(
    await fetchWithAuth(
      forCompany(`${environment}/activate/`, companyId),
      { method: "POST", body: JSON.stringify({ id: seen.id, version: seen.row_version, confirm }) },
    ),
    "No se pudo activar.",
  );
}

/** `seen`: the ACTIVE version on screen; if another one runs now, a 409 and nothing revoked. */
export async function revokeCredential(
  companyId: number, environment: CredentialEnvironment, seen: SeenVersion, confirm: string,
): Promise<CredentialVersion> {
  return read(
    await fetchWithAuth(
      forCompany(`${environment}/revoke/`, companyId),
      { method: "POST", body: JSON.stringify({ id: seen.id, version: seen.row_version, confirm }) },
    ),
    "No se pudo revocar.",
  );
}
