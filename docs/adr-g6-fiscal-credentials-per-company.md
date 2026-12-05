# ADR — G6: identidad fiscal y credenciales SUNAT por empresa

Estado: **ACEPTADA (decisiones definitivas del propietario P1–P7, 2026-11-30, §9). Implementación G6-1 en rama
(PR #478), sin fusionar, sin desplegar y apagada por defecto.**
Fecha: 2026-11-30. Decisión del propietario D2 (2026-11-30). Brecha G6 de
[sunat-estado-2026-11.md](sunat-estado-2026-11.md) (§4 y fila 7 de §6).

Límites de este trabajo: no se tocó producción, no se llamó a SUNAT, no se usó ni se migró ninguna credencial real,
no se activó nada. Todos los certificados de las pruebas se generan al vuelo y son de prueba.

---

## 1. Estado actual (master `d9500293`, producción R16 `fc8a9384`, esquema 0199)

- **Una sola identidad fiscal por instalación.** La Clave SOL (RUC, usuario, clave) y el certificado PKCS#12 viven
  en la consola de integraciones (`IntegrationConfig`, proveedor `sunat`, `SCOPE_PLATFORM`, `company` nulo),
  cifrados con `APP_CONFIG_ENCRYPTION_KEY` (`integrations/secret_store.py`). Si la consola no tiene fila, se leen
  las variables `FISCAL_*` del servidor.
- **El emisor es la empresa del RUC de la Clave SOL.** `fiscal_config.resolve_credentials(company)` devuelve esas
  credenciales a cualquier empresa, y `issuer_problems` las niega si el RUC de la empresa (o del documento) no es el
  de la SOL (#461, G3). En producción, `resolve_environment(company)` exige además que la empresa sea **la única
  activa** con ese RUC (`production_issuer`).
- **Series**: ya son por empresa, sucursal y ambiente (`FiscalSeries`, `resolve_series`). G6 no las cambia.
- **Ambiente, encendido y pausa**: de la instalación (consola SUNAT + `FISCAL_PRODUCTION_ENABLED`).
- **Permisos**: la consola y el panel de series son sólo del MASTER (`IsPlatformAdmin`).
- **Auditoría**: cada cambio de la consola deja `integration_*` en `AdminAuditLog`, con nombres de campos, nunca
  valores. Cada negativa al emitir deja `fiscal_issue_refused` / `fiscal_submit_refused` con la empresa.

Consecuencia: en una instalación con varias empresas **sólo emite la empresa del RUC de la Clave SOL**. Es seguro
(nadie emite con la identidad de otro), pero ninguna otra empresa puede emitir.

## 2. Modelo de amenazas

| # | Amenaza | Control |
|---|---|---|
| A1 | **Uso cruzado**: la empresa B firma o envía con la SOL o el certificado de A | Resolución por empresa: B sólo recibe **sus** credenciales activas. El respaldo a las de la instalación se concede sólo a la **única empresa activa con el RUC** de esas credenciales; cualquier otra recibe una negativa. Y `issuer_problems` sigue comprobando RUC de la SOL = RUC del emisor en cada firma y envío (defensa en profundidad). |
| A2 | Un id enviado por el navegador elige la empresa ajena | La empresa se resuelve en el servidor (`_company_context`, parámetro `company` sólo selecciona entre las accesibles). La credencial nunca se pide por id. |
| A3 | **Fuga de secretos** por API, bitácora, log, volcado o traza | Los secretos sólo existen sellados (Fernet/`MultiFernet`), con un contexto que ata el texto a **su fila** (`fiscal_credential|<empresa>|<ambiente>|<seal_id>`). Las API devuelven «configurado sí/no, cuándo, quién». La auditoría guarda nombres de campos y la huella parcial del certificado (pública). Ningún `logger` recibe valores. Una versión retirada o revocada **pierde** sus secretos (restricción de base de datos). |
| A4 | Pegar el texto sellado de una fila en otra | El contexto sellado incluye empresa, **ambiente** y `seal_id` único: el texto de otra fila, o la misma fila leída como de otro ambiente, no abre. |
| A5 | **Rotación** que deja comprobantes sin salida | La rotación exige el mismo RUC (el de la empresa). Enviar y consultar lo ya firmado no usa el certificado (`signing=False`), así que un documento firmado con la versión anterior se envía con la nueva. |
| A6 | **Respuestas inciertas** (envío sin respuesta) tras rotar o revocar | La conciliación (`getStatusCdr`) usa la SOL vigente del mismo RUC. Revocar una credencial de PRODUCCIÓN se niega mientras la empresa tenga comprobantes de producción (como «Revocar» en la consola). |
| A7 | Escalada: un administrador de empresa se concede el permiso, o quien lo recibió lo reparte | Capacidades de **concesión explícita** (`EXPLICIT_GRANT_CODES`) y **sólo del MASTER** (`MASTER_GRANT_ONLY_CODES`, P1): ningún preset, rol sembrado ni rol heredado las tiene, y `can_delegate_capabilities` niega a cualquiera que no sea el MASTER crear, editar, asignar o reactivar un rol que las lleve, aunque las tenga. PRODUCCIÓN exige además ser MASTER (P2). |
| A8 | Activar credenciales de producción por error | Texto `PRODUCCION <RUC>`, `FISCAL_PRODUCTION_ENABLED` encendido, certificado no autofirmado y con el RUC en el sujeto, y la verificación local aprobada. Usarlas sigue gobernado por `resolve_environment` (consola en producción, consulta encendida, emisor único). |
| A9 | Un tenant copia el RUC de otro en su ficha | El respaldo exige **una sola** empresa activa con ese RUC: con dos, ninguna lo recibe (falla cerrado). Con el interruptor encendido, **nadie asigna ni quita el RUC de las credenciales de la instalación** (`tax_id_change_problem`, en la ficha y al crear empresas): si la dueña estuviera inactiva, otra no puede quedarse con el respaldo tomando su RUC. Las credenciales propias toman el RUC de la ficha, y sin la Clave SOL y el certificado reales de ese RUC no hay nada que firmar. Desde P6 (§12): **un RUC es de una sola empresa activa** por instalación, con o sin interruptor: crear, cambiar el RUC o reactivar una empresa con un RUC en uso se niega bajo bloqueo, y activar una credencial también; un índice único parcial lo respalda en la base. |
| A10 | Mensajes de error que revelan datos | Las negativas no nombran RUC ajenos, usuarios SOL ni valores; dicen qué falta y dónde se configura. |
| A11 | Pérdida de `APP_CONFIG_ENCRYPTION_KEY` | Igual que hoy: las credenciales se vuelven a escribir. `reseal_integration_secrets` vuelve a sellar también las credenciales por empresa tras rotar la clave raíz. Recuperación de una versión destruida: §11 (backup cifrado, manual). |
| A12 | **Cambio de ambiente entre resolver y firmar**: un comprobante BETA firmado con lo de PRODUCCIÓN, o al revés | `resolve_credentials` lee el ambiente **una vez** (el del documento si lo hay) para elegir la versión y para juzgarla, y marca el resultado con él (`environment`). Quien firma un comprobante, nota, resumen o baja compara esa marca con el ambiente del documento y se niega si difieren (`refuse_credentials_of_another_environment`). Enviar y consultar ya usaban el ambiente del documento. |

## 3. Modelo de datos (migración `0201_fiscal_credential`)

Un modelo nuevo, `FiscalCredential`: **una fila por versión** de la identidad de una empresa en un ambiente.

| Campo | Qué guarda |
|---|---|
| `company`, `environment` (`beta`/`production`), `provider` (`sunat_see`: SEE-Del contribuyente; el único que implementa el código) | de quién, dónde y por qué vía |
| `version` | 1, 2, 3… por empresa y ambiente |
| `status` | `draft` → `active` → `retired` (rotada) o `revoked` |
| `ruc` | instantánea del RUC de la empresa al crear el borrador; se vuelve a exigir igual al activar y en cada firma |
| `sol_user` | usuario SOL (no secreto, pero sólo se muestra enmascarado) |
| `seal_id`, `sealed_secrets` | `sol_password`, `certificate_p12`, `certificate_password`, sellados juntos para esta fila |
| `secret_meta` | por secreto: configurado, cuándo, quién. Nada del valor |
| `certificate_*` | huella SHA-256, vigencia, autofirmado, RUC en el sujeto: metadatos públicos para el panel y la auditoría |
| `validated`, `last_verified_*` | resultado de la última **verificación local** (sin red) sobre esta versión exacta |
| `row_version` | concurrencia optimista: cada escritura nombra la versión que leyó |
| `created_*`, `activated_*`, `ended_*`, `end_reason` | historial de rotación |

Restricciones de base de datos:
- una sola `active` y un solo `draft` por empresa y ambiente (índices únicos parciales);
- **P6**: un RUC tiene a lo sumo **una** versión `active` por ambiente en toda la instalación
  (`fiscal_credential_one_active_per_ruc`, índice único parcial sobre `(ruc, environment)` con `status='active'`);
- `version` único por empresa y ambiente;
- una fila `retired` o `revoked` **no puede** tener `sealed_secrets` (los secretos se destruyen al retirarla);
- `status`, `environment` y `provider` dentro de sus valores.

Descartado: reutilizar `IntegrationConfig` con `SCOPE_COMPANY`. No tiene historial de versiones (borrador y activa
se sobrescriben), mezcla la identidad fiscal con «encendido/pausa/ambiente» de la instalación y sus guardas
(`activation_guard`, `production_activation_problems`) suponen una sola fila de plataforma. Un modelo propio deja la
consola intacta (requisito: no retirar el mecanismo actual).

## 4. Resolución y compatibilidad

Interruptor de instalación nuevo: **`FISCAL_COMPANY_CREDENTIALS_ENABLED`**, apagado por defecto
(`deploy/.env.production.example` = 0; `deploy/preflight.py` lo conoce).

**Apagado (por defecto)**: `resolve_credentials` hace exactamente lo de hoy. Las credenciales por empresa se pueden
preparar, verificar y activar en el panel, pero **no se usan para emitir**; el panel lo dice.

**Encendido**, para `resolve_credentials(company, signing, issuer_tax_id)`:

1. El interruptor de emisión de la instalación (`fiscal_enabled()`: consola SUNAT o `FISCAL_ENABLED`) sigue
   mandando. Apagado, nadie emite.
2. `environment = resolve_environment(company)` — sin cambios (producción sólo para el emisor de la consola).
3. Si la empresa tiene una versión **activa** para ese ambiente → ésas.
4. Si no, **respaldo de compatibilidad**: las credenciales de la instalación (consola, o `FISCAL_*`) **sólo** si
   `company` es la única empresa activa con su RUC (`production_issuer`). Cualquier otra empresa recibe:
   «Esta empresa no tiene credenciales SUNAT propias activas para el ambiente «beta». Se configuran en
   Configuración › Credenciales SUNAT.» — sin RUC ajeno.
5. Siempre `_checked`: par de firma legible y que casa, `issuer_problems` (RUC, vigencia, y en producción RUC en el
   sujeto y no autofirmado), juzgado con **el mismo ambiente** con que se eligió la versión (A12). El resultado
   lleva ese ambiente (`environment`) y los firmantes lo comparan con el del documento.

**Ambiente del documento.** Enviar o consultar un comprobante existente usa la versión del ambiente **del documento**
(`resolve_credentials(..., environment=)`, desde `resolve_provider` y `resolve_consult_provider`): consultar un
comprobante de producción nunca lleva la Clave SOL de BETA.

`fiscal_preflight` sigue la misma resolución y dice el origen («credenciales propias, versión N» o «de la
instalación») sin imprimir valores. Cuando la **consola** pregunta por sus propias credenciales (reencender o
seguir en producción), el preflight las juzga a ellas (`console_only`), nunca a la versión propia de la empresa.

Limitación hasta encender el interruptor (requisito del propietario): **ninguna otra empresa emite con la identidad
fiscal de Black Dog Store**. Se conserva por `issuer_problems` (apagado) y por el respaldo atado al RUC (encendido).

**No cambia en G6-1** (queda para **G6-2**, aprobada por el propietario como fase posterior con su propia ADR, P5):
- encendido, pausa y ambiente siguen siendo de la instalación (consola SUNAT);
- producción para una empresa que no sea la emisora de la consola;
- retirar el mecanismo de la consola o de `FISCAL_*`.

## 5. Permisos

| Capacidad | Para qué | Concesión |
|---|---|---|
| `sales.fiscal.credentials.view` | ver el estado enmascarado y el historial de su empresa | explícita |
| `sales.fiscal.credentials.manage` | guardar y descartar borradores, verificar, activar (rotar) y revocar en BETA; preparar y comprobar un borrador de PRODUCCIÓN | explícita |
| MASTER (además) | activar, revocar o descartar el borrador de credenciales de **PRODUCCIÓN** | — |

**Quién concede (P1).** Sólo el MASTER, una persona a la vez: crea (o reutiliza) un rol con
`sales.fiscal.credentials.view` y, si corresponde, `.manage`, y lo asigna al responsable fiscal designado. Nadie más
puede crear, editar, asignar ni reactivar un rol con esos códigos, **aunque los tenga** (`MASTER_GRANT_ONLY_CODES` en
`capabilities.py`, comprobado en `tenancy.can_delegate_capabilities`, que guarda crear y editar un rol, asignarlo,
reactivar un rol o una asignación, conceder un rol heredado y crear una invitación de personal). **Ninguna invitación
de personal lleva esos códigos**, la cree quien la cree (también el MASTER): se niega al crearla, al **reenviarla**
(no sale un enlace que sólo podría fallar) y otra vez al aceptarla, con el rol tal como está en cada momento. Una invitación sobrevive a quien la envió (cualquiera con
`memberships.manage` la reenvía, y su rol puede ganar códigos antes de aceptarse), así que no se confía en quién
invitó. El MASTER concede el rol a la persona **ya dentro**, en un acto aparte. Desactivar a una persona retira sus asignaciones; reactivarla no las devuelve. Nunca se conceden solos: no están en ningún
preset (`PRESET_ROLES`), en la matriz heredada (`LEGACY_ROLE_CAPABILITIES`) ni en `DEFAULT_ADMIN_CAPABILITY_CODES`.

**Concurrencia optimista.** Guardar nombra la `row_version` del borrador; comprobar, activar, descartar y revocar
nombran la versión que la persona tiene en pantalla por su **id y su `row_version`** (dos filas pueden llegar a la
misma `row_version`: sólo el id las distingue). Si otra persona la cambió (por ejemplo, activó una versión nueva), la
respuesta es 409 y no se toca nada; una revocación negada así se audita (`stale`). Revocar nunca destruye «lo que esté activo ahora», sólo lo que se vio. El panel recarga siempre
la empresa que muestra (`?company=` con su id), no la que se elija después en otra pestaña.

**Instalación nueva (ajuste de 0201).** La migración 0061 construye el rol sembrado `Administrador` leyendo el
catálogo **vivo**; en una base nueva ese rol ya tendría los dos códigos cuando corre 0201. `0201::strip` se los
quita, **sólo** al rol con slug `administrador` y **sólo** si la base no tiene ningún `Membership` (nadie trabaja
en ella todavía, así que nadie pudo concederlos a propósito). En una base con datos no toca nada, y su reversa no
hace nada. Es la misma reparación que 0157, 0163 y 0194.

En G6-1 sólo se activan credenciales de PRODUCCIÓN para la **empresa emisora de la consola** (la dueña del RUC de la
instalación): para cualquier otra no se podrían usar, porque `resolve_environment` sólo le da producción a ésa.

La empresa se resuelve en el servidor; sin la capacidad en esa empresa, 403. Sin legado: ningún rol anterior a RBAC
la recibe.

## 6. Auditoría (`AdminAuditLog`, siempre con `company`, `target_type='fiscal_credential'`)

`fiscal_credential_draft_saved` (campos y secretos cambiados, por nombre) · `fiscal_credential_draft_discarded` ·
`fiscal_credential_verified` (resultado) · `fiscal_credential_revoke_refused` · `fiscal_credential_activated` (ambiente, versión, versión anterior, huella
parcial y vencimiento del certificado) · `fiscal_credential_rotated` (de versión N a M) · `fiscal_credential_revoked`
· `fiscal_credential_activation_refused` (motivo, sin valores) · `fiscal_credential_imported` (procedimiento de
migración, §7). Las negativas al emitir siguen en `fiscal_issue_refused`/`fiscal_submit_refused`.

## 7. Migración de credenciales reales (P4: no ahora; orden del propietario)

**No se migra nada en este PR ni en su despliegue.** El comando `fiscal_credentials_from_installation` es el único
camino y **por defecto no escribe** (ensayo: dice con sí/no el origen, si la empresa es dueña del RUC, si hay activa
o borrador, el ambiente y la vigencia; no imprime RUC, usuario, clave ni certificado). Con
`--apply --confirm "MIGRAR <RUC>"` crea **sólo un borrador** de la empresa dueña del RUC; no activa nada ni toca la
consola.

Orden decidido por el propietario (2026-11-30), cada paso con su propio GO y bajo `prod_lock.sh`:

1. Desplegar **R17**.
2. Integrar y ensayar **R18** con G6-1 (`deploy/rehearsal.sh`).
3. Desplegar R18 con `FISCAL_COMPANY_CREDENTIALS_ENABLED=0` (apagado).
4. Comprobar que el flujo fiscal anterior sigue igual (`fiscal_preflight --company black-dog-store` sin cambios,
   emisión BETA como antes).
5. Diagnosticar las credenciales actuales y el entorno (consola o `FISCAL_*`, vigencia, RUC), sin imprimir valores.
6. Preparar la migración de las credenciales actuales a un **BORRADOR** de Black Dog Store
   (`fiscal_credentials_from_installation --company black-dog-store`, primero ensayo, luego `--apply` con backup
   previo).
7. Validar el borrador («Comprobar» en el panel: local, sin red).
8. **GO específico** para activarlo (y, aparte, para encender el interruptor, recreando sólo el backend:
   `up -d --no-deps --no-build backend`, nunca `restart`).
9. Verificar que **no cambió** la identidad fiscal de los documentos: el RUC, el certificado autorizado, las series y
   el emisor de cada comprobante son los mismos que antes (`fiscal_preflight` dice «credenciales propias de la
   empresa (versión 1)» y GO; huella del certificado igual a la de la consola).

**Vuelta atrás**, en este orden y sin pérdida: apagar el interruptor (vuelve exactamente al comportamiento de hoy);
o revocar la versión de la empresa (vuelve al respaldo, que sigue siendo sólo para la dueña del RUC). La consola no
se toca en ningún paso.

## 8. Plan de release

- **No entra en R17** (`d9500293`, congelada, sin migraciones). G6-1 va en una release propia (R18 o la que decida el
  propietario) con **su SHA, su kit y su ensayo**.
- Migración `0201_fiscal_credential`: aditiva (tabla nueva, sin datos de credenciales). **Depende de
  `0200_fiscal_submission_unknown`** (#467, G5, fusionado en master `cc408a38`): se escribió sobre 0199 mientras #467
  estaba abierto y se re-apuntó al fusionarse #467. El grafo de `store` tiene **una sola hoja**: 0201.
- **La guarda de 0200 viaja también en 0201** (revisión de #478): una reversa a 0199 deshace 0201 (borra
  `store_fiscalcredential`) antes de llegar a 0200, cuya reversa se niega mientras se guarde un CDR descartado como
  evidencia; negada allí, la cadena quedaría a medio deshacer. Por eso 0201 hace la misma pregunta
  (`refuse_reverse_with_discarded_cdrs`, su copia) **antes de deshacer nada propio**: en la lista va justo antes de su
  propia guarda, así que en la reversa corre después de las guardas de cotizaciones y de parte de pago y antes de
  borrar la tabla. `NODES`/`TRADE_IN_NODES` de `test_migration_reverse_guards` incluyen 0200 y 0201, y
  `test_sunat_g6_decisions.SubmissionUnknownGuardTest` exige esa guarda en todo nodo que dependa de 0200.
- **Ensayo de ida y vuelta** (2026-12-03, base desechable en PostgreSQL local): 0201 → 0199 → 0201 vacía, bien; con
  una credencial con secretos, la reversa se niega en 0201 (su propia guarda); sin secretos pero con un CDR descartado
  (bytes, o sólo su hash), se niega en 0201 con la copia de la guarda de 0200, **con la tabla de credenciales
  intacta**; sin nada que proteger, vuelve a 0199 y avanza otra vez a 0201.
- Orden de 0201: (1) **auditoría P6** `refuse_duplicate_active_rucs`, que se detiene si dos empresas activas comparten
  RUC (§12); (2) la tabla con sus restricciones; (3) el ajuste de instalación nueva `strip` (§5); (4) la guarda de 0200
  (`refuse_reverse_with_discarded_cdrs`); (5) las guardas de reversa propia y de la cadena.
- Termina con las guardas de reversa de la cadena (`refuse_reverse_with_trade_in_tickets`,
  `refuse_reverse_with_quote_tickets`) y una propia: **no se deshace mientras exista una credencial con secretos**
  (borrar la tabla destruiría credenciales); nombra el comando para revocarlas antes.
- Vuelta atrás de código a R17: segura con el interruptor apagado (el código anterior ignora la tabla). Con el
  interruptor encendido y empresas emitiendo con credenciales propias, volver atrás deja a esas empresas sin emitir
  (falla cerrado por `issuer_problems`, nunca con la identidad de otro).
- Kit: auditoría de RUC duplicados de sólo lectura (hecha en producción el 2026-11-30: una empresa con RUC, ningún
  duplicado) → backup verificado → `migrate` con `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'` →
  `showmigrations` → `fiscal_preflight --company black-dog-store` sin cambios → interruptor sigue en 0.
- Ensayo: `deploy/rehearsal.sh` con la migración y la reversa vacía.

## 9. Decisiones del propietario (definitivas, 2026-11-30)

- **P1 — quién gestiona.** El **MASTER** gestiona las credenciales. Puede conceder `sales.fiscal.credentials.view`
  y/o `.manage`, **individualmente**, a un responsable fiscal designado. Nunca se conceden solos a roles, presets ni
  administradores existentes. Aislamiento por empresa y capacidad explícita. *Implementación*: §5
  (`MASTER_GRANT_ONLY_CODES`, ajuste de instalación nueva de 0201); pruebas en `test_sunat_g6_decisions.py::P1*`.
- **P2 — PRODUCCIÓN.** En G6-1 sólo el MASTER activa, revoca o descarta credenciales de PRODUCCIÓN; `.manage` no
  basta (puede preparar y comprobar el borrador). No se amplía aquí: delegar producción es **G6-2**, con su ADR.
  *Implementación*: `fiscal_credentials._master_only`; pruebas `P2ProductionIsTheMastersTest`.
- **P3 — rotación.** Se mantiene: al rotar o revocar, la versión anterior **pierde sus secretos** en la misma
  transacción (restricción `CHECK` en la base). Quedan su historial: versión, RUC, usuario SOL, huella y vigencia del
  certificado, quién y cuándo la activó y la retiró, motivo. Ningún valor secreto de una versión reemplazada se puede
  recuperar desde la aplicación. La versión nueva se valida **entera antes** de rotar: comprobación local aprobada
  sobre esa misma versión (`validated` + `row_version`), texto de confirmación, interruptores de producción, P6, y
  `_local_problems` otra vez (abre el PKCS#12, par de firma, RUC, vigencia, reglas del ambiente) **antes** de tocar
  la activa; cualquier fallo, incluido uno a mitad de la escritura, deshace todo y deja la activa como estaba.
  Recuperación: §11. *Pruebas*: `P3RotationTest`.
- **P4 — migración de Black Dog Store.** No se migra ahora. Orden de 9 pasos: §7.
- **P5 — G6-2.** Aprobada como **fase posterior y separada**, con su propia ADR (otro trabajo la redacta): interruptor
  y ambiente por empresa, pausa, estado y diagnóstico, series, credenciales, concurrencia, auditoría, permisos e
  idempotencia. El interruptor global sigue como defensa adicional. **G6-1 no la implementa.**
- **P6 — RUC único.** Dos empresas **activas** emisoras no usan el mismo RUC en una instalación. Se audita antes de
  restringir (producción, sólo lectura, 2026-11-30: una empresa con RUC, ningún duplicado); nunca se modifican,
  fusionan ni desactivan filas históricas automáticamente. Diseño: §12.
- **P7 — modalidad.** Emisión **directa a SUNAT** (SEE del contribuyente) primero; PSE/OSE en el futuro. Se conserva la
  abstracción de proveedor (`provider`, hoy sólo `sunat_see`, con su `CHECK`); no se escriben adaptadores falsos.

## 10. Revisión independiente (2026-11-30)

Una revisión independiente del diff (seguridad y fallos silenciosos) no encontró P0 ni P1. Se corrigieron en el
mismo PR: la consulta de CDR usa la versión del ambiente del documento (P2); el RUC de la instalación no se asigna
ni se quita con el interruptor encendido (P2); el panel nombra la empresa que muestra en cada escritura, para que
otra pestaña no cambie el destino de una clave (P2); descartar un borrador de producción es del MASTER; producción
sólo para la emisora de la consola; el preflight de la consola juzga sus propias credenciales; el historial no dice
«configurado» de una versión sin secretos; el panel puede indicar un certificado sin contraseña; y las negativas a
revocar se auditan. Queda anotado: `reseal_integration_secrets` no escribe bitácora (operación de servidor, sin
empresa), y la numeración 0201 depende de qué se fusione antes (§8).

## 11. Recuperación de una versión destruida (P3)

La aplicación **no** guarda copias de los secretos de una versión reemplazada o revocada y **no** tiene ninguna
pantalla, API ni comando para restaurarlos. Lo normal ante una rotación equivocada es **volver a cargar** la Clave SOL
y el certificado correctos como borrador nuevo, comprobarlo y activarlo (otra rotación).

Si eso no es posible (el certificado ya no está en manos del contribuyente), la única recuperación es **manual,
desde el backup cifrado** de la base, con acceso restringido:

1. **Quién**: el operador de producción con GO explícito del propietario para esa operación (`prod_lock.sh`, un solo
   ejecutor). Nadie desde la aplicación.
2. **De dónde**: el backup cifrado de la base anterior a la rotación (los `pg_dump` del kit). El texto sellado de la
   fila sólo se abre con la `APP_CONFIG_ENCRYPTION_KEY` (o la anterior, si se rotó la clave raíz) y con el contexto
   de **esa** fila (`fiscal_credential|<empresa>|<ambiente>|<seal_id>`).
3. **Dónde**: se restaura el backup en una base **aislada y desechable**, nunca sobre producción. Allí se abre la
   versión antigua y se vuelve a escribir su contenido, por el panel o el servicio de la aplicación, como **un
   borrador nuevo** en la instalación viva (nunca copiando `sealed_secrets` de una fila a otra: el contexto lo
   rechaza). Ese borrador sigue el camino normal: comprobar, GO, activar.
4. **Nunca**: imprimir, registrar ni copiar los valores a un ticket, chat o archivo; restaurar automáticamente;
   reponer `sealed_secrets` en la fila retirada (la restricción `fiscal_credential_ended_without_secrets` lo impide).
5. **Después**: destruir la base aislada y dejar constancia (quién, cuándo, qué versión, sin valores) en la bitácora de
   operación.

## 12. RUC único por instalación (P6)

**Regla.** Un RUC no blanco pertenece, como mucho, a **una empresa activa** de la instalación, y tiene como mucho
**una** credencial activa por ambiente. Se aplica con el interruptor apagado o encendido.

**Validación transaccional** (`fiscal_credentials.claim_ruc_problem` y `ruc_taken`):
- Se juzga sólo **una toma**: crear una empresa con RUC, cambiar su RUC o **reactivar** una empresa con RUC
  (`settings_views` PATCH de la ficha, `tenant_views` POST y PATCH de empresas) y **activar** una credencial
  (`fiscal_credentials._activate`; una empresa inactiva no activa nada).
- Dentro de la transacción que escribe: se bloquea la fila de la propia empresa (`select_for_update`) y luego un
  **bloqueo consultivo de PostgreSQL por RUC** (`pg_advisory_xact_lock` sobre `fiscal-ruc|<RUC>`). El bloqueo es
  sobre el **nombre** porque la fila que chocaría puede no existir todavía (una empresa que se está creando); con él,
  dos tomas simultáneas del mismo RUC se ponen en fila y la segunda ve lo que escribió la primera. Un solo orden de
  bloqueo en todas partes, sin ciclos: fila de la empresa `FOR NO KEY UPDATE` → sus filas de credenciales → RUC →
la versión activa anterior de la misma empresa. `no_key` porque un alta que sólo **referencia** a la empresa (un
comprobante, una nota, un intento que se emite mientras tanto) toma `FOR KEY SHARE`, que ese bloqueo no frena: la
emisión nunca espera a una operación de credenciales, y la emisión no toma ninguno de estos bloqueos (sólo lee la
versión activa). `reseal_all` (rotación de la clave raíz) sigue el mismo orden: primero las empresas por `pk`, luego
sus filas por `(empresa, pk)`.
- «En uso» = otra empresa **activa** con ese RUC en su ficha, o **cualquier** otra empresa (activa o no) con una
  credencial activa de ese RUC. El RUC de una empresa desactivada queda libre cuando se revocan sus credenciales.
- También el **admin de Django** (`CompanyAdmin`): hace las mismas dos preguntas que el panel y la API de empresas
  (`tax_id_change_problem`, que con el interruptor encendido no deja mover el RUC de la instalación, y P6). El
  formulario las hace y `save_model` las repite bajo el bloqueo, con la escritura (403 sin escribir).
- Los RUC se comparan sin espacios, tabuladores ni saltos de línea alrededor (en SQL con `REGEXP_REPLACE` y
  `[[:space:]]`; `TRIM` sólo quita espacios), igual que `strip()` en la auditoría de 0201.
- La negativa es **genérica** (`RUC_UNAVAILABLE`, código `ruc_unavailable`, 409 en la ficha y en empresas, error de
  campo `ruc` al activar, auditado como `fiscal_credential_activation_refused`): no nombra a la otra empresa, ni sus
  datos, ni repite el RUC.
- Editar otra cosa de una empresa que **ya** comparte RUC (duplicado histórico) no se niega: no es una toma, y los
  datos históricos no se tocan.

**Restricción de base de datos.** `fiscal_credential_one_active_per_ruc`: índice único parcial sobre
`FiscalCredential(ruc, environment)` con `status='active'`. Es el respaldo de la validación: si dos activaciones la
eludieran, la segunda choca, se traduce en la misma negativa genérica y se deshace entera (la versión anterior sigue
activa). Va en 0201 (tabla nueva: no puede chocar al crearse).

**Por qué no un índice único en `store_company.tax_id`.** `Company.tax_id` es un texto libre (`blank=True`) que hoy
usan también empresas sin emisión y filas históricas; las pruebas comparten RUC entre empresas a propósito para
ejercitar los cierres por ambigüedad (`production_issuer`), y un índice obligaría a corregir datos al migrar, que P6
prohíbe. La validación con bloqueo cubre todos los caminos de la aplicación que escriben el RUC o reactivan; un
cambio hecho a mano en la base por debajo de la aplicación sigue fallando cerrado (dos empresas con el RUC: ninguna
es emisora de producción ni recibe el respaldo de la instalación).

**Guarda de la migración.** `0201::refuse_duplicate_active_rucs` corre **antes** de crear nada: si dos empresas
activas comparten un RUC no blanco (comparado sin espacios), **se detiene** con un mensaje que dice cuántos RUC y
cuántas empresas, sin nombrarlos, y la consulta SQL para que el operador los vea. **No corrige datos**: qué empresa
conserva el RUC lo decide el propietario.

*Pruebas*: `test_sunat_g6_decisions.py::P6OneRucOneActiveCompanyTest`, `P6MigrationStopsOnDuplicatesTest` y
`TwoClaimsOfOneRucAtOnceTest` (dos tomas simultáneas en hilos con `TransactionTestCase`; sin el bloqueo, las dos
pasan).

## 13. Qué cambia aunque el interruptor esté apagado (dicho con exactitud)

«Apagado = exactamente lo de hoy» vale para **qué credenciales se usan**: las de la instalación, sólo para la empresa
de su RUC. Hay tres diferencias deliberadas, y ninguna emite con otra identidad:

1. **Un solo ambiente de punta a punta.** `resolve_credentials` marca las credenciales con el ambiente para el que se
   resolvieron y los firmantes se niegan si no es el del documento. Si la consola cambia de ambiente justo entre
   resolver las credenciales (antes de reservar el número) y crear el documento, la respuesta es **503 con el número
   ya reservado**. El documento queda creado y sin firmar; **el reintento firma ESE documento con ESE número** y no
   crea otro (`SwitchOffDifferencesStayHarmlessTest`), **mientras el servidor siga en el ambiente nuevo**. Si la
   consola vuelve al ambiente anterior, ese documento (del ambiente nuevo) sigue negado: no se firma en otro ambiente
   (`refuse_signing_in_another_environment`), y queda sin firmar hasta que el servidor vuelva a su ambiente. Es lo
   correcto: nunca se firma un comprobante con lo de otro ambiente. Antes se habría firmado con las reglas del
   ambiente anterior.
2. **P6 se aplica siempre**: tomar un RUC que usa otra empresa activa responde 409 `ruc_unavailable` con el
   interruptor encendido o apagado.
3. **P1 se aplica siempre**: los códigos de credenciales sólo los concede el MASTER, y ninguna invitación los lleva.

## 14. Una sola integración SUNAT (SUNAT-UNIFY-01, decisión del propietario 2026-12-05)

**Por qué había dos pantallas.** La consola de integraciones (Configuración › Integraciones › SUNAT, proveedor
`sunat`, sólo MASTER) nació antes de G6 y guarda las credenciales **de la instalación**: ambiente, prueba, activación y
pausa. G6 añadió las versiones **propias de cada empresa** en otra pantalla (Configuración › Credenciales SUNAT), con su
propio permiso, porque la emisión multiempresa no puede leer las credenciales de otro. Las dos capas son correctas;
lo que sobraba era pedir al propietario que escribiera dos veces las mismas credenciales y verlas en dos sitios.

**Decisión.**

1. **Una entrada**: Configuración › Integraciones › SUNAT (`/admin/settings/integrations/sunat`, MASTER) reúne, en este
   orden: estado, identidad fiscal, credenciales y certificado, series, ambiente, pruebas de conexión, activación y
   pausa, diagnóstico. Reutiliza el editor de la consola, el panel de credenciales G6 y el de series: no hay una
   tercera integración ni proveedor nuevo. La ruta `/admin/settings/fiscal-credentials` sigue sirviendo a quien tiene la
   concesión explícita `sales.fiscal.credentials.*` (no MASTER); al MASTER el menú sólo le muestra «Integraciones».
2. **Las credenciales se escriben una vez.** `fiscal_credentials.import_from_installation` copia las de la consola a un
   **borrador** de la empresa dueña de su RUC, en BETA o en PRODUCCIÓN, y lo comprueba en local (sin red). Sólo el
   MASTER, con la palabra `MIGRAR <RUC>` (BETA) o `MIGRAR PRODUCCION <RUC>` (PRODUCCIÓN): una confirmación de BETA nunca
   abre producción. Antes de escribir exige: empresa activa y única dueña del RUC, RUC de la consola = RUC de la
   empresa, usuario y Clave SOL presentes, certificado que abre y vigente; para PRODUCCIÓN, además, certificado **no
   autofirmado** y **con el RUC de la empresa**. **Idempotente**: si un borrador o la versión activa ya tienen
   exactamente esas credenciales (comparadas en memoria, en tiempo constante) no escribe nada; nunca sustituye un
   borrador distinto ni una versión activa distinta. Nunca activa. Audita `fiscal_credential_imported` y
   `fiscal_credential_import_refused` (sin valores). API: `POST /api/admin/fiscal-credentials/<ambiente>/import/`;
   comando: `fiscal_credentials_from_installation --environment beta|production` (por defecto, el de la consola, como
   antes).
3. **Estado real, sin secretos**: `GET /api/admin/fiscal-overview/?company=<id>` (MASTER, sólo lectura) devuelve la
   consola (ambiente, habilitada, pausa, última prueba), los tres interruptores del servidor, el ambiente que usaría la
   emisión (`resolve_environment`, o su negativa: nunca «BETA» por defecto), y por ambiente: versión propia activa y
   borrador (nunca un borrador como activo), estado de la migración (`pending`, `prepared`, `active`, `blocked`,
   `not_owner`, `other_draft`, `other_active`, `unavailable`), de quién leería la emisión las credenciales
   (`company`, `installation`, `none`), series y preflight.
4. **Fuente definitiva**: con `FISCAL_COMPANY_CREDENTIALS_ENABLED` encendido, la versión **propia y activa** de la
   empresa. La consola sigue guardando las credenciales de la instalación como **origen de la migración** y respaldo
   sólo para la dueña de su RUC (§4); no se borran en esta fase: retirarlas tendrá su propio procedimiento y GO.
5. **Sin esquema nuevo**: todo usa `FiscalCredential` (0201) e `IntegrationConfig`. Una vuelta atrás de código a R18.1
   conserva las versiones y los borradores creados (las filas son las mismas).

**Producción hoy (R18.1, sin este cambio desplegado).** El kit `backups/sunat-g6-import-r181/` hace la misma migración
con el código de R18.1 (BETA con el comando oficial, PRODUCCIÓN con `save_draft` + `verify`), con su ensayo sobre copia
aislada. Cada paso sigue con su propio GO (§7 y `docs/sunat-series-g6-pausa-r18.md`).
