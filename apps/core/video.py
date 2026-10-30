"""Utilidades de video (T3, acuerdos 2026-10-25).

El navegador no reproduce AVI/MKV/MOV: al subir uno se extraen los EXIF
del ORIGINAL (maquinaria T1, la base siempre respalda las fechas), se
convierte a MP4 (H.264 + faststart para reproducción web) estampando la
fecha de captura en los metadatos del archivo, y se guarda SOLO el MP4
(decisión de Enil: sin duplicar almacenamiento); el original se descarta.
MP4/WebM se guardan tal cual.
"""
import os
import subprocess

# El navegador reproduce estos sin conversión:
FORMATOS_REPRODUCIBLES = {".mp4", ".webm", ".m4v"}
# Estos necesitan copia MP4 para la web:
FORMATOS_CONVERTIBLES = {".avi", ".mkv", ".mov"}

TIMEOUT = 300  # un clip largo de cámara trampa no debe pasar de esto


def requiere_conversion(nombre_archivo):
    extension = os.path.splitext(nombre_archivo)[1].lower()
    return extension in FORMATOS_CONVERTIBLES


def convertir_a_mp4(ruta_origen, fecha_iso=None):
    """Convierte un video a MP4 web (H.264, faststart) y devuelve sus bytes.

    fecha_iso estampa creation_time para que el MP4 conserve la fecha de
    captura en sus metadatos. Devuelve None si ffmpeg falla o no existe
    (la vista decide: rechazar el registro con mensaje claro).
    """
    salida = ruta_origen + ".mp4conv.mp4"
    comando = [
        "ffmpeg", "-y", "-loglevel", "error",
        "-i", ruta_origen,
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac",
        "-movflags", "+faststart",
    ]
    if fecha_iso:
        comando += ["-metadata", f"creation_time={fecha_iso}"]
    comando += [salida]
    try:
        subprocess.run(comando, capture_output=True, timeout=TIMEOUT, check=True)
        with open(salida, "rb") as archivo:
            return archivo.read()
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        if os.path.exists(salida):
            os.remove(salida)


def es_video_valido(ruta):
    """ffprobe confirma que el archivo es un video real de verdad.

    Equivalente al Pillow.verify() de las imágenes: no basta el
    content-type que elige el cliente. Si ffprobe no existe, devuelve
    True (la extensión ya pasó la lista blanca; no bloqueamos por una
    herramienta ausente).
    """
    try:
        resultado = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=format_name",
             "-of", "default=noprint_wrappers=1:nokey=1", ruta],
            capture_output=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    return resultado.returncode == 0 and bool(resultado.stdout.strip())


def extraer_fotograma(ruta_video, segundo, ruta_salida):
    """Extrae el primer fotograma del segundo indicado como JPG.

    Para "Ver predicción" de video (T3 Pieza 5): el overlay se dibuja
    sobre el fotograma ganador, no sobre el archivo de video.
    """
    import subprocess as sp
    try:
        resultado = sp.run(
            ["ffmpeg", "-y", "-loglevel", "error",
             "-ss", str(max(0, float(segundo))), "-i", ruta_video,
             "-frames:v", "1", ruta_salida],
            capture_output=True, timeout=60, check=True,
        )
    except (OSError, sp.SubprocessError):
        return False
    return os.path.exists(ruta_salida) and os.path.getsize(ruta_salida) > 0
