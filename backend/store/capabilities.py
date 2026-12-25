"""
Capability catalogue — SaaS Phase 2A.1.

DESIGN DECISION (alternative B, catalogue in code)
--------------------------------------------------
Capabilities are defined HERE, in code, and roles store their `code` strings.
The rejected alternative was a `PermissionDefinition` table.

Why B:
  - Security: the PLATFORM owns what capabilities exist. With a table, anything
    able to write it could invent a capability; tenants would be defining the
    vocabulary of their own authority. Here a tenant only chooses WHICH of the
    platform's capabilities its roles hold.
  - Migrations: adding or renaming a capability is a code change plus a test,
    not a schema migration and a data migration per environment.
  - One source of truth: Phase 2A already expressed capabilities as code
    constants. A table would have created a second, divergent authority.
  - Integrity: enforced by validation against this catalogue (model `clean()`
    plus serializer), which is where the meaning lives anyway.
  - UI: the catalogue is served read-only by /api/admin/capabilities/, so a
    front-end can render checkboxes without duplicating the list.

Django's `auth.Permission` is deliberately NOT used: it is global, model-bound
and has no tenant dimension, so it cannot express "this capability, inside this
company".

STATUS — honest about what is actually enforced
-----------------------------------------------
  ACTIVE    the platform enforces it today
  AVAILABLE the module exists but its endpoints are still authorised by the
            legacy RBAC (UserProfile.role); assignable, not yet enforced
  RESERVED  the module does not exist yet. Listed for design only and NOT
            assignable to a role — no fake permissions for absent features.
"""

from __future__ import annotations

from dataclasses import dataclass

STATUS_ACTIVE = 'active'
STATUS_AVAILABLE = 'available'
STATUS_RESERVED = 'reserved'


@dataclass(frozen=True)
class Capability:
    code: str
    module: str
    name: str
    description: str
    status: str

    @property
    def is_assignable(self) -> bool:
        """Reserved capabilities describe features that do not exist yet."""
        return self.status != STATUS_RESERVED


def _cap(code, module, name, description, status):
    return Capability(code=code, module=module, name=name,
                      description=description, status=status)


