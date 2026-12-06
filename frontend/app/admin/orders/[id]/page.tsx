"use client";

import { useEffect, useState } from "react";
import { useParams } from "next/navigation";
import Link from "next/link";
import { AccessGuard } from "../../components/AccessGuard";
import type { InternalAccess } from "../../lib/internal-access";
import { AdminShell } from "../../components/AdminShell";
import { PageHeader, internalButtonClass } from "../../components/internal-ui";
import { OrderStatusBadge } from "../../components/OrderStatusBadge";
import { FulfillmentStatusBadge } from "../../components/FulfillmentStatusBadge";
import { DispatchPanel } from "../../components/DispatchPanel";
import { OrderUnitsPanel } from "../../components/OrderUnitsPanel";
import { SalesNotePanel } from "../../components/SalesNotePanel";
import { ReceiptCoverageNotice } from "../../components/ReceiptCoverageNotice";
import { ExternalReceiptPanel } from "../../components/ExternalReceiptPanel";
import { FiscalDocumentPanel } from "../../components/FiscalDocumentPanel";
import { OrderDocumentCopyPanel } from "../../components/OrderDocumentCopyPanel";
import {
  AdminOrderDetail,
  fetchAdminOrderDetail,
  formatAdminDate,
  downloadOrderReceiptPdf,
  resendOrderConfirmationEmail,
} from "../../../lib/admin";
import { StockShortfallPanel } from "../../components/StockShortfallPanel";
import { OrderRiskCard } from "../../components/OrderRiskCard";
import { OrderDeliveryCard } from "../../components/OrderDeliveryCard";
import { OrderSupplyPanel } from "../../components/OrderSupplyPanel";
import { OrderCancelPanel } from "../../components/OrderCancelPanel";
import { OrderRefundsPanel } from "../../components/OrderRefundsPanel";
import { OrderReturnPanel } from "../../components/OrderReturnPanel";
import {
  DOCUMENT_TYPE_LABELS,
  DELIVERY_METHOD_LABELS,
  RECEIPT_TYPE_LABELS,
} from "../../../lib/business";
import type { AuthUser } from "../../../lib/auth";

