from django.views.generic import TemplateView

from .mixins import ProjectContextMixin


class HomeView(ProjectContextMixin, TemplateView):
    """Landing pública; el editor completo llega con la Fase 2."""

    template_name = "core/home.html"
