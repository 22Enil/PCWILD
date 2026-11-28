"""Filtro de fecha según las preferencias del proyecto (solo pantalla).

El mes siempre viaja como palabra ("29 Oct") para no ser ambiguo; el
usuario elige el orden (DD-MM / MM-DD) y el reloj (24 h / 12 h). El CSV
científico NO usa este filtro: conserva su formato fijo por
reproducibilidad (acuerdo del acta, T4 2026-11-28).
"""
from django import template
from django.template.defaultfilters import date as filtro_date
from django.utils import timezone as tz

register = template.Library()

CADENAS = {
    ("dd-mm-aaaa", "24h"): "d M Y H:i",
    ("dd-mm-aaaa", "12h"): "d M Y g:i A",
    ("mm-dd-aaaa", "24h"): "M d Y H:i",
    ("mm-dd-aaaa", "12h"): "M d Y g:i A",
}


@register.filter(name="fecha_proyecto")
def fecha_proyecto(valor, project):
    if not valor:
        return valor
    cadena = CADENAS.get(
        (
            getattr(project, "formato_fecha", "dd-mm-aaaa"),
            getattr(project, "formato_hora", "24h"),
        ),
        "d M Y H:i",
    )
    # El |date de las plantillas conviene la zona via el motor
    # (expects_localtime); al llamarlo desde Python hay que hacerlo a mano
    # o la fecha sale corrida (lección: 14:30 → 20:30 en UTC).
    return filtro_date(tz.template_localtime(valor), cadena)
