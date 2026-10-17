"""Crea el proyecto (inquilino) por defecto de desarrollo.

Debe coincidir con DEBUG_PROJECT del .env (por defecto "wldcam").
"""
from django.db import migrations

DEFAULT_PROJECT = {
    "name": "wldcam",
    "slug": "wldcam",
    "domain": "wldcam.local",
    "theme": "light",
}


def create_default_project(apps, schema_editor):
    Projects = apps.get_model("core", "Projects")
    if not Projects.objects.filter(name__iexact=DEFAULT_PROJECT["name"]).exists():
        Projects.objects.create(**DEFAULT_PROJECT)


def remove_default_project(apps, schema_editor):
    Projects = apps.get_model("core", "Projects")
    Projects.objects.filter(name__iexact=DEFAULT_PROJECT["name"]).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(create_default_project, remove_default_project),
    ]
