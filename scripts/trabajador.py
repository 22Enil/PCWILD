#!/usr/bin/env python3
"""Trabajador REAL de detección (T2 Pieza 8) — cascada de 3 YOLO.

Corre en el env Yolov (ultralytics + torch); consulta la cola del
servidor por HTTP con el mismo contrato que el trabajador mock.
`flujo_final.ipynb` es SOLO referencia (modelos, clases y umbrales);
la forma del programa es nueva para la arquitectura web.

Cascada por registro (acuerdo 2026-10-24):
  1. vacio-objeto v12  — si "Vacio": predicción vacio y SE DETIENE.
                         si "Objeto": se registra y continúa.
  2. personas yolov8s  — clases COCO {0,1,2,3,7} (persona y vehículos,
                         que cuentan como Persona): predicción persona.
  3. especies 125ep    — coyote / dog / gray_fox (clase de mayor
                         confianza como etiqueta, todas las cajas).

Cada paso guarda su predicción (modelo+versión+etiqueta+confianza+cajas
normalizadas): la última de la cadena es la sugerencia del card.

Uso (env Yolov):
    python scripts/trabajador.py --token VALOR_DE_.ENV
    python scripts/trabajador.py --token X --una-vez
"""
import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request

# --- Configuración (todo sobreescribible por línea de comandos) --------------

RUTA_MODELO_VACIO = "C:/Users/HUAWEI/Proyects/Yolov_Proyect/temp/EmptyObject/v12_50Epoch_VacioObjeto/runs/detect/train/weights/last.pt"
RUTA_MODELO_PERSONA = "C:/Users/HUAWEI/Proyects/Yolov_Proyect/temp/v7YolovN/yolov8s.pt"
RUTA_MODELO_ESPECIES = "C:/Users/HUAWEI/Proyects/Yolov_Proyect/temp/NewCoyotPerrZorro/1-FinalVersions/125epoch/runs/detect/train/weights/last.pt"

MODELO_VACIO_ID = "vacio-objeto"
MODELO_VACIO_VER = "v12"
MODELO_PERSONA_ID = "personas-yolov8s"
MODELO_PERSONA_VER = "s"
MODELO_ESPECIES_ID = "especies"
MODELO_ESPECIES_VER = "125ep"

# Umbrales del notebook (imágenes; video llega con T3): objeto 0.3,
# persona 0.5, especies 0.65.
UMBRAL_VACIO = 0.3
UMBRAL_PERSONA = 0.5
UMBRAL_ESPECIES = 0.65
# Umbrales de VIDEO del notebook (más estrictos: más fotogramas = más
# oportunidades de falso positivo) y tope de fotogramas por clip
# (blindaje contra cámaras desconfiguradas — acuerdos T3 2026-10-25).
UMBRAL_PERSONA_VIDEO = 0.85
UMBRAL_ESPECIES_VIDEO = 0.7
TOPE_FOTOGRAMAS_CLIP = 90

# Clases COCO que cuentan como Persona (vehículos incluidos, decisión
# de Enil registrada en el acta).
CLASES_PERSONA = {0, 1, 2, 3, 7}

MODELOS = {}  # id -> YOLO cargado (lazy)


def cargar_modelos():
    from ultralytics import YOLO

    print("cargando modelos (CPU)…")
    MODELOS["vacio"] = YOLO(RUTA_MODELO_VACIO)
    MODELOS["persona"] = YOLO(RUTA_MODELO_PERSONA)
    MODELOS["especies"] = YOLO(RUTA_MODELO_ESPECIES)
    print("modelos listos")


