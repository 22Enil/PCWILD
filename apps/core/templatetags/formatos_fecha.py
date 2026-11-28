"""Filtro de fecha según las preferencias del proyecto (solo pantalla).

Tres preferencias componen el formato: orden (DD-MM / MM-DD), reloj
(24 h / 12 h) y mes (letra / número). El CSV científico NO usa este
filtro: conserva su formato numérico fijo por reproducibilidad
(acuerdo del acta, T4 2026-11-28).
"""
from django import template
from django.template.defaultfilters import date as filtro_date
from django.utils import timezone as tz

register = template.Library()

CADENAS = {
    # (orden, reloj, mes) -> cadena de formato
    ("dd-mm-aaaa", "24h", "letra"): "d M Y H:i",
    ("dd-mm-aaaa", "24h", "numero"): "d-m-Y H:i",
    ("dd-mm-aaaa", "12h", "letra"): "d M Y g:i A",
    ("dd-mm-aaaa", "12h", "numero"): "d-m-Y g:i A",
    ("mm-dd-aaaa", "24h", "letra"): "M d Y H:i",
    ("mm-dd-aaaa", "24h", "numero"): "m-d-Y H:i",
    ("mm-dd-aaaa", "12h", "letra"): "M d Y g:i A",
    ("mm-dd-aaaa", "12h", "numero"): "m-d-Y g:i A",
}


@register.filter(name="fecha_proyecto")
def fecha_proyecto(valor, project):
    if not valor:
        return valor
    cadena = CADENAS.get(
        (
            getattr(project, "formato_fecha", "dd-mm-aaaa"),
            getattr(project, "formato_hora", "24h"),
            getattr(project, "formato_mes", "letra"),
        ),
        "d M Y H:i",
    )
    # El |date de las plantillas conviene la zona via el motor
    # (expects_localtime); al llamarlo desde Python hay que hacerlo a mano
    # o la fecha sale corrida (lección: 14:30 → 20:30 en UTC).
    return filtro_date(tz.template_localtime(valor), cadena)
