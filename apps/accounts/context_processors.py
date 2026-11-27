"""Context processor del velo: expone el estado a todas las plantillas.

El middleware marca `request.velo_estado`; aquí se completa con la solicitud
para que la capa de base.html se dibuje sobre la página real (solo para
usuarios velados — los demás no pagan consultas).

Etapa 2: el hero SOLO acompaña al velo en "Mis proyectos" — la landing ya
muestra el suyo tras el cristal y no se duplica (acuerdo con Enil).
"""
from .models import SolicitudRegistro


def velo(request):
    estado = getattr(request, "velo_estado", None)
    if not estado:
        return {}
    project = getattr(request, "project", None)
    solicitud = (
        SolicitudRegistro.objects.filter(user=request.user, project=project).first()
        if project
        else None
    )

    hero_url = ""
    match = getattr(request, "resolver_match", None)
    if match and match.namespace == "core" and match.url_name == "project-list":
        landing = getattr(project, "landing", None)
        if landing is not None and landing.hero_image:
            hero_url = landing.hero_image.url

    return {
        "velo": {
            "estado": estado,
            "solicitud": solicitud,
            "hero_url": hero_url,
        }
    }
