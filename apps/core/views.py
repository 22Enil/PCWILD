from django.http import HttpResponse
from django.views.generic import TemplateView

from .mixins import ProjectContextMixin


class HomeView(ProjectContextMixin, TemplateView):
    """Landing pública: hero, contenido principal, carrusel y secciones.

    El editor de la landing se construye en la Fase 2 con HTMX y permisos;
    por eso cada bloque vive en un parcial (templates/core/landing/) que
    podrá re-renderizarse solo.
    """

    template_name = "core/home.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = context.get("project")

        landing = None
        sections = []
        if project:
            landing = getattr(project, "landing", None)
            sections = project.page_sections.filter(is_active=True).order_by(
                "display_order"
            )

        context["landing"] = landing
        context["sections"] = sections
        return context


def project_css(request):
    """CSS dinámico del inquilino: variables con los colores del proyecto.

    Puerto de css_first_page de projectCWL. Los colores del modelo están
    validados como HEX (Fase 1), por lo que interpolarlos aquí es seguro.
    """
    project = getattr(request, "project", None)

    primary_color = project.primary_color if project and project.primary_color else "#007bff"
    secondary_color = project.secondary_color if project and project.secondary_color else "#6c757d"
    background_color = project.background_color if project and project.background_color else "#ffffff"
    text_color = project.text_color if project and project.text_color else "#1c1c1c"
    header_color = project.header_color if project and project.header_color else "#ffffff"
    card_color = project.card_color if project and project.card_color else "#ffffff"
    border_color = project.border_color if project and project.border_color else "#e5e5e5"

    css = f"""
    :root {{
        --body-bg: {background_color};
        --text-main: {text_color};
        --text-secondary: {secondary_color};

        --primary-color: {primary_color};
        --link-color: {primary_color};

        --header-bg: {header_color};
        --footer-bg: {header_color};

        --card-bg: {card_color};
        --border-color: {border_color};

        --input-bg: {card_color};
        --input-text: {text_color};
        --placeholder-color: {secondary_color};

        /* La landing también toma los colores del inquilino (Fase 1.3) */
        --landing-bg: {background_color};
        --landing-text: {text_color};

        color-scheme: light;
    }}
    """
    return HttpResponse(css, content_type="text/css")
