"""Modelos del núcleo, trasplantados de projectCWL (apps/my_web_pcwl/models.py).

Mejoras aplicadas en el trasplante (auditoría 2026-10):
- campos de color validados como HEX (evita inyección CSS),
- slug de Projects autogenerado si viene vacío,
- FK a usuario referidas a settings.AUTH_USER_MODEL (no a 'auth.User'),
- índices en las consultas frecuentes.
"""
import os
import re
import unicodedata
import uuid
from datetime import timedelta

from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.db import models


def clean_name(text):
    text = unicodedata.normalize("NFKD", text)
    text = text.encode("ascii", "ignore").decode("ascii")
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def favicon_path(instance, filename):
    return f"{instance.slug}/branding/favicons/{filename}"


def logo_path(instance, filename):
    return f"{instance.slug}/branding/logos/{filename}"


def trap_project_cover_path(instance, filename):
    name = clean_name(instance.name)
    return f"{instance.project.slug}/trap_projects/{name}/cover/{filename}"


def page_section_image_path(instance, filename):
    return f"{instance.project.slug}/page_sections/{filename}"


def hero_image_path(instance, filename):
    extension = os.path.splitext(filename)[1]
    return f"{instance.project.slug}/branding/personalized/hero{extension}"


def main_content_image_path(instance, filename):
    extension = os.path.splitext(filename)[1]
    return f"{instance.project.slug}/branding/personalized/main{extension}"


def carousel_item_1_path(instance, filename):
    extension = os.path.splitext(filename)[1]
    return f"{instance.project.slug}/branding/personalized/carousel_1{extension}"


def carousel_item_2_path(instance, filename):
    extension = os.path.splitext(filename)[1]
    return f"{instance.project.slug}/branding/personalized/carousel_2{extension}"


def carousel_item_3_path(instance, filename):
    extension = os.path.splitext(filename)[1]
    return f"{instance.project.slug}/branding/personalized/carousel_3{extension}"


def detection_path(instance, filename):
    filename = os.path.basename(filename)
    instance.original_filename = filename
    ext = filename.split(".")[-1]
    station_id = instance.station.id
    short_uuid = str(uuid.uuid4())[:8]
    new_filename = f"e{station_id}_{short_uuid}.{ext}"
    project_slug = instance.station.project.project.slug
    trap_name = clean_name(instance.station.project.name)
    station_name = clean_name(instance.station.name)
    return (
        f"{project_slug}/trap_projects/{trap_name}/stations/"
        f"{station_name}/records/{new_filename}"
    )


hex_color_validator = RegexValidator(
    regex=r"^#[0-9a-fA-F]{6}$",
    message="El color debe tener formato HEX, p. ej. #007bff.",
)


class Projects(models.Model):
    """Tenant: un proyecto/inquilino de la plataforma (marca blanca)."""

    THEME_CHOICES = [
        ("light", "Light"),
        ("dark", "Dark"),
        ("custom", "Custom"),
    ]

    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(unique=True, blank=True)
    favicon = models.ImageField(upload_to=favicon_path, blank=True, null=True)
    logo = models.ImageField(upload_to=logo_path, blank=True, null=True)
    domain = models.CharField(
        max_length=255,
        unique=True,
        help_text="Dominio o subdominio asociado",
    )
    theme = models.CharField(max_length=10, choices=THEME_CHOICES, default="light")

    primary_color = models.CharField(
        max_length=7, default="#007bff", validators=[hex_color_validator]
    )
    secondary_color = models.CharField(
        max_length=7, default="#6c757d", validators=[hex_color_validator]
    )
    background_color = models.CharField(
        max_length=7, default="#ffffff", validators=[hex_color_validator]
    )
    text_color = models.CharField(
        max_length=7, default="#1c1c1c", validators=[hex_color_validator]
    )
    header_color = models.CharField(
        max_length=7, default="#ffffff", validators=[hex_color_validator]
    )
    card_color = models.CharField(
        max_length=7, default="#ffffff", validators=[hex_color_validator]
    )
    border_color = models.CharField(
        max_length=7, default="#e5e5e5", validators=[hex_color_validator]
    )

    is_active = models.BooleanField(default=True)
    features = models.JSONField(default=dict, blank=True)

    class Meta:
        verbose_name = "Configuración del Proyecto"
        verbose_name_plural = "Configuraciones de Proyectos"

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = clean_name(self.name) or uuid.uuid4().hex[:8]
        super().save(*args, **kwargs)


class ProjectMembership(models.Model):
    ROLE_CHOICES = [
        ("owner", "Owner"),
        ("manager", "Manager"),
        ("member", "Member"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="project_memberships",
    )
    project = models.ForeignKey(
        Projects, on_delete=models.CASCADE, related_name="memberships"
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default="member")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "project"], name="unique_user_per_project"
            )
        ]

    def __str__(self):
        return f"{self.user} - {self.project} ({self.role})"


