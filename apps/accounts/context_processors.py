"""Context processor del velo: expone el estado a todas las plantillas.

El middleware marca `request.velo_estado`; aquí se completa con la solicitud
y el hero del inquilino para que la capa de base.html se dibuje sobre la
página real (solo para usuarios velados — los demás no pagan consultas).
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
    landing = getattr(project, "landing", None)
    if landing is not None and landing.hero_image:
        hero_url = landing.hero_image.url
    return {"velo": {"estado": estado, "solicitud": solicitud, "hero_url": hero_url}}
