"""Mixins de contexto y permisos por proyecto (tenant).

Lección central de la auditoría 2026-10: el control de acceso vive en el
servidor (mixin/decorador), nunca en el botón de la plantilla.
"""
from django.contrib.auth.mixins import LoginRequiredMixin
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseForbidden
from django.contrib.auth.views import redirect_to_login
from functools import wraps


class ProjectContextMixin:
    """Agrega `project` (inquilino del middleware) y `membership` al contexto."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = getattr(self.request, "project", None)
        context["project"] = project

        membership = None
        if self.request.user.is_authenticated and project:
            membership = project.memberships.filter(user=self.request.user).first()
        context["membership"] = membership
        return context


def _get_membership(request):
    project = getattr(request, "project", None)
    if project is None or not request.user.is_authenticated:
        return None
    return project.memberships.filter(user=request.user).first()


class ProjectMemberRequiredMixin(LoginRequiredMixin):
    """Vista CBV que exige membresía del usuario en el proyecto actual.

    Uso:
        class MiVista(ProjectMemberRequiredMixin, TemplateView):
            required_roles = None            # cualquier miembro
            required_roles = ("owner",)      # solo propietarios
    """

    required_roles = None

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()

        membership = _get_membership(request)
        if membership is None:
            raise PermissionDenied("Sin acceso a este proyecto")

        if self.required_roles and membership.role not in self.required_roles:
            raise PermissionDenied("Tu rol no permite esta acción")

        request.membership = membership
        return super().dispatch(request, *args, **kwargs)


class MiembroOVeladoRequiredMixin(LoginRequiredMixin):
    """Como ProjectMemberRequiredMixin, pero el usuario VELADO (solicitud
    sin veredicto) también pasa: verá "Mis proyectos" (su lista, vacía)
    detrás de la capa del velo. El candado real no cambia: el queryset solo
    lista SUS proyectos/accesos, y el resto del sitio exige membresía.
    """

    def dispatch(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return self.handle_no_permission()

        if getattr(request, "velo_estado", None):
            request.membership = None
            return super().dispatch(request, *args, **kwargs)

        membership = _get_membership(request)
        if membership is None:
            raise PermissionDenied("Sin acceso a este proyecto")
        request.membership = membership
        return super().dispatch(request, *args, **kwargs)


def project_member_required(roles=None):
    """Decorador para vistas funcionales; mismo contrato que el mixin."""

    def decorator(view_func):
        @wraps(view_func)
        def wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())

            membership = _get_membership(request)
            if membership is None:
                return HttpResponseForbidden("Sin acceso a este proyecto")
            if roles and membership.role not in roles:
                return HttpResponseForbidden("Tu rol no permite esta acción")

            request.membership = membership
            return view_func(request, *args, **kwargs)

        return wrapped

    return decorator
