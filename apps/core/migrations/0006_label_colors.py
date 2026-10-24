"""Colores por etiqueta (F2.5 Pieza E).

Asigna colores HEX al catálogo global y a las etiquetas ya existentes en
los proyectos. Semilla acordada con Enil: Vacío = azul; el gris queda
reservado para registros Pendientes (sin etiqueta).
"""
from django.db import migrations

COLORES = {
    "Vacío": "#0d6efd",          # azul
    "Persona": "#fd7e14",        # naranja
    "Mazama americana": "#198754",   # verde
    "Puma concolor": "#6f42c1",      # púrpura
    "Tayassu pecari": "#20c997",     # turquesa
}


def asignar(apps, schema_editor):
    GlobalLabel = apps.get_model("core", "GlobalLabel")
    Label = apps.get_model("core", "Label")

    for nombre, color in COLORES.items():
        GlobalLabel.objects.filter(common_name=nombre).update(color=color)
        Label.objects.filter(common_name=nombre).update(color=color)


def desasignar(apps, schema_editor):
    GlobalLabel = apps.get_model("core", "GlobalLabel")
    Label = apps.get_model("core", "Label")
    for nombre in COLORES:
        GlobalLabel.objects.filter(common_name=nombre).update(color="")
        Label.objects.filter(common_name=nombre).update(color="")


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0005_globallabel_color_label_color"),
    ]

    operations = [
        migrations.RunPython(asignar, desasignar),
    ]
