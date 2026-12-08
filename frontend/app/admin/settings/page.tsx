"use client";

/**
 * Administración → Configuración — Phase 3.
 *
 * The screen where a business stops being described by constants in the code and
 * starts describing itself. What it edits reaches customer emails, receipt PDFs
 * and the public storefront, so two things matter more than the layout:
 *
 *   1. WHAT IT CANNOT REACH. `Company.slug` (routing) and `Company.is_active`
 *      (whether the business may transact) are platform decisions and are not on
 *      this form. They are not hidden — the endpoint behind it cannot write them.
 *
 *   2. ERRORS ARE SHOWN, NEVER SWALLOWED. Field-level messages come back from
 *      the backend and are rendered under the field they belong to: "el color
 *      debe tener el formato #RRGGBB" tells somebody what to fix.
 *
 * Everything saves in ONE request, so a rejected colour cannot leave the company
 * name already changed.
 */

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { AdminShell } from "../components/AdminShell";
import { ImageUploadField } from "../components/ImageUploadField";
import { InternalControlGuard, type InternalContext } from "../components/InternalControlGuard";
import { DashboardSection } from "../components/dashboard-ui";
import { PageHeader, internalButtonClass, internalPrimaryButtonClass } from "../components/internal-ui";
import { SequenceSettings } from "../components/SequenceSettings";
import { OrderReviewSettings } from "../components/OrderReviewSettings";
import { PublicationSettings } from "../components/PublicationSettings";
import { UsedPhotoCompactSettings } from "../components/UsedPhotoCompactSettings";
import { FiscalCopyPanel } from "../components/FiscalCopyPanel";
import { DeviceHoldSettings } from "../components/DeviceHoldSettings";
import { PosCancelSettings } from "../components/PosCancelSettings";
import { SupplierPricingSettings, showsSupplierPricing } from "../components/SupplierPricingSettings";
import { CarrierSettings } from "../components/CarrierSettings";
import { InventoryAISettings } from "../components/InventoryAISettings";
import {
  fetchCompanyConfiguration,
  updateCompanyConfiguration,
  type CompanyConfiguration,
} from "../lib/internal-api";
import { hasCompanyWideScope } from "../lib/branch-authority";

type Draft = Record<string, string>;

const FIELD = (label: string, name: string, extra?: Partial<FieldProps>): FieldProps => ({
  label,
  name,
  ...extra,
});

type FieldProps = {
  label: string;
  name: string;
  type?: "text" | "email" | "url" | "textarea" | "color";
  hint?: string;
  readOnly?: boolean;
  placeholder?: string;
};

const GENERAL: FieldProps[] = [
  FIELD("Nombre comercial", "name", { hint: "Como lo ven tus clientes." }),
  FIELD("Razón social", "legal_name"),
  FIELD("Identificación fiscal (RUC)", "tax_id"),
  FIELD("Zona horaria", "timezone", { placeholder: "America/Lima", hint: "Nombre IANA." }),
  FIELD("Moneda", "currency", {
    readOnly: true,
    hint: "El checkout cobra en la moneda configurada por la plataforma. Cambiarla aquí no cambiaría lo que la pasarela cobra.",
  }),
];

const CONTACT: FieldProps[] = [
  FIELD("Email de contacto", "contact_email", { type: "email" }),
  FIELD("Teléfono", "phone"),
  FIELD("WhatsApp", "whatsapp_number", {
    placeholder: "51987654321",
    hint: "Solo dígitos, con código de país y sin «+».",
  }),
  FIELD("Sitio web", "website_url", { type: "url" }),
  FIELD("Facebook", "facebook_url", { type: "url" }),
  FIELD("Instagram", "instagram_url", { type: "url" }),
  FIELD("Dirección legal", "legal_address"),
  FIELD("Ciudad", "city"),
  FIELD("País (ISO)", "country_code", { placeholder: "PE" }),
];