CAPABILITY_LIST: tuple[Capability, ...] = (
    # --- company (enforced today on the SaaS surface) ---
    _cap('company.view', 'company', 'Ver la empresa',
         'Acceder al panel interno de la empresa.', STATUS_ACTIVE),
    _cap('company.manage', 'company', 'Administrar la empresa',
         'Editar datos y sucursales de la empresa.', STATUS_ACTIVE),

    # --- memberships (enforced today) ---
    _cap('memberships.view', 'memberships', 'Ver personal',
         'Consultar el personal interno de la empresa.', STATUS_ACTIVE),
    _cap('memberships.manage', 'memberships', 'Administrar personal',
         'Dar de alta, editar y desactivar personal interno.', STATUS_ACTIVE),

    # --- areas and roles (enforced today) ---
    _cap('areas.manage', 'areas', 'Administrar áreas',
         'Crear y editar las áreas internas de la empresa.', STATUS_ACTIVE),
    _cap('roles.manage', 'roles', 'Administrar roles',
         'Crear y editar los roles internos y sus permisos.', STATUS_ACTIVE),

    # --- catalogue (module exists; endpoints still legacy-authorised) ---
    _cap('products.view', 'products', 'Ver productos',
         'Consultar el catálogo interno.', STATUS_AVAILABLE),
    _cap('products.manage', 'products', 'Administrar productos',
         'Crear y editar productos y categorías.', STATUS_AVAILABLE),
    # VARIANT-SAFE-01. Deleting a variant for good is a DESTRUCTIVE act and its own authority, on top of
    # `products.manage` (both are required): whoever edits prices and options does not thereby erase rows.
    # Migration 0188 grants it to the roles that hold `company.manage` (the administration preset), nobody else.
    # Even with it, only a variant without history is deleted; with history it is archived.
    _cap('products.delete', 'products', 'Eliminar variantes',
         'Eliminar definitivamente una variante sin historial (con motivo y confirmación). Con historial, '
         'sólo se archiva.', STATUS_ACTIVE),

    # --- inventory (ENFORCED from Phase 2D) ---
    #
    # These became real authority the moment stock acquired an owner and a
    # place. Before 2D they were assignable but decorative: BranchStock did not
    # exist and StockMovement had no company, so granting "inventory.view" in
    # company A would have shown company B's stock — a tenant-shaped permission
    # over platform-wide data, which is worse than no permission at all because
    # it looks correct.
    #
    # Holding one of these is only half of an inventory decision. The other half
    # is WHICH BRANCH, answered by MembershipBranchAccess. See tenancy.py.
    _cap('inventory.view', 'inventory', 'Ver inventario',
         'Consultar stock y Kardex de las sucursales asignadas.', STATUS_ACTIVE),
    _cap('inventory.adjust', 'inventory', 'Mover inventario',
         'Registrar entradas, salidas, transferencias y recuentos.', STATUS_ACTIVE),
    _cap('inventory.reports', 'inventory', 'Reportes de inventario',
         'Ver reportes de stock, rotación y reposición.', STATUS_ACTIVE),
    # MIGRATION-C (docs/adr-migration-count.md §6). Applying a physical count is
    # its own authority: whoever counts does not thereby approve. Migration 0148
    # gives it to every role that held `inventory.adjust`, so nobody lost the
    # approval they had; the owner removes it where four eyes are wanted.
    _cap('inventory.counts.approve', 'inventory', 'Aprobar recuentos',
         'Aprobar un recuento físico: aplica sus diferencias al stock.', STATUS_ACTIVE),
    # MEDIA-OPT-01 · C+D (docs/adr-media-retention.md §4, check 6): holding a device's photos keeps them out of the
    # sold-device photo policy (a dispute, a legal obligation, warranty, an administrative decision). An EXPLICIT
    # grant, like `sales.tradein.evidence_hold`: no preset holds it, so at first only the platform master.
    _cap('inventory.units.evidence_hold', 'inventory', 'Retener fotos de un equipo',
         'Poner y liberar la retención de las fotos de un equipo vendido (disputa, obligación legal, garantía o '
         'retención administrativa): mientras dura, sus fotos no se compactan ni se eliminan. Exige motivo y queda '
         'en la auditoría.', STATUS_ACTIVE),
    # DEC-INV-06 (owner rule: whoever performs a count does not approve it). The small-team way out, opt-in
    # per company and per role: approving a count one counted or submitted, always with a reason, stored on
    # the count and flagged in the audit. An EXPLICIT_GRANT: no preset, no legacy role, not `Administrador`.
    _cap('inventory.counts.approve_own', 'inventory', 'Aprobar recuentos propios',
         'Aprobar, indicando un motivo, un recuento en el que contaste o que enviaste a revisión. '
         'Para equipos pequeños: queda marcado en la auditoría.', STATUS_ACTIVE),
    # LABEL-02 (docs/adr-inventory-labels.md D6). Printing labels is its own
    # authority, granted with `inventory.view` by the label-capabilities
    # migration so nobody loses the labels LABEL-03 opened with it.
    _cap('inventory.labels.print', 'inventory', 'Imprimir etiquetas',
         'Generar e imprimir etiquetas comerciales, sin IMEI ni serie, en las sucursales asignadas.',
         STATUS_ACTIVE),
    # An IMEI or a serial on paper. Implied by NO other capability; by default only
    # the administration preset holds it, and it only matters in a company whose
    # label profile is «IMEI 1». Every such label is audited.
    _cap('inventory.labels.sensitive', 'inventory', 'Imprimir IMEI y series',
         'Imprimir etiquetas que muestran el IMEI o la serie de un equipo (perfil «IMEI 1» y '
         'etiqueta técnica). Cada impresión queda registrada.', STATUS_ACTIVE),
    # USED-READY-01. Saying a used device was checked — and so may be sold — is its own authority: whoever
    # receives it (`inventory.adjust`) does not thereby approve it. Migration 0187 grants it to the roles that
    # hold `company.manage` (the administration preset); a tenant hands it to its technicians on purpose.
    _cap('inventory.units.inspect', 'inventory', 'Inspeccionar seminuevos',
         'Aprobar o rechazar la inspección de un equipo seminuevo. Sin inspección aprobada no se vende '
         'en caja ni se publica en línea.', STATUS_ACTIVE),
    # DEVICE-COMMERCE-01 · DC1. What a thing COST is its own authority, and it
    # is NOT `inventory.adjust`: whoever puts a device on the shelf does not
    # thereby see what the shop paid for it, nor the margin it leaves. Owner's
    # decision (2026-10-14): granted by default to the administration preset and
    # to the legacy admin/superadmin roles only. It gates every surface that
    # returns a cost — the unit list, the inventory exports, the valuation at
    # cost and the commercial margin of the sales dashboard.
    _cap('costs.view', 'inventory', 'Ver costos y márgenes',
         'Ver el costo de productos y equipos, el inventario valorizado al costo y '
         'el margen comercial estimado de las ventas.', STATUS_ACTIVE),

    # --- sales (module exists; endpoints still legacy-authorised) ---
    # ENFORCED from M6.
    #
    # These were AVAILABLE — assignable, but the endpoints that used them were
    # still authorised by the legacy `UserProfile.role`. `/api/v1/internal/`
    # changed that: it checks `has_capability` and nothing else, with no legacy
    # role path at all, so granting or withholding one of these now decides what
    # actually happens.
    #
    # Promoted because the definition of ACTIVE is met, not to tidy a table.
    # `sales.notes.manage` below stays AVAILABLE precisely because M6 did not
    # build that module.
    _cap('sales.orders.view', 'sales', 'Ver pedidos',
         'Consultar pedidos de la empresa.', STATUS_ACTIVE),
    _cap('sales.orders.manage', 'sales', 'Administrar pedidos',
         'Gestionar el despacho de pedidos.', STATUS_ACTIVE),
    _cap('sales.notes.manage', 'sales', 'Notas de venta internas',
         'Emitir y descargar notas de venta internas.', STATUS_AVAILABLE),
    # SALES-EMAIL-03. Sending a sale's paperwork to an address the operator
    # TYPES is its own authority, and it is NOT `sales.orders.manage`: the
    # counter (`Ventas`) manages orders and may resend the confirmation to the
    # customer's own address, but an arbitrary destination is a way for the
    # buyer's name, document, phone and purchase to leave the company. Held by
    # the administration preset and the legacy admin/superadmin roles only
    # (migration 0161 gives it to the roles that hold `company.manage`); every
    # send is audited with the address masked.
    _cap('sales.documents.send_copy', 'sales', 'Enviar documentos a otro correo',
         'Enviar la confirmación, la nota de venta interna o el comprobante de una venta a un '
         'correo distinto del cliente. Dato personal: cada envío se audita.', STATUS_ACTIVE),
    # PHASE C2.2A.1 — ACTIVE, because the fiscal endpoints enforce these
    # directly and there is no legacy role that ever meant «may issue an
    # electronic invoice»: the concept did not exist before this phase.
    #
    # DOS CAPACIDADES, NO CUATRO. Ver y emitir son decisiones distintas —quien
    # atiende el mostrador consulta el estado de un comprobante sin poder
    # declarar nada ante SUNAT—, pero «reintentar» no es una tercera: es el
    # mismo acto de emitir sobre un documento que ya existe. Y configurar series
    # es configuración de empresa, que `company.manage` ya expresa.
    _cap('sales.fiscal.view', 'sales', 'Ver comprobantes electrónicos',
         'Consultar el estado de facturas electrónicas y descargar sus '
         'archivos.', STATUS_ACTIVE),
    _cap('sales.fiscal.issue', 'sales', 'Emitir comprobantes electrónicos',
         'Emitir y enviar facturas electrónicas a SUNAT.', STATUS_ACTIVE),
    # G6 (docs/adr-g6-fiscal-credentials-per-company.md). The company's OWN SUNAT identity: its SOL
    # user and password and its signing certificate. Explicit grants (below): no preset and no legacy
    # role holds them, so at first only the platform master. PRODUCTION versions additionally need the
    # master, whatever role holds these.
    _cap('sales.fiscal.credentials.view', 'sales', 'Ver credenciales SUNAT',
         'Ver si la empresa tiene credenciales SUNAT propias (usuario enmascarado, vigencia del '
         'certificado e historial). Nunca muestra una clave.', STATUS_ACTIVE),
    _cap('sales.fiscal.credentials.manage', 'sales', 'Gestionar credenciales SUNAT',
         'Cargar, comprobar, activar, rotar y revocar la Clave SOL y el certificado de la empresa '
         '(BETA). Cada cambio queda en la auditoría.', STATUS_ACTIVE),
    # FISCAL-ANNUL-01 (docs/adr-fiscal-anulaciones-ajustes.md §8; owner, 2026-12-05). Asking SUNAT to void a
    # document or emitting the credit note that reverses it is not issuing: it undoes a document the customer may
    # hold. An EXPLICIT grant (below): no preset holds it — not `Administrador`, never `Ventas` by itself — so at
    # first only the platform master; whoever holds it may hand it on. The owner names the roles it is meant for:
    # MASTER, Administrador and Ventas.
    _cap('sales.fiscal.annul', 'sales', 'Anular o ajustar comprobantes electrónicos',
         'Solicitar la anulación o el ajuste de un comprobante ya emitido: el sistema decide si corresponde una '
         'comunicación de baja o una nota de crédito y la envía a SUNAT. Exige motivo y confirmación, y queda en la '
         'auditoría. No devuelve dinero ni mueve stock.', STATUS_ACTIVE),
    # PHASE C1 — ACTIVE, because the POS and analytics endpoints enforce these
    # directly, with no legacy-role bridge behind them.
    #
    # (This note used to say "the three above stay AVAILABLE". Two of them no
    # longer do: M6 built the internal orders module and promoted
    # `sales.orders.view` and `.manage` to ACTIVE, which is why the comment
    # above them explains that promotion. `sales.notes.manage` is the one that
    # is still AVAILABLE, and for the original reason: nothing enforces it yet,
    # and relabelling it would be a lie told by a status field.)
    #
    # `sales.pos.use` is deliberately NOT folded into `sales.orders.manage`.
    # Reading the order book and taking money at a counter are different
    # authorities, and a shop that lets someone look up a dispatch has not
    # thereby let them sell.
    _cap('sales.pos.use', 'sales', 'Punto de venta',
         'Registrar ventas presenciales y descontar stock de la sucursal.',
         STATUS_ACTIVE),
    # Being allowed to sell is not being allowed to see what the business earns.
    _cap('sales.analytics.view', 'sales', 'Analítica comercial',
         'Ver facturación, productos más vendidos y comparativa de canales.',
         STATUS_ACTIVE),
    # PHASE C1.2 — four authorities that all sound like "selling" and are not.
    #
    # Attributing a sale to a colleague MOVES MONEY: without a gate, anyone
    # could credit any commission to anyone, including themselves.
    _cap('sales.pos.assign_seller', 'sales', 'Atribuir venta a otro vendedor',
         'Registrar una venta a nombre de otro vendedor de la empresa.',
         STATUS_ACTIVE),
    # A coupon needs no permission — the company configured that promotion in
    # advance. Typing a discount at the counter is a decision, and decisions
    # about price are not part of working a till.
    _cap('sales.discounts.apply', 'sales', 'Aplicar descuentos manuales',
         'Descontar un porcentaje o un monto fuera de una promoción configurada.',
         STATUS_ACTIVE),
    # POS-CUSTOM-01 (docs/adr-pos-custom-lines.md). Typing what is sold and what it costs is not working a till:
    # an explicit grant, outside every preset (D-CUS-1, pending). The catalogue's prices stay untouchable.
    _cap('sales.pos.custom_lines', 'sales', 'Vender productos o servicios personalizados',
         'Agregar en caja líneas que no están en el catálogo, con su descripción, cantidad y precio. '
         'Nunca descuentan ni crean stock, y cada venta queda registrada.', STATUS_ACTIVE),
    _cap('sales.commissions.view', 'sales', 'Ver comisiones',
         'Consultar comisiones devengadas por vendedor.', STATUS_ACTIVE),
    _cap('sales.commissions.manage', 'sales', 'Configurar comisiones',
         'Definir el porcentaje de comisión de cada miembro del equipo.',
         STATUS_ACTIVE),
    # PHASE C1.3 — configuring a promotion is giving product away, and that is
    # NOT implied by `products.manage`. Being allowed to edit a price tag and
    # being allowed to decide that three articles together cost less than their
    # parts are different commercial authorities, and a shop should be able to
    # grant one without the other.
    _cap('sales.promotions.view', 'sales', 'Ver promociones',
         'Consultar promociones automáticas, combos y códigos de descuento.',
         STATUS_ACTIVE),
    _cap('sales.promotions.manage', 'sales', 'Administrar promociones',
         'Crear, editar y archivar promociones, combos y códigos.',
         STATUS_ACTIVE),
    # SALES-QUOTE-01 — commercial quotes, three authorities. Reading what the shop
    # offered is not composing an offer, and composing one is not committing the
    # shop to it: `approve` is the second pair of eyes before a price leaves the
    # counter. Converting into a sale is NOT a quote authority — it is a counter
    # sale and asks `sales.pos.use` like any other (the till's own rules apply).
    _cap('sales.quotes.view', 'sales', 'Ver cotizaciones',
         'Consultar las cotizaciones comerciales y descargar o imprimir sus documentos.',
         STATUS_ACTIVE),
    _cap('sales.quotes.manage', 'sales', 'Elaborar cotizaciones',
         'Crear, editar, duplicar y enviar cotizaciones, y registrar la respuesta del cliente.',
         STATUS_ACTIVE),
    _cap('sales.quotes.approve', 'sales', 'Aprobar cotizaciones',
         'Aprobar una cotización antes de enviarla o convertirla en venta.',
         STATUS_ACTIVE),
    # TRADE-IN VALUATION PRO · Phase 1 (docs/adr-trade-in-valuation.md §4). What the shop would pay for a used
    # device is a commercial decision of its own: reading the tariff (with its internal estimates) is not writing
    # it, and proposing a price is not committing the shop to it. `approve` is the second pair of eyes on a change
    # that raises what the shop pays; `approve_own` is the small-team way out (DEC-INV-06 pattern: a reason, flagged
    # in the audit). All four are EXPLICIT grants (D7 recommendation: nobody gains this authority by default).
    _cap('sales.tradein.tariff.view', 'sales', 'Ver tarifario de parte de pago',
         'Consultar y exportar el tarifario de recepción de equipos usados, con sus costos y márgenes estimados.',
         STATUS_ACTIVE),
    _cap('sales.tradein.tariff.manage', 'sales', 'Editar tarifario de parte de pago',
         'Proponer precios de recepción, importar el tarifario desde Excel y desactivar entradas.',
         STATUS_ACTIVE),
    _cap('sales.tradein.tariff.approve', 'sales', 'Aprobar tarifario de parte de pago',
         'Aprobar o rechazar los cambios relevantes del tarifario, reactivar entradas y fijar la política de '
         'aprobación.', STATUS_ACTIVE),
    _cap('sales.tradein.tariff.approve_own', 'sales', 'Aprobar cambios propios del tarifario',
         'Aprobar, indicando un motivo, un cambio del tarifario que propusiste tú. Para equipos pequeños: queda '
         'marcado en la auditoría.', STATUS_ACTIVE),
    # TRADE-IN VALUATION PRO · Phase 3 (docs/adr-trade-in-valuation.md §4). Looking at the checks of devices offered
    # is not checking one: `value` registers a device, answers its blockers and records what an official source said.
    # Explicit grants as well (D7).
    _cap('sales.tradein.view', 'sales', 'Ver comprobaciones de parte de pago',
         'Consultar las comprobaciones de identidad y seguridad de los equipos ofrecidos, con los identificadores '
         'enmascarados.', STATUS_ACTIVE),
    _cap('sales.tradein.value', 'sales', 'Comprobar y valorizar equipos usados',
         'Registrar un equipo ofrecido, responder sus bloqueos y registrar la consulta manual de su IMEI o serie '
         'en una fuente oficial.', STATUS_ACTIVE),
    # Phase 4: approving a valuation that needs it (a rule asks for it, or the offer was raised above what the rules
    # computed, never above the tariff's maximum). Whoever calculated it does not approve it. Explicit grant (D7).
    _cap('sales.tradein.approve', 'sales', 'Aprobar valorizaciones de equipos usados',
         'Aprobar una valorización que lo requiere o cuyo valor ofrecido supera el calculado, hasta el máximo del '
         'tarifario.', STATUS_ACTIVE),
    # Phase 5a: the small-team way out (DEC-INV-06 pattern) for valuations and trade-in quotes one took part in.
    _cap('sales.tradein.approve_own', 'sales', 'Aprobar valorizaciones propias',
         'Aprobar, indicando un motivo, una valorización o cotización de recepción en la que participaste. Para '
         'equipos pequeños: queda marcado en la auditoría.', STATUS_ACTIVE),
    # TRADE-IN PHOTO RETENTION (docs/politica-conservacion-fotos-parte-de-pago.md; owner, 2026-12-07). Holding the
    # evidence of an assessment keeps its photos out of every purge (a device received, a dispute, a legal obligation,
    # an administrative hold); releasing it lets the retention term run again. An EXPLICIT grant like
    # `sales.fiscal.annul` (below): no preset holds it — never Ventas or the technicians, not even Administrador —, so
    # at first only the platform master; whoever holds it may hand it on, to a person by name.
    _cap('sales.tradein.evidence_hold', 'sales', 'Retener evidencia de parte de pago',
         'Poner y liberar la retención de evidencia de una evaluación (equipo recibido, disputa, obligación legal o '
         'retención administrativa): mientras dura, sus fotos no se purgan ni se retiran. Exige motivo y queda en '
         'la auditoría.', STATUS_ACTIVE),

    # --- accounting (ACCOUNTING-02, `docs/adr-accounting.md` §6) ---
    # Read-only. `view` opens the three views with the buyer's document masked;
    # `export` is the SENSITIVE one: the same data unmasked and, in later
    # phases, the files and the evidence package. Neither writes anything.
    _cap('accounting.view', 'accounting', 'Ver el centro contable',
         'Consultar operaciones, comprobantes y pendientes del período, con los '
         'documentos de los compradores enmascarados.', STATUS_ACTIVE),
    _cap('accounting.export', 'accounting', 'Exportar el centro contable',
         'Ver los documentos de los compradores sin enmascarar y descargar los '
         'reportes y la evidencia del período. Dato sensible: se audita.',
         STATUS_ACTIVE),

    # --- finance (FINANCE-OBLIGATIONS-01, `docs/adr-finance-obligations.md` §8) ---
    # One module, one authority per act: seeing what is owed is not paying it,
    # paying is not undoing a payment, and none of them is voiding a debt.
    # Only `view`, `manage` and `payments.record` reach the Administrador preset
    # by default (owner's P3, provisional): the rest are EXPLICIT_GRANT_CODES.
    _cap('finance.view', 'finance', 'Ver finanzas',
         'Consultar pagos fijos, obligaciones, pendientes, calendario e historial.', STATUS_ACTIVE),
    _cap('finance.manage', 'finance', 'Administrar pagos fijos y obligaciones',
         'Crear y editar reglas, categorías y obligaciones por pagar; pausar o terminar una regla.',
         STATUS_ACTIVE),
    _cap('finance.payments.record', 'finance', 'Registrar pagos',
         'Registrar un pago o un cobro confirmado contra una obligación.', STATUS_ACTIVE),
    _cap('finance.payments.reverse', 'finance', 'Revertir pagos',
         'Marcar un pago registrado como error, con motivo. No devuelve dinero.', STATUS_ACTIVE),
    _cap('finance.adjust', 'finance', 'Ajustar obligaciones',
         'Cargos, descuentos, importe de un período y castigos, siempre con motivo.', STATUS_ACTIVE),
    _cap('finance.void', 'finance', 'Anular obligaciones',
         'Anular una obligación sin pagos confirmados, con motivo.', STATUS_ACTIVE),
    _cap('finance.dispute', 'finance', 'Gestionar disputas',
         'Marcar una obligación «en disputa» y resolverla, con motivo.', STATUS_ACTIVE),
    _cap('finance.receivables.manual', 'finance', 'Registrar cuentas por cobrar manuales',
         'Dar de alta una deuda de un cliente con su justificación.', STATUS_ACTIVE),
    _cap('finance.export', 'finance', 'Exportar finanzas',
         'Descargar listados y antigüedad de obligaciones. Dato sensible: se audita.', STATUS_ACTIVE),
    _cap('finance.messages.prepare', 'finance', 'Preparar mensajes de cobro y pago',
         'Ver, preparar y copiar los mensajes de una obligación. No envía nada.', STATUS_ACTIVE),
    _cap('finance.templates.manage', 'finance', 'Plantillas de mensajes',
         'Adaptar las plantillas de mensajes de la empresa.', STATUS_ACTIVE),
    _cap('finance.automation.manage', 'finance', 'Recordatorios internos',
         'Configurar los recordatorios internos de vencimiento.', STATUS_ACTIVE),

    # --- cross-cutting (module exists; endpoints still legacy-authorised) ---
    _cap('reports.view', 'reports', 'Ver reportes',
         'Acceder a los reportes operativos.', STATUS_AVAILABLE),
    _cap('settings.view', 'settings', 'Ver configuración',
         'Consultar la configuración de la empresa.', STATUS_AVAILABLE),
    _cap('settings.manage', 'settings', 'Administrar configuración',
         'Editar la configuración de la empresa.', STATUS_AVAILABLE),

    # --- technical service ---
    # `service.manage` mirrors the Phase 2A technical-service role, which exists
    # as an authority concept even though no endpoint consumes it yet.
    _cap('service.manage', 'service', 'Servicio técnico',
         'Pertenecer a la autoridad de servicio técnico.', STATUS_AVAILABLE),
    # PHASE 4 — the customers module exists and its endpoints enforce THESE
    # capabilities directly, with no legacy-role bridge behind them. ACTIVE
    # rather than AVAILABLE: available would mean the module exists but is still
    # authorised by UserProfile.role, and it is not.
    _cap('service.customers.view', 'service', 'Ver clientes',
         'Consultar la ficha y el historial comercial de los clientes.',
         STATUS_ACTIVE),
    _cap('service.customers.manage', 'service', 'Administrar clientes',
         'Crear, editar y archivar clientes.', STATUS_ACTIVE),
    # M8 — BR-005A. THE CORE OF THE SERVICE MODULE NOW EXISTS, so these five
    # stop being reserved. ACTIVE rather than AVAILABLE, and the distinction is
    # load-bearing: AVAILABLE would mean the endpoints exist but are still
    # authorised by the legacy `UserProfile.role`, and
    # `/api/v1/internal/<slug>/service/` checks `has_capability` and nothing
    # else. Granting or withholding one of these decides what actually happens.
    #
    # The split follows what the surface actually enforces: reading a device or
    # an order is one authority, receiving a device into the workshop is
    # another, and moving an order through its lifecycle — including who works
    # on it — is a third.
    _cap('service.devices.view', 'service', 'Ver equipos',
         'Consultar los equipos registrados de los clientes.', STATUS_ACTIVE),
    _cap('service.devices.manage', 'service', 'Administrar equipos',
         'Registrar y editar los equipos de los clientes.', STATUS_ACTIVE),
    _cap('service.orders.view', 'service', 'Ver órdenes de servicio',
         'Consultar las órdenes de servicio y su historial.', STATUS_ACTIVE),
    _cap('service.orders.create', 'service', 'Crear órdenes de servicio',
         'Recibir un equipo y abrir su orden de servicio.', STATUS_ACTIVE),
    # Covers moving an order through its lifecycle AND deciding who works on
    # it. It used to be the only way to assign, by design: nobody had asked to
    # separate the two. SVC-ASSIGN-01 is that request — reception and the till
    # choose the technician when they take a device in, and must not thereby
    # be able to move orders through the workshop. So assigning now also has
    # its own code below, and this one keeps implying it: no existing role
    # loses anything.
    _cap('service.orders.manage', 'service', 'Administrar órdenes de servicio',
         'Cambiar el estado de una orden y asignar al técnico responsable.',
         STATUS_ACTIVE),
    _cap('service.orders.assign', 'service', 'Asignar técnico',
         'Asignar o reasignar el técnico responsable de una orden de servicio.',
         STATUS_ACTIVE),
    # STILL RESERVED. Each of these names a module M8 did not build: a
    # diagnosis needs a diagnosis record, a repair needs parts and execution,
    # quality control needs a checklist. A capability that can be granted but
    # that no endpoint consults is authority over absent code.
    # M9 — BR-005B. The module exists: a diagnosis, a versioned quote and the
    # customer's decision on it. ACTIVE for the same reason the M8 five are —
    # `/api/v1/internal/<slug>/service/` checks `has_capability` and nothing
    # else, with no legacy role path behind it.
    #
    # It covers composing and publishing, not reading: a colleague who may see
    # an order may see the quote on it, and requiring a second capability to
    # read what the order already shows would be authority theatre.
    _cap('service.diagnostic.manage', 'service', 'Diagnóstico y cotización',
         'Registrar diagnósticos y componer, publicar o anular cotizaciones.',
         STATUS_ACTIVE),
    # QUOTE-DECISION. Writing down that a customer approved or rejected a quote
    # —at the counter, by phone, by WhatsApp— is asserting somebody else's
    # consent. It is NOT part of `service.diagnostic.manage`: whoever composes
    # the price should not, by that alone, be able to declare it accepted. The
    # record always says a staff member wrote it and which one.
    _cap('service.quotes.record_decision', 'service', 'Registrar decisión del cliente',
         'Registrar la aprobación o el rechazo de una cotización que el cliente '
         'comunicó en persona, por teléfono o por mensaje.',
         STATUS_ACTIVE),
    # M10 — BR-005C. The module exists: an execution row with the bench work on
    # it, and parts consumed out of the order's own branch through the one
    # inventory primitive that writes stock. ACTIVE on the same terms as the
    # rest — every write calls `has_capability` and there is no legacy role
    # path behind it.
    #
    # IT IS NOT `inventory.adjust`, AND MUST NOT BECOME IT. This lets somebody
    # consume an approved part inside a repair they can already open. It does
    # not let them adjust a shelf, move stock between shops, or run a count;
    # those stay behind the inventory capabilities, and a technician holding
    # this one has no route to them. Authority follows the workflow, not the
    # table it happens to touch.
    _cap('service.repair.manage', 'service', 'Reparación',
         'Ejecutar la reparación y consumir los repuestos aprobados.',
         STATUS_ACTIVE),
    # M11 — BR-005D. The module exists: a tenant-configurable checklist, a
    # snapshot of it per inspection, and a pass that is computed from the
    # answers rather than asserted by the caller. ACTIVE on the same terms as
    # the rest — every write calls `has_capability`, no legacy role path.
    #
    # SEPARATE FROM `service.repair.manage` ON PURPOSE. A shop that wants a
    # second pair of eyes on finished work grants one and withholds the other,
    # and the platform must not make that impossible by folding them together.
    _cap('service.quality.manage', 'service', 'Control de calidad',
         'Ejecutar el control de calidad de una reparación terminada.',
         STATUS_ACTIVE),
    # M12 — BR-005E. ITS OWN CAPABILITY, and the justification matters because
    # the alternative was to reuse `service.orders.manage`.
    #
    # Handing a device back is a COUNTER act, not a workshop act. The person who
    # does it is often reception, and `service.orders.manage` is far wider than
    # that — it can move an order through the lifecycle and cancel it outright.
    # A shop that wants the front desk to release devices should not have to
    # hand them the technical machine to do it.
    #
    # The reverse also holds: a technician who repairs and inspects need not be
    # the one who releases the device, and a shop that wants those separate must
    # be able to say so.
    _cap('service.delivery.manage', 'service', 'Entrega',
         'Registrar la entrega de un equipo reparado a quien lo recoge.',
         STATUS_ACTIVE),
    # M12B. ITS OWN CAPABILITY, and the reasoning is the same one that gave
    # delivery its own — only sharper, because this is money.
    #
    # NOT `service.orders.manage`: that moves an order through its lifecycle and
    # can cancel it outright, and a shop should be able to let the till take
    # money without handing it the technical machine. NOT `inventory.adjust`
    # either, which is a different kind of value entirely.
    #
    # And NOT bundled into the technician preset. The owner's decision is that
    # authorised technicians manage the STATES of a repair; it does not follow
    # that every technician handles cash. A shop that wants theirs to can grant
    # this to a role of their own — which is exactly what a capability
    # catalogue is for.
    _cap('service.payments.manage', 'service', 'Cobro del servicio',
         'Registrar y reversar pagos recibidos por una reparación.',
         STATUS_ACTIVE),
    # SVC-PAY-01. TAKING money and CORRECTING the ledger are different acts.
    # A technician who hands a repaired device over can record what the
    # customer paid; undoing a recorded payment is an accounting correction and
    # stays with `service.payments.manage`, which keeps implying this one.
    _cap('service.payments.collect', 'service', 'Registrar cobro del servicio',
         'Registrar el dinero recibido por una reparación. No permite reversar.',
         STATUS_ACTIVE),

    # --- communications (M12C) ---
    #
    # ONE capability, not two. Composing and publishing a message to the
    # company is an authority; READING one's own inbox is not, and never was:
    # M12B's inbox endpoints ask for no capability at all because a person is
    # always entitled to the notices addressed to them. A `communications.view`
    # added for symmetry would be a permission that grants nothing, appear in
    # every role editor, and eventually be withheld from somebody by a shop
    # that assumed it meant something.
    _cap('communications.manage', 'communications', 'Comunicados internos',
         'Redactar y publicar comunicados internos para el personal.',
         STATUS_ACTIVE),
)