class TrapProject(models.Model):
    """Proyecto de fototrampeo dentro de un tenant."""

    project = models.ForeignKey(
        Projects, on_delete=models.CASCADE, related_name="trap_projects"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trap_projects_created",
    )
    members = models.ManyToManyField(
        settings.AUTH_USER_MODEL,
        through="TrapProjectAccess",
        related_name="trap_projects",
    )

    # Paso 1 — información general
    name = models.CharField(max_length=255)
    organization = models.CharField(max_length=255, blank=True)
    description = models.TextField(blank=True)

    PROJECT_TYPE_CHOICES = [
        ("investigacion", "Investigación"),
        ("monitoreo", "Monitoreo"),
        ("conservacion", "Conservación"),
    ]
    project_type = models.CharField(max_length=20, choices=PROJECT_TYPE_CHOICES)
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    cover_image = models.ImageField(
        upload_to=trap_project_cover_path, null=True, blank=True
    )

    # Paso 2 — ubicación
    country = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=100, blank=True)
    region = models.CharField(max_length=150, blank=True)
    site_description = models.TextField(blank=True)

    ECOSYSTEM_CHOICES = [
        ("bosque", "Bosque"),
        ("selva", "Selva"),
        ("desierto", "Desierto"),
        ("mixto", "Mixto"),
    ]
    ecosystem = models.CharField(
        max_length=20, choices=ECOSYSTEM_CHOICES, blank=True
    )

    # Paso 3 — muestreo
    SAMPLING_CHOICES = [
        ("sistematico", "Sistemático"),
        ("aleatorio", "Aleatorio"),
        ("dirigido", "Dirigido"),
    ]
    sampling_type = models.CharField(
        max_length=20, choices=SAMPLING_CHOICES, blank=True
    )
    stations_count = models.PositiveIntegerField(null=True, blank=True)
    duration_days = models.PositiveIntegerField(null=True, blank=True)
    check_interval = models.PositiveIntegerField(null=True, blank=True)
    study_objective = models.TextField(blank=True)

    # Paso 4 — configuración inicial
    use_ai = models.BooleanField(default=False)

    # T3 (acuerdos 2026-10-25): ritmo de muestreo de video para la IA.
    VIDEO_MUESTREO_CHOICES = [
        ("1s", "1 fotograma por segundo"),
        ("3s", "3 por segundo (primero, medio y último)"),
        ("15s", "1 cada 15 segundos (económico)"),
        ("30s", "1 cada 30 segundos (económico)"),
    ]
    video_muestreo = models.CharField(
        max_length=3,
        choices=VIDEO_MUESTREO_CHOICES,
        default="1s",
        help_text="Cuántos fotogramas analiza la IA por segundo de video",
    )
    allow_bulk_upload = models.BooleanField(default=False)
    notes = models.TextField(blank=True)

    # Preferencias de presentación de fechas (SOLO pantalla: el CSV
    # científico conserva su formato fijo por reproducibilidad — acta).
    # El mes siempre viaja como palabra ("29 Oct") para no ser ambiguo;
    # el usuario elige el orden y el reloj.
    FORMATO_FECHA_CHOICES = [
        ("dd-mm-aaaa", "DD-MM-AAAA"),
        ("mm-dd-aaaa", "MM-DD-AAAA"),
    ]
    formato_fecha = models.CharField(
        max_length=12, choices=FORMATO_FECHA_CHOICES, default="dd-mm-aaaa"
    )
    FORMATO_HORA_CHOICES = [
        ("24h", "24 horas (14:30)"),
        ("12h", "12 horas (2:30 PM)"),
    ]
    formato_hora = models.CharField(
        max_length=3, choices=FORMATO_HORA_CHOICES, default="24h"
    )
    FORMATO_MES_CHOICES = [
        ("letra", "Letra (29 Oct 2026)"),
        ("numero", "Número (29-10-2026)"),
    ]
    formato_mes = models.CharField(
        max_length=6, choices=FORMATO_MES_CHOICES, default="letra"
    )

    # Zona horaria del estudio: se GUARDA desde hoy (decisión de datos,
    # no de lógica) para no re-preguntarla cuando la plataforma soporte
    # zonas por proyecto. Dormante: nada la lee todavía.
    ZONA_HORARIA_CHOICES = [
        ("America/Mexico_City", "GMT-06:00 · Ciudad de México"),
        ("America/Costa_Rica", "GMT-06:00 · Costa Rica"),
        ("America/Guatemala", "GMT-06:00 · Guatemala"),
        ("America/Bogota", "GMT-05:00 · Bogotá"),
        ("America/Lima", "GMT-05:00 · Lima"),
        ("America/New_York", "GMT-05:00 · Nueva York"),
        ("America/Santiago", "GMT-04:00 · Santiago"),
        ("America/Sao_Paulo", "GMT-03:00 · São Paulo"),
        ("America/Los_Angeles", "GMT-08:00 · Los Ángeles"),
        ("Europe/Madrid", "GMT+01:00 · Madrid"),
        ("UTC", "UTC"),
    ]
    zona_horaria = models.CharField(
        max_length=32, choices=ZONA_HORARIA_CHOICES, default="America/Mexico_City"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Proyecto de Fototrampeo"
        verbose_name_plural = "Proyectos de Fototrampeo"
        constraints = [
            models.UniqueConstraint(
                fields=["project", "name"], name="unique_trap_project_per_project"
            )
        ]
        indexes = [models.Index(fields=["project", "-created_at"])]

    def __str__(self):
        return f"{self.name} ({self.project.name})"


class TrapProjectAccess(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="trap_project_accesses",
    )
    trap_project = models.ForeignKey(
        TrapProject, on_delete=models.CASCADE, related_name="accesses"
    )
    role = models.CharField(
        max_length=20,
        choices=[
            ("creator", "Creator"),
            ("collaborator", "Collaborator"),
        ],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["user", "trap_project"], name="unique_user_per_trap_project"
            )
        ]


