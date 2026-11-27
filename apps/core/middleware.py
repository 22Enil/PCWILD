"""Middleware multi-tenant: resuelve el proyecto (inquilino) de cada request.

Trasplantado de projectCWL con mejoras:
- en desarrollo, el identificador viene de DEBUG_PROJECT (solo existe en dev.py),
  no de settings.DEBUG — el runner de tests fuerza DEBUG=False y el modo
  desarrollo debe seguir funcionando bajo tests,
- no se cachean los fallos de búsqueda (None) para no ensuciar la caché,
- el dominio se valida contra ALLOWED_HOSTS antes de llegar aquí.
"""
from django.conf import settings
from django.core.cache import cache
from django.shortcuts import redirect
from django.urls import reverse

from apps.accounts.models import SolicitudRegistro

from .models import Projects

CACHE_TIMEOUT = 3600  # 1 hora


class ProjectMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        identifier = self._identifier(request)
        cache_key = f"project_{identifier}"

        project = cache.get(cache_key)
        if project is None:
            project = self._lookup(identifier, request.get_host().split(":")[0])
            if project is not None:
                cache.set(cache_key, project, timeout=CACHE_TIMEOUT)

        request.project = project
        return self.get_response(request)

    def _identifier(self, request):
        debug_project = getattr(settings, "DEBUG_PROJECT", None)
        if debug_project:
            return debug_project
        host = request.get_host().split(":")[0]
        if host.count(".") > 1:  # subdominio → pcwl.detector.com
            return host.split(".")[0]
        return host  # dominio completo → pcwl-detector.com

    def _lookup(self, identifier, host):
        if getattr(settings, "DEBUG_PROJECT", None):
            return Projects.objects.filter(name__iexact=identifier).first()
        # En producción: dominio exacto y, si aplica, subdominio.
        if Projects.objects.filter(domain__iexact=host).exists():
            return Projects.objects.filter(domain__iexact=host).first()
        return Projects.objects.filter(domain__iexact=identifier).first()


class PendingMembershipMiddleware:
    """El velo del registro con puerta (acta T4 2026-11-26).

    Regla QUIRÚRGICA: solo cubre a usuarios autenticados SIN membresía en el
    inquilino actual que SÍ tienen una solicitud de registro (pendiente o
    rechazada) para él. Los usuarios anteriores al cambio —sin solicitud—
    jamás se velan. Staff y superusers pasan siempre (gestionan veredictos).

    El velo es la PRESENTACIÓN del estado: la frontera real es que la
    membresía no existe, y ninguna vista del núcleo la concede sin ella.
    """

    RUTAS_EXENTAS = ("accounts:en_revision", "accounts:logout")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        estado = self._estado_de_velo(request)
        if estado is not None:
            return redirect(reverse("accounts:en_revision"))
        return self.get_response(request)

    def _estado_de_velo(self, request):
        user = getattr(request, "user", None)
        project = getattr(request, "project", None)
        if user is None or project is None or not user.is_authenticated:
            return None
        if user.is_staff or user.is_superuser:
            return None
        path = request.path
        if path.startswith(settings.STATIC_URL) or path.startswith(
            settings.MEDIA_URL
        ):
            return None
        if path in {reverse(name) for name in self.RUTAS_EXENTAS}:
            return None
        if project.memberships.filter(user=user).exists():
            return None
        solicitud = user.solicitudes_registro.filter(project=project).first()
        if solicitud is None or solicitud.estado == SolicitudRegistro.ESTADO_APROBADA:
            # Sin solicitud → usuario anterior al cambio: jamás se vela.
            # Aprobada sin membresía (editada a mano, sin correr la Acción)
            # tampoco: a una persona aprobada no se le dice "siendo validada".
            return None
        return solicitud.estado
