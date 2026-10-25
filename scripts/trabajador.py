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


def cascada(ruta_imagen):
    """Corre los 3 modelos en cascada sobre UNA imagen.

    Devuelve la lista de predicciones a registrar (vacio | objeto[+persona|
    especie]) — la última es la sugerencia. Lista vacía = sin detecciones
    (el registro queda sin sugerencia, para revisión manual).
    """
    resultado_vacio = MODELOS["vacio"].predict(ruta_imagen, conf=UMBRAL_VACIO, verbose=False)[0]
    clases_vacio = {int(c.cls) for c in resultado_vacio.boxes}

    if 0 not in clases_vacio:  # sin Objeto: ¿vacio explícito o nada?
        if 1 in clases_vacio:
            return [_prediccion(resultado_vacio, [], "vacio", MODELO_VACIO_ID, MODELO_VACIO_VER)]
        return []  # ni objeto ni vacio: sin detecciones confiables

    cajas_objeto = [c for c in resultado_vacio.boxes if int(c.cls) == 0]
    predicciones = [_prediccion(resultado_vacio, cajas_objeto, _etiqueta_unica("objeto"),
                                "objeto", MODELO_VACIO_ID, MODELO_VACIO_VER)]

    resultado_persona = MODELOS["persona"].predict(ruta_imagen, conf=UMBRAL_PERSONA, verbose=False)[0]
    cajas_persona = [c for c in resultado_persona.boxes if int(c.cls) in CLASES_PERSONA]
    if cajas_persona:
        predicciones.append(
            _prediccion(resultado_persona, cajas_persona, _etiqueta_unica("persona"),
                        "persona", MODELO_PERSONA_ID, MODELO_PERSONA_VER)
        )
        return predicciones

    resultado_especies = MODELOS["especies"].predict(ruta_imagen, conf=UMBRAL_ESPECIES, verbose=False)[0]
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


def procesar_trabajo(base, token, datos, pausa):
    trabajo = datos["trabajo"]
    print(f"[trabajo {trabajo['id']}] {trabajo['estacion']}: "
          f"{len(datos['registros'])} registro(s), exif recuperados: "
          f"{datos.get('exif_recuperados', 0)}")

    resultados = []
    for registro in datos["registros"]:
        ruta_temp = None
        try:
            contenido = descargar(base + registro["url"])
            descriptor, ruta_temp = tempfile.mkstemp(suffix=".jpg")
            with os.fdopen(descriptor, "wb") as archivo:
                archivo.write(contenido)
            predicciones = cascada(ruta_temp)
            for prediccion in predicciones:
                resultados.append({"detection_id": registro["id"], **prediccion})
            resumen = ", ".join(p["label"] for p in predicciones) or "sin detecciones"
            print(f"  registro {registro['id']} -> {resumen}")
        except Exception as error:  # un registro no tumba el trabajo
            print(f"  registro {registro['id']} ERROR: {error}")
        finally:
            if ruta_temp and os.path.exists(ruta_temp):
                os.remove(ruta_temp)
        time.sleep(pausa)  # "poco a poco": no sobrecargar la PC

    cierre = post_json(
        f"{base}/api/trabajador/resultados/",
        token,
        {"job_id": trabajo["id"], "estado": "hecho", "resultados": resultados},
    )
    print(f"[trabajo {trabajo['id']}] cerrado: {cierre['predicciones']} predicción(es)")


def main():
    parser = argparse.ArgumentParser(description="Trabajador de detección (cascada 3 YOLO)")
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--token", required=True)
    parser.add_argument("--intervalo", type=float, default=5.0)
    parser.add_argument("--pausa", type=float, default=1.0,
                        help="pausa entre registros (no sobrecargar la PC)")
    parser.add_argument("--una-vez", action="store_true")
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
                if args.una_vez:
                    print("sin trabajos pendientes")
                    return
                time.sleep(args.intervalo)
                continue

            procesar_trabajo(args.url, args.token, datos, args.pausa)
            if args.una_vez:
                return
    except KeyboardInterrupt:
        print("\ntrabajador detenido")


if __name__ == "__main__":
    main()