const BRANDING: FieldProps[] = [
  FIELD("Logo (URL)", "logo_url", { type: "url" }),
  FIELD("Primario", "primary_color", { type: "color" }),
  FIELD("Acento", "accent_color", { type: "color" }),
  FIELD("Fondo", "background_color", { type: "color" }),
  FIELD("Superficie", "surface_color", { type: "color" }),
  FIELD("Texto", "text_color", { type: "color" }),
  FIELD("Bordes", "border_color", { type: "color" }),
];

const POLICIES: FieldProps[] = [
  FIELD("Política de garantía", "warranty_policy_text", {
    type: "textarea",
    hint: "Texto plano. Aparece en los emails y PDFs de tus pedidos.",
  }),
  FIELD("Garantía (URL)", "warranty_policy_url", { type: "url" }),
  // USED-READY-01 — what a used device carries when its own record says nothing. Empty: only the policy text above.
  FIELD("Garantía de seminuevos (días)", "used_warranty_days", {
    placeholder: "Sin número: se muestra la política",
    hint: "Días de garantía de un equipo seminuevo cuando su ficha no indica los suyos. Vacío: la tienda muestra sólo la política de garantía; 0: sin garantía.",
  }),
  FIELD("Términos y condiciones (URL)", "terms_url", { type: "url" }),
  FIELD("Privacidad (URL)", "privacy_url", { type: "url" }),
];

const NOTIFICATIONS: FieldProps[] = [
  FIELD("Email de nuevas ventas", "order_notification_email", {
    type: "email",
    hint: "A dónde llegan los avisos de venta de ESTA empresa. Si está vacío no se envía ninguno — nunca se usa el correo de otra empresa.",
  }),
  // FISCAL-MAIL-COPY — the server sends here, once, each document SUNAT settled (production only).
  FIELD("Correo de copia de comprobantes electrónicos", "fiscal_copy_email", {
    type: "email",
    hint: "Recibe una copia interna de cada comprobante electrónico aceptado por SUNAT (factura, boleta y notas): XML firmado, PDF y constancia (CDR). Facturas y notas salen al aceptarse; las boletas (cuando SUNAT acepta su resumen diario) y los reintentos esperan al envío periódico del servidor, que requiere activación del envío programado. Una sola dirección. Si está vacío no se envía ninguna copia.",
  }),
];

// MEDIA-OPT-01 (D-MED-3) — how this company's public pictures are encoded, inside the platform's bounds.
const IMAGES: FieldProps[] = [
  FIELD("Calidad de las fotos (70–95)", "image_quality", {
    placeholder: "Sin número: 88, la de la plataforma",
    hint: "Calidad JPEG y WebP de las fotos que subes a partir de ahora. Más alta pesa más. No cambia las ya subidas ni las evidencias, y un PNG o un recorte no pierde nada.",
  }),
  FIELD("Lado mayor de las fotos (1200–2400 px)", "image_max_edge", {
    placeholder: "Sin número: 2400 px, el de la plataforma",
    hint: "Una foto más grande se reduce a este tamaño al subirla; una más pequeña nunca se amplía. La tienda sirve a cada pantalla la medida que necesita.",
  }),
  // MEDIA-OPT-01 · C+D — the sold used-device photo policy. Empty: nothing is removed.
  FIELD("Eliminar fotos de seminuevos vendidos a los (meses)", "used_photo_retention_months", {
    placeholder: "Sin número: no se elimina nada",
    hint: "Meses de calendario desde la entrega. Se eliminan las fotos comerciales; la principal queda como miniatura para el historial. Nunca las fotos de defecto, con garantía vigente, retenidas o con un caso abierto. Necesita la garantía de seminuevos en días.",
  }),
  FIELD("Plazo legal o contractual mayor (meses)", "used_photo_legal_retention_months", {
    placeholder: "Sin número: sólo el plazo anterior",
    hint: "Si una norma o un contrato exige conservar más tiempo, escríbelo aquí: prevalece el mayor.",
  }),
];

