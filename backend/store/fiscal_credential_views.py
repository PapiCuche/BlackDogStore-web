"""
G6 — Configuración › Credenciales SUNAT: a company's own SOL credentials and certificate
(docs/adr-g6-fiscal-credentials-per-company.md).

    GET    /api/admin/fiscal-credentials/?company=<id>                    state, masked, and history
    PUT    /api/admin/fiscal-credentials/<environment>/draft/?company=…    save the draft (secrets write-only)
    DELETE /api/admin/fiscal-credentials/<environment>/draft/?company=…    discard it
    POST   /api/admin/fiscal-credentials/<environment>/verify/?company=…   local check, no network
    POST   /api/admin/fiscal-credentials/<environment>/activate/?company=… activate (rotates), typed word
    POST   /api/admin/fiscal-credentials/<environment>/revoke/?company=…   revoke, typed word
    POST   /api/admin/fiscal-credentials/<environment>/import/?company=…   MASTER: copy the installation's
                                                                          credentials into a DRAFT, typed word

THE COMPANY IS RESOLVED ON THE SERVER: `?company=` only selects among the companies the caller
may reach (`admin_views._company_context`). Authority is `sales.fiscal.credentials.view` /
`.manage` in THAT company — explicit grants, no legacy role bridge — and PRODUCTION versions
also need the platform master. No response carries a secret: `fiscal_credentials.describe_row`
is the only shape a version leaves in.

There is no «test the connection» endpoint: testing the SOL password means sending SUNAT
something, and nothing in this phase talks to SUNAT.
"""
from rest_framework import permissions, status
from rest_framework.response import Response
from rest_framework.views import APIView

from . import fiscal_credentials as svc
from .admin_views import _company_context
from .integrations import secret_store
from .permissions import IsPlatformAdmin
from .tenancy import has_capability, is_platform_admin
from .throttles import AdminUsersThrottle

CAP_VIEW = 'sales.fiscal.credentials.view'
CAP_MANAGE = 'sales.fiscal.credentials.manage'
_NO_LEGACY_BRIDGE = frozenset()
_DRAFT_KEYS = {'sol_user', 'secrets', 'version'}


