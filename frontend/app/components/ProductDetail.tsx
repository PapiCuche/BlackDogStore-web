"use client";

import { useEffect, useRef, useState } from "react";
import { DEFAULT_CURRENCY, toItem } from "../lib/analytics/items";
import { track } from "../lib/analytics/service";
import { ImageCreditCaption } from "./ImageCreditCaption";
import { ProductImage } from "./ProductImage";
import Link from "next/link";
import { API_BASE } from "../lib/api";
import { fetchWithAuth } from "../lib/auth";
import { emitCartChange } from "../lib/cart";
import { CartError, SOLD_OUT_LABEL, addProductToCart, onOrderLabel, overStockOffer, type OnOrder } from "../lib/catalog-models";
import { photoLabel } from "../lib/model-configurator";
import { formatMoney } from "../lib/format";
import type { ImageCredit } from "../lib/image-credits";
import { v3ModelPath, v3VariantPath } from "../lib/structured-data";
import { ImagePending } from "./ImagePending";
import { OnOrderOfferPrompt, OverStockOnOrderOption } from "./OnOrderOffer";
import { ProductCard } from "./ProductCard";
import { RichText } from "./RichText";

/** DC3: how many may be asked «bajo pedido» from this page; the server decides what an offer covers. */
const ON_ORDER_MAX_QUANTITY = 10;

type Category = { id: number; name: string; slug: string };

type Product = {
  id: number;
  slug: string;
  name: string;
  description?: string;
  price: number | string;
  inventory: number;
  image_url?: string;
  /** La galería que la tienda subió. `image_url` es su principal. */
  images?: {
    url: string; alt_text: string; is_primary: boolean; width: number; height: number; is_demo?: boolean;
    /** R25 IMAGE-CREDITS-01: its CC BY / CC BY-SA credit, shown under it; null or absent = none needed. */
    credit?: ImageCredit | null;
  }[];
  average_rating?: number | null;
  review_count?: number;
  category?: Category;
  /** DC2: the model this product is one option of (slug), or null. */
  product_model?: string | null;
  condition_line?: "new" | "used";
  sells_by_unit?: boolean;
  /** DC3: sold «bajo pedido» when the shelf is empty; null when no offer covers it. */
  on_order?: OnOrder | null;
  /**
   * IMG-GATE-01 — a device variant only: the server sends just the pictures the shop may show (its own verified ones,
   * else its colour's verified finish); none → «Imagen pendiente», never another colour's photo. Absent otherwise.
   */
  image_pending?: boolean;
  /** Review of #408: the picture is a demo resource — shown and said («Imagen referencial»). */
  image_is_demo?: boolean;
};

/**
 * IMG-GATE-01 — where a device variant's options live: a NEW variant opens chosen on its model's page
 * (`/modelo/<model>?variante=<variant>`); a used one, on the page's used line. Null for a product without a
 * published model.
 */
export function modelPageHref(product: Pick<Product, "slug" | "product_model" | "condition_line">): string | null {
  if (!product.product_model) return null;
  return product.condition_line === "used"
    ? `${v3ModelPath(product.product_model)}?line=used`
    : v3VariantPath(product.product_model, product.slug);
}

type Review = {
  id: number;
  author_name: string;
  rating: number;
  comment: string;
  created_at: string;
};

function StarDisplay({ rating, size = "sm" }: { rating: number; size?: "sm" | "md" | "lg" }) {
  const sizeClass = size === "lg" ? "text-xl" : size === "md" ? "text-base" : "text-sm";
  return (
    <span className={`${sizeClass} tracking-tight`} aria-label={`${rating} de 5 estrellas`}>
      {[1, 2, 3, 4, 5].map((n) => (
        <span key={n} className={n <= rating ? "text-foreground" : "text-muted/35"} aria-hidden="true">★</span>
      ))}
    </span>
  );
}