// No se pinta con el formulario genérico: es una imagen que se sube, no un texto.
const DOCUMENTS: FieldProps[] = [FIELD("Logotipo de los comprobantes", "document_logo_url")];

const ALL_FIELDS = [
  ...GENERAL, ...CONTACT, ...BRANDING, ...POLICIES, ...NOTIFICATIONS, ...IMAGES, ...DOCUMENTS,
];

function draftFrom(config: CompanyConfiguration): Draft {
  const s = config.settings as unknown as Record<string, unknown>;
  const c = config.company as unknown as Record<string, unknown>;
  const draft: Draft = {};
  for (const field of ALL_FIELDS) {
    const source = ["name", "legal_name", "tax_id"].includes(field.name) ? c : s;
    draft[field.name] = String(source[field.name] ?? "");
  }
  return draft;
}

function Field({
  field,
  value,
  error,
  disabled,
  onChange,
}: {
  field: FieldProps;
  value: string;
  error?: string;
  disabled: boolean;
  onChange: (name: string, value: string) => void;
}) {
  const base =
    "w-full rounded-xl border bg-background px-3 py-2.5 text-sm text-foreground outline-none transition focus:border-foreground/25 disabled:cursor-not-allowed disabled:opacity-50";
  const borderClass = error ? "border-danger-border" : "border-bd-border";

  return (
    <div>
      <label
        className="mb-1.5 block text-[11px] font-semibold uppercase tracking-widest text-muted"
        htmlFor={`cfg-${field.name}`}
      >
        {field.label}
      </label>

      {field.type === "textarea" ? (
        <textarea
          id={`cfg-${field.name}`}
          rows={4}
          maxLength={2000}
          className={`${base} ${borderClass}`}
          value={value}
          disabled={disabled || field.readOnly}
          onChange={(e) => onChange(field.name, e.target.value)}
        />
      ) : field.type === "color" ? (
        <div className="flex items-center gap-2">
          <input
            type="color"
            aria-label={field.label}
            className="h-10 w-12 shrink-0 cursor-pointer rounded-xl border border-bd-border bg-background"
            value={/^#[0-9A-Fa-f]{6}$/.test(value) ? value : "#000000"}
            disabled={disabled}
            onChange={(e) => onChange(field.name, e.target.value.toUpperCase())}
          />
          <input
            id={`cfg-${field.name}`}
            className={`${base} ${borderClass} font-mono`}
            value={value}
            placeholder="#RRGGBB"
            disabled={disabled}
            onChange={(e) => onChange(field.name, e.target.value)}
          />
        </div>
      ) : (
        <input
          id={`cfg-${field.name}`}
          type={field.type === "email" ? "email" : field.type === "url" ? "url" : "text"}
          className={`${base} ${borderClass}`}
          value={value}
          placeholder={field.placeholder}
          disabled={disabled || field.readOnly}
          onChange={(e) => onChange(field.name, e.target.value)}
        />
      )}

      {error ? (
        <p className="mt-1.5 text-xs text-danger">{error}</p>
      ) : field.hint ? (
        <p className="mt-1.5 text-[11px] text-muted">{field.hint}</p>
      ) : null}
    </div>
  );
}

function relativeLuminance(hex: string): number | null {
  if (!/^#[0-9A-Fa-f]{6}$/.test(hex)) return null;
  const channels = [1, 3, 5].map((index) => parseInt(hex.slice(index, index + 2), 16) / 255);
  const linear = channels.map((value) =>
    value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrastRatio(a: string, b: string): number | null {
  const l1 = relativeLuminance(a);
  const l2 = relativeLuminance(b);
  if (l1 === null || l2 === null) return null;
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function BrandPreview({ draft, name }: { draft: Draft; name: string }) {
  const hex = (v: string, fallback: string) =>
    /^#[0-9A-Fa-f]{6}$/.test(v) ? v : fallback;
  const bg = hex(draft.background_color, "#0A0A0A");
  const surface = hex(draft.surface_color, "#141414");
  const text = hex(draft.text_color, "#FAFAFA");
  const border = hex(draft.border_color, "#262626");
  const primary = hex(draft.primary_color, "#FFFFFF");
  const accent = hex(draft.accent_color, "#A1A1AA");
  const textContrast = contrastRatio(text, bg);
  const primaryContrast = contrastRatio(primary, bg);
  const contrastChecks = [
    { label: "Texto / fondo", ratio: textContrast, passes: (textContrast ?? 0) >= 4.5 },
    { label: "Botón primario / fondo", ratio: primaryContrast, passes: (primaryContrast ?? 0) >= 4.5 },
  ];

  return (
    <div
      className="rounded-xl border p-5"
      style={{ background: bg, borderColor: border, color: text }}
    >
      <div className="flex items-center gap-3">
        {/^https?:\/\//.test(draft.logo_url) ? (
          /* eslint-disable-next-line @next/next/no-img-element */
          <img src={draft.logo_url} alt="" className="h-8 w-auto object-contain" />
        ) : null}
        <span className="font-display text-lg font-black uppercase tracking-tight">
          {name || "Tu empresa"}
        </span>
      </div>
      <div
        className="mt-4 rounded-lg border p-4"
        style={{ background: surface, borderColor: border }}
      >
        <p className="text-sm">Producto de ejemplo</p>
        <p className="mt-1 text-xs" style={{ color: accent }}>
          Así se verá tu tienda
        </p>
        <span
          className="mt-3 inline-block rounded-lg px-4 py-2 text-xs font-bold uppercase tracking-[0.06em]"
          style={{ background: primary, color: bg }}
        >
          Comprar
        </span>
      </div>

      <div className="mt-4 space-y-2 border-t pt-4" style={{ borderColor: border }}>
        <p className="text-[10px] font-bold uppercase tracking-[0.12em]" style={{ color: text }}>
          Contraste
        </p>
        {contrastChecks.map((check) => (
          <div key={check.label} className="flex items-center justify-between gap-3 text-[11px]">
            <span style={{ color: text }}>{check.label}</span>
            <span style={{ color: check.passes ? text : "#FCA5A5" }}>
              {check.ratio === null ? "Revisa el color" : `${check.ratio.toFixed(1)}:1 · ${check.passes ? "AA" : "Bajo"}`}
            </span>
          </div>
        ))}
        {contrastChecks.some((check) => !check.passes) ? (
          <p className="text-[11px] leading-5" style={{ color: text }}>
            Ajusta la paleta si quieres una lectura más accesible. Esta advertencia no bloquea el guardado.
          </p>
        ) : null}
      </div>
    </div>
  );
}

function SettingsContent({ user, ctx }: { user: InternalContext["user"]; ctx: InternalContext }) {
  const companyId = ctx.dashboard?.company?.id ?? null;
  const [config, setConfig] = useState<CompanyConfiguration | null>(null);
  const [draft, setDraft] = useState<Draft>({});
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const load = useCallback(async () => {
    const data = await fetchCompanyConfiguration(companyId);
    setConfig(data);
    setDraft(draftFrom(data));
    return data;
  }, [companyId]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        await load();
        if (!cancelled) setError(null);
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "No se pudo cargar la configuración.");
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [load]);

  function set(name: string, value: string) {
    setSaved(false);
    setDraft((d) => ({ ...d, [name]: value }));
    setErrors((e) => {
      if (!(name in e)) return e;
      const next = { ...e };
      delete next[name];
      return next;
    });
  }

  async function save() {
    setSaving(true);
    setErrors({});
    setError(null);
    try {
      // `currency` is read-only server-side; sending it would be noise.
      const payload = { ...draft };
      delete payload.currency;
      const updated = await updateCompanyConfiguration(companyId, payload);
      setConfig(updated);
      setDraft(draftFrom(updated));
      setSaved(true);
    } catch (err) {
      const fieldErrors = (err as { fields?: Record<string, string> }).fields;
      if (fieldErrors) setErrors(fieldErrors);
      setError(err instanceof Error ? err.message : "No se pudo guardar.");
    } finally {
      setSaving(false);
    }
  }

  const canManage = config?.can_manage ?? false;
  // WHAT is `can_manage`; WHERE is the branch scope. These settings reach every
  // branch, so editing them needs both (WRITE-SCOPE-01). Reading does not.
  const companyWide = hasCompanyWideScope(ctx.dashboard?.branch_scope);
  const canEdit = canManage && companyWide;
  const disabled = saving || !canEdit;

  const sections: [string, string, FieldProps[]][] = [
    ["General", "Identidad de la empresa.", GENERAL],
    ["Contacto", "Cómo te encuentran tus clientes.", CONTACT],
    ["Branding", "Logo y paleta de la tienda pública.", BRANDING],
    ["Políticas", "Textos y enlaces que aparecen en tus documentos.", POLICIES],
    ["Notificaciones", "Avisos internos de esta empresa.", NOTIFICATIONS],
    ["Imágenes", "Cómo se guardan las fotos que subes a la tienda.", IMAGES],
  ];

  return (
    <AdminShell user={user}>
      <div className="space-y-8">
        <PageHeader
          eyebrow="Administración"
          title="Configuración"
          description={`Identidad, branding y políticas de ${config?.company.name ?? "tu empresa"}. Estos datos aparecen en la tienda, emails y documentos de esta empresa.`}
          actions={
            <Link href="/admin/branches" className={internalButtonClass}>
              Sucursales
            </Link>
          }
        />

        {loading ? <p className="py-10 text-center text-muted">Cargando…</p> : null}

        {error && !Object.keys(errors).length ? (
          <div className="rounded-xl border border-danger-border bg-danger-surface px-5 py-4 text-sm text-danger">
            {error}
          </div>
        ) : null}

        {config && !canManage ? (
          <div className="rounded-lg border border-bd-border bg-surface px-4 py-3">
            <p className="text-sm text-muted">
              Puedes ver esta configuración pero no editarla. Se requiere la
              capacidad <code className="text-foreground/85">company.manage</code>.
            </p>
          </div>
        ) : null}
        {config && canManage && !companyWide ? (
          <div className="rounded-lg border border-bd-border bg-surface px-4 py-3">
            <p className="text-sm text-muted">
              Puedes ver esta configuración pero no editarla: afecta a toda la
              empresa y tu acceso está limitado a algunas sucursales. Sí puedes
              editar la numeración de tus sucursales.
            </p>
          </div>
        ) : null}

        {config && config.status.missing_count > 0 ? (
          <div className="rounded-xl border border-warning-border bg-warning-surface px-5 py-4">
            <p className="text-sm font-medium text-warning">
              Falta configurar {config.status.missing_count} dato(s)
            </p>
            <p className="mt-1 text-xs text-warning">
              {config.status.missing.map((m) => m.label).join(" · ")}
            </p>
          </div>
        ) : null}

        {config ? (
          <>
            <div className="grid gap-6 lg:grid-cols-[1fr_20rem]">
              <div className="space-y-8">
                {sections.map(([title, description, fields]) => (
                  <div key={title} className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                    <DashboardSection title={title} description={description}>
                      <div className="grid gap-4 sm:grid-cols-2">
                        {fields.map((field) => (
                          <div
                            key={field.name}
                            className={field.type === "textarea" ? "sm:col-span-2" : ""}
                          >
                            <Field
                              field={field}
                              value={draft[field.name] ?? ""}
                              error={errors[field.name]}
                              disabled={disabled}
                              onChange={set}
                            />
                          </div>
                        ))}
                      </div>
                    </DashboardSection>
                  </div>
                ))}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Comprobantes"
                    description="El logotipo que llevan tus comprobantes electrónicos."
                  >
                    <ImageUploadField
                      label="Logotipo de los comprobantes"
                      name="document_logo_url"
                      value={draft.document_logo_url ?? ""}
                      companyId={companyId}
                      onChange={set}
                      readOnly={disabled}
                      plain
                      errors={errors.document_logo_url
                        ? { document_logo_url: [errors.document_logo_url] } : undefined}
                      hint="PNG, JPEG o WebP. Se imprime tal cual sobre papel blanco, sin sombra. Cada comprobante conserva el logotipo con el que se emitió, aunque después lo cambies. Guarda los cambios para aplicarlo."
                    />
                  </DashboardSection>
                </div>
                {/* FISCAL-MAIL-COPY — what the internal copies of settled electronic documents are doing.
                    Read-only for company.view; «Reenviar» only where the server says so. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Copias fiscales por correo"
                    description="La copia interna de cada comprobante aceptado por SUNAT, al correo de copia configurado arriba."
                  >
                    <FiscalCopyPanel companyId={companyId} />
                  </DashboardSection>
                </div>
                {/* CLIENT-SEC-01 — the two order-review options. They save on
                    their own, with only their two fields: changing them takes a
                    second capability, and the form above must stay savable by
                    whoever could save it before. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Revisión de pedidos"
                    description="Cuándo un pedido en línea pide una segunda mirada, y si puede salir sin ella."
                  >
                    <OrderReviewSettings
                      companyId={companyId}
                      amount={config.settings.risk_review_amount ?? null}
                      hold={config.settings.hold_orders_pending_review ?? false}
                      canEdit={Boolean(config.can_manage_order_review) && companyWide}
                      onSaved={setConfig}
                    />
                  </DashboardSection>
                </div>
                {/* MEDIA-OPT-01 · C+D — compacting the photos of sold used devices. Its own save. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Fotos de seminuevos vendidos"
                    description="Qué pasa con las fotos de un equipo usado cuando su venta concluye."
                  >
                    <UsedPhotoCompactSettings
                      companyId={companyId}
                      compact={config.settings.used_photo_compact_after_sale ?? false}
                      canEdit={canEdit}
                      onSaved={setConfig}
                    />
                  </DashboardSection>
                </div>
                {/* INVENTORY-UNIFIED-01 — whether publishing in bulk asks for a
                    picture. Its own save, with only its field. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Publicación en e-commerce"
                    description="Qué necesita un producto para publicarse en bloque."
                  >
                    <PublicationSettings
                      companyId={companyId}
                      requiresImage={config.settings.publication_requires_image ?? false}
                      canEdit={canEdit}
                      onSaved={setConfig}
                    />
                  </DashboardSection>
                </div>
                {/* DEVICE-COMMERCE — device holds and web sale on order over
                    stock. Its own save, with only its four fields; the same
                    pair of capabilities as the order review. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Apartados de equipos y venta bajo pedido"
                    description="Cuánto queda apartado un equipo para un comprador, y si en la web se puede pedir al proveedor aunque haya stock."
                  >
                    <DeviceHoldSettings
                      companyId={companyId}
                      cartMinutes={config.settings.device_cart_hold_minutes ?? 15}
                      checkoutMinutes={config.settings.device_checkout_hold_minutes ?? 45}
                      ceilingMinutes={config.settings.device_hold_ceiling_minutes ?? 60}
                      overStock={config.settings.web_on_order_over_stock ?? false}
                      canEdit={Boolean(config.can_manage_order_review) && companyWide}
                      onSaved={setConfig}
                    />
                  </DashboardSection>
                </div>
                {/* FINANCIAL-CLOSURE — how many days a till sale is annulled
                    without a superior. Its own save; the same pair of capabilities. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Anulación de ventas POS"
                    description="Hasta cuántos días después de la venta puede anularla quien cancela pedidos; después, un superior."
                  >
                    <PosCancelSettings
                      companyId={companyId}
                      days={config.settings.pos_cancel_simple_days ?? 7}
                      canEdit={Boolean(config.can_manage_order_review) && companyWide}
                      onSaved={setConfig}
                    />
                  </DashboardSection>
                </div>
                {/* SUPPLY-MARGIN-01 — the margin of the suggested price of a supplier
                    offer. The server sends its two keys only to `costs.view`, so
                    without them there is no section at all. Its own save. */}
                {showsSupplierPricing(config.settings) ? (
                  <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                    <DashboardSection
                      title="Precio sugerido de ofertas de proveedor"
                      description="El margen sobre el costo pactado con el que se propone un precio. Sólo una propuesta: nunca cambia un precio."
                    >
                      <SupplierPricingSettings
                        companyId={companyId}
                        margin={config.settings.supplier_margin_percent ?? null}
                        roundTo={config.settings.supplier_price_round_to ?? null}
                        canEdit={Boolean(config.can_manage_supplier_pricing) && companyWide}
                        onSaved={setConfig}
                      />
                    </DashboardSection>
                  </div>
                ) : null}
                {/* DELIVERY-01 — the company's carriers. Their own endpoint and
                    their own save: nothing of the form above travels with them. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Transportistas"
                    description="Agencias y couriers con los que despacha esta empresa."
                  >
                    <CarrierSettings />
                  </DashboardSection>
                </div>
                {/* INV-SWITCH-01 — Inventario › Inteligencia artificial. Its own
                    endpoint and save; the server asks again on every import. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Inventario · Inteligencia artificial"
                    description="Si las importaciones de inventario pueden usar IA. Apagada por defecto; sin ella todo funciona igual."
                  >
                    <InventoryAISettings />
                  </DashboardSection>
                </div>
                {/* Phase 2E — the counter lives behind its own endpoint, so
                    it saves separately from the fields above. That is the point:
                    an unrelated settings save must not be able to move a
                    document counter. */}
                <div className="rounded-xl border border-bd-border bg-surface p-5 sm:p-6">
                  <DashboardSection
                    title="Numeración interna"
                    description="Cómo se numeran tus notas de venta internas."
                  >
                    <SequenceSettings companyId={companyId} companyWide={companyWide} />
                  </DashboardSection>
                </div>
              </div>

              <div className="space-y-4 lg:sticky lg:top-24 lg:self-start">
                <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                  Vista previa
                </p>
                <BrandPreview draft={draft} name={draft.name ?? ""} />
                <p className="text-[11px] text-muted">
                  Aproximación de la tienda pública. Se guarda solo al confirmar.
                </p>

                <div className="rounded-xl border border-bd-border bg-surface p-5">
                  <p className="text-[11px] font-semibold uppercase tracking-widest text-muted">
                    Sucursal de despacho
                  </p>
                  <p className="mt-2 text-sm text-foreground">
                    {config.fulfillment_branch?.name ?? "Sin configurar"}
                  </p>
                  <p className="mt-1 text-[11px] text-muted">
                    De aquí sale el stock de las ventas online.
                  </p>
                  <Link
                    href="/admin/branches"
                    className="mt-3 inline-flex text-xs font-semibold text-muted underline underline-offset-4 transition hover:text-foreground"
                  >
                    Cambiar en Sucursales
                  </Link>
                </div>
              </div>
            </div>

            {canEdit ? (
              <div className="flex flex-wrap items-center gap-3 border-t border-bd-border pt-6">
                <button
                  type="button"
                  onClick={() => void save()}
                  disabled={saving}
                  className={internalPrimaryButtonClass}
                >
                  {saving ? "Guardando…" : "Guardar configuración"}
                </button>
                {saved ? (
                  <span className="text-sm text-muted">Cambios guardados.</span>
                ) : null}
                {Object.keys(errors).length > 0 ? (
                  <span className="text-sm text-danger">
                    Revisa los campos marcados.
                  </span>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
      </div>
    </AdminShell>
  );
}

export default function SettingsPage() {
  return (
    <InternalControlGuard>
      {(ctx) => <SettingsContent user={ctx.user} ctx={ctx} />}
    </InternalControlGuard>
  );
}
