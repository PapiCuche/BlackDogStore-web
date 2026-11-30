# ADR — G6: identidad fiscal y credenciales SUNAT por empresa

Estado: **PROPUESTA con implementación (fase G6-1) en rama, sin desplegar y apagada por defecto.**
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
| A3 | **Fuga de secretos** por API, bitácora, log, volcado o traza | Los secretos sólo existen sellados (Fernet/`MultiFernet`), con un contexto que ata el texto a **su fila** (`fiscal_credential|<empresa>|<seal_id>`). Las API devuelven «configurado sí/no, cuándo, quién». La auditoría guarda nombres de campos y la huella parcial del certificado (pública). Ningún `logger` recibe valores. Una versión retirada o revocada **pierde** sus secretos (restricción de base de datos). |
| A4 | Pegar el texto sellado de una fila en otra | El contexto sellado incluye empresa y `seal_id` único: abre, autentica y se rechaza. |
| A5 | **Rotación** que deja comprobantes sin salida | La rotación exige el mismo RUC (el de la empresa). Enviar y consultar lo ya firmado no usa el certificado (`signing=False`), así que un documento firmado con la versión anterior se envía con la nueva. |
| A6 | **Respuestas inciertas** (envío sin respuesta) tras rotar o revocar | La conciliación (`getStatusCdr`) usa la SOL vigente del mismo RUC. Revocar una credencial de PRODUCCIÓN se niega mientras la empresa tenga comprobantes de producción (como «Revocar» en la consola). |
| A7 | Escalada: un administrador de empresa se concede el permiso | Capacidades de **concesión explícita** (`EXPLICIT_GRANT_CODES`): ningún preset ni rol heredado las tiene; nadie delega lo que no tiene, así que al inicio sólo el MASTER. PRODUCCIÓN exige además ser MASTER. |
| A8 | Activar credenciales de producción por error | Texto `PRODUCCION <RUC>`, `FISCAL_PRODUCTION_ENABLED` encendido, certificado no autofirmado y con el RUC en el sujeto, y la verificación local aprobada. Usarlas sigue gobernado por `resolve_environment` (consola en producción, consulta encendida, emisor único). |
| A9 | Un tenant copia el RUC de otro en su ficha | El respaldo exige **una sola** empresa activa con ese RUC: con dos, ninguna lo recibe (falla cerrado). Con el interruptor encendido, **nadie asigna ni quita el RUC de las credenciales de la instalación** (`tax_id_change_problem`, en la ficha y al crear empresas): si la dueña estuviera inactiva, otra no puede quedarse con el respaldo tomando su RUC. Las credenciales propias toman el RUC de la ficha, y sin la Clave SOL y el certificado reales de ese RUC no hay nada que firmar. Riesgo residual con el interruptor apagado (denegación de servicio copiando el RUC) **ya existe hoy**; pregunta P6. |
| A10 | Mensajes de error que revelan datos | Las negativas no nombran RUC ajenos, usuarios SOL ni valores; dicen qué falta y dónde se configura. |
| A11 | Pérdida de `APP_CONFIG_ENCRYPTION_KEY` | Igual que hoy: las credenciales se vuelven a escribir. `reseal_integration_secrets` vuelve a sellar también las credenciales por empresa tras rotar la clave raíz. |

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
   sujeto y no autofirmado).

**Ambiente del documento.** Enviar o consultar un comprobante existente usa la versión del ambiente **del documento**
(`resolve_credentials(..., environment=)`, desde `resolve_provider` y `resolve_consult_provider`): consultar un
comprobante de producción nunca lleva la Clave SOL de BETA.

`fiscal_preflight` sigue la misma resolución y dice el origen («credenciales propias, versión N» o «de la
instalación») sin imprimir valores. Cuando la **consola** pregunta por sus propias credenciales (reencender o
seguir en producción), el preflight las juzga a ellas (`console_only`), nunca a la versión propia de la empresa.

Limitación hasta encender el interruptor (requisito del propietario): **ninguna otra empresa emite con la identidad
fiscal de Black Dog Store**. Se conserva por `issuer_problems` (apagado) y por el respaldo atado al RUC (encendido).

**No cambia en G6-1** (queda para G6-2, con su propia ADR si se aprueba):
- encendido, pausa y ambiente siguen siendo de la instalación (consola SUNAT);
- producción para una empresa que no sea la emisora de la consola;
- retirar el mecanismo de la consola o de `FISCAL_*`.

## 5. Permisos

| Capacidad | Para qué | Concesión |
|---|---|---|
| `sales.fiscal.credentials.view` | ver el estado enmascarado y el historial de su empresa | explícita |
| `sales.fiscal.credentials.manage` | guardar y descartar borradores, verificar, activar (rotar) y revocar en BETA | explícita |
| MASTER (además) | activar, revocar o descartar el borrador de credenciales de **PRODUCCIÓN** | — |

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

## 7. Migración de credenciales reales (manual, dirigida por el propietario)

