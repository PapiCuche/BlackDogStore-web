import type { Metadata } from "next";
import { JsonLd } from "../../../components/JsonLd";
import { ModelConfiguratorV4 } from "../../../components/v4/ModelConfiguratorV4";
import { canonical } from "../../../lib/canonical";
import { readCatalogModel, readStorefrontConfig, type ServerModelRead } from "../../../lib/catalog-models-server";
import { markdownToPlainText } from "../../../lib/markdown-lite";
import { siteOrigin } from "../../../lib/site-origin";
import type { StorefrontConfig } from "../../../lib/storefront";
import { designOf } from "../../../lib/storefront-design";
import { breadcrumbJsonLd, modelGroupJsonLd, shareImage, v4ModelPath } from "../../../lib/structured-data";

/**
 * P2 · F1 — the model page in the V4 preview.
 *
 * Same data and same behaviour as `/modelo/<slug>` (V3); only the design
 * differs. Never indexed, whatever the model: the preview is not the shop's
 * public page.
 *
 * P2 · F2 — painted on the SERVER. The model is read here and handed to the
 * configurator as its first data, so the first HTML already has the name, the
 * price and the main photo (LCP). The browser still reads it again: prices and
 * availability move while somebody looks. `generateMetadata` and the page
 * share ONE read per request (`readCatalogModel` is `cache()`d).
 *
 * When the read failed the page is sent without data and the browser tries
 * again, as before F2. When the model does not exist, the first HTML says so.
 *
 * P2 · F5a — while the shop is in V3 (the default) this stays a preview:
 * never indexed, no canonical. When the owner chooses V4, `/modelo/<slug>`
 * redirects here (`proxy.ts`) and this page takes the V3 page's place in
 * search: indexed, with its own absolute canonical, the description as plain
 * text and the photo for link previews — the same metadata as the V3 page.
 *
 * V4-VARIANT-URL — `?variante=<variant slug>` opens the page with that new variant chosen, already in the first
 * HTML (`requestedVariant`); choosing another one rewrites it (`useVariantInUrl`). The canonical stays the model's
 * address without it, and indexing still follows the design switch only.
 *
 * V4-SEO — and, only then, the model as schema.org data (`ProductGroup` with
 * its new variants and their offers; used devices get none) plus its
 * breadcrumb, and an OpenGraph image made absolute from the request host. In
 * V3 mode the preview emits no JSON-LD: a noindex page sends no signals.
 */

type Props = {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ line?: string | string[]; variante?: string | string[] }>;
};

const NOINDEX = { index: false, follow: false } as const;
const INDEX = { index: true, follow: true } as const;

export async function generateMetadata(
  { params, searchParams }: Pick<Props, "params"> & Partial<Pick<Props, "searchParams">>,
): Promise<Metadata> {
  const { slug } = await params;
  const { variante } = (await searchParams) ?? {};
  const [read, config] = await Promise.all([readCatalogModel(slug), readStorefrontConfig()]);
  if (designOf(config.page) !== "v4") {
    if (read.status === "missing") return { title: "Modelo no encontrado", robots: NOINDEX };
    if (read.status === "error") return { title: "Modelo", robots: NOINDEX };
    return { title: read.model.name || "Modelo", robots: NOINDEX };
  }
  // V4 is the shop's design: the same rules as the V3 model page (`app/modelo/[slug]/page.tsx`). `robots` is
  // always written here because the V4 layout says noindex for the preview, and a page inherits it.
  if (read.status === "missing") return { title: "Modelo no encontrado", robots: { index: false, follow: true } };
  // A failed read is not «no such model»: like V3, it does not ask to be dropped from the index.
  if (read.status === "error") return { title: "Modelo", robots: INDEX };
  const { model } = read;
  const name = model.name || "Modelo";
  const summary = markdownToPlainText(model.description, 160);
  const origin = await siteOrigin();
  const alternates = await canonical(v4ModelPath(slug));
  // V4-SEO: a relative photo without `metadataBase` would resolve to localhost — absolute or none. COVER-LICENCE-GATE
  // (review of #489): the same rule as the V3 page (`shareImage`): a verified, non-demo cover, else the shop's logo.
  // Verification of #489: `?variante=` names the variant whose picture a shared link shows, as on the V3 page.
  const image = shareImage(model, typeof variante === "string" ? variante : undefined, origin, config.branding.logo_url);
  return {
    title: name,
    description: summary || `Elige la opción de ${name} que prefieras.`,
    alternates,
    robots: INDEX,
    openGraph: {
      title: name,
      description: summary || undefined,
      ...(alternates?.canonical ? { url: String(alternates.canonical) } : {}),
      ...(image ? { images: [{ url: image }] } : {}),
    },
  };
}

/**
 * V4-SEO — the model and its breadcrumb as JSON-LD, only when the shop's design is V4 (the page is indexed).
 * Review: JSON-LD is an extra. A payload it cannot be built from leaves it out; it never breaks the page.
 */
async function structuredData(read: ServerModelRead, config: StorefrontConfig) {
  if (read.status !== "found" || designOf(config.page) !== "v4") return null;
  try {
    const { model } = read;
    const origin = await siteOrigin();
    return [
      modelGroupJsonLd(model, origin, markdownToPlainText(model.description, 300)),
      breadcrumbJsonLd([
        { name: "Inicio", path: "/v4" },
        { name: "Catálogo", path: "/v4#modelos" },
        { name: model.name, path: v4ModelPath(model.slug) },
      ], origin),
    ].filter((item): item is Record<string, unknown> => item !== null);
  } catch {
    return null;
  }
}

/**
 * V4-VARIANT-URL — `?variante=` only when it is exactly the slug of one of this model's NEW variants (used devices
 * are never variants). What goes on is that variant's own slug from the payload: the request's value is only
 * compared, never rendered or fetched. Anything else — unknown, another model's, repeated, a failed read — is
 * `undefined`: the usual first choice, no error.
 */
function requestedVariant(read: ServerModelRead, value: string | string[] | undefined): string | undefined {
  if (read.status !== "found" || typeof value !== "string" || !value) return undefined;
  return (read.model.variants ?? []).find((variant) => variant.slug === value)?.slug;
}

export default async function ModelPageV4({ params, searchParams }: Props) {
  const { slug } = await params;
  const { line, variante } = await searchParams;
  const [read, config] = await Promise.all([readCatalogModel(slug), readStorefrontConfig()]);
  const initialModel = read.status === "found" ? read.model : read.status === "missing" ? null : undefined;
  const structured = await structuredData(read, config);
  return (
    <>
      <JsonLd data={structured} />
      <ModelConfiguratorV4
        slug={slug}
        initialLine={typeof line === "string" ? line : undefined}
        initialModel={initialModel}
        initialVariant={requestedVariant(read, variante)}
      />
    </>
  );
}
