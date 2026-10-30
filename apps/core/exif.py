"""Extracción de fechas EXIF con exiftool (T1, decisión 2026-10-24).

exiftool corre en el servidor al subir cada archivo (milisegundos por
archivo). Si la extracción falla —exiftool ausente, archivo dañado,
timeout— el registro queda "pendiente" y el trabajador (T2) lo completará:
la subida nunca se bloquea por los metadatos.
"""
import json
import re
import subprocess
from datetime import datetime

from django.conf import settings
from django.utils import timezone

from .models import (
    FUENTES_FECHA,
    NOMBRES_COLUMNAS_FECHA,
    RecordMetadata,
    corte_para_captura,
)

TIMEOUT_EXIFTOOL = 15  # segundos por archivo

# Subsegundos finales ("...14:30:00.123") y zona Zulu normalizada a +00:00
_SUBSEGUNDOS = re.compile(r"\.\d+$")


class ExiftoolError(Exception):
    """exiftool falló o devolvió algo inesperado: el registro queda pendiente."""


def parse_fecha(texto):
    """Valor de fecha exiftool (raw) -> datetime consciente, o None si es basura.

    Se lee SIN -d: las fechas EXIF de cámara llegan naive ("2024:03:05 14:30:00")
    y se interpretan en la zona del estudio (settings.TIME_ZONE) — nunca en la
    zona de la máquina, que exiftool inyectaría con -d %z desplazando la hora.
    Las que traen offset propio ("...14:30:00-06:00", fechas de archivo) lo
    conservan. Basura ('0000:00:00', 'NA') devuelve None: columna NULL,
    nunca un placeholder (decisión 2026-10-24).
    """
    if not texto:
        return None
    texto = _SUBSEGUNDOS.sub("", texto.strip())
    if not texto or texto.startswith("0000"):
        return None
    for formato in (
        "%Y:%m:%d %H:%M:%S%z", "%Y:%m:%d %H:%M:%S",
        "%Y-%m-%d %H:%M:%S%z", "%Y-%m-%d %H:%M:%S",
    ):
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


def reintentar_metadatos(detection):
    """Segunda oportunidad de extracción EXIF para un registro (T2).

    Se llama cuando el trabajador toma un trabajo: si la extracción de
    la subida falló (fila pendiente o ausente), se reintenta aquí —
    milisegundos en el servidor, el trabajador no se entera. Elige
    captured_at SOLO si aún es NULL: jamás pisa una fuente que el
    usuario eligió a mano. Devuelve la fila (sigue pendiente si falla).
    """
    if not detection.image:
        return detection.meta  # sin archivo no hay nada que extraer
    try:
        fechas = extraer_fechas(detection.image.path)
    except ExiftoolError:
        return detection.meta

    campos = {NOMBRES_COLUMNAS_FECHA[etiqueta]: valor for etiqueta, valor in fechas.items()}
    metadata, _ = RecordMetadata.objects.update_or_create(
        detection=detection, defaults={**campos, "estado": "extraido"}
    )

    if detection.captured_at is None:
        for etiqueta in ("DateTimeOriginal", "CreateDate"):
            valor = metadata.fecha_de_fuente(etiqueta)
            if valor is not None:
                detection.captured_at = valor
                detection.captured_at_source = etiqueta
                break
        # La fecha recuperada puede meter el registro a un corte
        detection.corte = corte_para_captura(detection.station, detection.captured_at)
        detection.save()

    return metadata