function StarPicker({ rating, onChange, labelledBy }: { rating: number; onChange: (rating: number) => void; labelledBy?: string }) {
  const [hover, setHover] = useState(0);
  return (
    <div className="flex gap-1" role="group" aria-label={labelledBy ? undefined : "Calificación"} aria-labelledby={labelledBy}>
      {[1, 2, 3, 4, 5].map((n) => (
        <button
          key={n}
          type="button"
          onMouseEnter={() => setHover(n)}
          onMouseLeave={() => setHover(0)}
          onFocus={() => setHover(n)}
          onBlur={() => setHover(0)}
          onClick={() => onChange(n)}
          className="rounded-md px-0.5 text-2xl leading-none transition"
          aria-label={`${n} estrella${n === 1 ? "" : "s"}`}
          aria-pressed={rating === n}
        >
          <span className={(hover || rating) >= n ? "text-foreground" : "text-muted/35"} aria-hidden="true">★</span>
        </button>
      ))}
    </div>
  );
}

export default function ProductDetail({ product }: { product: Product }) {
  const [quantity, setQuantity] = useState(1);
  // La galería que la tienda subió; sin ella, la dirección de siempre.
  const gallery: NonNullable<Product["images"]> = product.images?.length
    ? product.images
    : product.image_url
      ? [{ url: product.image_url, alt_text: "", is_primary: true, width: 0, height: 0, is_demo: product.image_is_demo }]
      : [];
  const [selected, setSelected] = useState(() => Math.max(0, gallery.findIndex((image) => image.is_primary)));
  const shown = gallery[selected] ?? gallery[0] ?? null;
  // IMG-GATE-01: a device variant without a picture the shop may show is «Imagen pendiente», as on its model page.
  const pending = !shown && (product.image_pending === true || Boolean(product.product_model));
  const optionsHref = modelPageHref(product);
  // Review of #408: a demo resource or a picture the shop did not upload is said, as on the model page.
  const shownLabel = shown ? photoLabel(shown.url, "catalog", Boolean(shown.is_demo)) : null;
  const [status, setStatus] = useState<string | null>(null);
  const [statusType, setStatusType] = useState<"success" | "error">("success");
  const [loading, setLoading] = useState(false);

  const [reviews, setReviews] = useState<Review[]>([]);
  const [reviewRating, setReviewRating] = useState(5);
  const [reviewError, setReviewError] = useState<string | null>(null);
  const [reviewComment, setReviewComment] = useState("");
  const [reviewSubmitting, setReviewSubmitting] = useState(false);
  const [reviewSuccess, setReviewSuccess] = useState(false);

  const [relatedProducts, setRelatedProducts] = useState<Product[]>([]);

  useEffect(() => {
    void fetchReviews();
    if (product.category) {
      fetch(`${API_BASE}/products/?category=${product.category.slug}`)
        .then((response) => response.json())
        .then((data) => {
          if (Array.isArray(data)) {
            setRelatedProducts(
              data.filter((candidate: Product) => candidate.id !== product.id).slice(0, 3),
            );
          }
        })
        .catch(() => {
          // Related products are optional; the main product remains usable.
        });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [product.id, product.category?.slug]);

  const viewedProduct = useRef<number | string | null>(null);
  useEffect(() => {
    // Once per product shown. The ref is what makes it once: an effect can run
    // again for the same product (a remount, React's development double-run)
    // and that is not a second look at it.
    if (viewedProduct.current === product.id) return;
    viewedProduct.current = product.id;
    track({ name: "VIEW_ITEM", item: toItem(product), currency: DEFAULT_CURRENCY, value: Number(product.price) });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [product.id]);

  async function fetchReviews() {
    try {
      const res = await fetch(`${API_BASE}/reviews/?product=${product.id}`);
      if (res.ok) setReviews(await res.json());
    } catch {
      // Reviews are secondary content; product purchase remains available.
    }
  }

  // DC3: the offer the server proposed when the shelf fell short of the quantity.
  const [offer, setOffer] = useState<OnOrder | null>(null);

  async function handleAddToCart(onOrder = false) {
    setStatus(null);
    setOffer(null);
    setLoading(true);
    try {
      // Con `fetchWithAuth` (dentro de `addProductToCart`): el carrito es de la
      // sesión del navegador, pero la cookie de acceso viaja sola y con ella el
      // servidor exige el token CSRF.
      await addProductToCart(product.id, quantity, { onOrder });
      const unitPrice = onOrder ? Number(product.on_order?.price ?? offer?.price ?? product.price) : Number(product.price);
      setStatusType("success");
      setStatus(onOrder ? "Agregado al carrito bajo pedido." : "Producto agregado al carrito.");
      emitCartChange();
      track({
        name: "ADD_TO_CART", item: toItem({ ...product, price: unitPrice }, quantity), currency: DEFAULT_CURRENCY,
        value: Math.round(unitPrice * quantity * 100) / 100,
      });
    } catch (error: unknown) {
      if (error instanceof CartError && error.code === "on_order_available" && error.onOrder) {
        // Not an error to the buyer: a choice. They decide whether to wait.
        setOffer(error.onOrder);
        return;
      }
      setStatusType("error");
      setStatus(error instanceof Error ? error.message : "Error al agregar.");
    } finally {
      setLoading(false);
    }
  }

  async function handleReviewSubmit(event: React.FormEvent) {
    event.preventDefault();
    setReviewSubmitting(true);
    setReviewError(null);
    try {
      const res = await fetchWithAuth(`${API_BASE}/reviews/`, {
        method: "POST",
        body: JSON.stringify({
          product: product.id,
          rating: reviewRating,
          comment: reviewComment,
        }),
      });
      if (res.ok) {
        setReviewSuccess(true);
        setReviewComment("");
        setReviewRating(5);
        await fetchReviews();
      } else if (res.status === 401 || res.status === 403) {
        setReviewError("Inicia sesión para publicar una reseña.");
      } else {
        setReviewError("No se pudo publicar la reseña.");
      }
    } catch {
      setReviewError("No se pudo publicar la reseña.");
    } finally {
      setReviewSubmitting(false);
    }
  }

  const inStock = product.inventory > 0;
  const lowStock = product.inventory > 0 && product.inventory <= 3;
  // DC3: no shelf, but an offer covers it — sold «bajo pedido», at the offer's price.
  const onOrder = !inStock && product.on_order ? product.on_order : null;
  // Owner's decision: with stock, the company may let the buyer ask the supplier anyway — an extra choice, never the default.
  const overStock = inStock ? overStockOffer(product.on_order) : null;
  const purchasable = inStock || onOrder !== null;
  const maxQuantity = inStock ? product.inventory : onOrder ? ON_ORDER_MAX_QUANTITY : 1;

  return (
    <div className="min-h-screen bg-background text-foreground">
      <div className="mx-auto max-w-7xl px-6 py-10 lg:px-8 lg:py-14">
        <nav className="mb-8 flex flex-wrap items-center gap-2 text-xs font-medium text-muted" aria-label="Ruta del producto">
          <Link href="/" className="transition hover:text-foreground">Inicio</Link>
          <span aria-hidden="true">/</span>
          <Link href="/product" className="transition hover:text-foreground">Catálogo</Link>
          {product.category ? (
            <>
              <span aria-hidden="true">/</span>
              <Link href={`/product?category=${product.category.slug}`} className="transition hover:text-foreground">
                {product.category.name}
              </Link>
            </>
          ) : null}
          <span aria-hidden="true">/</span>
          <span className="text-foreground/80">{product.name}</span>
        </nav>

        <div className="grid gap-10 lg:grid-cols-[1.15fr_0.85fr] lg:gap-14">
          <div className="min-w-0">
          <div className="relative overflow-hidden rounded-[1.75rem] border border-bd-border bg-surface">
            {shown ? (
              <div data-testid="product-main-image" className="relative aspect-[4/3] min-h-80 lg:min-h-[520px]">
                <ProductImage
                  key={shown.url}
                  src={shown.url}
                  alt={shown.alt_text || product.name}
                  className="object-contain p-6 sm:p-10"
                  sizes="(max-width: 1024px) 100vw, 58vw"
                  priority
                  // PERF-LCP: la foto principal es el LCP de la ficha.
                  fetchPriority="high"
                />
                {shownLabel ? (
                  <span data-testid="product-image-label" className="absolute bottom-3 left-3 rounded-full border border-bd-border bg-background/90 px-2.5 py-1 text-[10px] font-semibold uppercase tracking-wider text-muted">
                    {shownLabel}
                  </span>
                ) : null}
              </div>
            ) : pending ? (
              <div className="relative aspect-[4/3] min-h-80 text-muted lg:min-h-[520px]">
                <ImagePending />
              </div>
            ) : (
              <div className="flex aspect-[4/3] min-h-80 items-center justify-center lg:min-h-[520px]">
                <div className="flex h-28 w-28 items-center justify-center rounded-full border border-bd-border text-5xl font-black text-foreground/[0.10]" aria-hidden="true">
                  {product.name.trim().charAt(0).toUpperCase() || "·"}
                </div>
              </div>
            )}
          </div>
          {/* R25 IMAGE-CREDITS-01: the credit of the photo on show, under its box. */}
          {shown ? <ImageCreditCaption credit={shown.credit} className="mt-2" /> : null}
          {gallery.length > 1 ? (
            <div role="group" aria-label="Imágenes del producto" className="mt-3 flex gap-2 overflow-x-auto pb-1">
              {gallery.map((image, index) => (
                <button
                  key={image.url}
                  type="button"
                  aria-label={`Ver imagen ${index + 1} de ${gallery.length}`}
                  aria-pressed={index === selected}
                  onClick={() => setSelected(index)}
                  className={`relative h-20 w-20 shrink-0 overflow-hidden rounded-xl border bg-surface transition-colors ${
                    index === selected ? "border-foreground" : "border-bd-border hover:border-foreground/40"
                  }`}
                >
                  <ProductImage src={image.url} alt="" sizes="80px" className="object-contain p-1.5" />
                </button>
              ))}
            </div>
          ) : null}
          </div>

          <div className="flex flex-col">
            {product.category ? (
              <Link
                href={`/product?category=${product.category.slug}`}
                className="w-fit text-[10px] font-bold uppercase tracking-[0.16em] text-muted transition hover:text-foreground"
              >
                {product.category.name}
              </Link>
            ) : null}

            <h1 className="mt-3 font-display text-4xl font-semibold leading-[1.08] tracking-tight text-foreground sm:text-5xl">
              {product.name}
            </h1>

            {product.average_rating !== null && product.average_rating !== undefined ? (
              <div className="mt-5 flex items-center gap-3">
                <StarDisplay rating={Math.round(product.average_rating)} size="md" />
                <span className="text-sm text-muted">
                  {product.average_rating.toFixed(1)} · {product.review_count ?? 0} reseña{product.review_count !== 1 ? "s" : ""}
                </span>
              </div>
            ) : null}

            {product.description?.trim() ? (
              <RichText source={product.description} collapsible testId="product-description" className="mt-6 text-sm leading-7 text-muted sm:text-base" />
            ) : (
              <p className="mt-6 text-sm leading-7 text-muted sm:text-base">Consulta el detalle, precio y disponibilidad de este producto.</p>
            )}

            {optionsHref ? (
              <Link
                href={optionsHref}
                className="mt-4 inline-flex w-fit items-center gap-1 text-sm font-bold text-foreground underline underline-offset-4 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary"
              >
                Ver todas las opciones
                <span aria-hidden="true">→</span>
              </Link>
            ) : null}

            <div className="mt-6 flex items-center gap-2 text-sm">
              <span
                className={`h-2 w-2 rounded-full ${inStock ? "bg-emerald-400" : onOrder ? "bg-warning" : "bg-muted/40"}`}
                aria-hidden="true"
              />
              <span data-testid="product-availability" className={purchasable ? "text-foreground" : "text-muted"}>
                {onOrder
                  ? onOrderLabel(onOrder.lead_time_days)
                  : !inStock
                    ? SOLD_OUT_LABEL
                    : lowStock
                      ? `Últimas ${product.inventory} unidades`
                      : "En stock"}
              </span>
            </div>

            <div className="mt-8 rounded-2xl border border-bd-border bg-surface p-5 sm:p-6">
              <span className="text-[10px] font-bold uppercase tracking-[0.14em] text-muted">
                {onOrder ? "Precio bajo pedido" : "Precio"}
              </span>
              <p data-testid="product-price" className="mt-1 font-display text-4xl font-extrabold tabular-nums tracking-[-0.04em] text-foreground sm:text-5xl">
                S/ {formatMoney(onOrder ? onOrder.price : product.price)}
              </p>
              {onOrder ? (
                <p className="mt-2 text-xs leading-5 text-muted">
                  No lo tenemos en tienda ahora: lo pedimos para ti al confirmar tu compra.
                </p>
              ) : null}

              {/* DC2: a product sold device by device adds ONE device per press; there is no quantity to choose. */}
              {product.sells_by_unit ? null : (
              <div className="mt-6 flex items-center justify-between gap-4 border-t border-bd-border pt-5">
                <span id="qty-label" className="text-sm font-semibold text-muted">Cantidad</span>
                <div className="flex overflow-hidden rounded-xl border border-bd-border bg-background" role="group" aria-labelledby="qty-label">
                  <button
                    type="button"
                    onClick={() => setQuantity(Math.max(1, quantity - 1))}
                    disabled={!purchasable || quantity <= 1}
                    className="flex h-11 w-11 items-center justify-center text-foreground transition hover:bg-foreground/[0.05] disabled:opacity-30"
                    aria-label="Reducir cantidad"
                  >
                    −
                  </button>
                  <span className="flex h-11 w-12 items-center justify-center border-x border-bd-border text-sm font-bold tabular-nums text-foreground">
                    {quantity}
                  </span>
                  <button
                    type="button"
                    onClick={() => setQuantity(Math.min(maxQuantity, quantity + 1))}
                    disabled={!purchasable || quantity >= maxQuantity}
                    className="flex h-11 w-11 items-center justify-center text-foreground transition hover:bg-foreground/[0.05] disabled:opacity-30"
                    aria-label="Aumentar cantidad"
                  >
                    +
                  </button>
                </div>
              </div>
              )}

              <button
                type="button"
                onClick={() => void handleAddToCart(onOrder !== null)}
                disabled={loading || !purchasable}
                className="mt-5 w-full rounded-full bg-foreground px-4 py-3.5 text-sm font-extrabold uppercase tracking-[0.08em] text-background transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
              >
                {loading ? "Agregando…" : onOrder ? "Pedir bajo pedido" : !inStock ? SOLD_OUT_LABEL : "Agregar al carrito"}
              </button>

              {offer ? (
                <OnOrderOfferPrompt offer={offer} busy={loading} onAccept={() => void handleAddToCart(true)} />
              ) : overStock ? (
                <OverStockOnOrderOption offer={overStock} busy={loading} onChoose={() => void handleAddToCart(true)} />
              ) : null}

              <Link
                href="/cart"
                className="mt-3 block w-full rounded-xl border border-bd-border px-4 py-3 text-center text-sm font-bold uppercase tracking-[0.06em] text-foreground transition hover:border-foreground/25"
              >
                Ver carrito
              </Link>

              {status ? (
                <div
                  role={statusType === "error" ? "alert" : "status"}
                  className={`mt-4 rounded-xl border p-3 text-sm ${
                    statusType === "success"
                      ? "border-bd-border bg-background text-foreground"
                      : "border-danger-border bg-danger-surface text-danger"
                  }`}
                >
                  {status}
                </div>
              ) : null}
            </div>
          </div>
        </div>

        <section className="mt-16 border-t border-bd-border pt-10 sm:mt-20 sm:pt-12">
          <div className="flex items-end justify-between gap-4">
            <div>
              <span className="section-label">Opiniones</span>
              <h2 className="mt-2 font-display text-3xl font-semibold tracking-tight text-foreground">
                Reseñas
              </h2>
            </div>
            {reviews.length > 0 ? <span className="text-sm text-muted">{reviews.length}</span> : null}
          </div>

          {reviews.length === 0 ? (
            <p className="mt-6 text-sm text-muted">Todavía no hay reseñas publicadas para este producto.</p>
          ) : (
            <div className="mt-6 grid gap-4 md:grid-cols-2">
              {reviews.map((review) => (
                <article key={review.id} className="rounded-2xl border border-bd-border bg-surface p-5">
                  <div className="flex items-start justify-between gap-4">
                    <div>
                      <p className="font-semibold text-foreground">{review.author_name || "Cliente"}</p>
                      <StarDisplay rating={review.rating} />
                    </div>
                    <time className="shrink-0 text-xs text-muted" dateTime={review.created_at}>
                      {new Date(review.created_at).toLocaleDateString("es-PE", {
                        year: "numeric",
                        month: "short",
                        day: "numeric",
                      })}
                    </time>
                  </div>
                  {review.comment ? <p className="mt-3 text-sm leading-6 text-muted">{review.comment}</p> : null}
                </article>
              ))}
            </div>
          )}

          <div className="mt-8 rounded-2xl border border-bd-border bg-surface p-5 sm:p-6">
            <h3 className="font-display text-xl font-extrabold uppercase text-foreground">Deja tu reseña</h3>
            {reviewSuccess ? (
              <div className="mt-4 rounded-xl border border-bd-border bg-background p-4 text-sm text-foreground" role="status">
                Gracias. Tu reseña fue publicada.
              </div>
            ) : (
              <form onSubmit={handleReviewSubmit} className="mt-5 space-y-4">
                <div>
                  <p id="review-rating-label" className="mb-2 block text-sm font-semibold text-muted">Calificación</p>
                  <StarPicker rating={reviewRating} onChange={setReviewRating} labelledBy="review-rating-label" />
                </div>
                <div>
                  <label htmlFor="review-comment" className="mb-1.5 block text-sm font-semibold text-muted">Comentario (opcional)</label>
                  <textarea
                    id="review-comment"
                    name="review_comment"
                    value={reviewComment}
                    onChange={(event) => setReviewComment(event.target.value)}
                    placeholder="¿Qué te pareció el producto?"
                    rows={3}
                    className="w-full resize-none rounded-xl border border-bd-border bg-background px-4 py-3 text-sm text-foreground placeholder:text-muted/60 focus:border-foreground/25 focus:outline-none"
                  />
                </div>
                {reviewError ? <p className="text-sm text-danger" role="alert">{reviewError}</p> : null}
                <button
                  type="submit"
                  disabled={reviewSubmitting}
                  className="rounded-full bg-foreground px-5 py-3 text-sm font-bold uppercase tracking-[0.06em] text-background transition hover:opacity-90 disabled:opacity-50"
                >
                  {reviewSubmitting ? "Enviando…" : "Publicar reseña"}
                </button>
              </form>
            )}
          </div>
        </section>

        {relatedProducts.length > 0 ? (
          <section className="mb-8 mt-16 border-t border-bd-border pt-10 sm:mt-20 sm:pt-12">
            <span className="section-label">Explorar</span>
            {/* A 320 px «RELACIONADOS» no cabía a 1.875rem y desbordaba la página. */}
            <h2 className="mt-2 font-display text-[min(1.875rem,8vw)] font-semibold leading-9 tracking-tight text-foreground">
              Productos relacionados
            </h2>
            <div className="mt-6 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {relatedProducts.map((related) => (
                <ProductCard key={related.id} {...related} />
              ))}
            </div>
          </section>
        ) : null}
      </div>
    </div>
  );
}