def _cajas_normalizadas(result, cajas, etiqueta_caja):
    """xyxy de YOLO -> cajas normalizadas {x,y,w,h,label,conf} (0..1).

    Cada caja lleva SU etiqueta y confianza: "Ver predicción" las dibuja
    estilo visión por computadora (tag sobre la caja). etiqueta_caja es
    una función clase->texto (p. ej. persona para todo lo que cuenta como
    Persona, o el nombre de la clase para especies).
    """
    ancho, alto = result.orig_shape[1], result.orig_shape[0]
    salida = []
    for caja in cajas:
        x1, y1, x2, y2 = (float(v) for v in caja.xyxy[0])
        salida.append(
            {
                "x": round(x1 / ancho, 4),
                "y": round(y1 / alto, 4),
                "w": round((x2 - x1) / ancho, 4),
                "h": round((y2 - y1) / alto, 4),
                "label": etiqueta_caja(int(caja.cls)),
                "conf": round(float(caja.conf), 3),
            }
        )
    return salida


def _prediccion(result, cajas, etiqueta_caja, etiqueta, model_name, model_version):
    confianzas = [float(c.conf) for c in cajas] or [0.0]
    return {
        "model_name": model_name,
        "model_version": model_version,
        "label": etiqueta,
        "confidence": max(confianzas),
        "bboxes": _cajas_normalizadas(result, cajas, etiqueta_caja),
    }


def _etiqueta_unica(texto):
    """Caja con una sola etiqueta (persona cuenta personas y vehículos)."""
    return lambda _clase: texto


def _etiqueta_por_clase(result):
    """Caja con el nombre de SU clase (especies: coyote/dog/gray_fox)."""
    return lambda clase: result.names[clase]


def cascada(ruta_imagen, umbral_persona=None, umbral_especies=None):
    """(ver docstring original — ahora con umbrales opcionales)"""
    """Corre los 3 modelos en cascada sobre UNA imagen.

    Devuelve la lista de predicciones a registrar (vacio | objeto[+persona|
    especie]) — la última es la sugerencia. Lista vacía = sin detecciones
    (el registro queda sin sugerencia, para revisión manual).
    """
    resultado_vacio = MODELOS["vacio"].predict(ruta_imagen, conf=UMBRAL_VACIO, verbose=False)[0]
    clases_vacio = {int(c.cls) for c in resultado_vacio.boxes}

    if 0 not in clases_vacio:  # sin Objeto: ¿vacio explícito o nada?
        if 1 in clases_vacio:
            return [_prediccion(resultado_vacio, [], _etiqueta_unica("vacio"),
                                "vacio", MODELO_VACIO_ID, MODELO_VACIO_VER)]
        return []  # ni objeto ni vacio: sin detecciones confiables

    cajas_objeto = [c for c in resultado_vacio.boxes if int(c.cls) == 0]
    predicciones = [_prediccion(resultado_vacio, cajas_objeto, _etiqueta_unica("objeto"),
                                "objeto", MODELO_VACIO_ID, MODELO_VACIO_VER)]

    resultado_persona = MODELOS["persona"].predict(
        ruta_imagen, conf=umbral_persona or UMBRAL_PERSONA, verbose=False
    )[0]
    cajas_persona = [c for c in resultado_persona.boxes if int(c.cls) in CLASES_PERSONA]
    if cajas_persona:
        predicciones.append(
            _prediccion(resultado_persona, cajas_persona, _etiqueta_unica("persona"),
                        "persona", MODELO_PERSONA_ID, MODELO_PERSONA_VER)
        )
        return predicciones

    resultado_especies = MODELOS["especies"].predict(
        ruta_imagen, conf=umbral_especies or UMBRAL_ESPECIES, verbose=False
    )[0]
    if resultado_especies.boxes:
        mejor = max(resultado_especies.boxes, key=lambda c: float(c.conf))
        etiqueta = resultado_especies.names[int(mejor.cls)]
        predicciones.append(
            _prediccion(resultado_especies, resultado_especies.boxes, _etiqueta_por_clase(resultado_especies),
                        etiqueta, MODELO_ESPECIES_ID, MODELO_ESPECIES_VER)
        )
    # sin persona ni especie: la sugerencia queda como "objeto" (el
    # usuario etiqueta a mano; el mapeo no inventa)
    return predicciones


# --- T3: muestreo y análisis de video -----------------------------------------