CAPABILITIES: dict[str, Capability] = {c.code: c for c in CAPABILITY_LIST}
ALL_CAPABILITY_CODES: frozenset[str] = frozenset(CAPABILITIES)
ASSIGNABLE_CAPABILITY_CODES: frozenset[str] = frozenset(
    c.code for c in CAPABILITY_LIST if c.is_assignable
)
RESERVED_CAPABILITY_CODES: frozenset[str] = ALL_CAPABILITY_CODES - ASSIGNABLE_CAPABILITY_CODES

#: TRADE-IN VALUATION PRO · Phase 1: the tariff's four authorities, all explicit grants.
TRADE_IN_TARIFF_CODES: frozenset[str] = frozenset({
    'sales.tradein.tariff.view', 'sales.tradein.tariff.manage', 'sales.tradein.tariff.approve',
    'sales.tradein.tariff.approve_own',
})

#: TRADE-IN VALUATION PRO · Phase 3: checking and valuing devices, explicit grants too.
TRADE_IN_ASSESSMENT_CODES: frozenset[str] = frozenset({'sales.tradein.view', 'sales.tradein.value',
                                                       'sales.tradein.approve', 'sales.tradein.approve_own'})

#: G6: the company's own SUNAT identity. Explicit grants too.
FISCAL_CREDENTIAL_CODES: frozenset[str] = frozenset({'sales.fiscal.credentials.view',
                                                     'sales.fiscal.credentials.manage'})

