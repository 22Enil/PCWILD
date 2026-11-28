"""Formularios por paso del wizard de creación de proyectos de fototrampeo.

Cada paso se valida por completo en el servidor; el wizard (views) solo
avanza con datos limpios y crea el proyecto al final en una transacción.
"""
import json
import os
import uuid
from datetime import timedelta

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
    cover_image = forms.ImageField(label="Imagen de portada", required=False)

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
    formato_fecha = forms.ChoiceField(
        label="Formato de fecha",
        choices=TrapProject.FORMATO_FECHA_CHOICES,
        initial="dd-mm-aaaa",
        help_text="En pantalla. El mes siempre se muestra como palabra: "
        "29 Oct 2026 (DD-MM) · Oct 29 2026 (MM-DD).",
    )
    formato_hora = forms.ChoiceField(
        label="Formato de hora",
        choices=TrapProject.FORMATO_HORA_CHOICES,
        initial="24h",
    )
    formato_mes = forms.ChoiceField(
        label="Mes",
        choices=TrapProject.FORMATO_MES_CHOICES,
        initial="letra",
        help_text="Cómo se muestra el mes en las fechas del proyecto "
        "(solo en pantalla).",
    )
    zona_horaria = forms.ChoiceField(
        label="Zona horaria del estudio",
        choices=TrapProject.ZONA_HORARIA_CHOICES,
        initial="America/Mexico_City",
        help_text="Por ahora solo se guarda: las fechas del proyecto siguen "
        "manejándose en la zona general. Se usará cuando la plataforma "
        "soporte zonas por proyecto.",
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
# Ajuste 3: pesos con evidencia de cortes reales (acta 2026-11-15) —
# foto máx real 3.4 MB (30 = aire para cámaras 20 MP de otros inquilinos);
# video máx real 883 MB (1 GB = frontera sana a grabaciones largas).
# Sin topes de cantidad: la subida es de UN archivo por petición.
MAX_POR_ARCHIVO_MB = 30
MAX_VIDEO_MB = 1000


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


def validar_registro_video(archivo):
    """Valida UN archivo de video (T3): extensión de la lista y tamaño.

    La verificación de que es un video real (ffprobe) se hace en la
    vista después de guardarlo en temporal — ver video.es_video_valido.
    """
    nombre = os.path.basename(archivo.name)
    extension = os.path.splitext(nombre)[1].lower()
    if extension not in EXTENSIONES_VIDEO:
        return f'"{nombre}": formato no permitido.'
    if archivo.size > MAX_VIDEO_MB * 1024 * 1024:
        return f'"{nombre}": supera el máximo de {MAX_VIDEO_MB} MB por video.'
    return None


def validar_registro(archivo):
    """Dispatcher de validación (T3): imagen o video según extensión."""
    extension = os.path.splitext(archivo.name)[1].lower()
    if extension in EXTENSIONES_VIDEO:
        return validar_registro_video(archivo)
    return validar_registro_imagen(archivo)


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


class CorreccionRelojForm(forms.Form):
    """Corrección del reloj de un corte (T1/T2) — wizard de 3 modos.

    Los tres modos (y "quitar") producen lo mismo: un timedelta para
    Corte.offset, con fecha_efectiva calculada al vuelo (EXIF intactos).
    - fecha:   par "la cámara decía / en realidad era" (precargable con
               el primer registro del corte).
    - hora:    cantidad (con signo) en horas o minutos.
    - anclaje: una sola fecha real — despliegue (primer registro) o
               recuperación (último); el offset se calcula solo.
    """

    MODOS = [
        ("fecha", "Fecha"),
        ("hora", "Hora"),
        ("anclaje", "Anclaje"),
    ]

    modo = forms.ChoiceField(choices=MODOS + [("quitar", "Quitar")], initial="fecha")
    # modo fecha
    camara_decia = forms.DateTimeField(
        required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    hora_real = forms.DateTimeField(
        required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )
    # modo hora
    cantidad = forms.IntegerField(required=False, min_value=-100000, max_value=100000)
    unidad = forms.ChoiceField(
        required=False, choices=[("horas", "horas"), ("minutos", "minutos")]
    )
    # modo anclaje
    tipo_anclaje = forms.ChoiceField(
        required=False, choices=[("despliegue", "despliegue"), ("recuperacion", "recuperación")]
    )
    fecha_ancla = forms.DateTimeField(
        required=False, widget=forms.DateTimeInput(attrs={"type": "datetime-local"}),
        input_formats=["%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M"],
    )

    def __init__(self, *args, corte=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.corte = corte
        self.offset_final = None
        self.modo_activo = None

    def clean(self):
        limpio = super().clean()
        modo = limpio.get("modo", "fecha")
        self.modo_activo = modo

        if modo == "quitar":
            self.offset_final = timedelta(0)
            return limpio

        if modo == "fecha":
            camara = limpio.get("camara_decia")
            real = limpio.get("hora_real")
            if not camara or not real:
                raise forms.ValidationError(
                    "Indica la fecha que decía la cámara y la fecha real."
                )
            self.offset_final = real - camara

        elif modo == "hora":
            cantidad = limpio.get("cantidad")
            unidad = limpio.get("unidad") or "horas"
            if cantidad is None:
                raise forms.ValidationError("Indica cuánto sumar o restar (con signo).")
            self.offset_final = timedelta(
                **{"hours": cantidad} if unidad == "horas" else {"minutes": cantidad}
            )

        elif modo == "anclaje":
            ancla = limpio.get("fecha_ancla")
            tipo = limpio.get("tipo_anclaje") or "despliegue"
            if not ancla:
                raise forms.ValidationError("Indica la fecha del anclaje.")
            registros = self.corte.registros.exclude(captured_at__isnull=True).order_by(
                "captured_at"
            )
            if not registros.exists():
                raise forms.ValidationError(
                    "El corte no tiene registros con fecha para anclar."
                )
            referencia = registros.first() if tipo == "despliegue" else registros.last()
            self.offset_final = ancla - referencia.captured_at

        else:
            raise forms.ValidationError("Modo de corrección desconocido.")

        if self.offset_final == timedelta(0):
            raise forms.ValidationError(
                "La corrección resulta en cero: revisa las fechas (o usa Quitar)."
            )
        return limpio


class CapaMapaForm(forms.Form):
    """Añadir (o editar) una capa GeoJSON del mapa del proyecto.

    La validación es de verdad: extensión, peso y QUE SEA GeoJSON
    (FeatureCollection, Feature o geometría suelta). Editar sin archivo
    nuevo conserva el actual (patrón del hero).
    """

    nombre = forms.CharField(label="Nombre de la capa", max_length=150)
    archivo = forms.FileField(
        label="Archivo GeoJSON", required=False, help_text=".geojson o .json, máx. 2 MB"
    )

    def __init__(self, *args, requiere_archivo=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.requiere_archivo = requiere_archivo
        if not requiere_archivo:
            self.fields["archivo"].help_text = (
                "Opcional: sin archivo nuevo se conserva el actual"
            )

    def clean_archivo(self):
        archivo = self.cleaned_data.get("archivo")
        if not archivo:
            if self.requiere_archivo:
                raise forms.ValidationError("Sube un archivo .geojson")
            return archivo
        ext = os.path.splitext(archivo.name)[1].lower()
        if ext not in (".geojson", ".json"):
            raise forms.ValidationError("Solo archivos .geojson o .json")
        if archivo.size > 2 * 1024 * 1024:
            raise forms.ValidationError("Máximo 2 MB")
        try:
            contenido = json.load(archivo)
        except (ValueError, UnicodeDecodeError):
            raise forms.ValidationError("El archivo no es JSON válido")
        finally:
            archivo.seek(0)
        tipo = contenido.get("type") if isinstance(contenido, dict) else None
        if tipo == "FeatureCollection":
            if not isinstance(contenido.get("features"), list):
                raise forms.ValidationError("El FeatureCollection no trae features")
        elif tipo == "Feature":
            if "geometry" not in contenido:
                raise forms.ValidationError("El Feature no trae geometry")
        elif tipo in ("Point", "MultiPoint", "LineString", "MultiLineString",
                      "Polygon", "MultiPolygon", "GeometryCollection"):
            pass  # geometría suelta: válida para Leaflet
        else:
            raise forms.ValidationError(
                "No parece GeoJSON: se esperaba FeatureCollection, Feature o una geometría"
            )
        return archivo


class FuenteCorteForm(forms.Form):
    """Fuente de fecha aplicada a todos los registros de un corte (masiva)."""

    fuente = forms.ChoiceField(label="Fuente de fecha", choices=())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from .models import FUENTES_FECHA

        self.fields["fuente"].choices = FUENTES_FECHA


# --- F2.6: editor de landing (HTMX + permisos por rol) -----------------------

from .models import LandingPage  # noqa: E402

class LandingHeroForm(forms.ModelForm):
    """Edición del hero de la landing (pieza 1). Imagen opcional y
    validada de verdad: peso máximo y verificación Pillow (no basta el
    content-type, que elige el cliente)."""

    class Meta:
        model = LandingPage
        fields = ["hero_title", "hero_subtitle", "hero_button_text",
                  "hero_button_url", "hero_image"]
        # Columna única con form-control uniforme (diseño del editor
        # original de Enil, rescatado como referencia de UX)
        widgets = {
            "hero_title": forms.TextInput(attrs={"class": "form-control"}),
            "hero_subtitle": forms.Textarea(
                attrs={"class": "form-control", "rows": 4}
            ),
            "hero_button_text": forms.TextInput(attrs={"class": "form-control"}),
            "hero_button_url": forms.TextInput(attrs={"class": "form-control"}),
            "hero_image": forms.FileInput(attrs={"class": "form-control"}),
        }

    def clean_hero_image(self):
        from django.core.files.uploadedfile import UploadedFile

        imagen = self.cleaned_data.get("hero_image")
        # Sin archivo nuevo (o el existente del registro): nada que validar —
        # el FieldFile viejo puede ni existir en esta media de pruebas.
        if not imagen or not isinstance(imagen, UploadedFile):
            return imagen
        if imagen.size > MAX_PORTADA_MB * 1024 * 1024:
            raise forms.ValidationError(
                f"La imagen no puede superar {MAX_PORTADA_MB} MB."
            )
        from PIL import Image as _PIL
        try:
            with _PIL.open(imagen) as prueba:
                prueba.verify()
        except Exception:
            raise forms.ValidationError("El archivo no es una imagen válida.")
        finally:
            imagen.seek(0)
        return imagen


def _es_subida_nueva(archivo):
    from django.core.files.uploadedfile import UploadedFile
    return archivo is not None and isinstance(archivo, UploadedFile)


def _validar_imagen_landing(archivo, campo="La imagen"):
    """Imágenes de la landing: peso máximo + verificación Pillow real.
    Solo se valida lo RECIÉN SUBIDO (el archivo existente se conserva)."""
    if not _es_subida_nueva(archivo):
        return archivo
    if archivo.size > MAX_PORTADA_MB * 1024 * 1024:
        raise forms.ValidationError(f"{campo} no puede superar {MAX_PORTADA_MB} MB.")
    from PIL import Image as _PIL
    try:
        with _PIL.open(archivo) as prueba:
            prueba.verify()
    except Exception:
        raise forms.ValidationError(f"{campo} no es una imagen válida.")
    finally:
        archivo.seek(0)
    return archivo


MAX_CARRUSEL_VIDEO_MB = 50
EXTENSIONES_CARRUSEL = {".jpg", ".jpeg", ".png", ".webp", ".mp4"}


def _validar_medio_carrusel(archivo, numero):
    """Carrusel: imagen (verificada) o video MP4 (tope de peso)."""
    if not _es_subida_nueva(archivo):
        return archivo
    import os as _os
    extension = _os.path.splitext(archivo.name)[1].lower()
    if extension not in EXTENSIONES_CARRUSEL:
        raise forms.ValidationError(
            "Solo JPG/PNG/WebP (imagen) o MP4 (video)."
        )
    if extension == ".mp4":
        if archivo.size > MAX_CARRUSEL_VIDEO_MB * 1024 * 1024:
            raise forms.ValidationError(
                f"El video del carrusel no puede superar {MAX_CARRUSEL_VIDEO_MB} MB."
            )
        return archivo
    return _validar_imagen_landing(archivo, f"La imagen {numero} del carrusel")


class LandingMainForm(forms.ModelForm):
    """F2.6 pieza 2: contenido principal + carrusel (diseño en columna
    única del editor original de Enil)."""

    class Meta:
        model = LandingPage
        fields = ["main_subtitle", "main_title", "main_content", "main_image",
                  "carousel_item_1", "carousel_item_2", "carousel_item_3"]
        widgets = {
            "main_subtitle": forms.TextInput(attrs={"class": "form-control"}),
            "main_title": forms.TextInput(attrs={"class": "form-control"}),
            "main_content": forms.Textarea(
                attrs={"class": "form-control", "rows": 5}
            ),
            "main_image": forms.FileInput(attrs={"class": "form-control"}),
            "carousel_item_1": forms.FileInput(attrs={"class": "form-control"}),
            "carousel_item_2": forms.FileInput(attrs={"class": "form-control"}),
            "carousel_item_3": forms.FileInput(attrs={"class": "form-control"}),
        }

    def clean_main_image(self):
        return _validar_imagen_landing(
            self.cleaned_data.get("main_image"), "La imagen principal"
        )

    def clean_carousel_item_1(self):
        return _validar_medio_carrusel(self.cleaned_data.get("carousel_item_1"), 1)

    def clean_carousel_item_2(self):
        return _validar_medio_carrusel(self.cleaned_data.get("carousel_item_2"), 2)

    def clean_carousel_item_3(self):
        return _validar_medio_carrusel(self.cleaned_data.get("carousel_item_3"), 3)


class SeccionForm(forms.ModelForm):
    """F2.6 pieza 3: crear/editar una sección de la landing."""

    class Meta:
        from .models import PageSection

        model = PageSection
        fields = ["internal_name", "title", "content", "image", "section_type"]
        widgets = {
            "internal_name": forms.TextInput(attrs={"class": "form-control"}),
            "title": forms.TextInput(attrs={"class": "form-control"}),
            "content": forms.Textarea(attrs={"class": "form-control", "rows": 5}),
            "image": forms.FileInput(attrs={"class": "form-control"}),
            "section_type": forms.Select(attrs={"class": "form-select"}),
        }

    def clean_image(self):
        return _validar_imagen_landing(
            self.cleaned_data.get("image"), "La imagen de la sección"
        )
