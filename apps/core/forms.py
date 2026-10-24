"""Formularios por paso del wizard de creación de proyectos de fototrampeo.

Cada paso se valida por completo en el servidor; el wizard (views) solo
avanza con datos limpios y crea el proyecto al final en una transacción.
"""
import os
import uuid

from django import forms
from django.core.files.storage import default_storage

from .models import Station, TrapProject

MAX_PORTADA_MB = 5


class PasoWizardForm(forms.Form):
    """Base común: título del paso y clases Bootstrap para los widgets."""

    step_title = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            if isinstance(field.widget, forms.CheckboxInput):
                field.widget.attrs.setdefault("class", "form-check-input")
            elif isinstance(field.widget, forms.Select):
                field.widget.attrs.setdefault("class", "form-select")
            elif isinstance(field.widget, forms.ClearableFileInput):
                field.widget.attrs.setdefault("class", "form-control")
                field.widget.attrs.setdefault("accept", "image/*")
            else:
                field.widget.attrs.setdefault("class", "form-control")


class Paso1Form(PasoWizardForm):
    step_title = "Información general"

    name = forms.CharField(label="Nombre del proyecto", max_length=255)
    organization = forms.CharField(label="Organización", max_length=255, required=False)
    description = forms.CharField(
        label="Descripción", widget=forms.Textarea(attrs={"rows": 3}), required=False
    )
    project_type = forms.ChoiceField(
        label="Tipo de proyecto", choices=TrapProject.PROJECT_TYPE_CHOICES
    )
    start_date = forms.DateField(
        label="Fecha de inicio",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    end_date = forms.DateField(
        label="Fecha de fin",
        required=False,
        widget=forms.DateInput(attrs={"type": "date"}),
    )
    cover_image = forms.ImageField(label="Imagen de portada (opcional)", required=False)

    def __init__(self, *args, tenant=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.tenant = tenant

    def clean_name(self):
        name = self.cleaned_data["name"]
        if self.tenant is not None:
            existe = TrapProject.objects.filter(
                project=self.tenant, name__iexact=name
            ).exists()
            if existe:
                raise forms.ValidationError(
                    "Ya existe un proyecto con ese nombre en este sitio."
                )
        return name

    def clean(self):
        cleaned = super().clean()
        inicio = cleaned.get("start_date")
        fin = cleaned.get("end_date")
        if inicio and fin and fin < inicio:
            raise forms.ValidationError(
                "La fecha de fin no puede ser anterior a la de inicio."
            )
        return cleaned

    def clean_cover_image(self):
        imagen = self.cleaned_data.get("cover_image")
        if imagen and imagen.size > MAX_PORTADA_MB * 1024 * 1024:
            raise forms.ValidationError(
                f"La portada no puede superar {MAX_PORTADA_MB} MB."
            )
        return imagen


class Paso2Form(PasoWizardForm):
    step_title = "Ubicación"

    country = forms.CharField(label="País", max_length=100, required=False)
    state = forms.CharField(
        label="Estado / Departamento", max_length=100, required=False
    )
    region = forms.CharField(label="Región", max_length=150, required=False)
    site_description = forms.CharField(
        label="Descripción del sitio",
        widget=forms.Textarea(attrs={"rows": 3}),
        required=False,
    )
    ecosystem = forms.ChoiceField(
        label="Ecosistema",
        choices=[("", "— Sin especificar —")] + list(TrapProject.ECOSYSTEM_CHOICES),
        required=False,
    )


class Paso3Form(PasoWizardForm):
    step_title = "Muestreo"

    sampling_type = forms.ChoiceField(
        label="Tipo de muestreo",
        choices=[("", "— Sin especificar —")] + list(TrapProject.SAMPLING_CHOICES),
        required=False,
    )
    stations_count = forms.IntegerField(
        label="N.º de estaciones previstas", min_value=0, required=False
    )
    duration_days = forms.IntegerField(
        label="Duración del estudio (días)", min_value=0, required=False
    )
    check_interval = forms.IntegerField(
        label="Intervalo de revisión (días)", min_value=0, required=False
    )
    study_objective = forms.CharField(
        label="Objetivo del estudio",
        widget=forms.Textarea(attrs={"rows": 3}),
        required=False,
    )


class Paso4Form(PasoWizardForm):
    step_title = "Configuración"

    use_ai = forms.BooleanField(
        label="Usar detección asistida por IA", required=False
    )
    allow_bulk_upload = forms.BooleanField(
        label="Permitir subida masiva de registros", required=False
    )
    notes = forms.CharField(
        label="Notas", widget=forms.Textarea(attrs={"rows": 3}), required=False
    )


def guardar_portada_temporal(imagen):
    """Guarda la portada validada en media/temp/ con nombre controlado.

    Devuelve (ruta_temporal, nombre_original). El wizard borra el temporal
    al finalizar, cancelar o reemplazar.
    """
    extension = os.path.splitext(imagen.name)[1].lower() or ".jpg"
    ruta = default_storage.save(f"temp/wizard_{uuid.uuid4().hex}{extension}", imagen)
    return ruta, os.path.basename(imagen.name)


class StationForm(PasoWizardForm):
    """Nueva estación: coordenadas con rangos reales y nombre único en el proyecto."""

    step_title = "Nueva estación"

    name = forms.CharField(label="Nombre de la estación", max_length=100)
    latitude = forms.DecimalField(
        label="Latitud",
        max_digits=9,
        decimal_places=6,
        min_value=-90,
        max_value=90,
        error_messages={
            "max_value": "La latitud no puede superar 90°.",
            "min_value": "La latitud no puede ser menor a -90°.",
        },
        widget=forms.NumberInput(attrs={"step": "any"}),
    )
    longitude = forms.DecimalField(
        label="Longitud",
        max_digits=9,
        decimal_places=6,
        min_value=-180,
        max_value=180,
        error_messages={
            "max_value": "La longitud no puede superar 180°.",
            "min_value": "La longitud no puede ser menor a -180°.",
        },
        widget=forms.NumberInput(attrs={"step": "any"}),
    )

    def __init__(self, *args, trap_project=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.trap_project = trap_project

    def clean_name(self):
        name = self.cleaned_data["name"]
        if self.trap_project is not None:
            existe = Station.objects.filter(
                project=self.trap_project, name__iexact=name
            ).exists()
            if existe:
                raise forms.ValidationError(
                    "Ya existe una estación con ese nombre en este proyecto."
                )
        return name


# --- F2.3: Validación de subida de registros (imágenes) --------------------

EXTENSIONES_IMAGEN = {".jpg", ".jpeg", ".png", ".webp"}
EXTENSIONES_VIDEO = {".mp4", ".avi", ".mov", ".webm", ".mkv"}
MAX_POR_ARCHIVO_MB = 8
MAX_POR_TANDA = 20


def validar_registro_imagen(archivo):
    """Valida UN archivo de registro. Devuelve None si es válido,
    o un mensaje de error listo para mostrar al usuario.

    La validación es de servidor y real: extensión, tamaño y verificación
    de imagen con Pillow (no basta el content-type, que elige el cliente).
    """
    from PIL import Image

    nombre = os.path.basename(archivo.name)
    extension = os.path.splitext(nombre)[1].lower()

    if extension in EXTENSIONES_VIDEO:
        return f'"{nombre}": el video llega en la Fase 3 — por ahora solo imágenes.'
    if extension not in EXTENSIONES_IMAGEN:
        return f'"{nombre}": formato no permitido (solo JPG, PNG o WebP).'
    if archivo.size > MAX_POR_ARCHIVO_MB * 1024 * 1024:
        return f'"{nombre}": supera el máximo de {MAX_POR_ARCHIVO_MB} MB.'

    try:
        with Image.open(archivo) as imagen:
            imagen.verify()
    except Exception:
        return f'"{nombre}": el archivo no es una imagen válida o está dañado.'
    finally:
        archivo.seek(0)

    return None


# --- T1: Cortes de una estación ---------------------------------------------

from django.utils import timezone as dj_timezone  # noqa: E402

from .models import Corte  # noqa: E402


class CorteForm(PasoWizardForm):
    """Crear o editar un corte: ventana de fechas que captura registros.

    Las fechas llegan naive (datetime-local, hora del estudio) y se
    convierten a conscientes en la vista con la zona del proyecto.
    """

    step_title = "Corte"

    nombre = forms.CharField(label="Nombre del corte", max_length=100)
    fecha_inicio = forms.DateTimeField(
        label="Inicio",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    fecha_fin = forms.DateTimeField(
        label="Fin",
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )

    def __init__(self, *args, station=None, instancia=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.station = station
        self.instancia = instancia
        if instancia is not None:
            self.fields["nombre"].initial = instancia.name
            self.fields["fecha_inicio"].initial = dj_timezone.localtime(
                instancia.fecha_inicio
            ).strftime("%Y-%m-%dT%H:%M")
            self.fields["fecha_fin"].initial = dj_timezone.localtime(
                instancia.fecha_fin
            ).strftime("%Y-%m-%dT%H:%M")

    def clean_nombre(self):
        nombre = self.cleaned_data["nombre"]
        duplicados = Corte.objects.filter(station=self.station, name__iexact=nombre)
        if self.instancia is not None:
            duplicados = duplicados.exclude(pk=self.instancia.pk)
        if self.station is not None and duplicados.exists():
            raise forms.ValidationError(
                "Ya existe un corte con ese nombre en esta estación."
            )
        return nombre

    def clean(self):
        limpio = super().clean()
        inicio = limpio.get("fecha_inicio")
        fin = limpio.get("fecha_fin")
        if inicio and fin and fin < inicio:
            raise forms.ValidationError(
                "La fecha de fin no puede ser anterior a la de inicio."
            )
        return limpio


class OffsetCorteForm(forms.Form):
    """Offset del reloj de un corte (T1 Pieza 5) como par de referencia.

    "La cámara decía X / la hora real era Y" → offset = Y − X. Soporta
    correcciones de años (p. ej. 2024→2026). Ambas vacías = quitar offset;
    solo una = error.
    """

    camara_decia = forms.DateTimeField(
        label="La cámara decía",
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    hora_real = forms.DateTimeField(
        label="La hora real era",
        required=False,
        widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )

    def clean(self):
        limpio = super().clean()
        camara = limpio.get("camara_decia")
        real = limpio.get("hora_real")
        if bool(camara) != bool(real):
            raise forms.ValidationError(
                "Indica ambas fechas (cámara y real) o ninguna para quitar el offset."
            )
        return limpio

    @property
    def offset_calculado(self):
        """timedelta a guardar, o None si no vino par (se interpreta como 0)."""
        camara = self.cleaned_data.get("camara_decia")
        real = self.cleaned_data.get("hora_real")
        if camara and real:
            return real - camara
        return None


class FuenteCorteForm(forms.Form):
    """Fuente de fecha aplicada a todos los registros de un corte (masiva)."""

    fuente = forms.ChoiceField(label="Fuente de fecha", choices=())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import FUENTES_FECHA

        self.fields["fuente"].choices = FUENTES_FECHA
