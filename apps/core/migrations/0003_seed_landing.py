"""Semilla de la landing pública del inquilino PCWILD (Fase 1.2).

Los archivos referenciados viven en media/pcwild/ (incluidos en git como
assets semilla, ver .gitignore).
"""
from django.db import migrations

LANDING = {
    "hero_title": "Cada imagen es evidencia",
    "hero_subtitle": "Explora, analiza y descubre patrones ecológicos.",
    "hero_button_text": "Ver más",
    "hero_button_url": "#contenido",
    "hero_image": "pcwild/branding/personalized/hero.jpg",
    "main_subtitle": "Análisis ecológico",
    "main_title": "Diseñada para proyectos de fototrampeo.",
    "main_content": (
        "Organiza, clasifica y analiza tus imágenes con ayuda de inteligencia "
        "artificial. Simplifica el manejo de grandes volúmenes de datos y "
        "concéntrate en comprender los patrones ecológicos con mayor rapidez."
    ),
    "main_image": "pcwild/branding/personalized/main.jpg",
    "carousel_item_1": "pcwild/branding/personalized/carousel_1.jpg",
    "carousel_item_2": "pcwild/branding/personalized/carousel_2.jpg",
    "carousel_item_3": "pcwild/branding/personalized/carousel_3.mp4",
}

SECTIONS = [
    {
        "internal_name": "organizacion",
        "title": "Organiza tus estaciones y cámaras",
        "content": (
            "Registra cada estación con su ubicación GPS, vegetación y "
            "configuración de cámara. Todo el proyecto de fototrampeo queda "
            "documentado y ordenado en un solo lugar."
        ),
        "image": "pcwild/page_sections/default_secc1.jpg",
        "display_order": 1,
    },
    {
        "internal_name": "deteccion",
        "title": "Detección asistida por IA",
        "content": (
            "El modelo detecta animales, personas y vehículos en cada registro "
            "y propone una etiqueta. Tú confirmas o corriges: la palabra final "
            "siempre es tuya."
        ),
        "image": "pcwild/page_sections/default_detection.jpg",
        "display_order": 2,
    },
    {
        "internal_name": "patrones",
        "title": "Descubre patrones ecológicos",
        "content": (
            "Con los registros etiquetados y validados, explora qué especies "
            "visitan cada estación y cuándo, y convierte miles de fotos en "
            "información para tu investigación."
        ),
        "image": "pcwild/page_sections/default_secc2.jpg",
        "display_order": 3,
    },
]


def seed_landing(apps, schema_editor):
    Projects = apps.get_model("core", "Projects")
    LandingPage = apps.get_model("core", "LandingPage")
    PageSection = apps.get_model("core", "PageSection")

    project = Projects.objects.filter(slug="pcwild").first()
    if project is None:
        return

    if not LandingPage.objects.filter(project=project).exists():
        LandingPage.objects.create(project=project, **LANDING)

    if not PageSection.objects.filter(project=project).exists():
        for section in SECTIONS:
            PageSection.objects.create(
                project=project,
                section_type="text_image",
                is_active=True,
                **section,
            )


def unseed_landing(apps, schema_editor):
    Projects = apps.get_model("core", "Projects")
    LandingPage = apps.get_model("core", "LandingPage")
    PageSection = apps.get_model("core", "PageSection")

    project = Projects.objects.filter(slug="pcwild").first()
    if project:
        LandingPage.objects.filter(project=project).delete()
        PageSection.objects.filter(project=project).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("core", "0002_seed_default_project"),
    ]

    operations = [
        migrations.RunPython(seed_landing, unseed_landing),
    ]