def _ffprobe(ruta):
    """(duracion_segundos, fps) de un video, o None si ffprobe falla."""
    import subprocess as sp
    try:
        salida = sp.run(
            ["ffprobe", "-v", "error",
             "-select_streams", "v:0",
             "-show_entries", "stream=avg_frame_rate,duration",
             "-of", "default=noprint_wrappers=1:nokey=1", ruta],
            capture_output=True, timeout=30,
        ).stdout.decode().split()
    except (OSError, sp.SubprocessError):
        return None
    if len(salida) < 2:
        return None
    try:
        num, den = salida[0].split("/")
        fps = float(num) / float(den) if float(den) else 0.0
        duracion = float(salida[1])
    except (ValueError, ZeroDivisionError, IndexError):
        return None
    if fps <= 0 or duracion <= 0:
        return None
    return duracion, fps


def fotogramas_a_muestrear(duracion, fps, modo, tope=TOPE_FOTOGRAMAS_CLIP):
    """Números de fotograma a analizar según el modo (acuerdos T3).

    1s/15s/30s: el PRIMER fotograma de cada intervalo. 3s: primero,
    de en medio y último de cada segundo (idea de Enil). El tope corta
    SIEMPRE desde el inicio (el animal suele pasar al principio).
    """
    numeros = []
    paso = {"1s": 1, "15s": 15, "30s": 30}.get(modo, 1)
    segundos = int(duracion) + 1
    if modo == "3s":
        for s in range(segundos):
            primero = round(s * fps)
            numeros += [primero, primero + int(fps) // 2, round((s + 1) * fps) - 1]
    else:
        numeros = [round(s * fps) for s in range(0, segundos, paso)]
    # únicos en orden (el "último" de un segundo roza el "primero" del siguiente)
    unicos, vistos = [], set()
    for n in numeros:
        if n not in vistos and n < round(duracion * fps):
            vistos.add(n)
            unicos.append(n)
    return unicos[:tope]


def extraer_fotogramas(ruta_video, numeros, carpeta):
    """Extrae EXACTOS números de fotograma como JPGs numerados.

    Devuelve la lista de rutas esperadas (en el orden de `numeros`).
    """
    import subprocess as sp
    expresion = "+".join(f"eq(n\\,{n})" for n in numeros)
    salida = os.path.join(carpeta, "f_%05d.jpg")
    resultado = sp.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", ruta_video,
         "-vf", f"select='{expresion}'", "-vsync", "vfr",
         "-frames:v", str(len(numeros)), salida],
        capture_output=True, timeout=600,
    )
    if resultado.returncode != 0:
        return []
    return [os.path.join(carpeta, f"f_{i:05d}.jpg") for i in range(1, len(numeros) + 1)]


