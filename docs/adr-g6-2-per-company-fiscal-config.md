# ADR — G6-2: configuración fiscal por empresa (encendido, ambiente, pausa, diagnóstico y aprobación reforzada)

Estado: **PROPUESTA DE DISEÑO. Nada implementado.** Este documento no trae código, migraciones ni cambios de
configuración. **No forma parte de R18.** R18 = #467 (G5), #478 (G6-1) y #476 (C3b), ya fusionados en `master`
`c1f76641`. Entrar en R18 o en su release exigiría una revisión, una estimación y un ensayo nuevos.

Fecha: 2026-11-30; referencias de código actualizadas el 2026-12-03 sobre `master` `c1f76641`. Continúa
[adr-g6-fiscal-credentials-per-company.md](adr-g6-fiscal-credentials-per-company.md) (G6-1, PR #478) y la brecha G6 de
[sunat-estado-2026-11.md](sunat-estado-2026-11.md) (§4 y fila 7 de §6).

**Fuente de las decisiones.** Las decisiones G6-2, P1, P2, P6, P7 y C3b citadas aquí vienen del texto del propietario
del 2026-11-30 «DECISIONES DEFINITIVAS G6 + C3b». Si todavía no están en `docs/NEXT_ACTION.md`, la sesión principal
las registrará allí.

Límites de este trabajo:
- Se leyó `master` `c1f76641` en modo de sólo lectura. Contiene #467, #478 y #476. Las líneas `archivo:línea` son de
  ese SHA.
- No se tocó producción, no se llamó a SUNAT, no se usó ninguna credencial real y no se activó nada.
- Todo lo que sigue es diseño: donde dice «se hace», léase «se propone hacer».

---

## 0. Resumen

- Cada empresa tiene un **perfil fiscal** propio (`CompanyFiscalProfile`): encendido, ambiente BETA o PRODUCCIÓN y
  pausa, con su historial, su diagnóstico y sus series.
- **Las dos capas deben estar encendidas** para emitir:
  - la capa global de la instalación, que **no depende de ningún RUC**: encendido y pausa de la consola,
    `FISCAL_PRODUCTION_ENABLED`, `FISCAL_CONSULT_ENABLED` y el interruptor nuevo `FISCAL_COMPANY_PROFILES_ENABLED`;
  - la capa de la empresa: su perfil.

  Lo global sólo puede **restar**: nunca enciende a una empresa.
- **Delegación de las acciones de PRODUCCIÓN** (pasar a producción; activar, revocar o descartar credenciales de
  producción). Se pueden delegar a administradores fiscales de la empresa, con aprobación reforzada:
  - dos personas distintas y texto escrito;
  - ninguna «aprobación propia»;
  - capacidades que **sólo el MASTER concede**.

  La tabla de §8.3 dice, acción por acción, cuándo el MASTER puede actuar solo.
- **Ambiente explícito y re-comprobado.** Toda emisión nueva lleva su ambiente explícito, en BETA y en PRODUCCIÓN. Se
  vuelve a comprobar dentro de la transacción que reserva el correlativo, bajo el candado de ambiente que trajo C3b.
  Ese candado pasa a ser **por empresa** (§6.1).
- **Reglas que se conservan:**
  - el RUC único entre empresas emisoras (P6), con la primitiva de #478;
  - un solo proveedor real: SUNAT SEE del contribuyente (P7).
- Todo nace apagado. Cada paso necesita su propio GO (§15).

## 1. Contexto

### 1.1 Lo que hay en `master` (`c1f76641`, con #467, #478 y #476)

**Instalación y consola**
- **Encendido, pausa y ambiente son de la instalación.** Los decide la consola SUNAT (`IntegrationConfig`, proveedor
  `sunat`, sin empresa) con `enabled`, `paused` y `public.environment`. Los leen `fiscal_config.fiscal_enabled()`,
  `new_documents_paused()` e `intended_environment()`.
- **Producción** exige cuatro cosas, y si falta alguna falla cerrado, sin volver nunca a BETA en silencio:
  - `FISCAL_PRODUCTION_ENABLED`;
  - la consola en modo producción (texto `PRODUCCION <RUC>`, con el preflight de **la empresa dueña de ese RUC** en
    GO);
  - `FISCAL_CONSULT_ENABLED`;
  - **una sola** empresa activa con el RUC de la Clave SOL (`resolve_environment`, `production_issuer`).
- **Un documento sólo se envía al ambiente que opera el servidor.** `resolve_provider` se niega si el ambiente del
  documento no es el actual (`fiscal_config.py:901-905`).
- **Pausa.** No nace ningún comprobante nuevo. Lo emitido se sigue firmando, enviando, consultando y conciliando, y
  los RC y las RA siguen. **Desactivar** corta también los envíos (emergencia).

**Series y diagnóstico**
- Las series ya son por empresa, sucursal y ambiente (`FiscalSeries`). Su panel es sólo del MASTER
  (`fiscal_series_views.py`, `IsPlatformAdmin`).
- `fiscal_preflight --company <slug> [--target]` diagnostica sin red y sin secretos.
- `fiscal_production_state --json` da booleanos y conteos de la instalación.

**G5 (#467).** La factura incierta tiene su estado propio, `SUBMISSION_UNKNOWN` (migración
`0200_fiscal_submission_unknown`).

**G6-1 (#478)**
- `FiscalCredential` guarda versiones selladas de la identidad SUNAT de una empresa en cada ambiente (migración
  `0201_fiscal_credential`).
- `FISCAL_COMPANY_CREDENTIALS_ENABLED` está apagado por defecto.
- Las capacidades `sales.fiscal.credentials.view` y `.manage` son de concesión explícita.
- **PRODUCCIÓN es sólo del MASTER**, y sólo para la empresa dueña de la consola (`PRODUCTION_ONLY_ISSUER`).
- **P1.** `MASTER_GRANT_ONLY_CODES` (`capabilities.py:550`) cubre dos caminos:
  - roles: `tenancy.can_delegate_capabilities` (`tenancy.py:513`) niega a quien no es el MASTER poner esas
    capacidades en un rol, asignarlo o reactivarlo;
  - invitaciones: `staff_services._refuse_master_only_role` (`staff_services.py:110`) niega una invitación cuyo rol
    las lleve, al crearla, al reenviarla y al aceptarla.
- **P6.** El RUC único está en `fiscal_credentials.claim_ruc_problem` (`:218`), con el bloqueo consultivo `_lock_ruc`
  (`:179`), `ruc_taken` (`:198`) y `RUC_UNAVAILABLE` (`:64`). El índice de respaldo es
  `fiscal_credential_one_active_per_ruc`.
- Los bloqueos de `Company` de G6-1 son `select_for_update(no_key=True)`.
- **Credenciales marcadas con su ambiente.** `_checked` (`fiscal_config.py:653`) juzga y **marca** las credenciales
  con el ambiente para el que se resolvieron (`credentials['environment']`). Quien firma lo compara con el documento
  (`refuse_credentials_of_another_environment`, `:694`).

**C3b (#476)**
- **Ambiente explícito.** Caja, conversión de cotizaciones y «Emitir» exigen el ambiente que se mostró, **también en
  BETA**: si falta, 409 `environment_missing`. El POS móvil (v1) sigue con su nota de venta interna, pero no obtiene
  comprobantes electrónicos (`test_sunat_c3b_explicit_env.py`). Si el ambiente cambió, 409 `environment_changed`,
  auditado.
- **Confirmación de emisión real.** El contexto `GET admin/orders/<id>/fiscal-document/context/` es de sólo lectura.
  El **POST** exige en PRODUCCIÓN `confirm_real_emission: true`; si falta, 409 `production_confirmation_required`
  (`fiscal_views.py:432-441`).
- **Ambiente fijado.** La caja, la cotización, «Emitir» y las notas **fijan** el ambiente de `credentials['environment']`
  (`fiscal_views.py:406-409`, `pos_services.py:1624-1627`, `fiscal_note_services.py:174-177`).
- **Candado de ambiente de la instalación** (`fiscal_config.lock_environment`, `fiscal_config.py:166-218`):
  - es un candado consultivo con **una sola clave** (`_ENVIRONMENT_LOCK`);
  - una emisión lo toma **compartido** dentro de su transacción y lo mantiene hasta confirmar;
  - un cambio de la consola (activar, encender o apagar, pausar o reanudar, revocar: `SunatProvider.lock_changes`) lo
    toma **exclusivo**. Nunca se pone en cola: lo **intenta** durante `FISCAL_ENVIRONMENT_LOCK_WAIT_SECONDS` (5 s por
    defecto) y, si no lo consigue, responde 409 `emissions_in_flight` sin cambiar nada (`integrations/providers/sunat.py:93-103`).
- **Orden de una emisión hoy** (`fiscal_services.py:775-808`):
  1. fila del pedido (`_locked_paid_order`, `:602-604`);
  2. candado de ambiente compartido;
  3. `issuing_still_running` (consola en pausa o apagada);
  4. fila de la serie (`_reserve`, `:583-595`);
  5. `_environment_still` (`:174`);
  6. inserción de `FiscalDocument`.
- **Las notas** se numeran bajo el mismo candado, sin la fila del pedido (`fiscal_note_services.py:186-193`).
- **Lo que no toma el candado.** La generación de RC y RA y el envío (creación del intento, `fiscal_services.py:1041-1044`)
  **no** lo toman. Se protegen con sus propias filas y con la regla de `resolve_provider`.

### 1.2 Lo que deja G6-1 para G6-2

El ADR de G6-1 (§4) deja para esta fase el encendido, la pausa y el ambiente por empresa, y la producción para otra
empresa.

El código de C3b añade otra tarea. **La clave del candado de ambiente es de la instalación y tiene que pasar a ser por
empresa** (comentario en `fiscal_config.py:166-169`): con la clave de la instalación, el cambio de una empresa
esperaría las ventas de todas las demás, y una caja muy activa podría impedirlo indefinidamente (limitación
documentada en `lock_environment`).

### 1.3 Observaciones de la lectura (verificadas sobre `c1f76641`)

1. **Comprobación dentro de la transacción.** La serie se vuelve a comparar con el ambiente bajo el candado y bajo la
   fila de la serie (`_environment_still`). G6-2 parte de ahí.
2. **Comprobaciones del emisor.** Se hacen con el ambiente de las credenciales (`_checked(..., environment=)`). G6-2
   lo mantiene y lo prueba (§14).
3. **P6.** G6-2 **reutiliza** la primitiva de #478 y su definición de empresa emisora: una empresa activa con ese RUC
   en su ficha, o cualquier empresa con una credencial activa de ese RUC. No crea un índice propio (§3.1).
4. **Ambiente explícito en notas, RC y RA.** Hoy no reciben el ambiente que mostró la pantalla: fijan el de las
   credenciales. G6-2 añade el ambiente explícito (§6.2).
5. **Reautenticación.** No existe (pedir la contraseña otra vez). La aprobación reforzada no puede contar con ella sin
   trabajo nuevo (Q5).

## 2. Decisión

| Decisión del propietario (2026-11-30) | Dónde se diseña |
|---|---|
| Interruptor individual por empresa | §3.1, §4 |
| Ambiente BETA/PRODUCCIÓN individual | §4, §5 |
| Pausa de emisión por empresa | §4, §6.3 |
| Estado y diagnóstico por empresa | §11 |
| Series propias | §3.4, §9 |
| Credenciales propias | G6-1, sin cambios de modelo; delegación en §8 |
| Protección de transacciones concurrentes | §6 |
| Auditoría | §10 |
| Permisos | §9 |
| Idempotencia | §7 |
| Interruptor GLOBAL además del individual (los dos encendidos) | §5 |
| ADR y pruebas multiempresa propias | este documento, §14 |
| Fuera de R18 sin nueva revisión, estimación y ensayo | §15 |
| P1: las capacidades fiscales las concede sólo el MASTER (`MASTER_GRANT_ONLY_CODES`, #478) | §9 |
| P2: delegar activar/revocar/descartar credenciales de PRODUCCIÓN con aprobación reforzada | §8 |
| P6: RUC único entre empresas emisoras activas | §3.1, §5.3 |
| P7: SUNAT directo; PSE/OSE en el futuro; abstracción de proveedor; sin adaptadores falsos | §3.1, §17 |
| C3b: ambiente explícito en toda emisión nueva; 409 `environment_missing` / `environment_changed` | §6.2 |
| GO separados: despliegue, migración de secretos, interruptor G6, activación de producción, interruptor de producción, emisión real | §15.3 |

Descartado:
- **Reutilizar la consola con `SCOPE_COMPANY`** para el estado de cada empresa. Mezcla estado y secretos, no guarda
  historial, y sus guardas suponen una sola fila de plataforma (el mismo motivo que en G6-1, §3).
- **Columnas sueltas en `Company`.** El estado fiscal necesita bloqueo propio, historial e idempotencia, y `Company`
  se bloquea por motivos ajenos (ficha, P6, credenciales).
- **Un solo campo «estado» libre.** El ambiente y el encendido tienen reglas distintas (producción nunca vuelve a
  BETA con comprobantes), así que se modelan por separado y se combinan con restricciones de base de datos.
- **Usar el modo producción de la consola como requisito global.** Ese modo está atado a un RUC (`PRODUCCION <RUC>`,
  preflight de la empresa dueña). Exigirlo ataría a todas las empresas a la identidad de la dueña de la instalación
  (§5.2).

## 3. Modelo de datos (boceto)

Los nombres son de trabajo; los definitivos se fijan en el PR. Todas las tablas son nuevas y nacen vacías.

### 3.1 `CompanyFiscalProfile` — una fila por empresa

| Campo | Qué guarda |
|---|---|
| `company` | `OneToOneField(Company, PROTECT)` |
| `provider` | `sunat_see` (único valor; `CHECK`). Tiene que coincidir con el `provider` de la credencial que se usa (§5.2). PSE/OSE no se añade sin su ADR y su adaptador real (P7) |
| `environment` | `beta` / `production` |
| `status` | `off` / `active` / `paused` / `stopped` (§4) |
| `issuer_ruc` | **instantánea** del RUC de la empresa al encender. Cada transición y cada firma exigen que siga siendo igual a `Company.tax_id`. No lleva índice propio: la unicidad es la de P6 |
| `state_version` | entero que sube en **cada** transición. Sirve para la concurrencia optimista de las pantallas y como huella de lo que se aprobó |
| `production_since`, `production_by` | la primera entrada en producción; nunca se borra |
| `pause_reason` | texto corto opcional, sin datos de clientes; se limita y se audita |
| `last_preflight_at`, `last_preflight_target`, `last_preflight_verdict` | el último diagnóstico guardado (GO/AVISO/NO-GO), sin detalle sensible |
| `created_*`, `updated_*` | quién y cuándo |

Restricciones de base de datos:
- `status='off'` ⇒ `environment='beta'`: apagado sólo existe antes de producción.
- `status='stopped'` ⇒ `environment='production'`: la detención de emergencia es de producción; en BETA basta con
  apagar.
- `status`, `environment` y `provider` dentro de sus valores.

**Quién crea la fila.**
- La crea T1 (§4) dentro de la transición, después de bloquear la empresa y de pasar `claim_ruc_problem`.
- Para la empresa dueña de la consola, la crea el comando de §12.
- Sin fila, la empresa está **apagada**: la emisión no encuentra perfil y se niega. No hay ningún valor por defecto
  que emita.

**P6.** Las transiciones que dan el RUC a una empresa emisora (T1, y reactivar una empresa con perfil) llaman a
`fiscal_credentials.claim_ruc_problem` de #478, dentro de su transacción. Así usan el mismo bloqueo consultivo
(`_lock_ruc`), la misma definición (`ruc_taken`) y la misma negativa (`RUC_UNAVAILABLE`), que no nombra a la otra
empresa. El índice de respaldo es el de #478 (`fiscal_credential_one_active_per_ruc`). **No** se añade un segundo
índice sobre `issuer_ruc`: con otra definición de «emisora», dos reglas podrían contradecirse.

### 3.2 `CompanyFiscalProfileEvent` — historial e idempotencia (sólo se añade)

Columnas:
- `profile`, `request_key` (UUID, **único por perfil**);
- `from_status`, `from_environment`, `to_status`, `to_environment`, `state_version_after`;
- `actor`, `approval` (FK nula a §3.3), `reason_code`, `created_at`.

La aplicación nunca edita ni borra una fila.

### 3.3 `FiscalApprovalRequest` — aprobación reforzada (§8)

| Campo | Qué guarda |
|---|---|
| `company`, `action` | `profile_to_production`, `profile_resume_from_stopped`, `profile_production_to_beta`, `credential_activate_production`, `credential_revoke_production`, `credential_discard_production_draft` |
| `target_type`, `target_id`, `target_version` | lo que se aprueba **exactamente**: el perfil con su `state_version`, o la credencial con su `row_version` |
| `status` | `pending` → `executed` · `failed` · `rejected` · `cancelled` · `expired` (§8.4). **No hay estado «aprobado»**: aprobar es ejecutar |
| `requested_by`, `requested_at`, `request_reason`, `request_key` | quién pide; `request_key` es un UUID único por empresa |
| `decided_by`, `decided_at`, `decision_note` | quién ejecutó, falló o rechazó al decidir |
| `cancelled_by`, `cancelled_at` | quién canceló: puede ser quien pidió, o el MASTER |
| `executed_at`, `failure_code` | el resultado |
| `expires_at` | la caducidad (propuesta: 30 minutos, Q4) |
| `preflight_digest` | resumen sin secretos del diagnóstico que vio quien decide |

Restricciones:
- `decided_by <> requested_by` (`CHECK`): nadie decide sobre lo suyo. La cancelación va en columnas aparte, así que
  quien pidió puede cancelar sin chocar con esta regla.
- Una sola `pending` por empresa y acción (índice parcial).
- Estados válidos, y `executed` ⇒ `decided_by` no nulo.

### 3.4 Cambios en tablas existentes

- **`FiscalSeries`**: sin columnas nuevas. Cambia quién la gestiona (§9). El código de anexo (`AddressTypeCode`)
  sigue fuera de alcance.
- **`FiscalCredential`** (G6-1): sin columnas nuevas. Las acciones de producción pasan por §8.
- **`FiscalDocument`** (opcional, Q16): una columna `profile_state_version` nula, para saber bajo qué estado nació
  cada documento.
- **Roles**: puede hacer falta una migración de datos como la que G6-1 usó para el mismo fin, para que las capacidades nuevas
  no queden en el `Administrador` sembrado de una instalación nueva.

### 3.5 Migraciones futuras (desde 0202; `0200` es de G5 y `0201_fiscal_credential` de G6-1)

1. `CompanyFiscalProfile` y `CompanyFiscalProfileEvent` (aditiva, sin datos).
2. `FiscalApprovalRequest` (aditiva, sin datos).
3. (Opcional) `FiscalDocument.profile_state_version`: nula y sin valor por defecto, para no reescribir la tabla.
4. (Si hace falta) los datos de roles, como en G6-1.

Ninguna migración crea perfiles ni copia el estado de la consola: eso lo hace un comando, con su GO (§12). Todas
corren con `PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'` y tienen guardas de reversa (§13).

## 4. Máquina de estados del perfil

| Estado | `status` · `environment` | Comprobantes nuevos | Firmar y enviar lo ya creado; RC y RA | Consultar y conciliar |
|---|---|---|---|---|
| **Desactivada** | `off` · `beta` | no | no | no aplica: nunca operó producción |
| **BETA** | `active` · `beta` | sí, en BETA | sí | no aplica: BETA no tiene consulta |
| **BETA en pausa** | `paused` · `beta` | no | sí | no aplica |
| **PRODUCCIÓN** | `active` · `production` | sí, en PRODUCCIÓN | sí | sí |
| **PRODUCCIÓN en pausa** | `paused` · `production` | no | sí | sí |
| **PRODUCCIÓN detenida** | `stopped` · `production` | no | **no** (emergencia) | sí (propuesta; Q7) |

```
Desactivada ──T1──▶ BETA ◀──T3──▶ BETA en pausa
BETA / BETA en pausa ──T2──▶ Desactivada
BETA ──T4 (aprobación §8)──▶ PRODUCCIÓN ◀──T5 / T6──▶ PRODUCCIÓN en pausa
PRODUCCIÓN / PRODUCCIÓN en pausa ──T7──▶ PRODUCCIÓN detenida
PRODUCCIÓN detenida ──T11──▶ PRODUCCIÓN en pausa          (para vaciar lo pendiente)
PRODUCCIÓN detenida ──T8 (aprobación §8)──▶ PRODUCCIÓN
cualquier estado de PRODUCCIÓN, SIN documentos de producción ──T9 (aprobación §8)──▶ BETA
cualquier estado de PRODUCCIÓN ──✗──▶ Desactivada          (T10: no existe)
```

Transiciones permitidas (cualquier otra se niega con 409 `transition_not_allowed`, auditado). La columna «MASTER
solo» se detalla en §8.3.

| # | De → a | Quién (§9) | Confirmación | Condiciones (además de la capa global, §5) |
|---|---|---|---|---|
| T1 | Desactivada → BETA | `sales.fiscal.profile.operate` o MASTER | texto `ACTIVAR` | RUC válido y razón social; `claim_ruc_problem` sin problema (P6); credencial BETA activa o respaldo de la instalación (G6-1); serie BETA de cada tipo que la empresa emite; preflight BETA sin NO-GO |
| T2 | BETA o BETA en pausa → Desactivada | `operate` o MASTER | texto `APAGAR` | ninguna, porque BETA no tiene plazos legales. Los documentos BETA pendientes quedan congelados |
| T3 | BETA ⇄ BETA en pausa | `operate` o MASTER | ninguna al pausar; `ACTIVAR` al reanudar | reanudar repite el preflight BETA |
| T4 | BETA → PRODUCCIÓN | aprobación reforzada (§8) | `PRODUCCION <RUC>`, de quien decide | todo lo de §5; cola BETA vacía o descartada por escrito (Q10), porque los pendientes de BETA no se envían después (§6.3); preflight `--target production` en GO con la credencial y las series de producción **de esta empresa**; y, fuera del sistema, el GO de activación de §15.3 |
| T5 | PRODUCCIÓN → PRODUCCIÓN en pausa | `operate` o MASTER | ninguna: detener tiene que ser fácil | ninguna |
| T6 | PRODUCCIÓN en pausa → PRODUCCIÓN | `sales.fiscal.production.approve` o MASTER, una persona (Q6) | `PRODUCCION <RUC>` | preflight de producción sin NO-GO, **salvo cola y plazos** (`staying`, como la consola), porque lo pendiente necesita la emisión encendida |
| T7 | PRODUCCIÓN o en pausa → detenida | `production.approve` o MASTER | `DETENER <RUC>` | se avisa del primer plazo legal pendiente (`fiscal_production_state`) |
| T8 | detenida → PRODUCCIÓN | aprobación reforzada (§8) | `PRODUCCION <RUC>` | como en T6 |
| T9 | cualquier estado de PRODUCCIÓN → BETA | aprobación reforzada (o MASTER solo, §8.3), **sólo si la empresa no tiene ningún documento, RC ni RA de producción** | `BETA <RUC>` | es para una activación por error (Q11). Con documentos de producción se niega siempre, como la consola hoy |
| T10 | cualquier estado de PRODUCCIÓN → Desactivada | **no existe** | — | con producción no se apaga: se pausa o se detiene (restricción de §3.1) |
| T11 | detenida → PRODUCCIÓN en pausa | `production.approve` o MASTER, una persona | `PAUSA <RUC>` | ninguna más. Sirve para que lo ya emitido vuelva a enviarse antes de su plazo legal sin que nazca nada nuevo |

Reglas comunes:
- Cada transición nombra el `state_version` que leyó y la empresa que muestra la pantalla (§9). Si el
  `state_version` cambió, 409 `profile_changed` (§6.4).
- Cada transición vuelve a comprobar bajo bloqueo que `issuer_ruc == Company.tax_id` y que la empresa está activa.
- **Desactivar la empresa** (`Company.is_active=False`) con el perfil en cualquier estado que no sea Desactivada se
  niega (Q12): una empresa inactiva con producción dejaría documentos sin quien los envíe. Reactivarla pasa por
  `claim_ruc_problem` (#478).
- **Cambiar el RUC** de la empresa con el perfil encendido se niega (extiende `tax_id_change_problem`).

## 5. Capa global y capa de la empresa

### 5.1 Regla

Una empresa **emite un comprobante nuevo** en el ambiente E sólo si las dos capas lo permiten:

| Capa | Qué tiene que ser cierto | Quién la cambia |
|---|---|---|
| Global | consola SUNAT **encendida y sin pausa** (`fiscal_enabled()`, `new_documents_paused()`): un interruptor general, sin RUC (Q1) | MASTER |
| Global | `FISCAL_COMPANY_PROFILES_ENABLED=1` (nuevo, apagado por defecto) | operador, con su GO |
| Global | `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` para cualquier empresa que no sea la dueña del RUC de la instalación (G6-1) | operador, con su GO |
| Global, sólo producción | `FISCAL_PRODUCTION_ENABLED=1` y `FISCAL_CONSULT_ENABLED=1` | operador, con su GO |
| Empresa | perfil `active` en el ambiente E | §4 |

- **La capa global sólo resta.** Apagar o pausar la consola detiene a todas las empresas sin tocar sus perfiles; al
  volver, cada una sigue en su estado. Ninguna combinación global enciende a una empresa.
- **Enviar lo ya emitido** exige la consola encendida (aunque esté en pausa) y que el perfil no esté detenido ni
  apagado.

### 5.2 Cómo cambian `resolve_environment(company)` y el papel de la consola

**`FISCAL_COMPANY_PROFILES_ENABLED` apagado.**
- Pasa exactamente lo de hoy (consola, G6-1).
- Además hay una guarda nueva para proteger la vuelta atrás (§13): una empresa que **no** es la dueña de la consola y
  tiene documentos de producción recibe una negativa. Nunca BETA.

**Encendido.**
- El ambiente es el del perfil de la empresa.
- Producción exige tres cosas:
  - la capa global de producción;
  - el perfil en producción;
  - la credencial de producción activa **de la empresa** (o el respaldo de la instalación, sólo en el caso de abajo).
- Si falta algo, `FiscalConfigError`: falla cerrado, nunca BETA.
- El `provider` del perfil tiene que coincidir con el de la credencial. Hoy los dos sólo admiten `sunat_see`.

**La consola deja de decidir el ambiente de nadie.** Su modo producción está atado a un RUC (`PRODUCCION <RUC>`, y
`production_activation_problems` corre el preflight de la empresa dueña), así que no se usa como requisito global.
Con perfiles encendidos, la consola conserva:
- el **encendido y la pausa globales** (§5.1);
- las **credenciales de la instalación**. Su modo dice de qué ambiente son esas credenciales. El respaldo de G6-1
  sirve a la empresa dueña de la consola sólo cuando el perfil de esa empresa está en ese mismo ambiente. Si no
  coinciden, se niega: unas credenciales BETA nunca firman producción, y al revés tampoco.
- un papel de **semilla**: al crear el perfil de la empresa dueña (§12), se copia el ambiente de la consola.

### 5.3 Credenciales de la instalación y RUC único

- El respaldo de G6-1 sigue igual: sólo lo recibe la única empresa activa con el RUC de la instalación, y además en
  el ambiente de §5.2.
- **P6.** Se cumple con la primitiva de #478 (§3.1). La negativa no nombra a la otra empresa.

## 6. Concurrencia

### 6.1 Candados y su orden

**Punto de partida (`master` `c1f76641`).** La consistencia entre «qué ambiente opera» y «qué se numera» ya la da un
candado consultivo de transacción, `fiscal_config.lock_environment`:
- las emisiones lo toman **compartido** y no se esperan entre sí;
- los cambios de la consola lo toman **exclusivo** con un **intento acotado**: lo intentan durante
  `FISCAL_ENVIRONMENT_LOCK_WAIT_SECONDS` y, si no lo consiguen, responden 409 `emissions_in_flight` sin cambiar nada.

Como el lado exclusivo nunca se pone en cola, no puede formar un ciclo de espera con las emisiones. Los bloqueos de
fila de `Company` de G6-1 son `FOR NO KEY UPDATE`. La inserción de un documento toma `FOR KEY SHARE` sobre su empresa
(es una FK), y esos dos modos no chocan. G6-2 conserva este mecanismo y **no** añade bloqueos de fila sobre el perfil
en la ruta de emisión.

**Cambio que hace G6-2: dos claves.**
- **Clave de la instalación**: `_ENVIRONMENT_LOCK`, sin cambios. Su exclusivo lo toman sólo los cambios de la consola,
  que es la capa global.
- **Clave de la empresa, nueva**: un único `bigint`,
  `int.from_bytes(sha256(f'fiscal-environment|{company.pk}'.encode()).digest()[:8], 'big', signed=True)`.
  - Su prefijo, `fiscal-environment|`, es distinto del de `_lock_ruc` (`fiscal-ruc|`).
  - **Prohibido** derivarla con aritmética sobre `_ENVIRONMENT_LOCK` (por ejemplo, sumarle el `pk`): podría caer
    sobre otra clave fija.
- **Las otras claves del mismo espacio de un solo `bigint`:**
  - `_CONFIGURATION_LOCK = 0x70617931` de pagos (`integrations/payments.py:204`);
  - `_ENVIRONMENT_LOCK = 0x73756e31`;
  - `_LOCK_KEY = 7_340_011` de recordatorios (`finance/reminders.py:49`), que es de **sesión** (`pg_try_advisory_lock`),
    no de transacción;
  - las claves por huella SHA-256 (`_lock_ruc`, `pos_device_services`, `registration_views`, `receipt_services`).

  La forma de dos enteros de la caja (`pg_advisory_xact_lock(%s, hashtext(%s))`, `pos_services.py:227`) es **otro**
  espacio y no choca con éstas. Una colisión de huellas sólo añadiría espera: el lado exclusivo se intenta y responde
  409. Nunca rompe la corrección.
- **Las emisiones** toman **las dos claves compartidas**, primero la de la instalación y después la de la empresa, y
  leen el perfil (una lectura simple, sin bloquear la fila) **después** de tomarlas.
  - Si no se puede derivar la clave de la empresa (no hay empresa), la emisión se niega.
  - Una emisión nunca sigue con una sola de las dos claves: si la de la instalación está tomada en exclusivo, espera
    o se niega. Falla cerrado.

**Quién toma la clave de la empresa en exclusivo.** Sólo lo que cambia el **ambiente** o la **identidad** con que se
firma:
- T4 y T9 (cambio de ambiente);
- **toda** acción de credenciales de PRODUCCIÓN (activar, revocar, descartar el borrador), con o sin aprobación,
  también cuando la hace el MASTER solo (§8.3).

**Pausar, detener, reanudar, encender y apagar no la toman** (T1, T2, T3, T5, T6, T7, T8, T11). Les basta el bloqueo
de la fila del perfil.
- **Así nunca se quedan sin turno.** Una caja muy activa no puede impedir una pausa ni una detención de emergencia.
- **Lo que cuesta:**
  - una emisión que ya leyó «activa» bajo sus claves compartidas **termina** y su documento nace;
  - las emisiones que lean el perfil después se niegan bajo sus propias claves compartidas.

  Por eso **un 200 de una pausa o de una detención ya no significa «no hay nada en curso»**. Significa «no empieza
  nada nuevo». Lo que estaba en curso es como mucho una transacción por caja, sin red, y queda en la bitácora con su
  hora. El panel y el diagnóstico lo dicen.

**Qué se hace bajo la clave exclusiva.**
1. **Antes de intentarla** se hace todo lo lento: el preflight, los conteos (por ejemplo, documentos de producción para
   T9), abrir los secretos y comprobar el certificado. Con eso se calcula un **resumen**: `state_version` del perfil,
   `row_version` de la credencial y versión de la fila de la consola.
2. **Con la clave tomada** sólo se compara ese resumen con lo que hay y se escribe. Si algo cambió, se suelta todo y
   la respuesta es 409 `profile_changed` o `target_changed`.

Así el tiempo que una venta puede esperar detrás de una transición es el de una comparación y una escritura.

**Orden por ruta** («→» = se toma después):

| Ruta | Orden |
|---|---|
| Emisión de un original (caja, cotización, «Emitir») | fila de `Order` (`_locked_paid_order`) → clave de la instalación compartida → clave de la empresa compartida → lectura del perfil y de la consola (`issuing_still_running`, más el estado del perfil) → fila de `FiscalSeries` (`_reserve`) → `_environment_still` → inserción de `FiscalDocument` |
| Nota de crédito o débito | (sin fila del pedido) clave de la instalación compartida → clave de la empresa compartida → lecturas → fila de `FiscalSeries` → `_environment_still` → inserción (como hoy en `fiscal_note_services.py:186-193`, con la clave nueva) |
| Generación de RC o RA (**nuevo**: hoy no toman el candado) | clave de la instalación compartida → clave de la empresa compartida → lecturas → filas de `FiscalDailySummary` / `FiscalVoidCommunication` (`fiscal_summary_services.py:178`, `fiscal_void_services.py:405`) → inserción |
| Reserva del turno de envío (**nuevo**: hoy no toma el candado) | dentro de la transacción de `_claim_attempt` (`fiscal_services.py:1017`, transacción `:1034-1064`): fila de `FiscalDocument` → clave de la instalación compartida → clave de la empresa compartida → lectura del perfil (detenida o apagada: no se reserva) → fila de `FiscalSubmissionAttempt` → inserción del intento. **Las claves se sueltan al confirmar**: la llamada a SUNAT ocurre después, fuera de la transacción. Para RC y RA, la fila del resumen o de la baja ocupa el lugar del documento |
| Cambio de la consola (sin cambios) | clave de la instalación **exclusiva** (intento acotado) → fila de la consola |
| Acción de credenciales de G6-1 (sin cambios en BETA; docstring de `fiscal_credentials.py` y `_activate`, `:574-604`) | `Company` `FOR NO KEY UPDATE` → sus filas de credencial (borrador `FOR UPDATE`) → `_lock_ruc` → fila activa anterior de la misma empresa → escritura |
| Acción de credenciales de PRODUCCIÓN (G6-2) | `Company` `FOR NO KEY UPDATE` → borrador `FOR UPDATE` → `_lock_ruc` → **clave de la empresa exclusiva** (intento acotado) → fila activa anterior → `FiscalApprovalRequest` `FOR UPDATE` (si la hay) → comparación del resumen y escritura |
| Transición del perfil (§4) | `Company` `FOR NO KEY UPDATE` → perfil `FOR UPDATE` → (`_lock_ruc`, sólo si se da el RUC: T1 y reactivar) → (**clave de la empresa exclusiva**, sólo T4 y T9) → `FiscalApprovalRequest` `FOR UPDATE` (si la hay) → comparación del resumen y escritura |
| Crear, cancelar o hacer caducar una solicitud | `Company` `FOR NO KEY UPDATE` → `FiscalApprovalRequest` `FOR UPDATE` |

**Por qué no hay ciclo.**
- Las emisiones nunca piden nada que una transición tenga y que a su vez espere a la emisión:
  - las claves exclusivas se **intentan**, no se esperan;
  - `FOR KEY SHARE` (inserción) y `FOR NO KEY UPDATE` (`Company`) no chocan;
  - las emisiones no bloquean la fila del perfil;
  - las transiciones no tocan filas de negocio. Para T9 sólo **cuentan** documentos, antes de la clave y sin
    bloquearlos.
- Si una transición o una acción de credenciales no consigue la clave de la empresa a tiempo, responde 409
  `emissions_in_flight` y la persona reintenta.

**Lo que queda por medir en el ensayo (§14.5).**
- Cuánto tarda T4 o una acción de credenciales de producción con la caja de esa misma empresa muy activa: el hambre
  del lado exclusivo, ahora por empresa.
- Si el intento de 5 s basta.

### 6.2 Ambiente explícito y fijado (C3b) dentro de la transacción

Toda emisión **nueva** lleva su ambiente explícito:
- caja (web y v1), conversión de cotización y «Emitir»: ya en `master` (C3b);
- **notas de crédito y débito**: nuevo en G6-2; hoy fijan el ambiente de las credenciales, pero no reciben el de la
  pantalla;
- **generación manual de RC y RA**: igual, nuevo en G6-2.

Si el ambiente **falta**, la respuesta es **409 `environment_missing`, en BETA y en PRODUCCIÓN**. Su ausencia nunca
se lee como permiso para BETA (decisión definitiva de C3b).

Consecuencias de la regla:
- **POS móvil (API v1).** No manda el ambiente, así que deja de obtener comprobantes electrónicos hasta que una versión
  de la aplicación lo mande. Su nota de venta interna sigue funcionando.
- **Pestaña antigua de la caja web.** Recibe el 409, vuelve a leer el contexto y pide confirmar.
- **Generación automática futura de RC** (C3b siguientes). Nombra el ambiente en su llamada, como cualquier otra
  emisión.

Pasos:
1. La pantalla muestra el ambiente (contexto de C3b) y manda `expected_environment`. En PRODUCCIÓN, además,
   `confirm_real_emission: true`; sin él, 409 `production_confirmation_required`.
2. La emisión fija el ambiente de `credentials['environment']`, una sola lectura (C3b + G6-1), y lo compara con el
   que mandó la pantalla.
3. **Nuevo:** bajo las claves compartidas de §6.1 se leen la consola (`issuing_still_running`, como hoy) y el perfil.
   El perfil tiene que estar en `status == active` y en `environment ==` el fijado.
   - **Otro ambiente:** `FiscalEnvironmentChanged`, que se responde 409 `environment_changed`. La transacción se
     deshace entera (venta nueva, número, stock) y se audita después del rollback, con el mismo patrón que C3b.
   - **En pausa, detenida o apagada:** negativa con el motivo: 400, como `issuing_paused` hoy. Queda en la bitácora
     como `fiscal_issue_refused`, con motivo `company_paused`, `company_stopped` o `company_off`.
4. Después se bloquea la fila de la serie y se reserva el número. La serie tiene que ser del ambiente fijado: es la
   comprobación `_environment_still` (`fiscal_services.py:174`), que hoy ya corre después de `_reserve`.

Una nota hereda el ambiente de su original. Si la serie es de otro, se niega (`fiscal_note_services.py:178-183`), y lo
mismo si las credenciales se resolvieron para otro ambiente (`:174-177`).

### 6.3 Qué pasa con lo que está en curso

Recordatorio del código actual: un documento **sólo** se envía o se consulta en el ambiente que opera su empresa
(`resolve_provider`, `fiscal_config.py:901-905`). G6-2 **no** cambia esa regla. Por eso:
- T4 exige la cola BETA vacía o descartada;
- T9 sólo existe sin documentos de producción;
- nunca hay un documento de producción pendiente en una empresa que opera BETA.

| Momento | Pausa (T3/T5) | Cambio de ambiente (T4/T9) | Detención (T7) |
|---|---|---|---|
| Pantalla mostrada, sin enviar | al cobrar: negativa por pausa | 409 `environment_changed`; la pantalla vuelve a leer y pide confirmar otra vez | negativa por detención |
| Transacción de reserva en curso | termina si ya leyó «activa»; su documento nace aunque la pausa ya respondió 200 (§6.1); las que lean después se niegan | termina en el ambiente fijado; el cambio no consigue la clave de la empresa hasta que termine (o responde 409 `emissions_in_flight`) | igual que en la pausa; el documento nace, pero no se le reserva turno de envío mientras siga detenida |
| Documento creado, sin firmar o sin enviar | se firma y se envía | si es del ambiente anterior y **todavía no tiene turno de envío reservado**, **queda congelado**: `resolve_provider` lo niega. En T4 sólo puede ser de BETA (descartado por escrito); en T9 no puede existir | sin turno reservado: no se le reserva hasta T11 o T8 (cuidado con los plazos) |
| Turno ya reservado o envío en la red | termina y se registra | termina y se registra: el proveedor se resolvió y el turno se reservó antes del cambio, y la llamada a SUNAT ocurre después de esa transacción (`submit_fiscal_document`, `_claim_attempt`) | termina y se registra; lo incierto queda para conciliar |
| Incierto (`SUBMISSION_ERROR` / `SUBMISSION_UNKNOWN`) | se concilia | sólo existe en producción, y producción no vuelve a BETA con documentos | se concilia (Q7) |
| RC y RA | siguen | cada RC o RA es de un ambiente y sólo incluye documentos de ése | no se envían; T11 los libera |

### 6.4 Dos personas a la vez

- **Dos transiciones simultáneas.** La segunda ve otro `state_version` y recibe 409 `profile_changed`.
- **Decisión sobre una aprobación cuyo objetivo cambió** (por ejemplo, alguien guardó otro borrador de credencial).
  `target_version` ya no coincide: la solicitud pasa a `failed` (`target_changed`) y no ejecuta nada.
- **Dos decisiones sobre la misma solicitud.** La primera la lleva de `pending` a un estado final, bajo `FOR UPDATE`;
  la segunda recibe ese estado final sin efecto.

## 7. Idempotencia

- **Transiciones.** Cada petición trae `request_key` (UUID) y `expected_state_version`.
  - La misma clave con el mismo contenido devuelve el resultado guardado en `CompanyFiscalProfileEvent`, sin otra
    transición ni otra entrada en la bitácora.
  - La misma clave con otro contenido: 409 `idempotency_mismatch`.
  - Pedir el estado en que ya está: 200 `unchanged`, sin evento.
- **Aprobaciones.** `request_key` es único por empresa. La decisión ocurre una sola vez (§6.4).
- **Emisión: sin cambios.**
  - Un original vivo por venta.
  - `request_key` en las notas.
  - En la caja, la huella de idempotencia no incluye el ambiente (C3b). Un reintento con la misma clave devuelve la
    venta ya hecha, aunque el perfil haya cambiado. Una petición negada no escribió nada, así que se puede repetir
    con la misma clave.
- **Comando de importación** (§12). Volver a ejecutarlo con el perfil ya creado no hace nada, y lo dice.

## 8. Delegación de las acciones de PRODUCCIÓN (P2)

Hoy (G6-1) sólo el MASTER activa, revoca o descarta credenciales de producción. G6-2 permite delegarlo a
administradores fiscales que **el MASTER** designe. Ninguna persona de la empresa puede hacerlo sola, ni fabricar una
segunda firma.

### 8.1 Opciones

| Opción | Cómo | A favor | En contra |
|---|---|---|---|
| A. Sólo texto escrito | una persona con la capacidad escribe `PRODUCCION <RUC>` | simple | decide una sola persona (o una sesión robada) |
| B. Dos personas | una pide; **otra distinta** decide y escribe el texto | separa funciones; ya se usa en conteos (DEC-INV-06) y en parte de pago | hacen falta dos personas con capacidad |
| C. Aprobación del MASTER | la empresa pide; sólo el MASTER aprueba | control central | el MASTER se vuelve un cuello de botella; equivale a hoy |
| D. B con el MASTER en una de las dos firmas | B, y al menos una de las dos es el MASTER | el máximo control | casi igual a C |

### 8.2 Propuesta

- **Credenciales de producción** (activar, revocar, descartar el borrador): **opción B**.
  - Pide alguien con `sales.fiscal.production.request`.
  - Decide **otra persona** con `sales.fiscal.production.approve` en esa empresa, o el MASTER.
  - Quien decide ve el diagnóstico de la versión exacta y escribe el texto: `PRODUCCION <RUC>` para activar,
    `REVOCAR <RUC>` para revocar, `DESCARTAR <RUC>` para descartar.
- **Quién no puede decidir.** Quien decide **no puede** ser:
  - quien pidió;
  - quien guardó por última vez el borrador objetivo (`updated_by`);
  - ninguna persona nombrada en el `secret_meta` de ese borrador (quien cargó un secreto).

  Quien prepara la clave no la aprueba.
- **Pasar la empresa a PRODUCCIÓN** (T4) y **volver desde detenida** (T8): **opción D** (Q3).
- **No hay «aprobación propia».** No existe un equivalente de `inventory.counts.approve_own` ni de
  `sales.tradein.tariff.approve_own` ni de `sales.tradein.approve_own` (`capabilities.py:122`, `:285` y `:303`). El `CHECK` de §3.3 lo impide también en
  la base de datos.
- **Revocar con documentos de producción.** Se mantiene la regla de G6-1: revocar una credencial de producción **se
  niega** si la empresa tiene documentos de producción; lo que se hace es rotar. La revocación de emergencia de una
  credencial comprometida es Q8.
- **Reautenticación.** No se pide hasta que exista (Q5). Si se añade, la pide la decisión, no la solicitud.

### 8.3 Cuándo puede actuar solo el MASTER

| Acción | Personas | ¿El MASTER solo? |
|---|---|---|
| T1, T2, T3, T5 | una | sí |
| T6 (reanudar desde pausa), T7 (detener), T11 (de detenida a pausa) | una, con texto | sí |
| T4 (pasar a PRODUCCIÓN), T8 (de detenida a PRODUCCIÓN) | dos, y el MASTER es **obligatoriamente** una de ellas (D): o pide alguien con `production.request` y decide el MASTER, o pide el MASTER y decide alguien con `production.approve` | **no** (propuesta; Q3 pregunta si basta el MASTER solo con texto) |
| T9 (de PRODUCCIÓN a BETA sin documentos) | dos | sí, con texto (Q11) |
| Activar, revocar o descartar credenciales de PRODUCCIÓN | dos (B) | sí, con texto, como en G6-1 (Q2) |
| Encendido y pausa global de la consola; interruptores del servidor | — | sólo MASTER u operador, como hoy |

Las dos firmas tienen que ser de personas que, **en el momento de decidir**, sean **miembros activos de la empresa
con la capacidad, o el MASTER**.

### 8.4 Ciclo de vida de una solicitud

- `pending` puede terminar así:
  - **`executed`**: quien decide aprueba y, en la **misma** transacción, se ejecuta la acción.
  - **`failed`**: al decidir, el objetivo cambió (`target_changed`), o quien pidió o quien decide perdió la membresía
    o la capacidad (`authority_lost`).
  - **`rejected`**: quien decide la rechaza.
  - **`cancelled`**: la cancela quien pidió, o el MASTER (`cancelled_by`).
  - **`expired`**: pasó `expires_at`.
- **Una negativa temporal no la cierra.** Si al decidir el preflight está en NO-GO, la ejecución se niega, la
  solicitud **sigue `pending`** y la negativa queda en la bitácora (`fiscal_approval_refused`).
- **Caducidad perezosa, bajo bloqueo.** Al crear una solicitud nueva y al decidir una, toda `pending` vencida de esa
  empresa y acción pasa a `expired` (auditada) antes de seguir. Un comando de limpieza periódica es opcional y
  necesita su propio GO de cron.
- **Al ejecutar se vuelve a comprobar todo:**
  - quien pidió sigue siendo miembro activo con `request`, o es el MASTER;
  - quien decide sigue siendo miembro activo con `approve`, o es el MASTER;
  - el objetivo y su versión;
  - todas las condiciones de la transición o de la acción.

## 9. Permisos y capacidades

Todas las capacidades nuevas son **de concesión explícita** (`EXPLICIT_GRANT_CODES`) y **sólo las concede el MASTER**
(`MASTER_GRANT_ONLY_CODES`, `capabilities.py:550`, el mecanismo P1 de #478, ya en `master`). Eso significa:
- ningún preset las tiene, ni el `Administrador`, ni los roles anteriores a RBAC;
- quien tenga `roles.manage` o `memberships.manage` **no puede** ponerlas en un rol, ni asignar o reactivar un rol que
  las lleve, aunque él mismo las tenga (`tenancy.can_delegate_capabilities`);
- un rol que las lleve **no viaja en una invitación**: se niega al crearla, al reenviarla y al aceptarla
  (`staff_services._refuse_master_only_role`). El MASTER lo asigna después a la persona que ya está dentro.

G6-2 sólo tiene que añadir sus códigos a `MASTER_GRANT_ONLY_CODES`: los dos caminos ya existen.

Así un administrador de la empresa no puede invitar una segunda cuenta suya y darle la otra firma. Queda un riesgo
residual: el MASTER podría dar las dos capacidades a dos cuentas de una misma persona. Eso es confianza en el MASTER y
no lo resuelve el código.

| Capacidad (nombre de trabajo) | Para qué |
|---|---|
| `sales.fiscal.profile.view` | ver el estado, el historial y el diagnóstico de su empresa |
| `sales.fiscal.profile.operate` | T1, T2, T3 y T5: encender y apagar BETA, pausar y reanudar BETA, **pausar** producción |
| `sales.fiscal.production.request` | pedir T4, T8, T9 y las acciones de credenciales de producción |
| `sales.fiscal.production.approve` | decidir lo que pidió otra persona; T6, T7 y T11 |
| `sales.fiscal.series.manage` | las series BETA de su empresa; crear series de producción con texto (Q9) |

Se mantienen `sales.fiscal.credentials.view` y `.manage` de G6-1 para las acciones de BETA.

Reglas de acceso (como en `fiscal_credential_views.py`):
- **La empresa.** Se elige con `?company=` en la query, que `_requested_company_id` (`admin_views.py:138`) lee y `_company_context` (`admin_views.py:157`) valida
  contra el acceso de quien llama. Si no hay acceso a la empresa, o falta la capacidad, la respuesta es **403**.
- **Sin puente heredado.** Se llama con un conjunto de roles heredados vacío (`_NO_LEGACY_BRIDGE`): ningún rol
  anterior a RBAC entra por esa vía.
- **Objetos de otra empresa.** Una solicitud de aprobación o un evento de otra empresa se buscan dentro de la empresa
  del contexto. Si no están ahí, 404.
- **Cada escritura nombra la empresa** que muestra la pantalla, en el cuerpo de la petición. Si no coincide con el
  contexto, 409 sin cambios, para que otra pestaña no cambie el destino.
- **Las dos firmas.** `request` y `approve` en la misma persona no le permiten decidir lo suyo (§8.2 y el `CHECK` de
  §3.3).
- **Lo global** (encendido y pausa de la consola, interruptores del servidor) sigue siendo del MASTER y del operador.

## 10. Auditoría

Todo va a `AdminAuditLog`, siempre con `company` y con `target_type='fiscal_profile'` o `'fiscal_approval'`.
- **Metadatos:** estados de origen y destino, `state_version`, id de la aprobación y códigos de motivo.
- **Nunca:** secretos, el RUC de otra empresa, importes ni datos de clientes.

Eventos:
- **Perfil:**
  - `fiscal_profile_created`, `fiscal_profile_imported` (§12);
  - `fiscal_profile_enabled`, `fiscal_profile_disabled`;
  - `fiscal_profile_paused`, `fiscal_profile_resumed`, `fiscal_profile_stopped`;
  - `fiscal_profile_environment_changed`;
  - `fiscal_profile_change_refused`, con el motivo.
- **Aprobaciones:**
  - `fiscal_approval_requested`;
  - `fiscal_approval_executed`, que nombra a quien pidió y a quien decidió;
  - `fiscal_approval_refused` (negativa temporal, sigue pendiente);
  - `fiscal_approval_failed`, `fiscal_approval_rejected`, `fiscal_approval_cancelled`, `fiscal_approval_expired`.
- **Credenciales:** los eventos de G6-1 (`fiscal_credential_*`), con el id de la aprobación cuando la hubo.
- **Series:** los de hoy (`fiscal_series_*`), con quién y con qué capacidad.
- **Emisión:** `fiscal_issue_refused` y `fiscal_submit_refused`, con motivos nuevos: `company_off`, `company_paused`,
  `company_stopped`, `global_off`, `global_paused`, `environment_changed`, `environment_missing` y
  `production_confirmation_required`.

Las negativas se escriben **después** del rollback, para que sobrevivan (el patrón de C3b).

## 11. Diagnóstico por empresa

- **`fiscal_preflight --company <slug>`.**
  - El objetivo por defecto pasa a ser el ambiente del perfil.
  - Líneas nuevas en el área `perfil`:
    - el estado y el ambiente;
    - cada requisito global con su propio GO o NO-GO, para saber **qué** capa falta;
    - la credencial del ambiente: origen y versión, sin valores;
    - P6;
    - las aprobaciones pendientes.
  - Sigue sin red, sin escribir y sin secretos.
- **`fiscal_production_state --json`.**
  - Sigue dando los totales de la instalación.
  - Con una opción nueva, `--per-company`, da conteos por empresa en producción y el primer plazo legal de cada una.
  - Por empresa usa el `slug`, sin RUC ni identificadores de documentos.
  - **Los slugs son datos de los clientes de la plataforma.** El kit guarda esa salida en su carpeta de registros del
    servidor, con los mismos permisos que los respaldos. Fuera del servidor se comparten sólo los totales.
- **Panel «Configuración › SUNAT de la empresa».**
  - Muestra el estado, los botones que permiten la capacidad y la transición, el diagnóstico y las aprobaciones
    pendientes.
  - API de sólo lectura: `GET admin/fiscal-profile/?company=<id>` y `…/diagnosis/`.
  - Ninguna petición del panel llama a SUNAT.
- **Vigilancia.** La línea de cron propuesta en `sunat-estado-2026-11.md` §6.1 se repite por cada empresa en
  producción. Necesita su GO, como cualquier cron.

## 12. Compatibilidad y migración desde G6-1

1. **Despliegue con `FISCAL_COMPANY_PROFILES_ENABLED=0`.**
   - No cambia nada. Las tablas quedan vacías y el panel dice que el interruptor está apagado.
   - En el mismo PR se añaden el interruptor a `deploy/.env.production.example` (valor 0) y a `deploy/preflight.py`.
   - `deploy/preflight.py` lo conoce y marca ATENCIÓN en dos casos:
     - si está encendido sin `FISCAL_COMPANY_CREDENTIALS_ENABLED`;
     - si alguna empresa en producción no tiene perfil.
2. **Ensayo del comando** (no necesita GO). `manage.py fiscal_profiles_from_installation --company <slug>` dice qué
   perfil crearía:
   - el ambiente de la consola;
   - si la empresa es la dueña del RUC;
   - las credenciales y las series disponibles.

   No escribe nada.
3. **Creación del perfil de la empresa dueña de la consola** (con su GO). `… --apply --confirm "PERFIL <RUC>"` crea
   el perfil:
   - con el **ambiente** de la consola;
   - con `status=active`, aunque la consola esté en pausa o apagada.

   **El perfil no copia la pausa ni el apagado de la consola.** Esos dos siguen valiendo como capa global (§5.1).
   Copiarlos obligaría a reanudar dos veces y crearía dos estados que pueden discrepar. Las demás empresas no reciben
   perfil: quedan apagadas hasta que alguien las encienda.
4. **Interruptor `FISCAL_COMPANY_PROFILES_ENABLED=1`.** Lo enciende el operador, con su GO, recreando sólo el
   backend. El preflight de la empresa dueña de la consola tiene que decir exactamente lo mismo que antes.
5. **Después**, cada empresa nueva pasa por T1 (BETA) y, si llega, por T4 (producción).

Requisitos previos:
- R18 (#467, #478 y #476, ya fusionados en `master`) desplegada en producción;
- la credencial de producción de la empresa dueña activada según G6-1 §7, paso 3 (§15.3, paso 4).

## 13. Vuelta atrás

**Regla de C3, que se mantiene:** una vuelta atrás de **código** nunca edita `deploy/.env.production`. Por eso apagar
un interruptor es una **operación propia, anterior**, con su propio GO (§15.3), y no parte de la vuelta atrás.

Orden, deteniéndose en cuanto el problema quede resuelto:

1. **Pausar o detener** desde el panel a las empresas afectadas. No necesita GO de servidor: son acciones de la
   aplicación con su permiso.
2. **Apagar `FISCAL_COMPANY_PROFILES_ENABLED`** («GO apagar interruptor G6-2 perfiles»). El sistema vuelve a lo de
   G6-1. Es seguro **sólo si** ninguna empresa que no sea la dueña de la consola está en producción ni tiene
   documentos de producción.
   - Si las hay, la guarda de §5.2 las hace fallar cerrado (no emiten en BETA), pero sus envíos pendientes se quedan
     sin salida: hay que volver a encender antes del primer plazo legal.
   - El kit lo comprueba con `fiscal_production_state --per-company`.
3. **Apagar `FISCAL_COMPANY_CREDENTIALS_ENABLED`** («GO apagar interruptor G6 credenciales»). Sólo hace falta antes de
   volver a un código **sin** G6-2 si alguna empresa que no es la dueña tiene credenciales BETA activas. Ese código
   ignora los perfiles y la pausa, y les dejaría emitir en BETA. Con el interruptor apagado fallan cerrado por
   `issuer_problems`.
4. **Volver atrás el código** («GO vuelta atrás &lt;release&gt; &lt;sha&gt;»).
   - El código anterior **no sabe** enviar los documentos de producción de esas empresas: hay que volver a desplegar
     G6-2 antes del primer plazo.
   - Si no hay empresas así, la vuelta atrás es segura.
5. **Revertir las migraciones** («GO reversa migraciones G6-2»). Casi nunca hace falta: el código anterior ignora las
   tablas nuevas. Las guardas niegan la reversa mientras exista:
   - un perfil distinto de Desactivada;
   - una aprobación ejecutada;
   - un documento de producción de una empresa que no es la dueña de la consola.

   La reversa termina con las guardas de la cadena (`refuse_reverse_with_trade_in_tickets`,
   `refuse_reverse_with_quote_tickets`) y la de G6-1.

## 14. Plan de pruebas

Todo corre sin red (`socket.connect` bloqueado), en PostgreSQL, con certificados de prueba generados al vuelo.

### 14.1 Matriz multiempresa (nuevo `test_sunat_company_profiles.py`)

- **Empresas:**
  - **A**, dueña del RUC de la instalación;
  - **B**, con credenciales propias;
  - **C**, sin credenciales;
  - **D**, que intenta tomar el RUC de A (P6);
  - **E**, inactiva.
- **Estados del perfil:** los seis de §4, y «sin perfil».
- **Capa global:** la consola encendida, apagada o en pausa, y cada interruptor encendido o apagado. Incluye el
  respaldo de A con el modo de la consola distinto del ambiente de su perfil (debe negarse, §5.2).
- **Operaciones:**
  - caja web y v1, conversión de cotización, «Emitir», contexto de C3b;
  - NC, ND, RC y RA;
  - enviar, consultar, conciliar;
  - preflight.

  Cada operación nueva se prueba con el ambiente que falta (409 `environment_missing` en los dos ambientes) y con un
  ambiente equivocado.
- **Se comprueba:**
  - que las tablas de §4 y §5 se cumplen celda a celda;
  - que la pausa de B no toca a A;
  - que nunca hay credenciales cruzadas;
  - que nunca se emite en BETA en lugar de producción;
  - que un documento del ambiente anterior queda congelado (§6.3);
  - que las negativas quedan en la bitácora con la empresa;
  - que ninguna respuesta, log ni entrada de la bitácora lleva secretos.

### 14.2 Máquina de estados, permisos e idempotencia

- La tabla completa: origen × destino × actor × confirmación, incluida T11.
- Las restricciones de base de datos: una escritura directa que las viola da `IntegrityError`.
- Las capacidades:
  - ninguna está en presets ni en roles heredados (se amplía `test_finance_capabilities.py`);
  - todas están en `MASTER_GRANT_ONLY_CODES`;
  - un administrador con `roles.manage` y `memberships.manage` **no** puede crear, asignar ni reactivar un rol que las
    lleve, ni invitar con él (crear, reenviar o aceptar la invitación).
- El acceso: 403 sin acceso a la empresa; el puente heredado vacío; un objeto de otra empresa da 404; una empresa en
  el cuerpo que no coincide con el contexto da 409.
- La aprobación:
  - negada si quien decide es quien pidió, quien editó por última vez o quien cargó un secreto;
  - caducidad perezosa;
  - `failed` por pérdida de membresía o de capacidad;
  - quien pidió cancela sin chocar con el `CHECK`.
- La idempotencia: la misma `request_key` deja un solo evento; con otro contenido, 409.

### 14.3 Concurrencia (dos conexiones reales, como `C22ESummaryConcurrencyTest`)

- **Transición contra «Emitir» sobre un pedido ya pagado**, en los dos órdenes: sin interbloqueo. La transición
  espera a lo sumo el intento acotado y responde 409 `emissions_in_flight`, o se aplica después de la emisión.
- **Claves por empresa:** T4 de A no espera las ventas de B, mientras B tiene la caja ocupada sin pausa. Un cambio
  de la consola (clave de la instalación) sigue compitiendo con las ventas de todas: lo intenta durante un tiempo
  acotado y, si no lo consigue, 409.
- **Espera de una venta detrás de una transición:** se mide cuánto espera una emisión de A mientras T4 o una acción de
  credenciales de producción de A tiene la clave exclusiva. Debe ser del orden de una comparación y una escritura
  (§6.1): ni el preflight, ni los conteos, ni la apertura de secretos corren bajo la clave.
- **Pausa y detención no se quedan sin turno:** con la caja de A ocupada sin pausa, T5 y T7 responden 200 de
  inmediato. Una emisión que ya había leído «activa» termina; las siguientes se niegan.
- **Pausa contra emisión, y cambio de ambiente contra emisión**, en los dos órdenes. El resultado es un 409 o un
  documento en el ambiente fijado, nunca una mezcla.
- **Nota, RC y RA** contra una transición.
- **Detención contra la creación de un intento de envío.**
- **Dos administradores a la vez:** uno recibe 409 `profile_changed`.
- **Decisión contra un cambio del objetivo:** `failed`, sin efecto. **Doble decisión:** una sola ejecución.
- **Intento acotado agotado:** 409 `emissions_in_flight`, sin cambios (`FISCAL_ENVIRONMENT_LOCK_WAIT_SECONDS` bajo en la prueba).
- **Correlativos** únicos y contiguos por empresa, serie y ambiente después de todas las carreras.

### 14.4 Navegadores (Playwright, Chromium y WebKit)

Se amplían los trabajos de CI que ya están en `master`, `e2e-fiscal-env.yml` (de #476) y
`e2e-fiscal-credentials.yml` (de #478), o se añade uno propio con el mismo patrón.

Escenarios:
- **Panel por empresa:** encender BETA, pausar y reanudar.
- **Aprobación** en dos contextos de navegador con dos usuarios: pedir, decidir y ver el resultado. Se prueba también
  que la autoaprobación se niega.
- **Caja de A abierta en una pestaña** mientras en otra se pausa o se cambia el ambiente de A: el mensaje y el 409 se
  entienden, y la caja de B no se entera.
- **Al terminar:** cero intentos de envío a SUNAT. Base desechable y proxy inexistente, como en #476.

### 14.5 Migraciones, comando y ensayo

- Ida y reversa de las migraciones (`test_migration_reverse_guards.py`).
- El comando, en ensayo y con `--apply`.
- `deploy/preflight.py`: el interruptor nuevo con su valor por defecto y sus avisos.
- `deploy/rehearsal.sh`:
  - migraciones y reversa con las tablas vacías;
  - el preflight de la empresa dueña de la consola, sin cambios;
  - los interruptores en 0.
- Una medición sencilla: cuánto tarda una transición de una empresa con su propia caja muy activa (el intento acotado de la clave de la empresa), y si 5 s bastan.

## 15. Plan de release

### 15.1 Encaje

- **No entra en R18.** R18 = #467 (G5), #478 (G6-1) y #476 (C3b), fusionados en `master` `c1f76641`. G6-2 va en
  una release propia (R19 o la que decida el propietario), con **su SHA, su kit y su ensayo**, después de que R18
  esté desplegada y estable.
- Parte de lo que esos tres PR dejaron en `master`: `environment_missing`, `_environment_still`,
  `lock_environment`, P1 y P6.

### 15.2 Partición y tamaño (estimación aproximada, sin fechas comprometidas)

| PR | Contenido | Tamaño relativo |
|---|---|---|
| G6-2a | modelos, migraciones 0202+, servicio de transiciones, guardas de reversa, `.env.production.example` y `deploy/preflight.py` | M |
| G6-2b | emisión: clave de candado por empresa (§6.1), lectura del perfil bajo las claves compartidas, candado también en RC, RA y envío, ambiente explícito en notas, RC y RA, guarda de §5.2 | L |
| G6-2c | aprobaciones, capacidades, delegación de las credenciales de producción | M |
| G6-2d | API, panel, preflight y `fiscal_production_state` por empresa, comando de importación | M |
| G6-2e | Playwright y su trabajo de CI; kit de release | M |

Cada PR lleva revisión independiente. G6-2b es el de más riesgo, porque toca la ruta de emisión.

### 15.3 Kit y GO

Kit:
1. `backup_verified`.
2. `migrate` con `lock_timeout`, y después `showmigrations`.
3. `fiscal_production_state --json`.
4. `fiscal_preflight --company <cada empresa con perfil>`, sin cambios.
5. Comprobar que los interruptores siguen en 0.

Todo bajo `prod_lock.sh`, con un solo ejecutor y fuera de la ventana del cron.

Los nombres de esta tabla son **propuestos y no aceptados**. Ninguno se da por concedido. Ninguno implica el
siguiente, y un PR fusionado no es un GO.

| Paso | GO | Qué permite |
|---|---|---|
| 1 | «GO despliegue &lt;release&gt; &lt;sha&gt;» (propuesto) | desplegar el SHA ensayado; no enciende nada |
| 2 | «GO migración credenciales SUNAT &lt;empresa&gt;» (propuesto) | G6-1 §7, paso 2: copiar las credenciales de la instalación a un borrador |
| 3 | «GO interruptor G6 credenciales» (propuesto) | `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` |
| 4 | «GO activación credenciales SUNAT producción &lt;empresa&gt;» (propuesto) | G6-1 §7, paso 3: comprobar y activar en el panel la credencial de producción migrada (la activa el MASTER, o se hace por §8) |
| 5 | «GO perfil fiscal &lt;empresa&gt;» (propuesto) | §12, paso 3: crear el perfil de la empresa dueña de la consola |
| 6 | «GO interruptor G6-2 perfiles» (propuesto) | `FISCAL_COMPANY_PROFILES_ENABLED=1` |
| 7 | «GO activación SUNAT producción &lt;empresa&gt;»: **nombre ya en uso** en `sunat-estado-2026-11.md` §6 y en `NEXT_ACTION.md`; **no concedido** | T4 para esa empresa |
| 8 | «GO interruptor SUNAT producción prod-02»: el nombre **ya propuesto** en `NEXT_ACTION.md`, por aceptar | `FISCAL_PRODUCTION_ENABLED=1` y `FISCAL_CONSULT_ENABLED=1` |
| 9 | «GO primera emisión real &lt;empresa&gt;» (propuesto) | la primera venta real controlada, con seguimiento de 7 días |

GO de vuelta atrás, todos propuestos (§13):
- «GO apagar interruptor G6-2 perfiles»;
- «GO apagar interruptor G6 credenciales»;
- «GO vuelta atrás &lt;release&gt; &lt;sha&gt;»;
- «GO reversa migraciones G6-2».

El orden de los pasos 7 y 8 sigue el runbook vigente (`sunat-estado-2026-11.md` §6.1): el GO escrito del propietario
va antes que el interruptor del operador.

## 16. Riesgos

| # | Riesgo | Mitigación |
|---|---|---|
| R1 | Una empresa emite en BETA creyendo emitir en producción, o al revés | ambiente explícito en toda emisión nueva (409 `environment_missing`); nueva comprobación bajo bloqueo; 409 `environment_changed`; nunca BETA en lugar de producción |
| R2 | Una vuelta atrás deja documentos de producción sin envío | guarda de §5.2; orden de §13 con sus GO; kit con `fiscal_production_state --per-company`; volver a desplegar antes del plazo |
| R3 | Una sola persona (o una sesión robada) activa producción | dos firmas; capacidades que sólo concede el MASTER; `CHECK` contra la autoaprobación; quien edita no decide; texto escrito; caducidad; bitácora |
| R4 | Un interbloqueo entre transiciones y emisiones | orden de §6.1, con el de G6-1 copiado tal cual (`Company` → credenciales → `_lock_ruc` → fila activa anterior) y la clave de la empresa después de `_lock_ruc` y del borrador; el lado exclusivo sólo se intenta (nunca se pone en cola); las emisiones no bloquean la fila del perfil; `Company` siempre en `FOR NO KEY UPDATE`; prueba de §14.3 |
| R5 | Una caja muy activa impide cambiar el ambiente de su empresa o sus credenciales de producción (hambre del lado exclusivo) | la clave por empresa lo limita a la propia empresa; pausar y detener no usan la clave, así que nunca se quedan sin turno; 409 `emissions_in_flight` y reintento; medición en el ensayo |
| R6 | La pausa de una empresa se confunde con la global | el diagnóstico nombra cada capa; textos distintos; el perfil no copia la pausa de la consola (§12) |
| R7 | Plazos legales vencidos durante una detención | aviso con el primer plazo al detener; T11 para vaciar lo pendiente; vigilancia por empresa |
| R8 | El POS móvil pierde los comprobantes electrónicos | es consecuencia de la decisión C3b (§6.2); la nota de venta sigue; hace falta una versión de la aplicación que mande el ambiente |
| R9 | Más superficie de permisos | capacidades explícitas que sólo concede el MASTER; pruebas de presets y de delegación |
| R10 | Cada empresa debe ser emisora SEE ante SUNAT por su cuenta | el sistema no lo puede comprobar: lo atestigua el responsable de cada empresa |
| R11 | Slugs de clientes en los registros del kit | salida por empresa sólo bajo opción; registros con permisos de respaldo; fuera del servidor sólo los totales |

## 17. Fuera de alcance

- PSE/OSE. El campo `provider` lo deja previsto, sin ningún adaptador simulado. Necesita su ADR, un adaptador real y
  pruebas contra el entorno de pruebas del proveedor (P7).
- El código de anexo por serie (`AddressTypeCode`), el envío programado (lo que sigue de C3b) y las reglas de
  validación del 26.08.2026.
- Retirar la consola o las variables `FISCAL_*`.
- Las notificaciones por correo a quien debe decidir (Q14).
- La versión del POS móvil que mande el ambiente.

## 18. Lo que no se sabe

- Cuántas empresas además de la dueña de la consola emitirán, y cuándo. Condiciona la prioridad de §8.
- Cuánto espera, en la práctica, una transición de una empresa con su caja muy activa. Se mide en el ensayo.
- Lo que no comprueba ningún código: el alta como emisor en SOL, el registro del certificado y el usuario secundario
  con perfil de envío. Sigue siendo responsabilidad de cada empresa.

## 19. Preguntas para el propietario

1. **Q1.** La capa global de encendido y pausa: ¿se queda en la consola (propuesta; es un interruptor sin RUC, aunque
   la consola guarde las credenciales de la instalación), o pasa a un interruptor propio de la instalación? Tal como
   se propone, el modo producción de la consola **no** es un requisito global: sólo siembra el perfil de la empresa
   dueña de la consola y dice de qué ambiente son las credenciales de la instalación.
2. **Q2.** Credenciales de producción: ¿el MASTER puede seguir actuando solo (propuesta), o siempre hacen falta dos
   personas?
3. **Q3.** Pasar una empresa a PRODUCCIÓN y volver desde detenida: ¿siempre con el MASTER como una de las dos firmas
   (propuesta), o basta el MASTER solo con texto?
4. **Q4.** Caducidad de una solicitud de aprobación: ¿30 minutos (propuesta)?
5. **Q5.** ¿Hay que pedir la contraseña otra vez al decidir? Hoy no existe; sería trabajo nuevo.
6. **Q6.** Reanudar producción desde una pausa: ¿basta una persona con `production.approve` y texto (propuesta), o
   hacen falta dos?
7. **Q7.** Con PRODUCCIÓN detenida, ¿se permiten las consultas a SUNAT para resolver los inciertos (propuesta: sí)?
8. **Q8.** Si se compromete una credencial de producción con comprobantes pendientes: ¿se admite una revocación de
   emergencia (MASTER, con su propio texto), sabiendo que lo pendiente no sale hasta activar otra versión?
9. **Q9.** Series de producción: ¿las crea el administrador fiscal de la empresa con texto, o sólo el MASTER?
10. **Q10.** Al pasar a PRODUCCIÓN con documentos BETA pendientes: ¿se bloquea el paso, o se acepta con un texto que
    los da por descartados? En cualquier caso, esos documentos ya no se envían después.
11. **Q11.** ¿Se admite volver de PRODUCCIÓN a BETA sin ningún documento de producción (activación por error)?
12. **Q12.** ¿Se niega desactivar una empresa con su perfil encendido (propuesta)?
13. **Q13.** ¿La aprobación de T4 guarda una referencia al GO escrito del propietario?
14. **Q14.** ¿Se avisa por correo a quienes pueden decidir, o basta con el panel?
15. **Q15.** ¿Sirven los nombres de las capacidades (§9) y de los GO (§15.3)? ¿Es aceptable que los registros del kit
    del servidor contengan slugs de empresas (§11)?
16. **Q16.** ¿Se guarda en cada documento el `state_version` del perfil con que nació (columna opcional)?
