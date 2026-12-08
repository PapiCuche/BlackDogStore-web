"""MEDIA-OPT-01 · E — GET /api/admin/storage/?company=<id>: Configuración › Almacenamiento (`company.manage`)."""
from __future__ import annotations

from rest_framework import permissions
from rest_framework.response import Response
from rest_framework.views import APIView

from . import storage_report
from .settings_views import CAP_COMPANY_MANAGE, _settings_context
from .throttles import AdminUsersThrottle


class AdminStorageView(APIView):
    """What the company's pictures take and what the sold-device photo policy did and would do. Writes nothing."""

    permission_classes = [permissions.IsAuthenticated]
    throttle_classes = [AdminUsersThrottle]

    def get(self, request):
        company, _row, error = _settings_context(request, CAP_COMPANY_MANAGE)
        if error:
            return error
        return Response(storage_report.report(company))