#: FISCAL-ANNUL-01: annulling or adjusting an issued document. Explicit grant.
FISCAL_ANNUL_CODES: frozenset[str] = frozenset({'sales.fiscal.annul'})

#: TRADE-IN PHOTO RETENTION (owner, 2026-12-07): holding and releasing the evidence of an assessment. Explicit grant.
TRADE_IN_EVIDENCE_CODES: frozenset[str] = frozenset({'sales.tradein.evidence_hold'})

#: MEDIA-OPT-01 · C+D: holding a device's photos out of the sold-device photo policy. Explicit grant.
UNIT_EVIDENCE_CODES: frozenset[str] = frozenset({'inventory.units.evidence_hold'})

#: POS-CUSTOM-01: selling custom lines at the till. Explicit grant (D-CUS-1).
POS_CUSTOM_LINE_CODES: frozenset[str] = frozenset({'sales.pos.custom_lines'})

#: Assignable, but never handed out by a preset: somebody grants them on purpose
#: from Roles (FINANCE-OBLIGATIONS-01, owner's P3, provisional). Neither the
#: `Administrador` preset nor the pre-RBAC legacy admin/superadmin matrix
#: (`tenancy.LEGACY_ROLE_CAPABILITIES`) holds them; only the platform master
#: resolves to everything. Nobody delegates what they do not hold, so at first
#: only the master can grant these.
EXPLICIT_GRANT_CODES: frozenset[str] = frozenset({
    'finance.payments.reverse', 'finance.adjust', 'finance.void', 'finance.dispute',
    'finance.receivables.manual', 'finance.export', 'finance.messages.prepare',
    'finance.templates.manage', 'finance.automation.manage',
    # DEC-INV-06: the separation of duties of a physical count is the default; skipping it is a choice.
    'inventory.counts.approve_own',
    # TRADE-IN VALUATION PRO (docs/adr-trade-in-valuation.md §4): D7 — nobody gains trade-in authority by default.
    *TRADE_IN_TARIFF_CODES,
    *TRADE_IN_ASSESSMENT_CODES,
    # G6 (docs/adr-g6-fiscal-credentials-per-company.md §5): whoever may sign in the company's name is chosen.
    *FISCAL_CREDENTIAL_CODES,
    # FISCAL-ANNUL-01 (owner, 2026-12-05): never granted automatically, not even to Ventas.
    *FISCAL_ANNUL_CODES,
    # TRADE-IN PHOTO RETENTION (owner, 2026-12-07): never Ventas or the technicians, not the default Administrador.
    *TRADE_IN_EVIDENCE_CODES,
    # MEDIA-OPT-01 · C+D: the same rule for a device's photos.
    *UNIT_EVIDENCE_CODES,
    # POS-CUSTOM-01 (D-CUS-1): not Ventas, not the default Administrador.
    *POS_CUSTOM_LINE_CODES,
})
#: Explicit grants that ONLY the platform master hands out (G6 P1, owner 2026-11-30): the master
#: chooses the company's fiscal officer, one person at a time. Whoever holds them, even with
#: `roles.manage` / `memberships.manage`, cannot put them in a role, assign or reactivate a role that
#: carries them (`tenancy.can_delegate_capabilities`).
MASTER_GRANT_ONLY_CODES: frozenset[str] = FISCAL_CREDENTIAL_CODES
#: What the `Administrador` preset of a new company holds.
DEFAULT_ADMIN_CAPABILITY_CODES: frozenset[str] = ASSIGNABLE_CAPABILITY_CODES - EXPLICIT_GRANT_CODES