class LandingPage(models.Model):
    project = models.OneToOneField(
        Projects, on_delete=models.CASCADE, related_name="landing"
    )

    # Hero
    hero_title = models.CharField(max_length=200, blank=True)
    hero_subtitle = models.TextField(blank=True)
    hero_button_text = models.CharField(max_length=50, blank=True)
    hero_button_url = models.CharField(max_length=255, blank=True)
    hero_image = models.ImageField(
        upload_to=hero_image_path, blank=True, null=True
    )

    # Contenido principal
    main_title = models.CharField(max_length=200, blank=True)
    main_subtitle = models.CharField(max_length=200, blank=True)
    main_content = models.TextField(blank=True)
    main_image = models.ImageField(
        upload_to=main_content_image_path, blank=True, null=True
    )

    # Carrusel
    carousel_item_1 = models.FileField(
        upload_to=carousel_item_1_path, blank=True, null=True
    )
    carousel_item_2 = models.FileField(
        upload_to=carousel_item_2_path, blank=True, null=True
    )
    carousel_item_3 = models.FileField(
        upload_to=carousel_item_3_path, blank=True, null=True
    )

    def __str__(self):
        return f"Landing - {self.project.name}"


class PageSection(models.Model):
    SECTION_TYPES = [
        ("text", "Texto"),
        ("image", "Imagen"),
        ("text_image", "Texto + Imagen"),
    ]

    project = models.ForeignKey(
        Projects, on_delete=models.CASCADE, related_name="page_sections"
    )
    internal_name = models.CharField(max_length=100, blank=True)
    title = models.CharField(max_length=200, blank=True)
    content = models.TextField(blank=True)
    image = models.ImageField(
        upload_to=page_section_image_path, blank=True, null=True
    )
    section_type = models.CharField(
        max_length=20, choices=SECTION_TYPES, default="text_image"
    )
    display_order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["display_order", "id"]

    def __str__(self):
        return f"{self.project.name} - {self.title or 'Sin título'}"


class Station(models.Model):
    project = models.ForeignKey(
        TrapProject, on_delete=models.CASCADE, related_name="stations"
    )
    name = models.CharField(max_length=100)
    latitude = models.DecimalField(max_digits=9, decimal_places=6)
    longitude = models.DecimalField(max_digits=9, decimal_places=6)

    vegetation_type = models.CharField(
        max_length=20, blank=True, null=True, help_text="Bosque, selva, desierto, etc."
    )
    vegetation_detail = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        help_text="Bosque pino, pino-encino, selva seca, etc.",
    )
    trigger_type = models.CharField(
        max_length=10,
        choices=[
            ("foto", "Imagen"),
            ("video", "Video"),
            ("ambos", "Ambos"),
        ],
        blank=True,
        null=True,
        default="foto",
    )
    station_image = models.ImageField(upload_to="stations/", blank=True, null=True)
    trigger_interval = models.PositiveIntegerField(
        blank=True, null=True, help_text="Tiempo entre disparos en segundos"
    )
    description = models.TextField(blank=True, null=True)
    is_active = models.BooleanField(default=True)
    elevation = models.FloatField(
        blank=True, null=True, help_text="Elevación en metros sobre el nivel del mar"
    )
    camera_height_cm = models.FloatField(
        blank=True, null=True, help_text="Altura de la cámara en centímetros"
    )
    installation_date = models.DateField(blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["project", "name"], name="unique_station_per_project"
            )
        ]

    def __str__(self):
        return f"{self.name} ({self.project.name})"


class Camera(models.Model):
    station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="cameras"
    )
    name = models.CharField(max_length=50, help_text="Ej: cam1, cam2")
    brand = models.CharField(max_length=100, blank=True, null=True)
    installation_date = models.DateField(blank=True, null=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["station", "name"], name="unique_camera_per_station"
            )
        ]

    def __str__(self):
        return f"{self.name} - {self.station.name}"