Nada se migra solo. El comando `fiscal_credentials_from_installation` es el único camino y **por defecto no escribe**:

1. **Ensayo** (sin GO): `python manage.py fiscal_credentials_from_installation --company <slug>` — dice, con sí/no,
   el origen (consola o entorno), si la empresa es la dueña del RUC, si ya hay activa o borrador, el ambiente y la
   vigencia del certificado. No imprime RUC, usuario, clave ni certificado.
2. **Copia a borrador** (con GO del propietario para esa operación, bajo `prod_lock.sh`, con backup previo):
   `… --apply --confirm "MIGRAR <RUC>"`. Crea un **borrador** de la empresa con las credenciales de la instalación.
   No activa nada; no toca la consola.
3. **Verificación y activación** por el propietario en el panel: «Comprobar» (local) y «Activar» (texto).
4. **Encendido** del interruptor `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` por el operador, con su GO, recreando sólo
   el backend (`up -d --no-deps --no-build backend`, nunca `restart`).
5. **Verificación**: `fiscal_preflight --company <slug>` dice «credenciales propias de la empresa (versión 1)» y GO.
6. **Vuelta atrás**, en este orden y sin pérdida: apagar el interruptor (vuelve exactamente al comportamiento de
   hoy); o revocar la versión de la empresa (vuelve al respaldo, que sigue siendo sólo para la dueña del RUC). La
   consola no se tocó en ningún paso.

## 8. Plan de release

- **No entra en R17** (`d9500293`, congelada, sin migraciones). G6-1 va en una release propia (R18 o la que decida el
  propietario) con **su SHA, su kit y su ensayo**.
- Migración `0201_fiscal_credential`: aditiva (tabla nueva, sin datos). Número **0201** para no chocar con #467, que
  ocupará 0200 (hoy dice 0199, que ya usa `0199_trade_in_quote_print`). Depende de `0199_trade_in_quote_print`; si
  #467 se fusiona antes, esta rama re-apunta su dependencia a `0200_…` (y viceversa), para no dejar dos hojas.
- Termina con las guardas de reversa de la cadena (`refuse_reverse_with_trade_in_tickets`,
  `refuse_reverse_with_quote_tickets`) y una propia: **no se deshace mientras exista una credencial con secretos**
  (borrar la tabla destruiría credenciales); nombra el comando para revocarlas antes.
- Vuelta atrás de código a R17: segura con el interruptor apagado (el código anterior ignora la tabla). Con el
  interruptor encendido y empresas emitiendo con credenciales propias, volver atrás deja a esas empresas sin emitir
  (falla cerrado por `issuer_problems`, nunca con la identidad de otro).
- Kit: backup verificado → `migrate` con `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'` →
  `showmigrations` → `fiscal_preflight --company black-dog-store` sin cambios → interruptor sigue en 0.
- Ensayo: `deploy/rehearsal.sh` con la migración y la reversa vacía.

## 9. Preguntas abiertas para el propietario

- **P1.** ¿Quién debe poder gestionar las credenciales de una empresa además del MASTER? Propuesta: nadie por
  defecto; el MASTER concede `sales.fiscal.credentials.manage` a quien el contribuyente designe.
- **P2.** ¿Las credenciales de PRODUCCIÓN las activa sólo el MASTER (implementado) o también la empresa?
- **P3.** Al rotar, la versión anterior **pierde sus secretos** en el acto (implementado). ¿Se prefiere conservarla
  sellada N días para volver a ella sin reescribirla?
- **P4.** ¿Cuándo y con qué GO se migra Black Dog Store a credenciales propias (§7)? ¿Antes o después de la primera
  emisión real en producción?
- **P5.** G6-2: ¿encendido, pausa y ambiente por empresa (que otra empresa pueda emitir en producción con su
  propio RUC)? Exige ADR propia y tocar `resolve_environment`.
- **P6.** ¿Se impide que dos empresas activas tengan el mismo RUC (validación en la ficha)? Hoy es posible y deja sin
  emisor de producción a ambas.
- **P7.** Modalidad PSE/OSE: ¿alguna empresa la necesitará? El campo `provider` la deja prevista, sin implementarla.

## 10. Revisión independiente (2026-11-30)

Una revisión independiente del diff (seguridad y fallos silenciosos) no encontró P0 ni P1. Se corrigieron en el
mismo PR: la consulta de CDR usa la versión del ambiente del documento (P2); el RUC de la instalación no se asigna
ni se quita con el interruptor encendido (P2); el panel nombra la empresa que muestra en cada escritura, para que
otra pestaña no cambie el destino de una clave (P2); descartar un borrador de producción es del MASTER; producción
sólo para la emisora de la consola; el preflight de la consola juzga sus propias credenciales; el historial no dice
«configurado» de una versión sin secretos; el panel puede indicar un certificado sin contraseña; y las negativas a
revocar se auditan. Queda anotado: `reseal_integration_secrets` no escribe bitácora (operación de servidor, sin
empresa), y la numeración 0201 depende de qué se fusione antes (§8).
