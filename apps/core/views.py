from django.views.generic import TemplateView


class HomeView(TemplateView):
    """Pantalla inicial de la Fase 0; será la landing en la Fase 1."""

    template_name = "core/home.html"