def procesar_video(ruta_video, modo, tempdir):
    """Cascada por fotograma + agregado del clip (T3).

    Gana la detección de mayor confianza entre los finales de cada
    fotograma (se prefieren persona/especie sobre "objeto"). Guarda el
    DETALLE por fotograma (solo los que tuvieron detecciones) para poder
    re-agregar sin re-analizar (acuerdo 2026-10-25).
    """
    datos = _ffprobe(ruta_video)
    if datos is None:
        return []
    duracion, fps = datos
    numeros = fotogramas_a_muestrear(duracion, fps, modo)
    if not numeros:
        return []
    rutas = extraer_fotogramas(ruta_video, numeros, tempdir)

    finales = []       # (conf, prediccion_dict, seg)
    fotogramas_detalle = []
    for numero, ruta_f in zip(numeros, rutas):
        if not os.path.exists(ruta_f):
            continue
        seg = int(numero // max(fps, 1))
        predicciones = cascada(
            ruta_f, umbral_persona=UMBRAL_PERSONA_VIDEO,
            umbral_especies=UMBRAL_ESPECIES_VIDEO,
        )
        if not predicciones:
            continue
        final = predicciones[-1]  # persona/especie/vacio/objeto del fotograma
        if final["label"] != "vacio":
            finales.append((final["confidence"], final, seg))
            fotogramas_detalle.append({"seg": seg, "detecciones": final["bboxes"]})

    if not finales:
        return []  # nada en ningún fotograma: sin sugerencia (revisión manual)

    finas = [t for t in finales if t[1]["label"] != "objeto"] or finales
    _, mejor, _ = max(finas, key=lambda t: t[0])
    clip = dict(mejor)
    clip["detalle"] = {"modo": modo, "fotogramas": fotogramas_detalle}
    return [clip]


# --- Ajuste 3 (pieza 2): video anotado bajo demanda ----------------------------
# Modo de VISUALIZACIÓN aparte (acta: no se toca ni combina la detección
# muestreada): el usuario pide ver su video etiquetado y el trabajador
# dibuja recuadros y etiquetas. DENSIDAD (acuerdo 2026-11-19, tras el
# bautismo de fuego real): analizar hasta 10 fotogramas por segundo de
# video con tope total por clip — el recuadro se mantiene entre análisis
# (0.1 s a plena densidad: imperceptible) y la PC no sufre.

FPS_ANALISIS_ANOTADO = 10
TOPE_FOTOGRAMAS_ANOTADO = 150


def fotogramas_densos(total_fotogramas, fps, por_segundo=FPS_ANALISIS_ANOTADO,
                      tope=TOPE_FOTOGRAMAS_ANOTADO):
    """Números de fotograma a ANALIZAR en el render denso: uniformemente
    repartidos (incluye el primero y el último), hasta por_segundo por
    cada segundo de video y nunca más de tope en total."""
    import math
    if total_fotogramas <= 0:
        return []
    segundos = total_fotogramas / max(fps, 1.0)
    cantidad = max(1, min(math.ceil(segundos * por_segundo), tope, total_fotogramas))
    return sorted({round(i * (total_fotogramas - 1) / max(cantidad - 1, 1))
                   for i in range(cantidad)})


def _clasificador_denso():
    """ clasificar(frame_bgr) -> [(etiqueta, conf, x1, y1, x2, y2), ...]

    Corre la cascada sobre el fotograma (umbrales de video) y devuelve
    las cajas del resultado FINAL en píxeles, listas para dibujar.
    """
    def clasificar(frame):
        predicciones = cascada(
            frame, umbral_persona=UMBRAL_PERSONA_VIDEO,
            umbral_especies=UMBRAL_ESPECIES_VIDEO,
        )
        if not predicciones:
            return []
        alto, ancho = frame.shape[:2]
        cajas = []
        for caja in predicciones[-1]["bboxes"]:
            x, y, w, h = caja["x"], caja["y"], caja["w"], caja["h"]
            cajas.append((
                caja.get("label", ""), float(caja.get("conf", 0)),
                int(x * ancho), int(y * alto),
                int((x + w) * ancho), int((y + h) * alto),
            ))
        return cajas
    return clasificar


def renderizar_video_anotado(ruta_video, ruta_salida, clasificar):
    """Re-renderiza el video dibujando recuadros y etiquetas.

    Densidad (acuerdo 2026-11-19): se ANALIZAN hasta 10 fotogramas por
    segundo (tope 150 por clip, uniformes) y entre análisis se mantiene
    el último recuadro — a plena densidad la caja se refresca cada 0.1 s
    (imperceptible) con una fracción del costo. TODOS los fotogramas se
    escriben. Devuelve (fotogramas, segundos, analizados) o None.

    La salida se escribe con mp4v y se transcodifica a H.264 con ffmpeg
    (reproducible en navegador). Sin audio (nota del acta).
    """
    import cv2
    import subprocess as sp

    captura = cv2.VideoCapture(ruta_video)
    if not captura.isOpened():
        return None
    fps = captura.get(cv2.CAP_PROP_FPS) or 25.0
    ancho = int(captura.get(cv2.CAP_PROP_FRAME_WIDTH)) or 640
    alto = int(captura.get(cv2.CAP_PROP_FRAME_HEIGHT)) or 480
    total_estimado = int(captura.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    a_analizar = set(fotogramas_densos(total_estimado, fps))

    temporal = ruta_salida + ".mp4v.mp4"
    escritor = cv2.VideoWriter(
        temporal, cv2.VideoWriter_fourcc(*"mp4v"), fps, (ancho, alto)
    )
    if not escritor.isOpened():
        captura.release()
        return None

    def _dibujar(frame, cajas):
        for etiqueta, conf, x1, y1, x2, y2 in cajas:
            cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 255), 2)
            texto = f"{etiqueta} {conf:.0%}"
            base_y = max(14, y1 - 6)
            cv2.putText(frame, texto, (x1, base_y),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 0), 3)
            cv2.putText(frame, texto, (x1, base_y),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 1)

    n = 0
    cajas_actuales = []
    try:
        while True:
            ok, frame = captura.read()
            if not ok:
                break
            if n in a_analizar:
                cajas_actuales = clasificar(frame)
            _dibujar(frame, cajas_actuales)
            escritor.write(frame)
            n += 1
    finally:
        captura.release()
        escritor.release()

    if n == 0:
        if os.path.exists(temporal):
            os.remove(temporal)
        return None

    transcodificado = sp.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", temporal,
         "-c:v", "libx264", "-preset", "fast", "-crf", "23",
         "-movflags", "+faststart", ruta_salida],
        capture_output=True, timeout=3600,
    )
    if os.path.exists(temporal):
        os.remove(temporal)
    if transcodificado.returncode != 0:
        return None
    return n, n / max(fps, 1.0), len([i for i in a_analizar if i < n])