def _version(raw):
    """A row_version as the client sent it: a positive integer, None, or `False` when malformed."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw < 1:
        return False
    return raw


class _Base(APIView):
    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def handle_exception(self, exc):
        if isinstance(exc, svc.CredentialError):
            return Response({'detail': str(exc), 'errors': exc.errors}, status=status.HTTP_400_BAD_REQUEST)
        if isinstance(exc, (svc.Conflict, svc.Blocked)):
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        if isinstance(exc, svc.Forbidden):
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        if isinstance(exc, svc.NotFound):
            return Response({'detail': str(exc)}, status=status.HTTP_404_NOT_FOUND)
        if isinstance(exc, secret_store.SecretStoreError):
            # The store's own sentences: they name the setting, never a value.
            return Response({'detail': str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        return super().handle_exception(exc)

    @staticmethod
    def body(request) -> dict:
        if not isinstance(request.data, dict):
            raise svc.CredentialError({'__all__': 'El cuerpo de la petición tiene que ser un objeto JSON.'})
        return request.data

    @staticmethod
    def environment(environment) -> str:
        if environment not in svc.ENVIRONMENTS:
            raise svc.NotFound('Ese ambiente no existe.')
        return environment

    @staticmethod
    def company(request, *, write: bool):
        if write:
            return _company_context(request, CAP_MANAGE, _NO_LEGACY_BRIDGE)
        company, error = _company_context(request, CAP_VIEW, _NO_LEGACY_BRIDGE)
        if error is None:
            return company, None
        # Whoever may manage may also read.
        managed, _second = _company_context(request, CAP_MANAGE, _NO_LEGACY_BRIDGE)
        return (managed, None) if managed is not None else (None, error)

    @staticmethod
    def credential_id(data):
        """
        The id of the version on the caller's screen (with `version`, its row_version), or `svc.NO_ID` when the
        request named none. The SERVICE refuses a missing one, after deciding who may act at all: a non-master
        asking about PRODUCTION hears 403 (and is audited) whether or not they named a version.
        """
        raw = _version(data.get('id'))
        if raw is False:
            raise svc.CredentialError({'id': 'Tiene que ser un número entero.'})
        return svc.NO_ID if raw is None else raw

    @staticmethod
    def version(data) -> int | None:
        version = _version(data.get('version'))
        if version is False:
            raise svc.CredentialError({'version': 'Tiene que ser un número entero.'})
        return version


class FiscalCredentialListView(_Base):
    http_method_names = ['get', 'options']

    def get(self, request):
        company, error = self.company(request, write=False)
        if error is not None:
            return error
        return Response(svc.describe(company, can_manage=has_capability(request.user, company, CAP_MANAGE),
                                     platform_admin=is_platform_admin(request.user)))


class FiscalCredentialDraftView(_Base):
    http_method_names = ['put', 'delete', 'options']

    def put(self, request, environment):
        environment = self.environment(environment)
        company, error = self.company(request, write=True)
        if error is not None:
            return error
        data = self.body(request)
        unknown = sorted(set(data) - _DRAFT_KEYS)
        if unknown:
            raise svc.CredentialError({name: ('Este valor es un secreto: va en «secrets».'
                                              if name in svc.SECRET_FIELDS else 'Este campo no existe aquí.')
                                       for name in unknown})
        # A PRODUCTION draft may be prepared by the company; activating or revoking it is the master's.
        draft = svc.save_draft(company, environment, actor=request.user, sol_user=data.get('sol_user'),
                               secrets=data.get('secrets') or {}, version=self.version(data), request=request)
        return Response(svc.describe_row(draft))

    def delete(self, request, environment):
        environment = self.environment(environment)
        company, error = self.company(request, write=True)
        if error is not None:
            return error
        data = request.data if isinstance(request.data, dict) else {}
        svc.discard_draft(company, environment, actor=request.user, version=self.version(data),
                          credential_id=self.credential_id(data), platform_admin=is_platform_admin(request.user),
                          request=request)
        return Response(status=status.HTTP_204_NO_CONTENT)


class FiscalCredentialActionView(_Base):
    http_method_names = ['post', 'options']

    def post(self, request, environment, action):
        environment = self.environment(environment)
        if action not in ('verify', 'activate', 'revoke', 'import'):
            raise svc.NotFound('Esa acción no existe.')
        company, error = self.company(request, write=True)
        if error is not None:
            return error
        data = self.body(request)
        admin = is_platform_admin(request.user)
        if action == 'import':
            # The installation's credentials are the platform's: only the MASTER copies them, and only a draft.
            return Response(svc.import_from_installation(company, environment, actor=request.user,
                                                         confirm=data.get('confirm'), platform_admin=admin,
                                                         request=request))
        if action == 'verify':
            return Response(svc.verify(company, environment, actor=request.user, version=self.version(data),
                                       credential_id=self.credential_id(data), request=request))
        if action == 'activate':
            active = svc.activate(company, environment, actor=request.user, version=self.version(data),
                                  credential_id=self.credential_id(data), confirm=data.get('confirm'),
                                  platform_admin=admin, request=request)
            return Response(svc.describe_row(active))
        revoked = svc.revoke(company, environment, actor=request.user, version=self.version(data),
                             credential_id=self.credential_id(data), confirm=data.get('confirm'),
                             platform_admin=admin, request=request)
        return Response(svc.describe_row(revoked))


class FiscalOverviewView(_Base):
    """
    GET /api/admin/fiscal-overview/?company=<id> — Configuración › Integraciones › SUNAT, one state for one
    company (`fiscal_overview`). PLATFORM MASTER only, like the console it summarises; reads only.
    """
    permission_classes = [permissions.IsAuthenticated, IsPlatformAdmin]
    http_method_names = ['get', 'options']

    def get(self, request):
        from .fiscal_overview import overview

        company, error = self.company(request, write=False)
        if error is not None:
            return error
        return Response(overview(company))