function OrderDetailContent({ user, access }: { user: AuthUser; access: InternalAccess }) {
  const { id } = useParams<{ id: string }>();
  const orderId = parseInt(id, 10);

  const [order, setOrder] = useState<AdminOrderDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [pdfDownloading, setPdfDownloading] = useState(false);
  const [pdfError, setPdfError] = useState<string | null>(null);
  const [resendLoading, setResendLoading] = useState(false);
  const [resendSuccess, setResendSuccess] = useState<string | null>(null);
  const [resendError, setResendError] = useState<string | null>(null);

  async function handleDownloadPdf() {
    setPdfDownloading(true);
    setPdfError(null);
    try {
      const { blob, filename } = await downloadOrderReceiptPdf(orderId);
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      URL.revokeObjectURL(url);
    } catch (err) {
      setPdfError(err instanceof Error ? err.message : "Error al descargar el PDF.");
    } finally {
      setPdfDownloading(false);
    }
  }

  async function handleResendEmail() {
    if (!window.confirm(`¿Reenviar el email de confirmación a ${order?.customer_email}?`)) return;
    setResendLoading(true);
    setResendSuccess(null);
    setResendError(null);
    try {
      const result = await resendOrderConfirmationEmail(orderId);
      setResendSuccess(
        `Email reenviado a ${result.resent_to}${result.had_pdf_attachment ? " (con PDF adjunto)" : " (sin PDF)"}`,
      );
    } catch (err) {
      setResendError(err instanceof Error ? err.message : "Error al reenviar el email.");
    } finally {
      setResendLoading(false);
    }
  }

  // H4.1.2A — lo decide el servidor: `sales.orders.manage` en ESTA empresa, y
  // el rol legacy sólo en el puente del piloto, que es lo que el backend
  // acepta en ese camino (_LEGACY_RESEND_EMAIL_ROLES).
  const canResendEmail = access.can("sales.orders.manage", ["admin", "superadmin"]);
  // SALES-EMAIL-03 — a otra dirección hace falta, además, la capacidad propia
  // (`sales.documents.send_copy`): sólo la administración la tiene por omisión.
  const canSendCopy = canResendEmail && access.can("sales.documents.send_copy", ["admin", "superadmin"]);

  useEffect(() => {
    fetchAdminOrderDetail(orderId)
      .then(setOrder)
      .catch((err) => setError(err instanceof Error ? err.message : "Error al cargar la orden."))
      .finally(() => setLoading(false));
  }, [orderId]);

  if (loading) {
    return (
      <AdminShell user={user}>
        <p className="text-muted text-sm">Cargando…</p>
      </AdminShell>
    );
  }

  if (error || !order) {
    return (
      <AdminShell user={user}>
        <p className="text-danger text-sm">{error ?? "Orden no encontrada."}</p>
        <Link href="/admin/orders" className="text-muted hover:text-foreground text-sm mt-4 block">
          ← Volver a órdenes
        </Link>
      </AdminShell>
    );
  }

  const subtotal = parseFloat(order.total) + parseFloat(order.discount_amount);

  return (
    <AdminShell user={user}>
      <div className="max-w-5xl space-y-8">
        <div>
          <Link href="/admin/orders" className="mb-3 inline-flex text-xs font-semibold text-muted transition hover:text-foreground">
            ← Volver a órdenes
          </Link>
          <PageHeader
            eyebrow="Pedido"
            title={`Orden #${order.id}`}
            description={formatAdminDate(order.created_at)}
            actions={
              <>
                <OrderStatusBadge status={order.status} />
                <FulfillmentStatusBadge status={order.fulfillment_status} />
              </>
            }
          />
          {order.paid && (
            <div className="mt-4 flex flex-wrap items-center gap-3">
              <button
                onClick={handleDownloadPdf}
                disabled={pdfDownloading}
                className={internalButtonClass}
              >
                {pdfDownloading ? "Generando…" : "Descargar PDF"}
              </button>
              {pdfError && (
                <p className="text-danger text-xs">{pdfError}</p>
              )}
              {canResendEmail && (
                <>
                  <button
                    onClick={handleResendEmail}
                    disabled={resendLoading}
                    className={internalButtonClass}
                  >
                    {resendLoading ? "Enviando…" : "Reenviar al correo del cliente"}
                  </button>
                  {resendSuccess && (
                    <p className="text-success text-xs">{resendSuccess}</p>
                  )}
                  {resendError && (
                    <p className="text-danger text-xs">{resendError}</p>
                  )}
                </>
              )}
              {canSendCopy && order.status === "paid" && (
                <OrderDocumentCopyPanel orderId={order.id} customerEmail={order.customer_email} />
              )}
            </div>
          )}
          {/* ORDER-CANCEL-01: el botón sólo si el servidor dice que se puede;
              una vez cancelado, quién, cuándo, por qué y qué hizo. */}
          <div className="mt-4">
            <OrderCancelPanel
              order={order}
              mayCancel={access.can("sales.orders.manage", ["sales", "admin", "superadmin"])}
              onCancelled={setOrder}
            />
          </div>
        </div>

        {/* INV-04: stock shortfall (paid order, stock could not cover a line)
            plus the retry that resolves it. Owns its own state; hidden when the
            order is fully covered. Never reads payment_error.
            F1: first thing under the header — while it is short the order is
            not handed over, and the dispatch panel below says so too. */}
        <StockShortfallPanel
          orderId={order.id}
          shortfall={order.stock_shortfall}
          canReprocess={order.can_reprocess_stock_exit}
          onResolved={setOrder}
        />

        {/* COMMERCE-ADMIN-UX-01: lo cobrado y lo que se registró como devuelto
            de un pedido cancelado. Sólo aparece cancelado; acciones del servidor. */}
        <OrderRefundsPanel order={order} onChanged={setOrder} />

        {/* POST-DELIVERY-RETURN: la devolución del pedido completo cuando la
            mercadería ya salió — registrar, recibir, cerrar o retirar. Sólo
            aparece si el pedido la admite o ya tiene una; acciones del servidor. */}
        <OrderReturnPanel order={order} onChanged={setOrder} />

        {/* Summary cards */}
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 text-sm">
          <div className="rounded-xl border border-bd-border bg-surface p-4">
            <p className="text-xs text-muted mb-1">Total</p>
            <p className="text-base font-semibold text-foreground">S/ {parseFloat(order.total).toFixed(2)}</p>
          </div>
          {parseFloat(order.discount_amount) > 0 && (
            <div className="rounded-xl border border-bd-border bg-surface p-4">
              <p className="text-xs text-muted mb-1">Descuento</p>
              <p className="text-base font-semibold text-foreground">
                −S/ {parseFloat(order.discount_amount).toFixed(2)}
                {order.coupon_code && (
                  <span className="ml-1.5 text-[10px] text-muted">({order.coupon_code})</span>
                )}
              </p>
            </div>
          )}
          <div className="rounded-xl border border-bd-border bg-surface p-4">
            <p className="text-xs text-muted mb-1">Subtotal</p>
            <p className="text-base font-semibold text-muted">S/ {subtotal.toFixed(2)}</p>
          </div>
          <div className="rounded-xl border border-bd-border bg-surface p-4">
            <p className="text-xs text-muted mb-1">Ítems</p>
            <p className="text-base font-semibold text-foreground">{order.items.length}</p>
          </div>
        </div>

        {/* CLIENT-SEC-01: what was noticed about this order and what a person
            decided. Hidden for an order that was not assessed. The card gets
            the assessment the server answered with; the order is not touched. */}
        <OrderRiskCard
          orderId={order.id}
          risk={order.risk}
          onReviewed={(risk) => setOrder((current) => (current ? { ...current, risk } : current))}
        />

        {/* DELIVERY-01: carrier, agency, freight (information), waybill and
            where to follow it. The card gets the record the server answered
            with; the order itself is not touched. */}
        <OrderDeliveryCard
          orderId={order.id}
          delivery={order.delivery}
          onSaved={(delivery) => setOrder((current) => (current ? { ...current, delivery } : current))}
        />

        {/* Customer info */}
        <section className="rounded-xl border border-bd-border bg-surface p-6">
          <h2 className="text-sm font-semibold text-foreground mb-4">Cliente</h2>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
            <div>
              <dt className="text-muted text-xs mb-0.5">Nombre</dt>
              <dd className="text-foreground">{order.customer_name || "—"}</dd>
            </div>
            <div>
              <dt className="text-muted text-xs mb-0.5">Email</dt>
              <dd className="text-foreground">{order.customer_email}</dd>
            </div>
            {order.username && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Usuario</dt>
                <dd className="text-foreground">{order.username}</dd>
              </div>
            )}
            {order.paid_at && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Pagado el</dt>
                <dd className="text-foreground">{formatAdminDate(order.paid_at)}</dd>
              </div>
            )}
          </dl>
        </section>

        {/* Delivery and receipt data */}
        <section className="rounded-xl border border-bd-border bg-surface p-6">
          <h2 className="text-sm font-semibold text-foreground mb-4">Entrega y comprobante</h2>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
            {order.customer_phone && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Teléfono</dt>
                <dd className="text-foreground">{order.customer_phone}</dd>
              </div>
            )}
            {order.document_type && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Documento</dt>
                <dd className="text-foreground">
                  {DOCUMENT_TYPE_LABELS[order.document_type] ?? order.document_type}
                  {order.document_number && ` — ${order.document_number}`}
                </dd>
              </div>
            )}
            {order.receipt_type && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Comprobante</dt>
                <dd className="text-foreground">
                  {RECEIPT_TYPE_LABELS[order.receipt_type] ?? order.receipt_type}
                </dd>
              </div>
            )}
            {order.delivery_method && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Método de entrega</dt>
                <dd className="text-foreground">
                  {DELIVERY_METHOD_LABELS[order.delivery_method] ?? order.delivery_method}
                </dd>
              </div>
            )}
            {order.address_line && (
              <div className="col-span-2">
                <dt className="text-muted text-xs mb-0.5">Dirección</dt>
                <dd className="text-foreground">{order.address_line}</dd>
              </div>
            )}
            {order.city && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Ciudad</dt>
                <dd className="text-foreground">{order.city}</dd>
              </div>
            )}
            {order.district && (
              <div>
                <dt className="text-muted text-xs mb-0.5">Distrito</dt>
                <dd className="text-foreground">{order.district}</dd>
              </div>
            )}
            {order.reference && (
              <div className="col-span-2">
                <dt className="text-muted text-xs mb-0.5">Referencia</dt>
                <dd className="text-foreground">{order.reference}</dd>
              </div>
            )}
            {order.notes && (
              <div className="col-span-2">
                <dt className="text-muted text-xs mb-0.5">Notas del cliente</dt>
                <dd className="text-foreground whitespace-pre-wrap">{order.notes}</dd>
              </div>
            )}
            <div>
              <dt className="text-muted text-xs mb-0.5">Términos aceptados</dt>
              <dd className={order.accepted_terms ? "text-foreground" : "text-danger"}>
                {order.accepted_terms ? "Sí" : "No"}
              </dd>
            </div>
            <div>
              <dt className="text-muted text-xs mb-0.5">Garantía aceptada</dt>
              <dd className={order.accepted_warranty_policy ? "text-foreground" : "text-danger"}>
                {order.accepted_warranty_policy ? "Sí" : "No"}
              </dd>
            </div>
          </dl>
        </section>

        {/* Items */}
        <section className="rounded-xl border border-bd-border bg-surface p-6">
          <h2 className="text-sm font-semibold text-foreground mb-4">Productos</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-bd-border text-muted">
                <th className="text-left pb-2 pr-4 font-medium">Producto</th>
                <th className="text-right pb-2 pr-4 font-medium">Precio unit.</th>
                <th className="text-right pb-2 pr-4 font-medium">Cant.</th>
                <th className="text-right pb-2 font-medium">Subtotal</th>
              </tr>
            </thead>
            <tbody>
              {order.items.map((item) => (
                <tr key={item.id} className="border-b border-bd-border/70">
                  <td className="py-2.5 pr-4 text-foreground">
                    {item.product_name}
                    {item.supply_origin === "supplier" ? (
                      <span className="ml-2 inline-flex rounded border border-warning-border bg-warning-surface px-1.5 py-0.5 text-[10px] font-medium text-warning">
                        Bajo pedido
                      </span>
                    ) : null}
                  </td>
                  <td className="py-2.5 pr-4 text-right text-muted">
                    S/ {parseFloat(item.price).toFixed(2)}
                  </td>
                  <td className="py-2.5 pr-4 text-right text-muted">{item.quantity}</td>
                  <td className="py-2.5 text-right text-foreground">
                    S/ {parseFloat(item.subtotal).toFixed(2)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>

        {/* DC3: lo vendido bajo pedido y su abastecimiento. Sólo aparece con
            líneas de proveedor; las acciones las habilita el servidor. */}
        <OrderSupplyPanel order={order} onChanged={setOrder} />

        {/* SERIAL-PICK-01: qué equipos salen con este pedido. Sólo aparece
            cuando el pedido lleva productos con serie. */}
        {order.items.some((item) => item.is_serialized) ? (
          <section className="rounded-xl border border-bd-border bg-surface p-6">
            <h2 className="text-sm font-semibold text-foreground mb-1">Equipos que se entregan</h2>
            <p className="text-xs text-muted mb-4">
              Escanea el IMEI o la serie del equipo que entregas. Es el que saldrá en la nota de venta y en la garantía.
            </p>
            <OrderUnitsPanel order={order} onChanged={setOrder} />
          </section>
        ) : null}

        {/* Email status */}
        <section className="rounded-xl border border-bd-border bg-surface p-6">
          <h2 className="text-sm font-semibold text-foreground mb-4">Emails transaccionales</h2>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm">
            <div>
              <dt className="text-muted text-xs mb-0.5">Confirmación al cliente</dt>
              <dd className={order.confirmation_email_sent_at ? "text-foreground" : "text-muted"}>
                {order.confirmation_email_sent_at
                  ? formatAdminDate(order.confirmation_email_sent_at)
                  : "Pendiente"}
              </dd>
            </div>
            <div>
              <dt className="text-muted text-xs mb-0.5">Notificación interna</dt>
              <dd className={order.internal_notification_sent_at ? "text-foreground" : "text-muted"}>
                {order.internal_notification_sent_at
                  ? formatAdminDate(order.internal_notification_sent_at)
                  : "Pendiente / No configurado"}
              </dd>
            </div>
            {order.email_send_error && (
              <div className="col-span-2">
                <dt className="text-muted text-xs mb-0.5">Error de envío</dt>
                <dd className="text-danger text-xs font-mono whitespace-pre-wrap">{order.email_send_error}</dd>
              </div>
            )}
          </dl>
        </section>

        {/* NOTE-NOT-SUBSTITUTE: si la venta tiene su boleta o factura. La nota de
            venta no la reemplaza; el texto lo decide el servidor. */}
        <ReceiptCoverageNotice coverage={order.receipt_coverage} />

        {/* Internal sales note — sales/admin/superadmin only, paid orders only */}
        {access.can("sales.notes.manage", ["sales", "admin", "superadmin"]) && (
          <SalesNotePanel
            orderId={order.id}
            isPaid={order.paid && (order.status === "paid" || order.status === "cancelled")}
            cancelled={order.status === "cancelled"}
          />
        )}

        {/* El backend vuelve a comprobar la capacidad para cada acción fiscal. */}
        <FiscalDocumentPanel
          orderId={order.id}
          isPaid={order.status === "paid"}
          receiptType={order.receipt_type ?? ""}
          canIssue={access.can('sales.fiscal.issue')}
          canAnnul={access.can('sales.fiscal.annul')}
        />

        {/* NOTE-NOT-SUBSTITUTE: la boleta o factura emitida por SUNAT fuera del
            sistema, registrada para conciliar. Sólo con las capacidades
            fiscales; el servidor decide qué se puede hacer. */}
        {order.paid && access.can("sales.fiscal.view") ? (
          <ExternalReceiptPanel
            orderId={order.id}
            onCoverage={(coverage) => setOrder((current) => (current ? { ...current, receipt_coverage: coverage } : current))}
          />
        ) : null}

        {/* ORDER-FULFILLMENT-SAFETY-01: el despacho de esta modalidad, paso a
            paso, y su historial. Siempre visible; las acciones las habilita el
            servidor (`order.dispatch`), también la corrección de un marcado de
            salida por error. */}
        <DispatchPanel order={order} onChanged={setOrder} />
      </div>
    </AdminShell>
  );
}

export default function AdminOrderDetailPage() {
  return (
    <AccessGuard capability="sales.orders.view" legacyRoles={["inventory", "sales", "admin", "superadmin"]}>
      {(access) => <OrderDetailContent user={access.user} access={access} />}
    </AccessGuard>
  );
}
