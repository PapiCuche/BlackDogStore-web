# ADR — G6-2: configuración fiscal por empresa (encendido, ambiente, pausa, diagnóstico y aprobación reforzada)

Estado: **PROPUESTA DE DISEÑO. Nada implementado.** Este documento no trae código, migraciones ni cambios de
configuración. **No forma parte de la candidata R18** (congelada; C3b #476 y G6-1 #478): entrar en ella exigiría una
revisión, una estimación y un ensayo nuevos.

Fecha: 2026-11-30. Decisiones del propietario del 2026-11-30 (G6-2, P2, P6, P7 y C3b). Continúa
[adr-g6-fiscal-credentials-per-company.md](adr-g6-fiscal-credentials-per-company.md) (G6-1, PR #478) y la brecha G6
de [sunat-estado-2026-11.md](sunat-estado-2026-11.md) (§4 y fila 7 de §6).

Límites de este trabajo: se leyó código y documentación en modo de sólo lectura (`master` `e69802f6`, rama de #478
en `cadb029b`, rama de #476 en `551258d0`). No se tocó producción, no se llamó a SUNAT, no se usó ninguna credencial
real y no se activó nada. Todo lo que sigue es diseño: donde dice «se hace», léase «se propone hacer».

---

## 0. Resumen

- Cada empresa tiene un **perfil fiscal** propio (`CompanyFiscalProfile`): encendido, ambiente BETA o PRODUCCIÓN y
  pausa, con su historial, su diagnóstico y sus series.
- **Las dos capas deben estar encendidas** para emitir: la capa global de la instalación (consola SUNAT,
  `FISCAL_PRODUCTION_ENABLED`, `FISCAL_CONSULT_ENABLED` y un interruptor nuevo, `FISCAL_COMPANY_PROFILES_ENABLED`)
  y la capa de la empresa (su perfil). Lo global sólo puede **restar**: nunca enciende a una empresa.
- Las acciones de PRODUCCIÓN (pasar a producción, y activar, revocar o descartar credenciales de producción) se
  pueden **delegar** a administradores fiscales de la empresa, pero sólo con **aprobación reforzada**: dos personas
  distintas, texto escrito y bitácora. El MASTER sigue pudiendo todo.
- Toda emisión nueva lleva su ambiente explícito y **se vuelve a comprobar bajo bloqueo** dentro de la transacción
  que reserva el correlativo (C3b: 409 `environment_changed`).
- Sigue el RUC único entre empresas emisoras (P6) y un solo proveedor real, SUNAT SEE del contribuyente (P7).
- Apagado por defecto. Hacen falta GO separados para cada paso (§15).

## 1. Contexto

### 1.1 Lo que hay en `master` (`e69802f6`)

- **Encendido, pausa y ambiente son de la instalación.** Los decide la consola SUNAT (`IntegrationConfig`, proveedor
  `sunat`, sin empresa): `enabled`, `paused` y `public.environment`. `fiscal_config.fiscal_enabled()`,
  `new_documents_paused()` e `intended_environment()` leen esa fila.
- **Producción** sólo con `FISCAL_PRODUCTION_ENABLED` (servidor), la consola en modo producción (texto
  `PRODUCCION <RUC>`, preflight en GO), `FISCAL_CONSULT_ENABLED` y **una sola** empresa activa con el RUC de la
  Clave SOL (`resolve_environment`, `production_issuer`). Falla cerrado: nunca vuelve a BETA en silencio.
- **Pausa**: no nace ningún comprobante nuevo (factura, boleta, nota); lo emitido se sigue firmando, enviando,
  consultando y conciliando; RC y RA siguen. **Desactivar** corta también los envíos (emergencia).
- **Series**: ya son por empresa, sucursal y ambiente (`FiscalSeries`, única por empresa, tipo, serie y ambiente;
  `resolve_series` sin desempates). Panel sólo del MASTER (`fiscal_series_views.py`, `IsPlatformAdmin`).
- **Diagnóstico**: `fiscal_preflight --company <slug> [--target]` (sin red, sin secretos) y
  `fiscal_production_state --json` (booleanos y conteos de la instalación).

### 1.2 Lo que añade G6-1 (#478, abierto, sin fusionar)

- `FiscalCredential`: versiones de la identidad SUNAT de una empresa por ambiente, selladas, con rotación y
  revocación; migración `0201_fiscal_credential`.
- `FISCAL_COMPANY_CREDENTIALS_ENABLED` (apagado): encendido, cada empresa usa su versión activa; las de la
  instalación sólo para la única empresa activa con su RUC.
- Capacidades `sales.fiscal.credentials.view` y `.manage`, de concesión explícita. **PRODUCCIÓN: sólo el MASTER**, y
  sólo para la empresa emisora de la consola (`PRODUCTION_ONLY_ISSUER`).
- Deja para G6-2 (ADR G6-1 §4): encendido, pausa y ambiente por empresa, y producción para otra empresa.

### 1.3 Lo que añade C3b (#476, abierto, sin fusionar)

- Caja, conversión de cotizaciones y «Emitir» **fijan** el ambiente al empezar; si la serie resultante es de otro
  ambiente, `FiscalEnvironmentChanged` → **409 `environment_changed`**, sin escribir nada, auditado
  (`fiscal_issue_refused`).
- `GET admin/orders/<id>/fiscal-document/context/` muestra emisor, ambiente, serie y problemas antes de emitir; en
  PRODUCCIÓN exige `confirm_real_emission`.
- La huella de idempotencia de la caja **no** incluye el ambiente: un reintento con la misma clave devuelve lo hecho.

### 1.4 Observaciones de la lectura que condicionan este diseño

Son hechos del código leído, no defectos confirmados; se piden en la revisión de cada PR:

1. **Ventana entre la comprobación y el bloqueo.** En la rama de #476, `get_or_create_fiscal_document` compara
   `series.environment` con el ambiente fijado **antes** de `transaction.atomic()`; la fila de la serie se bloquea
   después (`_reserve`). Hoy la ventana es pequeña y el ambiente vive en una sola fila de la consola. Con un ambiente
   por empresa, G6-2 vuelve a comprobarlo **dentro** de la transacción, bajo el bloqueo del perfil (§6).
2. **Ambiente de las comprobaciones del emisor.** En la rama de #478, `_checked` evalúa `issuer_problems` con
   `resolve_environment(company)` (el ambiente actual), aunque las credenciales se elijan por el ambiente **del
   documento**. Con un ambiente por empresa que cambia, enviar un documento de un ambiente mientras la empresa opera
   otro tiene que juzgarse por el del documento. G6-2 lo exige y lo prueba (§14).
3. **P6.** La decisión del propietario dice que G6-1 añade el RUC único entre empresas emisoras. En `cadb029b` todavía
   no está en el código (hoy se tolera y se falla cerrado: dos empresas con el RUC → ninguna emite). G6-2 la
   necesita; si G6-1 se fusiona sin ella, la añade G6-2 (§3.4).
4. **No existe reautenticación** (pedir la contraseña otra vez) en el repositorio. La aprobación reforzada no puede
   contar con ella sin trabajo nuevo (pregunta Q5).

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
| P2: delegar activar/revocar/descartar credenciales de PRODUCCIÓN con aprobación reforzada | §8 |
| P6: RUC único entre empresas emisoras activas | §3.4, §5.3 |
| P7: SUNAT directo; PSE/OSE en el futuro; abstracción de proveedor; sin adaptadores falsos | §3.1, §17 |
| C3b: ambiente explícito en toda emisión nueva; 409 `environment_changed` | §6.2 |
| GO separados: despliegue, migración de secretos, interruptor G6, activación de producción, interruptor de producción, emisión real | §15.3 |

Descartado:
- **Reutilizar la consola con `SCOPE_COMPANY`** para el estado de cada empresa: mezcla estado y secretos, no guarda
  historial, y sus guardas suponen una sola fila de plataforma (mismo motivo que en G6-1 §3).
- **Columnas sueltas en `Company`**: el estado fiscal necesita bloqueo propio, historial e idempotencia, y `Company`
  se bloquea por motivos ajenos (credenciales de G6-1, ficha).
- **Un solo campo «estado» libre**: el ambiente y el encendido tienen reglas distintas (producción nunca vuelve a BETA
  con comprobantes); se modelan por separado y se combinan con restricciones de base de datos.

## 3. Modelo de datos (boceto)

Nombres de trabajo; los definitivos se fijan en el PR. Todas las tablas son nuevas y nacen vacías.

### 3.1 `CompanyFiscalProfile` — una fila por empresa

| Campo | Qué guarda |
|---|---|
| `company` | `OneToOneField(Company, PROTECT)` |
| `provider` | `sunat_see` (único valor; `CHECK`). PSE/OSE no se añade sin su ADR y su adaptador real (P7) |
| `environment` | `beta` / `production` |
| `status` | `off` / `active` / `paused` / `stopped` (§4) |
| `issuer_ruc` | el RUC de la empresa al encender; se exige igual a `Company.tax_id` en cada transición y en cada firma |
| `state_version` | entero que sube en **cada** transición; concurrencia optimista de las pantallas y huella de lo que se aprobó |
| `production_since`, `production_by` | primera entrada en producción (nunca se borra) |
| `pause_reason` | texto corto opcional, sin datos de clientes (se limita y se audita) |
| `last_preflight_at`, `last_preflight_target`, `last_preflight_verdict` | último diagnóstico guardado (GO/AVISO/NO-GO), sin detalle sensible |
| `created_*`, `updated_*` | quién y cuándo |

Restricciones de base de datos:
- `status='off'` ⇒ `environment='beta'` (apagado sólo existe antes de producción);
- `status='stopped'` ⇒ `environment='production'` (la detención de emergencia es de producción; en BETA basta apagar);
- `status`, `environment` y `provider` dentro de sus valores;
- **RUC único entre emisoras** (P6): índice único parcial sobre `issuer_ruc` donde `status <> 'off'`.

Sin perfil, una empresa está **apagada**: no hay valor por defecto que emita.

### 3.2 `CompanyFiscalProfileEvent` — historial e idempotencia (sólo se añade)

`profile`, `request_key` (UUID, **único por perfil**), `from_status`, `from_environment`, `to_status`,
`to_environment`, `state_version_after`, `actor`, `approval` (FK nula a §3.3), `reason_code`, `created_at`.
Ninguna fila se edita ni se borra desde la aplicación.

### 3.3 `FiscalApprovalRequest` — aprobación reforzada (§8)

| Campo | Qué guarda |
|---|---|
| `company`, `action` | `profile_to_production`, `profile_resume_from_stopped`, `profile_production_to_beta`, `credential_activate_production`, `credential_revoke_production`, `credential_discard_production_draft` |
| `target_type`, `target_id`, `target_version` | lo que se aprueba **exactamente**: el perfil y su `state_version`, o la credencial y su `row_version` |
| `status` | `pending` → `approved`/`executed` · `rejected` · `cancelled` · `expired` · `failed` |
| `requested_by`, `requested_at`, `request_reason`, `request_key` | quien pide (UUID único por empresa) |
| `decided_by`, `decided_at`, `decision_note` | quien aprueba o rechaza |
| `executed_at`, `failure_code` | resultado de la ejecución |
| `expires_at` | caducidad (propuesta: 30 minutos, Q4) |
| `preflight_digest` | resumen sin secretos del diagnóstico que vio quien aprueba |

Restricciones: `decided_by <> requested_by` (`CHECK`, nadie se aprueba a sí mismo); una sola `pending` por empresa y
acción (índice parcial); estados válidos.

### 3.4 Cambios en tablas existentes

- **`FiscalSeries`**: sin columnas nuevas. Cambia quién la gestiona (§9). El código de anexo (`AddressTypeCode`) sigue
  fuera de alcance.
- **`FiscalCredential`** (G6-1): sin columnas nuevas. Las acciones de producción pasan por §8.
- **`FiscalDocument`** (opcional, Q16): `profile_state_version` nula, para saber bajo qué estado nació cada documento.
- **`Company`**: si G6-1 no trae P6, aquí se valida en la ficha además del índice de §3.1.
- **Roles**: posible migración de datos como la de G6-1 (`cadb029b`) para que las capacidades nuevas no queden en el
  `Administrador` sembrado de una instalación nueva.

### 3.5 Migraciones futuras (números a partir de 0202+, a coordinar con #467 y #478)

1. `CompanyFiscalProfile` y `CompanyFiscalProfileEvent` (aditiva, sin datos).
2. `FiscalApprovalRequest` (aditiva, sin datos).
3. Índice único parcial del RUC emisor (sobre la tabla nueva y vacía: sin riesgo de duplicados en el despliegue).
   Si P6 se aplica también a `Company.tax_id`, ésa sí lee datos: antes se cuenta con una consulta de sólo lectura y
   la migración **se detiene** con duplicados (patrón de REGISTER-RACE, 0115).
4. (Opcional) `FiscalDocument.profile_state_version`, nula, sin valor por defecto que reescriba la tabla.
5. (Si hace falta) datos de roles, como la de G6-1.

Ninguna migración crea perfiles ni copia el estado de la consola: eso lo hace un comando, con GO (§12). Todas con
`PGOPTIONS='-c lock_timeout=5s -c statement_timeout=30s'` y guardas de reversa (§13).

## 4. Máquina de estados del perfil

| Estado | `status` · `environment` | Comprobantes nuevos | Firmar, enviar lo ya creado, RC, RA | Consultar y conciliar |
|---|---|---|---|---|
| **Desactivada** | `off` · `beta` | no | no | no hay nada que consultar en producción |
| **BETA** | `active` · `beta` | sí, en BETA | sí | — (BETA no tiene consulta) |
| **BETA en pausa** | `paused` · `beta` | no | sí | — |
| **PRODUCCIÓN** | `active` · `production` | sí, en PRODUCCIÓN | sí | sí |
| **PRODUCCIÓN en pausa** | `paused` · `production` | no | sí | sí |
| **PRODUCCIÓN detenida** | `stopped` · `production` | no | **no** (emergencia) | sí (propuesta; Q7) |

```
Desactivada ──T1──▶ BETA ◀──T3──▶ BETA en pausa
BETA / BETA en pausa ──T2──▶ Desactivada
BETA ──T4 (aprobación §8)──▶ PRODUCCIÓN ◀──T5 / T6──▶ PRODUCCIÓN en pausa
PRODUCCIÓN / PRODUCCIÓN en pausa ──T7──▶ PRODUCCIÓN detenida ──T8 (aprobación §8)──▶ PRODUCCIÓN
PRODUCCIÓN (cualquiera, SIN documentos de producción) ──T9 (aprobación §8)──▶ BETA
PRODUCCIÓN (cualquiera) ──✗──▶ Desactivada   (T10: no existe)
```

Transiciones permitidas (cualquier otra se niega con 409 `transition_not_allowed`, auditado):

| # | De → a | Quién (§9) | Confirmación | Condiciones (además de la capa global, §5) |
|---|---|---|---|---|
| T1 | Desactivada → BETA | `sales.fiscal.profile.operate` o MASTER | texto `ACTIVAR` | RUC válido y razón social; RUC único (P6); credencial BETA activa o respaldo de la instalación (G6-1); serie BETA de cada tipo que la empresa emite; preflight BETA sin NO-GO |
| T2 | BETA o BETA en pausa → Desactivada | `operate` o MASTER | texto `APAGAR` | ninguna (BETA no tiene plazos legales). Los documentos BETA pendientes quedan congelados |
| T3 | BETA ⇄ BETA en pausa | `operate` o MASTER | ninguno al pausar; `ACTIVAR` al reanudar | reanudar repite el preflight BETA |
| T4 | BETA → PRODUCCIÓN | **aprobación reforzada** (§8); propuesta: con el MASTER en una de las dos firmas (Q3) | `PRODUCCION <RUC>` de quien aprueba | todo §5.2; cola BETA vacía o descartada por escrito (Q10); preflight `--target production` en GO con la credencial y las series de producción **de esta empresa**; y fuera del sistema, «GO activación SUNAT producción &lt;empresa&gt;» |
| T5 | PRODUCCIÓN → PRODUCCIÓN en pausa | `operate` o MASTER | ninguno (detener tiene que ser fácil) | ninguna |
| T6 | PRODUCCIÓN en pausa → PRODUCCIÓN | `sales.fiscal.profile.production.approve` o MASTER, una persona (Q6) | `PRODUCCION <RUC>` | preflight de producción sin NO-GO, **salvo cola y plazos** (`staying`, como la consola): lo pendiente necesita la emisión encendida |
| T7 | PRODUCCIÓN o en pausa → detenida | `production.approve` o MASTER | `DETENER <RUC>` | aviso con el primer plazo legal pendiente (`fiscal_production_state`) |
| T8 | detenida → PRODUCCIÓN | aprobación reforzada (§8) | `PRODUCCION <RUC>` | como T6 |
| T9 | PRODUCCIÓN (cualquiera) → BETA | aprobación reforzada, **sólo si la empresa no tiene ningún documento, RC ni RA de producción** | `BETA <RUC>` | pensada para una activación por error (Q11). Con documentos de producción se niega siempre, como la consola hoy |
| T10 | PRODUCCIÓN (cualquiera) → Desactivada | **no existe** | — | con producción no se apaga: se pausa o se detiene (restricción de §3.1) |

Reglas comunes:
- Cada transición nombra el `state_version` que leyó; si cambió, 409 `profile_changed` (§6.4).
- Cada transición vuelve a comprobar, bajo bloqueo, que `issuer_ruc == Company.tax_id` y que la empresa está activa.
- **Desactivar la empresa** (`Company.is_active=False`) con el perfil distinto de Desactivada se niega (Q12): una
  empresa inactiva con producción dejaría documentos sin quien los envíe.
- **Cambiar el RUC** de la empresa con el perfil encendido se niega (extiende `tax_id_change_problem`).

## 5. Capa global y capa de la empresa

### 5.1 Regla

Una empresa **emite un comprobante nuevo** en el ambiente E sólo si las dos capas lo permiten:

| Capa | Qué tiene que ser cierto | Quién la cambia |
|---|---|---|
| Global — instalación | consola SUNAT **encendida y sin pausa** (`fiscal_enabled()`, `new_documents_paused()`) | MASTER |
| Global — instalación | `FISCAL_COMPANY_PROFILES_ENABLED=1` (nuevo, apagado por defecto) | operador, con su GO |
| Global — instalación | `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` para cualquier empresa que no sea la dueña del RUC de la instalación (G6-1) | operador, con su GO |
| Global — sólo producción | `FISCAL_PRODUCTION_ENABLED=1` y `FISCAL_CONSULT_ENABLED=1` | operador, con su GO |
| Empresa | perfil `active` en el ambiente E | §4 |

La capa global **sólo resta**: apagar o pausar la consola detiene a todas las empresas sin tocar sus perfiles; al
volver, cada una sigue en su estado. Ninguna combinación global enciende a una empresa.

### 5.2 Cómo cambia `resolve_environment(company)`

- **`FISCAL_COMPANY_PROFILES_ENABLED` apagado**: exactamente lo de hoy (consola, G6-1). Además, una guarda nueva:
  una empresa que **no** es la emisora de la consola y tiene documentos de producción recibe una negativa, nunca BETA
  (protege la vuelta atrás, §13).
- **Encendido**: el ambiente es el del perfil de la empresa. Producción exige la capa global de producción, la
  credencial de producción activa de la empresa (o el respaldo de la instalación sólo para su dueña) y el perfil en
  producción. Si algo falta, `FiscalConfigError`: falla cerrado, nunca BETA.
- **El campo «ambiente» de la consola** deja de decidir por las empresas. Propuesta (Q1): con perfiles encendidos,
  la consola conserva encendido, pausa global y credenciales de la instalación, y su modo producción se convierte en
  un requisito global más («la instalación admite producción»). Al encender el interruptor, el preflight exige que el
  perfil de la empresa dueña del RUC de la consola diga lo mismo que la consola, para que nada cambie en ese momento.

### 5.3 Credenciales de la instalación y RUC único

- El respaldo de G6-1 sigue igual: sólo la única empresa activa con el RUC de la instalación lo recibe.
- P6: dos empresas con perfil encendido no pueden compartir RUC (índice de §3.1 y validación en la ficha). La
  negativa no nombra a la otra empresa.

## 6. Concurrencia

### 6.1 Bloqueos y su orden

- Orden único: **venta (`Order`) → perfil → serie → intento de envío**. Las transiciones de estado bloquean
  **empresa → perfil → credencial** (G6-1 ya bloquea empresa → credencial). Nadie bloquea un perfil y después una
  venta, así que no hay ciclo.
- **Emisión**: dentro de la transacción que reserva el correlativo, después del bloqueo de la venta, lee el perfil
  con un bloqueo **compartido** (`SELECT … FOR SHARE`, SQL explícito: Django sólo ofrece `FOR UPDATE`). Varias
  emisiones de la misma empresa no se esperan entre sí.
- **Transición**: `SELECT … FOR UPDATE` del perfil con `SET LOCAL lock_timeout = '5s'`. Espera a que terminen las
  emisiones en curso (transacciones cortas, sin red) y bloquea las que empiecen después. Si se agota el tiempo, 409
  `profile_busy`, sin cambios.
- Alternativa, si `FOR SHARE` complica el código: `select_for_update(no_key=True)` en la emisión, que serializa las
  emisiones de una empresa. Se mide en el ensayo antes de elegir (§14.4).

### 6.2 Ambiente fijado (C3b) dentro de la transacción

1. La pantalla muestra el ambiente (contexto de C3b) y manda `expected_environment`.
2. La caja fija el ambiente al empezar (C3b) y comprueba las credenciales de ese ambiente.
3. **Nuevo**: bajo el bloqueo del perfil, se vuelve a leer: `status == active` y `environment ==` el fijado. Si no:
   - otro ambiente → `FiscalEnvironmentChanged` → **409 `environment_changed`**, la transacción se deshace entera
     (venta nueva, número, stock) y se audita después del rollback (patrón de C3b);
   - en pausa, detenida o apagada → negativa con el motivo (400, como la pausa de hoy; `fiscal_issue_refused`,
     motivo `company_paused`, `company_stopped` o `company_off`).
4. Recién entonces se bloquea la serie y se reserva el número. La serie tiene que ser del ambiente fijado.

Toda emisión **nueva** lleva el ambiente explícito: caja, conversión de cotización y «Emitir» (ya en C3b), y además
**notas de crédito y débito** y la **generación manual de RC y RA**. Una nota hereda el ambiente de su original: si
la empresa opera otro, se niega. Sin ambiente en PRODUCCIÓN, 409 (`environment_missing`); en BETA, el servidor
fija BETA, como C3b para pestañas antiguas y la app móvil.

### 6.3 Qué pasa con lo que está en curso

| Momento | Pausa (T3/T5) | Cambio de ambiente (T4/T9) | Detención (T7) |
|---|---|---|---|
| Pantalla mostrada, sin enviar | al cobrar: negativa por pausa | 409 `environment_changed`; la pantalla relee y pide confirmar otra vez | negativa por detención |
| Transacción de reserva en curso | termina; el documento nace; la pausa se aplica al confirmar | termina en el ambiente fijado; el cambio espera | termina; el documento nace pero no se envía mientras siga detenida |
| Documento creado, sin firmar o sin enviar | se firma y se envía | se envía con la credencial **de su ambiente**; BETA pendiente queda congelada al pasar a producción (como hoy) | no se envía hasta reanudar (atención a los plazos) |
| Envío en la red | termina y se registra | termina y se registra | termina y se registra; lo incierto queda para conciliar |
| Incierto (`SUBMISSION_ERROR` / `SUBMISSION_UNKNOWN`) | se concilia | se concilia con la credencial de su ambiente | se concilia (Q7) |
| RC y RA | siguen | cada RC/RA es de un ambiente y sólo incluye documentos de ése | no se envían |

### 6.4 Dos personas a la vez

- Dos transiciones simultáneas: la segunda ve otro `state_version` → 409 `profile_changed`.
- Aprobación y cambio del objetivo (por ejemplo, se guarda otro borrador de credencial): `target_version` ya no
  coincide → la aprobación pasa a `failed` (`target_changed`) y no ejecuta nada.
- Dos aprobaciones del mismo pedido: la ejecución cambia `approved → executed` bajo `FOR UPDATE` del pedido; la
  segunda devuelve el resultado ya registrado.

## 7. Idempotencia

- **Transiciones**: cada petición trae `request_key` (UUID) y `expected_state_version`. La misma clave con el mismo
  contenido devuelve el resultado guardado en `CompanyFiscalProfileEvent`, sin otra transición ni otra entrada de
  bitácora; con otro contenido, 409 `idempotency_mismatch`. Pedir el estado en que ya está: 200 `unchanged`, sin evento.
- **Aprobaciones**: `request_key` único por empresa; la ejecución ocurre una sola vez (`executed_at` bajo bloqueo).
- **Emisión**: sin cambios. Un original vivo por venta, `request_key` en notas, y en caja la huella de idempotencia
  sin el ambiente (C3b): un reintento con la misma clave devuelve la venta ya hecha aunque el perfil haya cambiado.
- **Comando de importación** (§12): volver a ejecutarlo con el perfil ya creado no hace nada y lo dice.

## 8. Delegación de las acciones de PRODUCCIÓN (P2)

Hoy (G6-1) sólo el MASTER activa, revoca o descarta credenciales de producción. G6-2 permite delegarlo a
administradores fiscales que el MASTER designe, **sin** que una sola persona de la empresa pueda hacerlo sola.

### 8.1 Opciones

| Opción | Cómo | A favor | En contra |
|---|---|---|---|
| A. Sólo texto escrito | una persona con la capacidad escribe `PRODUCCION <RUC>` | simple | una sola persona (o una sesión robada) decide |
| B. Dos personas | una pide, **otra distinta** aprueba y escribe el texto | separa funciones; patrón ya usado (conteos, DEC-INV-06; parte de pago) | hacen falta dos personas con capacidad |
| C. Aprobación del MASTER | la empresa pide; sólo el MASTER aprueba | control central | el MASTER es cuello de botella; equivale a hoy |
| D. B + MASTER en una de las dos firmas | B, y al menos una de las dos es el MASTER | máximo control | casi igual a C |

### 8.2 Propuesta

- **Credenciales de producción** (activar, revocar, descartar borrador): **B**. Pide alguien con
  `sales.fiscal.production.request`; aprueba **otra persona** con `sales.fiscal.production.approve` en esa empresa,
  o el MASTER. Quien aprueba ve el diagnóstico de la versión exacta y escribe `PRODUCCION <RUC>` (activar),
  `REVOCAR <RUC>` (revocar) o `DESCARTAR <RUC>` (descartar). Aprobar **es** ejecutar: no queda una ventana entre
  aprobado y hecho.
- **Pasar la empresa a PRODUCCIÓN** (T4) y **reanudar desde detenida** (T8): **D** (Q3).
- **El MASTER solo** sigue pudiendo las acciones de credenciales, con su texto, como en G6-1 (Q2).
- Se mantiene la regla de G6-1: revocar una credencial de producción **se niega** si la empresa tiene documentos de
  producción; se rota. La revocación de emergencia de una credencial comprometida es Q8.
- Caducidad (Q4), una sola petición pendiente por acción y empresa, cancelable por quien la pidió o por el MASTER.
- Sin reautenticación hasta que exista (Q5). Si se añade, la pide la aprobación, no la solicitud.
- Las capacidades nunca se conceden solas (§9). Las dos firmas tienen que ser de personas con membresía **activa**
  en la empresa en el momento de aprobar.

## 9. Permisos y capacidades

Todas **de concesión explícita** (`EXPLICIT_GRANT_CODES`): ningún preset, ni el `Administrador`, ni los roles
anteriores a RBAC las tienen. Nadie concede lo que no tiene, así que al principio sólo el MASTER.

| Capacidad (nombre de trabajo) | Para qué |
|---|---|
| `sales.fiscal.profile.view` | ver estado, historial y diagnóstico de su empresa |
| `sales.fiscal.profile.operate` | encender y apagar BETA, pausar y reanudar BETA, **pausar** producción |
| `sales.fiscal.production.request` | pedir pasar a producción y acciones de credenciales de producción |
| `sales.fiscal.production.approve` | aprobar lo que otra persona pidió; reanudar producción desde pausa; detener |
| `sales.fiscal.series.manage` | series BETA de su empresa; crear series de producción con texto (Q9) |

Se mantienen `sales.fiscal.credentials.view` y `.manage` (G6-1) para las acciones de BETA.

Reglas:
- La empresa sale de la sesión (`_company_context`), nunca de un id en la petición; sin la capacidad en esa empresa,
  403; sobre otra empresa, 404.
- `request` y `approve` en la misma persona no le permiten aprobar lo suyo (`CHECK` de §3.3).
- Lo global (consola, interruptores del servidor) sigue siendo del MASTER y del operador.

## 10. Auditoría

`AdminAuditLog`, siempre con `company`, `target_type='fiscal_profile'` o `'fiscal_approval'`. Metadatos: estados de
origen y destino, `state_version`, id de aprobación y códigos de motivo. **Nunca** secretos, RUC de otra empresa,
importes ni datos de clientes.

- Perfil: `fiscal_profile_created`, `fiscal_profile_enabled`, `fiscal_profile_disabled`, `fiscal_profile_paused`,
  `fiscal_profile_resumed`, `fiscal_profile_stopped`, `fiscal_profile_environment_changed`,
  `fiscal_profile_change_refused` (motivo), `fiscal_profile_imported` (§12).
- Aprobaciones: `fiscal_approval_requested`, `fiscal_approval_approved`, `fiscal_approval_rejected`,
  `fiscal_approval_cancelled`, `fiscal_approval_expired`, `fiscal_approval_executed`, `fiscal_approval_failed`.
- Credenciales: los de G6-1 (`fiscal_credential_*`), con el id de aprobación cuando lo hubo.
- Series: los de hoy (`fiscal_series_*`), con quién y por qué capacidad.
- Emisión: `fiscal_issue_refused` / `fiscal_submit_refused` con motivos nuevos (`company_off`, `company_paused`,
  `company_stopped`, `global_off`, `global_paused`, `environment_changed`, `environment_missing`).
- Las negativas se escriben **después** del rollback, para que sobrevivan (patrón de C3b).

## 11. Diagnóstico por empresa

- **`fiscal_preflight --company <slug>`**: el objetivo por defecto pasa a ser el ambiente del perfil. Líneas nuevas
  del área `perfil`: estado y ambiente; cada requisito global con su propio GO/NO-GO (para saber **cuál** capa
  falta); credencial del ambiente (origen y versión, sin valores); RUC único; aprobaciones pendientes. Sigue sin red,
  sin escribir y sin secretos.
- **`fiscal_production_state --json`**: conteos por empresa en producción (por `slug`, sin RUC ni identificadores
  de documentos) y el primer plazo legal de cada una. Lo lee el kit antes de desplegar o volver atrás.
- **Panel «Configuración › SUNAT de la empresa»**: estado, botones según la capacidad y la transición, diagnóstico
  y aprobaciones pendientes. API de sólo lectura `GET admin/fiscal-profile/` y `…/diagnosis/`. Ninguna petición del
  panel llama a SUNAT.
- **Vigilancia**: la línea de cron propuesta en `sunat-estado-2026-11.md` §6.1 se repite por cada empresa en
  producción (necesita su GO, como cualquier cron).

## 12. Compatibilidad y migración desde G6-1

1. **Despliegue** con `FISCAL_COMPANY_PROFILES_ENABLED=0`: nada cambia. Tablas vacías; el panel dice que el
   interruptor está apagado.
2. **Ensayo del comando** (sin GO): `manage.py fiscal_profiles_from_installation --company <slug>` dice qué perfil
   crearía (estado y ambiente de la consola, si la empresa es la dueña del RUC, credenciales y series disponibles).
   No escribe.
3. **Creación del perfil de la empresa dueña** (con GO): `… --apply --confirm "PERFIL <RUC>"` crea su perfil
   **igual** a la consola (BETA o PRODUCCIÓN, pausa incluida). Las demás empresas no reciben perfil: quedan
   apagadas hasta que alguien las encienda.
4. **Interruptor** `FISCAL_COMPANY_PROFILES_ENABLED=1` (operador, con su GO, recreando sólo el backend). El
   preflight de la empresa dueña tiene que decir exactamente lo mismo que antes.
5. Después, cada empresa nueva pasa por T1 (BETA) y, si llega, por T4 (producción).

Requisitos previos: G6-1 (#478) y C3b (#476) fusionados y desplegados; P6 en vigor.

## 13. Vuelta atrás

- **Apagar `FISCAL_COMPANY_PROFILES_ENABLED`**: vuelve a lo de G6-1. Seguro **sólo** si ninguna empresa que no sea la
  dueña de la consola está en producción o tiene documentos de producción; si las hay, la guarda de §5.2 las hace
  fallar cerrado (sin emitir en BETA), y sus envíos pendientes quedan sin salida: hay que volver a encender antes del
  primer plazo legal. El kit lo comprueba con `fiscal_production_state`.
- **Vuelta atrás de código a una versión sin G6-2**: el código anterior ignora los perfiles. Con empresas que no son
  la dueña operando producción, el código anterior **no sabría** enviarlas, y si tienen credenciales BETA activas
  (G6-1 encendido) podría emitir en BETA para ellas. Por eso, antes de volver atrás: pausar a esas empresas no basta
  (el código anterior no lee la pausa); hay que **apagar `FISCAL_COMPANY_CREDENTIALS_ENABLED`** (fallan cerrado por
  `issuer_problems`) y volver a desplegar G6-2 antes del primer plazo. Sin empresas así, la vuelta atrás es segura.
- **Reversa de migraciones**: guardas que la niegan mientras exista un perfil distinto de Desactivada, una
  aprobación ejecutada o un documento de producción de una empresa que no es la dueña de la consola. Termina con las
  guardas de la cadena (`refuse_reverse_with_trade_in_tickets`, `refuse_reverse_with_quote_tickets`) y la de G6-1.
- **Nunca** se edita `deploy/.env.production` como parte de una vuelta atrás de código (regla de C3).

## 14. Plan de pruebas

Todo sin red (`socket.connect` bloqueado), en PostgreSQL, con certificados de prueba generados al vuelo.

### 14.1 Matriz multiempresa (nuevo `test_sunat_company_profiles.py`)

- Empresas: **A** dueña del RUC de la instalación; **B** con credenciales propias; **C** sin credenciales; **D** que
  intenta el RUC de A (P6); **E** inactiva.
- Estados del perfil: los seis de §4 y «sin perfil».
- Capa global: consola encendida, apagada o en pausa; cada interruptor encendido o apagado.
- Operaciones: caja (web y v1), conversión de cotización, «Emitir», contexto de C3b, NC, ND, RC, RA, enviar,
  consultar, conciliar, preflight.
- Afirmaciones:
  - la tabla de §4 y §5 se cumple celda a celda;
  - la pausa de B no toca a A;
  - nunca credenciales cruzadas;
  - nunca BETA en lugar de producción;
  - las negativas quedan en la bitácora con la empresa;
  - ninguna respuesta, log ni bitácora lleva secretos.

### 14.2 Máquina de estados, permisos e idempotencia

- Tabla completa origen × destino × actor × confirmación.
- Restricciones de base de datos: escritura directa que las viola → `IntegrityError`.
- Capacidades: ninguna en presets ni roles heredados (ampliar `test_finance_capabilities.py`); 404 sobre otra
  empresa; autoaprobación negada por la API y por el `CHECK`.
- Misma `request_key`: un solo evento; contenido distinto: 409.

### 14.3 Concurrencia (dos conexiones reales, como `C22ESummaryConcurrencyTest`)

- Pausa contra emisión, en los dos órdenes.
- Cambio de ambiente contra emisión, en los dos órdenes: 409 o documento en el ambiente fijado, nunca mezcla.
- Dos administradores a la vez: un 409 `profile_changed`.
- Aprobación contra cambio del objetivo: `failed`, sin efecto.
- Doble aprobación: una sola ejecución.
- Tiempo de espera del bloqueo: 409 `profile_busy`, sin cambios.
- Correlativos únicos y contiguos por empresa, serie y ambiente tras todas las carreras.

### 14.4 Navegadores (Playwright, Chromium y WebKit; trabajo de CI propio, como `e2e-fiscal-env.yml`)

- Panel por empresa: encender BETA, pausar, reanudar.
- Aprobación en dos contextos de navegador con dos usuarios: pedir, aprobar y ver el resultado; autoaprobación
  negada.
- Caja de A abierta en una pestaña mientras se pausa o se cambia el ambiente de A en otra: mensaje y 409 entendibles;
  la caja de B no se entera.
- Al final: cero intentos de envío a SUNAT. Base desechable y proxy inexistente, como #476.

### 14.5 Migraciones, comando y ensayo

- Ida y reversa (`test_migration_reverse_guards.py`); comando en ensayo y con `--apply`.
- `deploy/rehearsal.sh`: migraciones y reversa con tablas vacías, preflight de `black-dog-store` sin cambios,
  interruptores en 0.
- Medición sencilla del costo del bloqueo del perfil en la emisión (`FOR SHARE` frente a `FOR NO KEY UPDATE`).

## 15. Plan de release

### 15.1 Encaje

- **No entra en R18.** Va en una release propia (R19 o la que decida el propietario), con **su SHA, su kit y su
  ensayo**, después de que R18 (C3b y G6-1) esté desplegada y estable.
- Depende de #476, #478 y de P6.

### 15.2 Partición y tamaño (estimación aproximada, sin fechas comprometidas)

| PR | Contenido | Tamaño relativo |
|---|---|---|
| G6-2a | modelos, migraciones 0202+, servicio de transiciones, guardas de reversa | M |
| G6-2b | emisión: bloqueo del perfil, re-comprobación bajo bloqueo, notas/RC/RA con ambiente explícito, guarda de §5.2 | L |
| G6-2c | aprobaciones, capacidades, delegación de credenciales de producción | M |
| G6-2d | API, panel, preflight y `fiscal_production_state` por empresa, comando de importación | M |
| G6-2e | Playwright y trabajo de CI; kit de release | M |

Cada PR con revisión independiente. G6-2b es el de más riesgo (toca la ruta de emisión).

### 15.3 Kit y GO (nombres **propuestos**, no aceptados)

Kit: `backup_verified` → `migrate` con `lock_timeout` → `showmigrations` → `fiscal_production_state --json` →
`fiscal_preflight --company <cada empresa con perfil>` sin cambios → interruptores siguen en 0. Bajo
`prod_lock.sh`, un solo ejecutor, fuera de la ventana del cron.

| Paso | GO propuesto | Qué permite |
|---|---|---|
| 1 | «GO despliegue &lt;release&gt; &lt;sha&gt;» | desplegar el SHA ensayado; no enciende nada |
| 2 | «GO migración credenciales SUNAT &lt;empresa&gt;» | G6-1 §7: copiar las credenciales de la instalación a un borrador |
| 3 | «GO interruptor G6 credenciales» | `FISCAL_COMPANY_CREDENTIALS_ENABLED=1` |
| 4 | «GO perfil fiscal &lt;empresa&gt;» | §12.3: crear el perfil de la empresa dueña igual a la consola |
| 5 | «GO interruptor G6-2 perfiles» | `FISCAL_COMPANY_PROFILES_ENABLED=1` |
| 6 | «GO interruptor producción SUNAT» | `FISCAL_PRODUCTION_ENABLED=1` y `FISCAL_CONSULT_ENABLED=1` |
| 7 | «GO activación SUNAT producción &lt;empresa&gt;» (ya existe) | T4 para esa empresa |
| 8 | «GO primera emisión real &lt;empresa&gt;» | la primera venta real controlada, con seguimiento de 7 días |

Ninguno implica el siguiente. Un PR fusionado no es un GO.

## 16. Riesgos

| # | Riesgo | Mitigación |
|---|---|---|
| R1 | Una empresa emite en BETA creyendo emitir en producción (o al revés) | ambiente explícito en toda emisión nueva; re-comprobación bajo bloqueo; 409; nunca BETA en lugar de producción |
| R2 | Vuelta atrás que deja documentos de producción sin envío | guarda de §5.2; kit con `fiscal_production_state`; volver a desplegar antes del plazo |
| R3 | Una sola persona (o una sesión robada) activa producción | dos firmas, `CHECK` contra la autoaprobación, texto escrito, caducidad, bitácora |
| R4 | Bloqueo del perfil que frena la caja | bloqueo compartido; transacciones sin red; medición en el ensayo |
| R5 | La pausa de una empresa se confunde con la global | diagnóstico que nombra cada capa; textos distintos |
| R6 | Plazos legales vencidos durante una detención | aviso con el primer plazo al detener; vigilancia por empresa |
| R7 | Desajuste entre consola y perfil al encender el interruptor | perfil creado igual a la consola; el preflight lo exige |
| R8 | Más superficie de permisos | capacidades explícitas, ninguna en presets, pruebas de presets |
| R9 | Cada empresa debe ser emisora SEE ante SUNAT por su cuenta | el sistema no lo puede comprobar: lo atestigua el propietario de cada empresa |

## 17. Fuera de alcance

- PSE/OSE: el campo `provider` lo deja previsto; ningún adaptador simulado. Necesita ADR, adaptador real y pruebas
  contra el entorno de pruebas del proveedor (P7).
- Código de anexo por serie (`AddressTypeCode`), envío programado (C3b siguientes), reglas de validación 26.08.2026.
- Retirar la consola o las variables `FISCAL_*`.
- Notificaciones por correo a quien debe aprobar (Q14).

## 18. Lo que no se sabe

- Cuántas empresas además de Black Dog Store emitirán, y cuándo: condiciona la prioridad de §8.
- El costo real del bloqueo del perfil con caja concurrente: se mide en el ensayo.
- Si G6-1 se fusiona con P6 o sin ella, y con qué número de migración final.
- Lo que no comprueba ningún código: alta como emisor en SOL, registro del certificado, usuario secundario con perfil
  de envío. Sigue siendo del propietario de cada empresa.

## 19. Preguntas para el propietario

1. **Q1.** Con perfiles encendidos, ¿el modo producción de la consola queda como requisito global adicional
   (propuesta) o se retira y sólo deciden los perfiles?
2. **Q2.** Credenciales de producción: ¿el MASTER solo sigue pudiendo (propuesta), o siempre dos personas?
3. **Q3.** Pasar una empresa a PRODUCCIÓN y reanudar desde detenida: ¿siempre con el MASTER como una de las dos
   firmas (propuesta)?
4. **Q4.** Caducidad de una solicitud de aprobación: ¿30 minutos (propuesta)?
5. **Q5.** ¿Hace falta pedir la contraseña otra vez al aprobar? No existe hoy; sería trabajo nuevo.
6. **Q6.** Reanudar producción desde pausa: ¿una persona con `production.approve` y texto (propuesta) o dos?
7. **Q7.** En PRODUCCIÓN detenida, ¿se permiten las consultas a SUNAT para resolver inciertos (propuesta: sí)?
8. **Q8.** Credencial de producción comprometida con comprobantes pendientes: ¿se admite una revocación de emergencia
   (MASTER, texto propio) sabiendo que lo pendiente no sale hasta activar otra versión?
9. **Q9.** Series de producción: ¿las crea el administrador fiscal de la empresa con texto, o sólo el MASTER?
10. **Q10.** Al pasar a PRODUCCIÓN con documentos BETA pendientes: ¿se bloquea o se acepta con texto que los da por
    descartados?
11. **Q11.** ¿Se admite volver de PRODUCCIÓN a BETA sin ningún documento de producción (activación por error)?
12. **Q12.** ¿Se niega desactivar una empresa con su perfil encendido (propuesta)?
13. **Q13.** ¿La aprobación de T4 guarda una referencia al GO escrito del propietario?
14. **Q14.** ¿Aviso por correo a quienes pueden aprobar, o basta con el panel?
15. **Q15.** ¿Los nombres de las capacidades (§9) y de los GO (§15.3) sirven así?
16. **Q16.** ¿Guardar en cada documento el `state_version` del perfil con que nació (columna opcional)?
