"""Context processor del velo: expone el estado a todas las plantillas.

El middleware marca `request.velo_estado`; aquí se completa con la solicitud
para que la capa de base.html se dibuje sobre la página real (solo para
usuarios velados — los demás no pagan consultas). Etapa 1: sin hero.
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
    return {"velo": {"estado": estado, "solicitud": solicitud}}