def procesar_video_anotado(base, token, datos):
    """Trabajo tipo video_anotado: descarga el ORIGINAL, lo re-renderiza
    denso y deja la copia en la ruta que el servidor indicó."""
    trabajo = datos["trabajo"]
    registro = datos["registros"][0]
    destino = trabajo["destino"]
    print(f"[trabajo {trabajo['id']}] video anotado del registro {registro['id']}")

    ruta_temp = None
    try:
        contenido = descargar(base + registro["url"])
        descriptor, ruta_temp = tempfile.mkstemp(suffix=".mp4")
        with os.fdopen(descriptor, "wb") as archivo:
            archivo.write(contenido)

        os.makedirs(os.path.dirname(destino), exist_ok=True)
        resultado = renderizar_video_anotado(ruta_temp, destino, _clasificador_denso())
        if resultado is None:
            raise RuntimeError("no se pudo renderizar el video (¿codec?)")
        fotogramas, segundos, analizados = resultado
        post_json(f"{base}/api/trabajador/video-anotado/", token, {
            "job_id": trabajo["id"], "ok": True, "ruta": destino,
            "fotogramas": fotogramas, "analizados": analizados,
            "segundos": round(segundos, 1),
        })
        print(f"  copia anotada lista: {fotogramas} fotogramas "
              f"({analizados} analizados, {segundos:.0f}s)")
    except Exception as error:
        try:
            post_json(f"{base}/api/trabajador/video-anotado/", token, {
                "job_id": trabajo["id"], "ok": False, "error": str(error)[:300],
            })
        except Exception:
            pass
        print(f"  FALLÓ: {error}")
    finally:
        if ruta_temp and os.path.exists(ruta_temp):
            os.remove(ruta_temp)


# --- Cliente de la cola (mismo contrato que el mock) --------------------------

