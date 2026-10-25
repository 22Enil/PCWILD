#!/usr/bin/env python3
"""Trabajador MOCK (T2 Pieza 4): consulta la cola y produce predicciones
FALSAS pero deterministas — la etiqueta depende solo del id del registro,
así el mismo lote siempre produce el mismo resultado.

Sirve para verificar todo el ciclo web (cola, endpoints, predicciones)
sin gastar CPU ni necesitar los modelos reales. El trabajador REAL
(Pieza 8) tendrá esta misma forma con tus 3 YOLO adentro.

Uso (cualquier Python 3, sin dependencias):

    python scripts/trabajador_mock.py --token VALOR_DE_.ENV
    python scripts/trabajador_mock.py --token X --una-vez      # un solo trabajo y sale
    python scripts/trabajador_mock.py --token X --intervalo 10 # consulta cada 10 s
"""
import argparse
import json
import sys
import time
import urllib.error
import urllib.request

ETIQUETAS = ("persona", "canis latrans", "vacio")  # según id % 3
CONFIANZAS = {"persona": 0.91, "canis latrans": 0.87, "vacio": 0.95}
MODELO = "mock-detector"
VERSION = "demo"


def post_json(url, token, cuerpo):
    peticion = urllib.request.Request(
        url,
        data=json.dumps(cuerpo).encode("utf-8"),
        headers={
            "Authorization": f"Token {token}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(peticion, timeout=30) as respuesta:
        return json.loads(respuesta.read().decode("utf-8"))


def prediccion_mock(registro_id):
    """Predicción falsa determinista: misma id -> misma predicción."""
    etiqueta = ETIQUETAS[registro_id % len(ETIQUETAS)]
    bboxes = []
    if etiqueta != "vacio":
        x = 0.08 + (registro_id % 5) * 0.12  # posición también determinista
        bboxes = [{"x": round(x, 2), "y": 0.22, "w": 0.30, "h": 0.44}]
    return {
        "model_name": MODELO,
        "model_version": VERSION,
        "label": etiqueta,
        "confidence": CONFIANZAS[etiqueta],
        "bboxes": bboxes,
    }


def procesar_trabajo(base, token, datos, pausa):
    trabajo = datos["trabajo"]
    print(f"[trabajo {trabajo['id']}] {trabajo['estacion']}: "
          f"{len(datos['registros'])} registro(s), exif recuperados: "
          f"{datos.get('exif_recuperados', 0)}")
    resultados = []
    for registro in datos["registros"]:
        prediccion = prediccion_mock(registro["id"])
        resultados.append({"detection_id": registro["id"], **prediccion})
        print(f"  registro {registro['id']} -> {prediccion['label']} "
              f"({prediccion['confidence']:.2f})")
        time.sleep(pausa)  # "poco a poco": así se comporta el real
    cierre = post_json(
        f"{base}/api/trabajador/resultados/",
        token,
        {"job_id": trabajo["id"], "estado": "hecho", "resultados": resultados},
    )
    print(f"[trabajo {trabajo['id']}] cerrado: "
          f"{cierre['predicciones']} predicción(es) guardadas")


def main():
    parser = argparse.ArgumentParser(description="Trabajador MOCK de detección")
    parser.add_argument("--url", default="http://127.0.0.1:8002")
    parser.add_argument("--token", required=True, help="WORKER_TOKEN del .env")
    parser.add_argument("--intervalo", type=float, default=5.0,
                        help="segundos entre consultas cuando no hay trabajo")
    parser.add_argument("--pausa", type=float, default=0.5,
                        help="pausa entre registros (no sobrecargar la PC)")
    parser.add_argument("--una-vez", action="store_true",
                        help="procesa un solo trabajo y termina")
    args = parser.parse_args()

    print(f"Trabajador MOCK contra {args.url} (Ctrl+C para detener)")
    try:
        while True:
            try:
                datos = post_json(
                    f"{args.url}/api/trabajador/siguiente-trabajo/",
                    args.token, {},
                )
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
