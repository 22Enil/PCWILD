"""Semilla del catálogo global de etiquetas (F2.5 Pieza A).

- Excepciones: Vacío, Persona (los vehículos se etiquetan como Persona).
- Tres especies por nombre científico, seleccionables por proyecto.
- Todo proyecto existente recibe su catálogo inicial (excepciones);
  al proyecto demo "Monitoreo Wayquecha" se le agregan además las
  tres especies para que el sidebar muestre contenido de ejemplo.
"""
from django.db import migrations, models

EXCEPCIONES = [
    {"common_name": "Vacío", "scientific_name": None, "is_exception": True},
    {"common_name": "Persona", "scientific_name": "Homo sapiens", "is_exception": True},
]

ESPECIES = [
    {"common_name": "Mazama americana", "scientific_name": "Mazama americana"},
    {"common_name": "Puma concolor", "scientific_name": "Puma concolor"},
    {"common_name": "Tayassu pecari", "scientific_name": "Tayassu pecari"},
]

PROYECTO_DEMO = "Monitoreo Wayquecha"


def seed(apps, schema_editor):
    GlobalLabel = apps.get_model("core", "GlobalLabel")
    TrapProject = apps.get_model("core", "TrapProject")
    LabelGroup = apps.get_model("core", "LabelGroup")
    Label = apps.get_model("core", "Label")

    # Catálogo global (idempotente)
    for datos in EXCEPCIONES + ESPECIES:
        GlobalLabel.objects.get_or_create(
            common_name=datos["common_name"], defaults=datos
        )

    excepciones = GlobalLabel.objects.filter(is_exception=True)
    especies = GlobalLabel.objects.filter(is_exception=False)

    for trap in TrapProject.objects.all():
        grupo, _ = LabelGroup.objects.get_or_create(
            project=trap, name="Catálogo"
        )
        for global_label in excepciones:
            Label.objects.get_or_create(
                group=grupo,
                global_label=global_label,
                defaults={
                    "common_name": global_label.common_name,
                    "scientific_name": global_label.scientific_name,
                },
            )
        if trap.name == PROYECTO_DEMO:
            for global_label in especies:
                Label.objects.get_or_create(
                    group=grupo,
                    global_label=global_label,
                    defaults={
                        "common_name": global_label.common_name,
                        "scientific_name": global_label.scientific_name,
                    },
                )


def unseed(apps, schema_editor):
    GlobalLabel = apps.get_model("core", "GlobalLabel")
    GlobalLabel.objects.filter(
        common_name__in=[d["common_name"] for d in EXCEPCIONES + ESPECIES]
    ).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0003_seed_landing"),
    ]

    operations = [
        migrations.AddField(
            model_name="globallabel",
            name="is_exception",
            field=models.BooleanField(default=False),
        ),
        migrations.RunPython(seed, unseed),
    ]