class GlobalLabel(models.Model):
    common_name = models.CharField(max_length=100)
    scientific_name = models.CharField(max_length=150, blank=True, null=True)
    # Taxonomía (Ajuste 2, pieza taxonomía): vive SOLO aquí — catálogo
    # global, una fila por especie — y los proyectos la leen vía su
    # global_label FK. Corregir un error aquí repara todos los proyectos
    # a la vez (fuente única). Se llena al agregar la especie (info
    # pública); las excepciones sin especie (Vacío) quedan vacías.
    orden = models.CharField(max_length=100, blank=True, null=True)
    familia = models.CharField(max_length=100, blank=True, null=True)
    genero = models.CharField(max_length=100, blank=True, null=True)
    # Color HEX por defecto (p. ej. Vacio azul); se copia al agregarse a un
    # proyecto. Los vehiculos se etiquetan como Persona (decision de Enil).
    color = models.CharField(max_length=7, blank=True, default="")
    # Excepciones (Vacío, Persona): se copian a todo proyecto nuevo y no
    # aparecen en el selector de especies. Nota de diseño: los vehículos se
    # etiquetan como Persona (decisión de Enil, 2026-10-21).
    is_exception = models.BooleanField(default=False)

    class Meta:
        indexes = [models.Index(fields=["common_name"])]

    def __str__(self):
        return self.common_name


def crear_catalogo_inicial(trap_project):
    """Crea el grupo de etiquetas de un proyecto con las excepciones
    (Vacío, Persona). Las especies las agrega el usuario desde el
    catálogo global según su estudio.
    """
    grupo = trap_project.label_groups.first()
    if grupo is None:
        grupo = trap_project.label_groups.create(name="Catálogo")

    for global_label in GlobalLabel.objects.filter(is_exception=True):
        existe = Label.objects.filter(
            group__project=trap_project, global_label=global_label
        ).exists()
        if not existe:
            grupo.labels.create(
                common_name=global_label.common_name,
                scientific_name=global_label.scientific_name,
                global_label=global_label,
                color=global_label.color,
            )
    return grupo


class LabelGroup(models.Model):
    name = models.CharField(max_length=100)
    project = models.ForeignKey(
        TrapProject, on_delete=models.CASCADE, related_name="label_groups"
    )

    def __str__(self):
        return f"{self.name} ({self.project})"


class Label(models.Model):
    common_name = models.CharField(max_length=100)
    scientific_name = models.CharField(max_length=150, blank=True, null=True)
    # Color HEX con el que se pinta la tarjeta del registro (F2.5 E)
    color = models.CharField(max_length=7, blank=True, default="")
    group = models.ForeignKey(
        LabelGroup, on_delete=models.CASCADE, related_name="labels"
    )
    global_label = models.ForeignKey(
        GlobalLabel,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="project_labels",
    )

    def __str__(self):
        return self.common_name

    @property
    def display_common_name(self):
        return self.common_name or (
            self.global_label.common_name if self.global_label else ""
        )

    @property
    def display_scientific_name(self):
        return self.scientific_name or (
            self.global_label.scientific_name if self.global_label else ""
        )


# Fuentes de fecha EXIF capturadas por exiftool (T1). El orden es la
# prioridad con la que se elige captured_at al subir: DateTimeOriginal
# primero si existe (imágenes), CreateDate por defecto (decisión 2026-10-24).
FUENTES_FECHA = [
    ("DateTimeOriginal", "Original EXIF"),
    ("CreateDate", "Creación EXIF"),
    ("ModifyDate", "Modificación EXIF"),
    ("FileModifyDate", "Modif. archivo"),
    ("FileCreateDate", "Creación archivo"),
]

NOMBRES_COLUMNAS_FECHA = {
    # etiqueta exiftool -> columna en RecordMetadata
    "DateTimeOriginal": "date_time_original",
    "CreateDate": "create_date",
    "ModifyDate": "modify_date",
    "FileModifyDate": "file_modify_date",
    "FileCreateDate": "file_create_date",
}


