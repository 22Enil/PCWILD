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
