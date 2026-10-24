"""Extracción de fechas EXIF con exiftool (T1, decisión 2026-10-24).

exiftool corre en el servidor al subir cada archivo (milisegundos por
archivo). Si la extracción falla —exiftool ausente, archivo dañado,
timeout— el registro queda "pendiente" y el trabajador (T2) lo completará:
la subida nunca se bloquea por los metadatos.
"""
import json
import subprocess
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from .models import FUENTES_FECHA, NOMBRES_COLUMNAS_FECHA, RecordMetadata

TIMEOUT_EXIFTOOL = 15  # segundos por archivo


class ExiftoolError(Exception):
    """exiftool falló o devolvió algo inesperado: el registro queda pendiente."""


def parse_fecha(texto):
    """'2024-03-05 14:32:00' (con o sin zona horaria) -> datetime consciente.

    Fechas basura ('0000-00-00 00:00:00', 'NA', vacío) devuelven None: la
    columna queda NULL, nunca un placeholder (decisión 2026-10-24). La hora
    de cámara se interpreta en la zona del proyecto (settings.TIME_ZONE).
    """
    if not texto:
        return None
    texto = texto.strip()
    if not texto or texto.startswith("0000"):
        return None
    for formato in ("%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S"):
        try:
            valor = datetime.strptime(texto, formato)
        except ValueError:
            continue
        if timezone.is_naive(valor):
            valor = timezone.make_aware(valor, timezone.get_current_timezone())
        return valor
    return None


def extraer_fechas(ruta):
    """Corre exiftool sobre UN archivo: {etiqueta exiftool: datetime|None}.

    Lanza ExiftoolError si el comando no se puede ejecutar o falla; quien
    llama decide dejar el registro pendiente en lugar de romper la subida.
    """
    etiquetas = [etiqueta for etiqueta, _ in FUENTES_FECHA]
    comando = [
        settings.EXIFTOOL_PATH,
        "-j",
        "-d", "%Y-%m-%d %H:%M:%S%z",
        *[f"-{etiqueta}" for etiqueta in etiquetas],
        str(ruta),
    ]
    try:
        resultado = subprocess.run(
            comando,
            capture_output=True,
            timeout=TIMEOUT_EXIFTOOL,
            encoding="utf-8",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ExiftoolError(str(exc))

    if resultado.returncode != 0:
        raise ExiftoolError(resultado.stderr.strip() or "exiftool falló")
    try:
        datos = json.loads(resultado.stdout)[0]
    except (json.JSONDecodeError, IndexError) as exc:
        raise ExiftoolError(f"salida inesperada de exiftool: {exc}")

    return {etiqueta: parse_fecha(datos.get(etiqueta)) for etiqueta in etiquetas}


def registrar_metadatos(detection):
    """Extrae EXIF del archivo ya guardado y crea la fila 1:1 del registro.

    Elige captured_at por prioridad (DateTimeOriginal primero —imágenes—,
    CreateDate por defecto); las demás fuentes quedan disponibles en el
    selector del card. Ante cualquier fallo la fila nace "pendiente" para
    el trabajador (T2) y captured_at queda NULL.
    """
    try:
        fechas = extraer_fechas(detection.image.path)
        estado = "extraido"
    except ExiftoolError:
        fechas = {etiqueta: None for etiqueta in NOMBRES_COLUMNAS_FECHA}
        estado = "pendiente"

    metadata = RecordMetadata.objects.create(
        detection=detection,
        estado=estado,
        **{
            NOMBRES_COLUMNAS_FECHA[etiqueta]: valor
            for etiqueta, valor in fechas.items()
        },
    )

    for etiqueta in ("DateTimeOriginal", "CreateDate"):
        valor = metadata.fecha_de_fuente(etiqueta)
        if valor is not None:
            detection.captured_at = valor
            detection.captured_at_source = etiqueta
            detection.save()
            break

    return metadata