class Detection(models.Model):
    station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="detections"
    )
    camera = models.ForeignKey(
        Camera, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="detections",
    )
    image = models.ImageField(upload_to=detection_path, blank=True, null=True)

    # Predicción IA
    label_ia = models.CharField(max_length=50, blank=True, null=True)
    confidence = models.FloatField(
        blank=True,
        null=True,
        validators=[MinValueValidator(0.0), MaxValueValidator(1.0)],
        help_text="Confianza del modelo (0.0 - 1.0)",
    )

    # Etiqueta final
    label = models.ForeignKey(
        Label, on_delete=models.SET_NULL, null=True, blank=True
    )
    is_validated = models.BooleanField(default=False)
    is_corrected = models.BooleanField(null=True, blank=True)
    validated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="validated_detections",
    )
    classroom_session = models.ForeignKey(
        "ClassroomSession",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    original_filename = models.CharField(max_length=255, blank=True)

    # T1: fecha de captura elegida + origen trazable. El valor vive en la
    # columna de RecordMetadata indicada por captured_at_source; cambiar la
    # fuente recalcula captured_at sin tocar los EXIF originales.
    captured_at = models.DateTimeField(
        null=True, blank=True, db_index=True, help_text="Fecha de captura elegida"
    )
    captured_at_source = models.CharField(
        max_length=20,
        choices=FUENTES_FECHA,
        null=True,
        blank=True,
        help_text="Campo EXIF del que proviene captured_at",
    )
    # T3 (idea de Enil): tope de intentos de IA por registro — agotados,
    # el registro queda "IA no pudo" (etiquetado manual), sin reintentos
    # infinitos sobre archivos imposibles.
    intentos_ia = models.PositiveSmallIntegerField(
        default=0, help_text="Intentos de IA consumidos (tope: 2)"
    )

    # T1: corte cuya ventana contiene captured_at (auto-asignación por
    # rango; NULL = fuera de todo corte, el registro sigue visible).
    corte = models.ForeignKey(
        "Corte", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="registros",
    )

    # Ajuste 2 (E1): borrado lógico. NULL = registro vivo. "Liberar
    # espacio" elimina el archivo físico y sella la fecha; la fila queda
    # congelada (los endpoints se niegan a tocarla) y cuenta en las
    # estadísticas/CSV para siempre. "Eliminar definitivamente" borra
    # la fila completa (error de carga).
    eliminado_en = models.DateTimeField(
        null=True, blank=True, db_index=True,
        help_text="Sello de borrado lógico (liberar espacio); NULL = vivo",
    )

    class Meta:
        indexes = [
            models.Index(fields=["station", "-created_at"]),
            models.Index(fields=["station", "captured_at"]),
        ]

    def __str__(self):
        return f"{self.label or self.label_ia or 'Sin etiqueta'} ({self.station.name})"

    @property
    def meta(self):
        """Metadatos 1:1 o None si el registro aún no tiene fila."""
        try:
            return self.metadata
        except RecordMetadata.DoesNotExist:
            return None

    @property
    def es_video(self):
        """True si el registro es un video (T3) — por extensión del archivo."""
        import os as _os
        return _os.path.splitext(self.image.name or "")[1].lower() in {
            ".mp4", ".avi", ".mov", ".webm", ".mkv", ".m4v",
        }

    @property
    def sugerencia_ia(self):
        """Predicción final de la cascada (la más reciente) o None.

        Con la cascada vacío→persona→especie, la última predicción creada
        ES la determinante. Las vistas hacen prefetch con to_attr
        "predicciones_ordenadas" para que la galería no dispare una
        consulta por tarjeta.
        """
        ordenadas = getattr(self, "predicciones_ordenadas", None)
        if ordenadas is not None:
            return ordenadas[0] if ordenadas else None
        return self.predictions.order_by("-created_at", "-pk").first()

    @property
    def fecha_efectiva(self):
        """captured_at + offset del reloj del corte (T1).

        Calculada al vuelo: los EXIF quedan intactos y la corrección es
        reversible (quitar el offset del corte la restaura).
        """
        if self.captured_at is None:
            return None
        if self.corte is not None and self.corte.offset:
            return self.captured_at + self.corte.offset
        return self.captured_at


def capa_mapa_path(instance, filename):
    nombre = clean_name(instance.trap_project.name)
    return f"{instance.trap_project.project.slug}/capas/{nombre}/{filename}"


# B1 (acta T4 2026-11-28): paleta fija de capas — una capa nueva toma el
# siguiente color libre; el selector de color queda para una vuelta futura.
PALETA_CAPAS = [
    "#2e7d32",  # verde bosque
    "#1565c0",  # azul
    "#e08e00",  # ocre
    "#7b1fa2",  # morado
    "#ad1457",  # guinda
    "#00838f",  # verde azulado
]


class CapaMapa(models.Model):
    """Capa GeoJSON sobre el mapa del proyecto (ANP, cuenca, ejido...).

    Un proyecto tiene varias capas; cada una vive en su archivo .geojson
    validado y lleva un color de la paleta. `visible` gobierna el ojito.
    """

    trap_project = models.ForeignKey(
        TrapProject, on_delete=models.CASCADE, related_name="capas_mapa"
    )
    nombre = models.CharField(max_length=150)
    archivo = models.FileField(upload_to=capa_mapa_path)
    color = models.CharField(max_length=7, default=PALETA_CAPAS[0])
    visible = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "capa del mapa"
        verbose_name_plural = "capas del mapa"
        ordering = ["created_at"]

    def __str__(self):
        return f"{self.nombre} ({self.trap_project.name})"

    @classmethod
    def siguiente_color(cls, trap_project):
        """El primer color de la paleta que el proyecto no usa; si agota,
        vuelve a empezar (los proyectos reales no llegan a 6 capas)."""
        usados = set(
            cls.objects.filter(trap_project=trap_project).values_list(
                "color", flat=True
            )
        )
        for color in PALETA_CAPAS:
            if color not in usados:
                return color
        return PALETA_CAPAS[0]


class Corte(models.Model):
    """Corte (tanda) de una estación: ventana de fechas + offset de reloj.

    Los registros se auto-asignan al corte cuya ventana contiene su
    captured_at (reasignar_cortes); los de fuera quedan "sin corte" y
    siguen visibles. El offset corrige el reloj de la cámara de forma no
    destructiva (ver Detection.fecha_efectiva).
    """

    station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="cortes"
    )
    name = models.CharField(max_length=100)
    fecha_inicio = models.DateTimeField()
    fecha_fin = models.DateTimeField()
    offset = models.DurationField(
        default=timedelta(0), blank=True,
        help_text="Corrección del reloj de la cámara (hora real − hora de la cámara)",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["fecha_inicio"]
        constraints = [
            models.UniqueConstraint(
                fields=["station", "name"], name="unique_corte_per_station"
            )
        ]
        indexes = [models.Index(fields=["station", "fecha_inicio"])]

    def __str__(self):
        return f"{self.name} ({self.station.name})"

    @property
    def primer_registro(self):
        """Primer registro del corte con fecha (anclaje por despliegue)."""
        return (
            self.registros.exclude(captured_at__isnull=True)
            .order_by("captured_at")
            .first()
        )

    @property
    def ultimo_registro(self):
        """Último registro del corte con fecha (anclaje por recuperación)."""
        return (
            self.registros.exclude(captured_at__isnull=True)
            .order_by("captured_at")
            .last()
        )

    @property
    def offset_descripcion(self):
        """Offset legible, p. ej. '+730 días 03:00' o '—' si es cero."""
        if not self.offset:
            return ""
        total = int(self.offset.total_seconds())
        signo = "+" if total >= 0 else "−"
        total = abs(total)
        dias, resto = divmod(total, 86400)
        horas, minutos = divmod(resto // 60, 60)
        partes = []
        if dias:
            partes.append(f"{dias} día{'s' if dias != 1 else ''}")
        if horas or minutos or not dias:
            partes.append(f"{horas:02d}:{minutos:02d}")
        return f"{signo}{' '.join(partes)}"


def corte_para_captura(station, captured_at):
    """Corte de la estación cuya ventana contiene captured_at, o None.

    Si dos ventanas se solapan, gana la de inicio más reciente (la más
    específica). Ambos extremos son inclusivos.
    """
    if captured_at is None:
        return None
    for corte in station.cortes.order_by("-fecha_inicio"):
        if corte.fecha_inicio <= captured_at <= corte.fecha_fin:
            return corte
    return None


# Fuentes que la subida JAMÁS elige automáticamente: si un registro las
# tiene, alguien las puso a mano desde el selector (T1).
FUENTES_MANUALES = {"ModifyDate", "FileModifyDate", "FileCreateDate"}


# Etiquetas crudas de los modelos que equivalen a las excepciones del
# proyecto (T2). Vehículos incluidos en Persona: decisión de Enil que vive
# en el detector de personas (clases COCO con autos/motos/bicis).
SUGERENCIA_SINONIMOS_PERSONA = {
    "persona", "person", "humano", "people",
    "vehicle", "car", "truck", "bus", "motorcycle", "bicycle", "train",
}
SUGERENCIA_SINONIMOS_VACIO = {"vacio", "vacío", "empty", "nada"}

# Clases crudas del clasificador de especies (entrenado con nombres en
# inglés) -> nombre común en el catálogo. El registro guarda la etiqueta
# CRUDA del modelo (trazable); la traducción vive aquí, en el mapeo.
SUGERENCIA_SINONIMOS_ESPECIES = {
    "coyote": "Coyote",
    "dog": "Perro",
    "gray_fox": "Zorro gris",
    "gray fox": "Zorro gris",
}


def _normalizar_sugerencia(texto):
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().strip().lower()


def etiqueta_desde_sugerencia(trap_project, texto):
    """Etiqueta cruda del modelo -> Label del proyecto (o None si no mapea).

    Orden: sinónimos de excepciones (Persona/Vacío) → etiqueta existente
    del proyecto por nombre común o científico → catálogo global (y si
    está ahí, se AGREGA al proyecto: regla F2.5/T2 "confirmar una especie
    nueva la agrega sola"). Nunca inventa etiquetas fuera del catálogo.
    """
    normalizado = _normalizar_sugerencia(texto or "")
    if not normalizado:
        return None

    etiquetas = Label.objects.filter(group__project=trap_project).select_related(
        "global_label"
    )

    if normalizado in SUGERENCIA_SINONIMOS_PERSONA:
        return etiquetas.filter(common_name__iexact="Persona").first()
    if normalizado in SUGERENCIA_SINONIMOS_VACIO:
        return etiquetas.filter(common_name__iexact="Vacío").first()

    # Especie: clase cruda del modelo -> nombre común del catálogo
    if normalizado in SUGERENCIA_SINONIMOS_ESPECIES:
        normalizado = _normalizar_sugerencia(SUGERENCIA_SINONIMOS_ESPECIES[normalizado])

    # Nombre común o científico, en el proyecto o en el catálogo global
    for etiqueta in etiquetas:
        candidatos = {etiqueta.common_name, etiqueta.scientific_name or ""}
        if etiqueta.global_label:
            candidatos.add(etiqueta.global_label.common_name)
            candidatos.add(etiqueta.global_label.scientific_name or "")
        if normalizado in {_normalizar_sugerencia(c) for c in candidatos if c}:
            return etiqueta

    global_label = GlobalLabel.objects.filter(
        models.Q(common_name__iexact=normalizado) | models.Q(scientific_name__iexact=normalizado)
    ).first()
    if global_label is None:
        return None
    grupo = crear_catalogo_inicial(trap_project)
    return grupo.labels.create(
        common_name=global_label.common_name,
        scientific_name=global_label.scientific_name,
        global_label=global_label,
        color=global_label.color,
    )


def sugerencias_aplicar_al_corte(station):
    """Detecta el patrón "esta fuente va para todo el corte" (T1).

    En campo, los archivos de un mismo corte suelen compartir
    configuración: si 2+ registros de un corte comparten una fuente que
    solo puede haberse puesto a mano (FUENTES_MANUALES), lo probable es
    que el corte completo necesite esa corrección — y se ofrece el botón
    "Aplicar al corte". Solo se sugiere si queda al menos un registro
    del corte con otra fuente (aplicado todo, el botón desaparece).
    """
    from collections import Counter

    cortes = {c.pk: c.name for c in station.cortes.all()}
    totales = Counter()
    manuales = Counter()
    for corte_id, fuente in (
        # Solo vivos: los liberados no generan sugerencias de pantalla
        station.detections.filter(eliminado_en__isnull=True)
        .exclude(corte__isnull=True)
        .values_list("corte_id", "captured_at_source")
    ):
        totales[corte_id] += 1
        if fuente in FUENTES_MANUALES:
            manuales[(corte_id, fuente)] += 1

    textos = dict(FUENTES_FECHA)
    sugerencias = []
    for (corte_id, fuente), cantidad in manuales.items():
        if cantidad >= 2 and cantidad < totales[corte_id]:
            sugerencias.append(
                {
                    "corte_pk": corte_id,
                    "corte_nombre": cortes[corte_id],
                    "valor": fuente,
                    "texto": textos[fuente],
                    "n": cantidad,
                    "total": totales[corte_id],
                }
            )
    sugerencias.sort(key=lambda s: (s["corte_pk"], s["valor"]))
    return sugerencias


def reasignar_cortes(station):
    """Auto-asignación por rango para TODOS los registros de la estación.

    Se llama al crear/editar/borrar un corte o al cambiar la fecha de
    captura de registros (incluye dejarlos todos "sin corte" si la
    estación ya no tiene cortes). Devuelve cuántos registros cambiaron.
    Los liberados (borrado lógico) quedan fuera: su corte se congela
    con el que tenían al eliminarse (Ajuste 2).
    """
    actualizados = []
    vivos = station.detections.filter(
        eliminado_en__isnull=True
    ).exclude(captured_at__isnull=True)
    for deteccion in vivos.iterator():
        objetivo = corte_para_captura(station, deteccion.captured_at)
        nuevo_id = objetivo.pk if objetivo else None
        if (deteccion.corte_id or None) != nuevo_id:
            deteccion.corte_id = nuevo_id
            actualizados.append(deteccion)
    Detection.objects.bulk_update(actualizados, ["corte"])
    return len(actualizados)


class RecordMetadata(models.Model):
    """Fechas EXIF de un registro (T1), tal como las reporta exiftool.

    Columnas nulificables: NULL significa "el archivo no trae ese campo"
    (nunca se guarda "NA"); el selector de fuente solo ofrece campos
    existentes. Si la extracción en la subida falla, la fila queda en
    estado "pendiente" para que el trabajador (T2) la complete.
    """

    ESTADO_CHOICES = [
        ("pendiente", "Pendiente de extracción"),
        ("extraido", "Extraído"),
    ]

    detection = models.OneToOneField(
        Detection, on_delete=models.CASCADE, related_name="metadata"
    )
    date_time_original = models.DateTimeField(null=True, blank=True)
    create_date = models.DateTimeField(null=True, blank=True)
    modify_date = models.DateTimeField(null=True, blank=True)
    file_modify_date = models.DateTimeField(null=True, blank=True)
    file_create_date = models.DateTimeField(null=True, blank=True)
    estado = models.CharField(
        max_length=10, choices=ESTADO_CHOICES, default="pendiente"
    )

    class Meta:
        verbose_name = "Metadatos de registro"
        verbose_name_plural = "Metadatos de registros"

    def __str__(self):
        return f"Metadatos de registro {self.detection_id}"

    @property
    def fuentes_disponibles(self):
        """Etiquetas exiftool con valor presente, en orden de prioridad."""
        return [
            etiqueta
            for etiqueta, columna in NOMBRES_COLUMNAS_FECHA.items()
            if getattr(self, columna) is not None
        ]

    @property
    def selector_fuentes(self):
        """Opciones del selector del card (T1): solo fuentes presentes,
        con la activa marcada. El selector nunca ofrece campos NULL."""
        textos = dict(FUENTES_FECHA)
        activa = self.detection.captured_at_source
        return [
            {"valor": etiqueta, "texto": textos[etiqueta], "activa": etiqueta == activa}
            for etiqueta in self.fuentes_disponibles
        ]

    def fecha_de_fuente(self, etiqueta):
        """Valor de la fuente indicada (etiqueta exiftool) o None."""
        columna = NOMBRES_COLUMNAS_FECHA.get(etiqueta)
        return getattr(self, columna) if columna else None


class Prediction(models.Model):
    """Predicción de un modelo de IA sobre un registro (T2, acta 2026-10-24).

    Un registro puede tener N predicciones (detector de vacío-objeto,
    detector de personas/vehículos, clasificador de especies…): cada una
    guarda su modelo+versión, etiqueta cruda, confianza y las cajas en
    coordenadas NORMALIZADAS (0..1) para poder re-dibujarlas con Pillow
    sin volver a correr el modelo. Reemplaza a label_ia/confidence como
    verdad única.
    """

    detection = models.ForeignKey(
        Detection, on_delete=models.CASCADE, related_name="predictions"
    )
    model_name = models.CharField(max_length=50)
    model_version = models.CharField(max_length=20, blank=True, default="")
    label = models.CharField(
        max_length=100,
        help_text="Etiqueta cruda del modelo (p. ej. 'persona', 'canis latrans')",
    )
    confidence = models.FloatField(
        validators=[MinValueValidator(0.0), MaxValueValidator(1.0)],
        help_text="Confianza del modelo (0.0 - 1.0)",
    )
    bboxes = models.JSONField(
        default=list,
        blank=True,
        help_text='Lista de cajas normalizadas: [{"x":0.1,"y":0.2,"w":0.3,"h":0.4}]',
    )
    # T3: detalle por fotograma de la película muestreada (solo videos).
    # Guarda qué detectó la IA en CADA fotograma con detecciones para
    # poder refinar la regla de agregación (n-de-m, votación) SIN
    # volver a correr los modelos (acuerdo 2026-10-25).
    detalle = models.JSONField(
        default=dict,
        blank=True,
        help_text='{"modo": "1s", "fotogramas": [{"seg": 3, "detecciones": [...]}]}',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Predicción IA"
        verbose_name_plural = "Predicciones IA"
        indexes = [
            models.Index(fields=["detection", "-created_at"]),
            models.Index(fields=["model_name"]),
        ]

    def __str__(self):
        return f"{self.label} ({self.confidence:.2f}) por {self.model_name}"

    @property
    def es_ultima_de_su_registro(self):
        return self.detection.predictions.latest("created_at").pk == self.pk


class DetectionJob(models.Model):
    """Trabajo de análisis IA para un lote de registros (T2, acta 2026-10-24).

    Nace automáticamente al subir registros cuando el proyecto usa IA:
    el usuario sube y se va; el trabajador (proceso aparte que Enil
    enciende) consulta la cola por HTTP y procesa de a un registro por
    vez. Las vistas JAMÁS ejecutan detección (frontera del acta
    2026-10-14 #4). El estado es del lote; en un reintento el trabajador
    salta los registros que ya tienen predicción.
    """

    ESTADO_CHOICES = [
        ("pendiente", "Pendiente"),
        ("procesando", "Procesando"),
        ("hecho", "Hecho"),
        ("error", "Error"),
    ]

    station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="detection_jobs"
    )
    detections = models.ManyToManyField(Detection, related_name="jobs")
    # Ajuste 3 (pieza 2): la cola también lleva trabajos de visualización —
    # el video anotado bajo demanda es un trabajo aparte que NO toca la
    # detección científica muestreada (acta: modos separados).
    TIPO_CHOICES = [
        ("deteccion", "Detección (muestreo científico)"),
        ("video_anotado", "Video anotado bajo demanda"),
    ]
    tipo = models.CharField(
        max_length=20, choices=TIPO_CHOICES, default="deteccion",
    )
    estado = models.CharField(
        max_length=10, choices=ESTADO_CHOICES, default="pendiente"
    )
    intentos = models.PositiveIntegerField(default=0)
    error = models.TextField(blank=True, default="")
    # Resiliencia (propuesta de Enil 2026-10-25): el total llega al nacer;
    # los fallos por registro los reporta el trabajador al entregar de a uno.
    total = models.PositiveIntegerField(
        default=0, help_text="Registros que trajo el trabajo al nacer"
    )
    fallos = models.JSONField(
        default=list, blank=True,
        help_text='[{"detection_id": 12, "error": "archivo corrupto"}]',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Trabajo de detección"
        verbose_name_plural = "Trabajos de detección"
        ordering = ["created_at"]
        indexes = [models.Index(fields=["estado", "created_at"])]

    def __str__(self):
        return f"Trabajo {self.pk} ({self.get_estado_display()}) — {self.station.name}"


# Tope de intentos de IA por registro (Enil, 2026-10-30): al agotarse,
# el registro pasa a "IA no pudo" y ya no se ofrece al trabajador.
TOPE_INTENTOS_IA = 2


class ClassroomSession(models.Model):
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE
    )
    token = models.UUIDField(default=uuid.uuid4, unique=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"Session {self.token}"