def post_json(url, token, cuerpo):
    peticion = urllib.request.Request(
        url,
        data=json.dumps(cuerpo).encode("utf-8"),
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(peticion, timeout=30) as respuesta:
        return json.loads(respuesta.read().decode("utf-8"))


def descargar(url):
    with urllib.request.urlopen(url, timeout=30) as respuesta:
        return respuesta.read()


EXTENSIONES_VIDEO = (".mp4", ".webm", ".m4v")


def procesar_trabajo(base, token, datos, pausa):
    trabajo = datos["trabajo"]
    modo_video = trabajo.get("video_muestreo", "1s")
    print(f"[trabajo {trabajo['id']}] {trabajo['estacion']}: "
          f"{len(datos['registros'])} registro(s), muestreo de video: {modo_video}, "
          f"exif recuperados: {datos.get('exif_recuperados', 0)}")

    url_registro = f"{base}/api/trabajador/registro/"
    entregadas = 0
    for registro in datos["registros"]:
        ruta_temp = None
        try:
            contenido = descargar(base + registro["url"])
            es_video = registro["url"].lower().endswith(EXTENSIONES_VIDEO)
            sufijo = ".mp4" if es_video else ".jpg"
            descriptor, ruta_temp = tempfile.mkstemp(suffix=sufijo)
            with os.fdopen(descriptor, "wb") as archivo:
                archivo.write(contenido)

            if es_video:
                carpeta_frames = tempfile.mkdtemp(prefix="frames_")
                try:
                    predicciones = procesar_video(ruta_temp, modo_video, carpeta_frames)
                finally:
                    import shutil
                    shutil.rmtree(carpeta_frames, ignore_errors=True)
            else:
                predicciones = cascada(ruta_temp)

            resultados = [{"detection_id": registro["id"], **p} for p in predicciones]
            post_json(url_registro, token, {
                "job_id": trabajo["id"], "detection_id": registro["id"],
                "ok": True, "resultados": resultados,
            })
            entregadas += len(resultados)
            resumen = ", ".join(p["label"] for p in predicciones) or "sin detecciones"
            print(f"  registro {registro['id']} -> {resumen}")
        except Exception as error:  # un registro no tumba el trabajo:
            # se salta, se reporta con motivo y sigue el siguiente
            try:
                post_json(url_registro, token, {
                    "job_id": trabajo["id"], "detection_id": registro["id"],
                    "ok": False, "error": str(error)[:300],
                })
            except Exception:
                pass
            print(f"  registro {registro['id']} FALLÓ: {error}")
        finally:
            if ruta_temp and os.path.exists(ruta_temp):
                os.remove(ruta_temp)
        time.sleep(pausa)  # "poco a poco": no sobrecargar la PC

    cierre = post_json(
        f"{base}/api/trabajador/resultados/",
        token,
        {"job_id": trabajo["id"], "estado": "hecho", "resultados": []},
    )
    print(f"[trabajo {trabajo['id']}] cerrado: {entregadas} predicción(es) guardadas")


def main():
    parser = argparse.ArgumentParser(description="Trabajador de detección (cascada 3 YOLO)")
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--token", required=True)
    parser.add_argument("--intervalo", type=float, default=5.0)
    parser.add_argument("--pausa", type=float, default=1.0,
                        help="pausa entre registros (no sobrecargar la PC)")
    parser.add_argument("--una-vez", action="store_true")
    parser.add_argument("--auto", action="store_true",
                        help="procesa lo pendiente y TERMINA al encontrar la cola vacía")
    args = parser.parse_args()

    cargar_modelos()
    print(f"trabajador contra {args.url} (Ctrl+C para detener)")
    try:
        while True:
            try:
                datos = post_json(f"{args.url}/api/trabajador/siguiente-trabajo/", args.token, {})
            except urllib.error.HTTPError as error:
                if error.code == 403:
                    print("403: token inválido (revisa WORKER_TOKEN en .env)")
                    sys.exit(1)
                print(f"HTTP {error.code}, reintentando…")
                time.sleep(args.intervalo)
                continue
            except urllib.error.URLError:
                print("servidor no disponible, reintentando…")
                time.sleep(args.intervalo)
                continue

            if datos.get("trabajo") is None:
                if args.una_vez or args.auto:
                    print("sin trabajos pendientes")
                    return
                time.sleep(args.intervalo)
                continue

            if datos["trabajo"].get("tipo") == "video_anotado":
                procesar_video_anotado(args.url, args.token, datos)
            else:
                procesar_trabajo(args.url, args.token, datos, args.pausa)
            if args.una_vez:
                return
    except KeyboardInterrupt:
        print("\ntrabajador detenido")


if __name__ == "__main__":
    main()
