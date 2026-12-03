"""
Alta de personal por invitación.

INVITAR NO ES DAR ACCESO
------------------------
Crear una invitación no crea `Membership`. Mientras nadie acepte, la persona no
puede entrar. Eso permite revocar sin dejar rastro de acceso, e impide que un
correo escrito con un dedo torcido conceda entrada a un desconocido.

LO QUE NO SE PUEDE AVERIGUAR DESDE AQUÍ
---------------------------------------
Un administrador de la empresa A no puede usar el alta para saber si un correo
está registrado en la plataforma, ni en qué otras empresas trabaja esa persona,
ni qué autoridad tiene allí. La respuesta es la misma exista o no la cuenta.

No es una precaución teórica: un formulario que responde distinto según si el
correo existe es un oráculo de enumeración de cuentas, y en una plataforma
multiempresa además filtra la plantilla de la competencia.

LA ÚNICA EXCEPCIÓN es cuando la persona YA pertenece a ESTA empresa. Eso el
administrador puede saberlo —es su propio personal— y decírselo evita que cree
una invitación que nunca serviría.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import (
    Branch, CompanyArea, CompanyRole, Membership, MembershipBranchAccess,
    MembershipRoleAssignment, StaffInvitation, hash_token, make_raw_token,
)

User = get_user_model()


class StaffError(Exception):
    """Una regla de negocio incumplida. Las vistas la traducen a 400."""


class StaffConflict(StaffError):
    """La persona ya forma parte de la empresa. Es información suya, no ajena."""


def normalize_email(value: str) -> str:
    return (value or '').strip().lower()


def _validate_organisation(company, *, role_id, area_id, branch_ids,
                           branch_access_mode):
    """
    Comprueba que rol, área y sucursales son DE ESTA EMPRESA y están activos.

    Se valida contra la empresa y no sólo contra la existencia: un `role_id` de
    otro inquilino no es un error de tipo, es un intento de conceder autoridad
    ajena, y tiene que responder igual que un id inexistente.
    """
    role = CompanyRole.objects.filter(
        company=company, pk=role_id, is_active=True,
    ).first()
    if role is None:
        raise StaffError('El rol indicado no existe en esta empresa.')

    area = None
    if area_id is not None:
        area = CompanyArea.objects.filter(
            company=company, pk=area_id, is_active=True,
        ).first()
        if area is None:
            # Un área desactivada no se ofrece para asignaciones nuevas. El
            # historial de quien ya la tenía se conserva; lo que no se hace es
            # incorporar gente a un área que la empresa retiró.
            raise StaffError('El área indicada no existe o está desactivada.')

    branches: list[int] = []
    if branch_access_mode == Membership.ACCESS_MODE_SELECTED:
        wanted = [int(b) for b in (branch_ids or [])]
        if not wanted:
            raise StaffError(
                'Con alcance por sucursales seleccionadas hay que elegir al '
                'menos una.'
            )
        found = set(
            Branch.objects.filter(company=company, pk__in=wanted, is_active=True)
            .values_list('pk', flat=True)
        )
        missing = [b for b in wanted if b not in found]
        if missing:
            raise StaffError('Alguna sucursal indicada no existe en esta empresa.')
        branches = wanted

    return role, area, branches


def _existing_membership(company, email: str):
    """La membresía de este correo en ESTA empresa, activa o no."""
    return (
        Membership.objects.filter(company=company, user__email__iexact=email)
        .select_related('user').first()
    )


MASTER_ONLY_ROLE = ('Este rol incluye permisos que sólo concede el administrador de la plataforma (credenciales '
                    'SUNAT): no viaja en una invitación. Invita con otro rol; el administrador de la plataforma '
                    'concede ese rol después, a la persona ya dentro.')


def _refuse_master_only_role(role) -> None:
    """
    G6 P1: a role carrying `MASTER_GRANT_ONLY_CODES` (the company's SUNAT credentials) never travels in an
    invitation, whoever invites, resends or accepts it. The master grants it to the person once inside
    (Roles › assignment), one explicit act. An invitation outlives its sender's check: it can be resent by
    anybody with `memberships.manage`, and its role can gain codes before it is accepted, so no snapshot of
    who invited is trusted at acceptance.
    """
    from .capabilities import MASTER_GRANT_ONLY_CODES

    if role is not None and set(role.capabilities or []) & MASTER_GRANT_ONLY_CODES:
        raise StaffError(MASTER_ONLY_ROLE)


def create_invitation(*, company, email: str, first_name: str, last_name: str,
                      role_id: int, area_id=None,
                      branch_access_mode: str = Membership.ACCESS_MODE_ALL,
                      branch_ids=None, invited_by=None,
                      ttl_days: int = StaffInvitation.DEFAULT_TTL_DAYS,
                      ) -> tuple[StaffInvitation, str, bool]:
    """
    Crea —o reemplaza— la invitación pendiente de este correo en esta empresa.

    Devuelve `(invitación, token_en_claro, es_nueva)`. El token en claro sale de
    aquí UNA vez, para enviarlo por correo; no se guarda en ninguna parte.

    IDEMPOTENTE DE VERDAD: NO ROTA EL TOKEN.

    Si ya hay una invitación pendiente y vigente para el mismo correo en la misma
    empresa, se devuelve ESA, con su token intacto y sin reenviar nada.

    Una versión anterior rotaba el token aquí, y era un defecto disfrazado de
    idempotencia: un doble clic accidental invalidaba el enlace que ya iba camino
    del buzón. La persona abría el primer correo y leía «token inválido» sin que
    nadie hubiera hecho nada malo.

    Rotar es un acto DELIBERADO y tiene su propia operación: `resend_invitation`.

    Los datos previstos —rol, área, sucursales— sí se actualizan, porque cambiar
    el rol de una invitación pendiente es una decisión del administrador sobre su
    propia empresa y no invalida el enlace: el enlace identifica a la persona, no
    al puesto.

    El tercer valor devuelto dice si hubo que crear la fila. `False` significa
    «ya existía»: quien llame puede decidir no enviar un segundo correo.
    """
    email = normalize_email(email)
    if not email:
        raise StaffError('Hace falta un correo de acceso.')

    role, area, branches = _validate_organisation(
        company, role_id=role_id, area_id=area_id, branch_ids=branch_ids,
        branch_access_mode=branch_access_mode,
    )
    _refuse_master_only_role(role)

    existing = _existing_membership(company, email)
    if existing is not None and existing.is_active:
        # SÍ se dice, y sólo en este caso: es personal propio de quien pregunta.
        raise StaffConflict('Esta persona ya forma parte de la empresa.')

    expires = timezone.now() + timezone.timedelta(days=ttl_days)

    with transaction.atomic():
        pending = StaffInvitation.objects.select_for_update().filter(
            company=company, email=email, status=StaffInvitation.STATUS_PENDING,
        ).first()

        if pending is not None:
            if pending.is_expired:
                # Una invitación caducada NO revive por un POST ambiguo. Se
                # cierra y se emite una nueva, que es un acto distinto y deja
                # rastro distinto.
                pending.status = StaffInvitation.STATUS_REVOKED
                pending.token_hash = ''
                pending.save(update_fields=['status', 'token_hash', 'updated_at'])
            else:
                # EL TOKEN NO SE TOCA. Ver la explicación de arriba: rotar aquí
                # invalidaría el enlace que ya va camino del buzón.
                pending.first_name = first_name
                pending.last_name = last_name
                pending.role = role
                pending.area = area
                pending.branch_access_mode = branch_access_mode
                pending.branch_ids = branches
                pending.save(update_fields=[
                    'first_name', 'last_name', 'role', 'area',
                    'branch_access_mode', 'branch_ids', 'updated_at',
                ])
                # Sin token en claro: no hay ninguno nuevo que enviar, y
                # devolver el viejo exigiría haberlo guardado.
                return pending, '', False

    raw = make_raw_token()
    with transaction.atomic():

        try:
            invitation = StaffInvitation.objects.create(
                company=company, email=email,
                first_name=first_name, last_name=last_name,
                role=role, area=area,
                branch_access_mode=branch_access_mode, branch_ids=branches,
                invited_by=invited_by,
                token_hash=hash_token(raw), expires_at=expires,
            )
        except IntegrityError:
            # Otra petición ganó la carrera entre el `select_for_update` y el
            # `create`. La restricción única hizo su trabajo; se reintenta la
            # lectura en vez de devolver un error que el usuario no entendería.
            raise StaffError(
                'Ya hay una invitación en curso para este correo. '
                'Vuelva a intentarlo.'
            ) from None
    return invitation, raw, True


def revoke_invitation(invitation: StaffInvitation) -> StaffInvitation:
    """
    Anula la invitación. El token deja de servir inmediatamente.

    No se borra la fila: quién invitó a quién y cuándo es historial, y borrarlo
    dejaría sin explicación un acceso que existió.
    """
    if invitation.status != StaffInvitation.STATUS_PENDING:
        raise StaffError('Sólo se puede revocar una invitación pendiente.')
    invitation.status = StaffInvitation.STATUS_REVOKED
    # El hash se vacía para que ni siquiera una colisión improbable pueda
    # resucitar el enlace.
    invitation.token_hash = ''
    invitation.save(update_fields=['status', 'token_hash', 'updated_at'])
    return invitation


def resend_invitation(invitation: StaffInvitation, *, ttl_days=None
                      ) -> tuple[StaffInvitation, str]:
    """
    Emite un token NUEVO para una invitación pendiente y reinicia el plazo.

    El anterior deja de servir. Reenviar el mismo token alargaría la vida de un
    enlace que quizá lleva días en un buzón que ya no controla nadie.
    """
    if invitation.status != StaffInvitation.STATUS_PENDING:
        raise StaffError('Sólo se puede reenviar una invitación pendiente.')
    # G6 P1: a link that could only fail on acceptance is not sent (the role gained master-only codes).
    _refuse_master_only_role(invitation.role)

    raw = make_raw_token()
    invitation.token_hash = hash_token(raw)
    invitation.expires_at = timezone.now() + timezone.timedelta(
        days=ttl_days or StaffInvitation.DEFAULT_TTL_DAYS,
    )
    invitation.save(update_fields=['token_hash', 'expires_at', 'updated_at'])
    return invitation, raw


def find_invitation(raw_token: str) -> StaffInvitation | None:
    """
    La invitación de este token, si sirve.

    Devuelve `None` para token inexistente, alterado, caducado, revocado o ya
    usado — LA MISMA respuesta para todos. Distinguirlos diría a quien prueba
    tokens si acertó el formato o sólo el plazo.
    """
    if not raw_token:
        return None
    invitation = (
        StaffInvitation.objects
        .select_related('company', 'role', 'area')
        .filter(token_hash=hash_token(raw_token)).first()
    )
    if invitation is None or not invitation.is_usable:
        return None
    return invitation


def requires_authentication(invitation: StaffInvitation) -> bool:
    """
    ¿Hay que demostrar control de la cuenta antes de aceptar?

    Sí cuando el correo invitado YA tiene cuenta en la plataforma. Poseer el
    enlace no puede bastar para vincular una cuenta ajena: quien intercepte un
    correo de invitación podría añadirse una membresía sobre la identidad de
    otra persona, con todo lo que esa identidad ya arrastra —pedidos, reseñas,
    membresías en otras empresas—.

    Cuando no existe cuenta, no hay nada que secuestrar: la persona establece
    sus credenciales por el flujo normal y el propio enlace es la prueba de que
    controla el buzón.

    ESTA FUNCIÓN NO REVELA NADA HACIA FUERA. La llama el flujo de aceptación,
    que ya tiene un token válido para ese correo — no un administrador ni un
    visitante cualquiera.
    """
    return User.objects.filter(email__iexact=invitation.email).exists()


ACCOUNT_NONE = 'none'
ACCOUNT_ACTIVE = 'active'
ACCOUNT_UNVERIFIED = 'unverified'


def account_state(invitation: StaffInvitation) -> str:
    """
    Qué tiene que hacer la persona invitada para poder aceptar.

      none        no hay cuenta con ese correo: la crea.
      active      hay cuenta: inicia sesión, o recupera su contraseña.
      unverified  hay cuenta, registrada y nunca confirmada: no puede iniciar
                  sesión con nada. Sólo le sirve establecer su contraseña.

    Sin el tercero la pantalla ofrecía un inicio de sesión que sólo podía
    fallar, o —si no se había recargado— un «Crear cuenta» que terminaba en
    «ese correo ya está registrado».

    COMO `requires_authentication`, NO REVELA NADA HACIA FUERA: sólo responde a
    quien trae un token válido para ese mismo correo.
    """
    from . import accounts

    found = accounts.with_email(invitation.email)
    if not found:
        return ACCOUNT_NONE
    if all(accounts.is_unverified(user) for user in found):
        return ACCOUNT_UNVERIFIED
    return ACCOUNT_ACTIVE


class StaffIdentityError(StaffError):
    """
    Quien acepta no ha demostrado controlar el correo invitado.

    Se distingue de `StaffError` porque la respuesta HTTP es otra: aquí no hay
    nada que corregir en los datos, hay que iniciar sesión.
    """


@transaction.atomic
def accept_invitation(invitation: StaffInvitation, user) -> Membership:
    """
    Convierte la invitación en acceso real. Todo o nada.

    QUIEN ACEPTA TIENE QUE SER QUIEN FUE INVITADO. Se comprueba que el correo
    del usuario coincida con el de la invitación. Sin esto, una persona
    autenticada con otra cuenta podría usar un enlace ajeno para meterse en una
    empresa a la que nadie la invitó.

    Se vuelve a validar la organización AHORA: entre invitar y aceptar puede
    haber pasado una semana, y el rol pudo desactivarse. Conceder lo que la
    empresa ya retiró sería peor que fallar.

    `select_for_update` sobre la invitación: dos aceptaciones simultáneas del
    mismo enlace deben producir UNA membresía, y la segunda encontrar el token
    ya consumido.
    """
    if user is None or not getattr(user, 'is_authenticated', False):
        raise StaffIdentityError('Hay que iniciar sesión para aceptar la invitación.')

    if normalize_email(getattr(user, 'email', '')) != invitation.email:
        # NO se dice de quién es la cuenta ni a quién iba la invitación: sólo
        # que no corresponde.
        raise StaffIdentityError(
            'Esta invitación es para otra cuenta. Inicie sesión con el correo '
            'al que fue enviada.'
        )

    locked = StaffInvitation.objects.select_for_update().get(pk=invitation.pk)
    if not locked.is_usable:
        raise StaffError('Esta invitación ya no es válida.')

    role, area, branches = _validate_organisation(
        locked.company, role_id=locked.role_id, area_id=locked.area_id,
        branch_ids=locked.branch_ids,
        branch_access_mode=locked.branch_access_mode,
    )
    # G6 P1: asked again NOW. The role may have gained the codes after the invitation was sent or resent.
    _refuse_master_only_role(role)

    membership = _existing_membership(locked.company, locked.email)
    if membership is None:
        membership = Membership.objects.create(
            user=user, company=locked.company,
            # EL ROL HEREDADO SE QUEDA EN `customer`, y es deliberado. La
            # autoridad de esta persona son sus `MembershipRoleAssignment`; darle
            # además un rol legacy ampliaría una vía de autorización que esta
            # fase no debe extender.
            role='customer',
            branch_access_mode=locked.branch_access_mode,
            is_active=True,
        )
    else:
        # REACTIVACIÓN: no se crea una segunda membresía. Se reutiliza la fila,
        # que es lo que conserva el historial de ventas, reparaciones y
        # auditoría asociado a esa persona en esta empresa.
        membership.user = user
        membership.is_active = True
        membership.branch_access_mode = locked.branch_access_mode
        membership.save(update_fields=[
            'user', 'is_active', 'branch_access_mode', 'updated_at',
        ])

    MembershipRoleAssignment.objects.get_or_create(
        membership=membership, role=role, area=area,
        defaults={'is_active': True, 'assigned_by': locked.invited_by},
    )

    if locked.branch_access_mode == Membership.ACCESS_MODE_SELECTED:
        # Se reemplaza el alcance, no se acumula: la invitación dice cuáles son
        # las sucursales de esta persona, y sumar a las de una etapa anterior le
        # daría acceso que nadie acaba de conceder.
        MembershipBranchAccess.objects.filter(membership=membership).update(
            is_active=False,
        )
        for branch_id in branches:
            access, _ = MembershipBranchAccess.objects.get_or_create(
                membership=membership, branch_id=branch_id,
                defaults={'granted_by': locked.invited_by},
            )
            if not access.is_active:
                access.is_active = True
                access.save(update_fields=['is_active', 'updated_at'])

    locked.status = StaffInvitation.STATUS_ACCEPTED
    locked.accepted_at = timezone.now()
    locked.membership = membership
    # El token se consume: un enlace usado no vuelve a funcionar.
    locked.token_hash = ''
    locked.save(update_fields=[
        'status', 'accepted_at', 'membership', 'token_hash', 'updated_at',
    ])
    return membership