assert len(CAPABILITIES) == len(CAPABILITY_LIST), 'códigos de capability duplicados'
assert EXPLICIT_GRANT_CODES <= ASSIGNABLE_CAPABILITY_CODES, 'concesión explícita de un código inexistente'
assert MASTER_GRANT_ONLY_CODES <= EXPLICIT_GRANT_CODES, 'un código que sólo concede el MASTER tiene que ser explícito'


def is_valid_capability(code: str) -> bool:
    return code in CAPABILITIES


def is_assignable_capability(code: str) -> bool:
    return code in ASSIGNABLE_CAPABILITY_CODES


def normalise_capabilities(codes) -> list[str]:
    """
    Validate and canonicalise a capability list coming from an API payload.

    Raises ValueError on an unknown or reserved code. Returns a sorted,
    duplicate-free list so a role's stored set is stable and diffable.
    """
    if codes is None:
        return []
    if isinstance(codes, str) or not hasattr(codes, '__iter__'):
        raise ValueError('Las capacidades deben enviarse como una lista de códigos.')

    cleaned: set[str] = set()
    for raw in codes:
        if not isinstance(raw, str):
            raise ValueError('Cada capacidad debe ser una cadena de texto.')
        code = raw.strip()
        if not is_valid_capability(code):
            raise ValueError(f'Capacidad desconocida: {code}')
        if not is_assignable_capability(code):
            raise ValueError(
                f'La capacidad "{code}" está reservada para un módulo que todavía '
                f'no existe y no puede asignarse.'
            )
        cleaned.add(code)
    return sorted(cleaned)


def serialise_catalog(include_reserved: bool = True) -> list[dict]:
    """Catalogue as plain data for the read-only API."""
    return [
        {
            'code': c.code,
            'module': c.module,
            'name': c.name,
            'description': c.description,
            'status': c.status,
            'assignable': c.is_assignable,
        }
        for c in CAPABILITY_LIST
        if include_reserved or c.is_assignable
    ]
