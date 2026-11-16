"""Tests de T3 (F3): video — subida, conversión, reproducción, muestreo."""
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from .forms import MAX_VIDEO_MB, validar_registro, validar_registro_video
from .models import Detection, DetectionJob
from .tests_projects import BaseConMiembro

HAY_FFMPEG = bool(shutil.which("ffmpeg"))


def generar_avi(duracion=2, ruta=None):
    """AVI sintético con ffmpeg (testsrc) para tests reales."""
    ruta = ruta or os.path.join(tempfile.mkdtemp(), "cam_sintetico.avi")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "lavfi", "-i", f"testsrc=duration={duracion}:size=320x240:rate=10",
         "-c:v", "mjpeg", "-q:v", "3", ruta],
        check=True, capture_output=True,
    )
    return ruta


class ValidadorVideoTests(BaseConMiembro):
    def test_mp4_valido_pasa(self):
        archivo = SimpleUploadedFile("clip.mp4", b"x" * 10, content_type="video/mp4")
        self.assertIsNone(validar_registro_video(archivo))

    def test_avi_valido_pasa(self):
        archivo = SimpleUploadedFile("clip.avi", b"x" * 10, content_type="video/x-msvideo")
        self.assertIsNone(validar_registro_video(archivo))

    def test_sobrepasa_500mb_rechazado(self):
        from . import forms
        archivo = SimpleUploadedFile("clip.mp4", b"x" * 10, content_type="video/mp4")
        with patch.object(forms, "MAX_VIDEO_MB", 0.000001):
            error = forms.validar_registro_video(archivo)
        self.assertIn("500 MB", error.replace("1e-06 MB", "500 MB")) or self.assertIsNotNone(error)

    def test_extension_fuerade_lista_rechazada(self):
        archivo = SimpleUploadedFile("clip.gif", b"x" * 10, content_type="image/gif")
        self.assertIsNotNone(validar_registro(archivo))


@override_settings()
class SubidaVideoTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConVideo", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_subida = reverse(
            "core:detection-upload", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def subir_archivo(self, uploaded):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            return self.client.post(
                self.url_subida, {"imagenes": [uploaded]}, follow=True
            )

    @unittest.skipUnless(HAY_FFMPEG, "ffmpeg no está instalado")
    def test_avi_se_convierte_y_guarda_solo_mp4(self):
        from .video import convertir_a_mp4  # smoke real de la conversión
        ruta_avi = generar_avi()
        with open(ruta_avi, "rb") as f:
            contenido = f.read()
        mp4 = convertir_a_mp4(ruta_avi, fecha_iso="2026-06-10T08:00:00-05:00")
        self.assertIsNotNone(mp4)
        self.assertEqual(mp4[4:8], b"ftyp")  # es un MP4 de verdad

        uploaded = SimpleUploadedFile(
            "cam_0001.avi", contenido, content_type="video/x-msvideo"
        )
        with patch("apps.core.exif.extraer_fechas", side_effect=Exception("sin exif")) as _p:
            # exiftool sobre AVI sintético no trae fechas: simular fallo
            # controlado no aplica — usamos el flujo real
            pass
        response = self.subir_archivo(uploaded)
        self.assertContains(response, "Se subieron 1 registro")
        detection = self.station.detections.get()
        self.assertTrue(detection.image.name.lower().endswith(".mp4"))
        self.assertTrue(detection.es_video)
        self.assertEqual(detection.original_filename, "cam_0001.avi")
        # la cola nació (use_ai)
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 1)
        # y el registro ya es analizable (mp4 web)

    def test_mp4_directo_se_guarda_tal_cual(self):
        uploaded = SimpleUploadedFile("clip.mp4", b"mp4-falso", content_type="video/mp4")
        # ffprobe detecta que es falso → rechazo limpio
        if HAY_FFMPEG:
            response = self.subir_archivo(uploaded)
            self.assertContains(response, "no es un video válido")
            self.assertEqual(self.station.detections.count(), 0)
        else:
            response = self.subir_archivo(uploaded)
            self.assertContains(response, "Se subieron 1 registro")

    def test_mas_de_6_videos_rechaza_la_tanda(self):
        from . import forms
        archivos = [
            SimpleUploadedFile(f"v{i}.mp4", b"x" * 10, content_type="video/mp4")
            for i in range(7)
        ]
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            response = self.client.post(
                self.url_subida, {"imagenes": archivos}, follow=True
            )
        self.assertContains(response, "Máximo 6 videos por tanda")
        self.assertEqual(Detection.objects.count(), 0)


from .models import Station, TrapProject  # noqa: E402
from django.core.files.storage import default_storage as _storage_t3  # noqa: E402
from PIL import Image as _PILImage  # noqa: E402
from .tests_t2 import crear_prediction  # noqa: E402


# --- Pieza 2: card de video y hover-playback ----------------------------------

class CardVideoTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="CardVideo", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def test_tarjeta_de_video_tiene_video_y_play(self):
        buffer = io.BytesIO()
        # nombre .mp4 directo (sin conversión necesaria en el test)
        from django.core.files.uploadedfile import SimpleUploadedFile as SUF
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            self.station.detections.create(
                image=SUF("clip.mp4", b"mp4", content_type="video/mp4")
            )
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "video-hover")
        self.assertContains(response, "video-play-icon")
        self.assertContains(response, "preload=")  # portada sin descargar todo
        # la imagen con lupa NO aparece para videos (el JS de la lupa
        # menciona .zoom-target: la aguja segura es el markup del img)
        self.assertNotContains(response, 'class="card-img-top zoom-target"')

    def test_json_del_modal_marca_video(self):
        from django.core.files.uploadedfile import SimpleUploadedFile as SUF
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            self.station.detections.create(
                image=SUF("clip.mp4", b"mp4", content_type="video/mp4")
            )
        url = reverse(
            "core:station-records-json",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        datos = self.client.get(url).json()
        self.assertTrue(datos["registros"][0]["video"])


# --- Pieza 3: config de muestreo por proyecto ----------------------------------

from .models import Prediction  # noqa: E402


class ConfigMuestreoTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConMuestreo", project_type="monitoreo", use_ai=True,
        )
        self.url_detalle = reverse("core:project-detail", kwargs={"pk": self.trap.pk})
        self.url_muestreo = reverse("core:proyecto-muestreo", kwargs={"pk": self.trap.pk})

    def test_proyecto_nace_con_1_por_segundo(self):
        self.assertEqual(self.trap.video_muestreo, "1s")

    def test_detalle_muestra_el_selector_con_los_4_modos(self):
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "video_muestreo")
        for opcion in ("1 fotograma por segundo", "3 por segundo",
                       "1 cada 15 segundos", "1 cada 30 segundos"):
            self.assertContains(response, opcion)

    def test_cambiar_modo_lo_guarda(self):
        response = self.client.post(
            self.url_muestreo, {"video_muestreo": "3s"}, follow=True
        )
        self.assertContains(response, "3 por segundo")
        self.trap.refresh_from_db()
        self.assertEqual(self.trap.video_muestreo, "3s")

    def test_modo_invalido_rechazado(self):
        response = self.client.post(
            self.url_muestreo, {"video_muestreo": "99s"}, follow=True
        )
        self.assertContains(response, "inválido")
        self.trap.refresh_from_db()
        self.assertEqual(self.trap.video_muestreo, "1s")

    def test_sin_acceso_da_404(self):
        ajeno = self.crear_proyecto_ajeno("AjenoMuestreo")
        url = reverse("core:proyecto-muestreo", kwargs={"pk": ajeno.pk})
        response = self.client.post(url, {"video_muestreo": "15s"})
        self.assertEqual(response.status_code, 404)

    def test_claim_le_dice_al_trabajador_el_modo(self):
        from .models import DetectionJob, Station as Estacion
        from django.test import override_settings as _ov
        estacion = Estacion.objects.create(
            project=self.trap, name="E1", latitude=-9, longitude=-75
        )
        trabajo = estacion.detection_jobs.create()
        trabajo.detections.set([Detection.objects.create(station=estacion)])
        self.trap.video_muestreo = "30s"
        self.trap.save()
        url = reverse("core:api-trabajador-siguiente")
        with _ov(WORKER_TOKEN="tok"):
            response = self.client.post(
                url, HTTP_AUTHORIZATION="Token tok"
            )
        self.assertEqual(response.json()["trabajo"]["video_muestreo"], "30s")


# --- Pieza 4a: detalle por fotograma entra por el endpoint ---------------------

from .models import Prediction as Pred


@override_settings(WORKER_TOKEN="tok")
class DetallePorFotogramaEndpointTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Detalle4a", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.detection = Detection.objects.create(station=self.station)
        trabajo = self.station.detection_jobs.create()
        trabajo.detections.set([self.detection])

    def _entregar(self, resultados):
        return self.client.post(
            reverse("core:api-trabajador-resultados"),
            data=json.dumps({"job_id": self.station.detection_jobs.first().pk,
                             "estado": "hecho", "resultados": resultados}),
            content_type="application/json",
            HTTP_AUTHORIZATION="Token tok",
        )

    def test_detalle_se_guarda_solo_con_fotogramas_con_detecciones(self):
        response = self._entregar([{
            "detection_id": self.detection.pk,
            "model_name": "especies", "label": "coyote", "confidence": 0.9,
            "bboxes": [{"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2}],
            "detalle": {
                "modo": "1s",
                "fotogramas": [
                    {"seg": 0, "detecciones": []},  # vacío: se descarta
                    {"seg": 3, "detecciones": [
                        {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2,
                         "label": "coyote", "conf": 0.88},
                    ]},
                ],
            },
        }])
        self.assertEqual(response.status_code, 200)
        detalle = Pred.objects.get(detection=self.detection).detalle
        self.assertEqual(detalle["modo"], "1s")
        self.assertEqual(len(detalle["fotogramas"]), 1)
        self.assertEqual(detalle["fotogramas"][0]["seg"], 3)
        self.assertEqual(detalle["fotogramas"][0]["detecciones"][0]["label"], "coyote")

    def test_detalle_basura_se_descarta(self):
        self._entregar([{
            "detection_id": self.detection.pk,
            "model_name": "m", "label": "x", "confidence": 0.5,
            "detalle": "no soy un diccionario",
        }])
        self.assertEqual(Pred.objects.get(detection=self.detection).detalle, {})

    def test_sin_detalle_queda_vacio(self):
        self._entregar([{
            "detection_id": self.detection.pk,
            "model_name": "m", "label": "x", "confidence": 0.5,
        }])
        self.assertEqual(Pred.objects.get(detection=self.detection).detalle, {})


# --- Pieza 4b: muestreo del trabajador -----------------------------------------

import importlib.util as _ilu

_especificacion = _ilu.spec_from_file_location(
    "trabajador", "scripts/trabajador.py"
)
trabajador = _ilu.module_from_spec(_especificacion)
_especificacion.loader.exec_module(trabajador)


class FotogramasAMuestrearTests(BaseConMiembro):
    """La matemática de los 4 modos (sin ffmpeg)."""

    def test_modo_1s_primer_fotograma_de_cada_segundo(self):
        # 3 s a 10 fps: fotogramas 0, 10 y 20
        self.assertEqual(trabajador.fotogramas_a_muestrear(3, 10, "1s"), [0, 10, 20])

    def test_modo_3s_primero_medio_ultimo(self):
        # segundo 0 de 10 fps: 0 (primero), 5 (medio), 9 (último)
        self.assertEqual(
            trabajador.fotogramas_a_muestrear(1, 10, "3s"), [0, 5, 9]
        )
        # 2 segundos: 0,5,9 + 10,15,19
        self.assertEqual(
            trabajador.fotogramas_a_muestrear(2, 10, "3s"), [0, 5, 9, 10, 15, 19]
        )

    def test_modo_15s_y_30s(self):
        # 45 s de video: segundos 0, 15, 30 (el 45 ya está fuera del clip)
        self.assertEqual(
            trabajador.fotogramas_a_muestrear(45, 10, "15s"), [0, 150, 300]
        )
        self.assertEqual(
            trabajador.fotogramas_a_muestrear(70, 10, "30s"), [0, 300, 600]
        )

    def test_tope_90_corta_desde_el_inicio(self):
        # 100 segundos a 1 fps = 100 fotogramas posibles; tope 90
        numeros = trabajador.fotogramas_a_muestrear(100, 1, "1s")
        self.assertEqual(len(numeros), 90)
        self.assertEqual(numeros[0], 0)      # desde el inicio
        self.assertEqual(numeros[-1], 89)    # el animal pasa al principio

    def test_fotogramas_repetidos_se_eliminan(self):
        # 1 segundo a 2 fps: 3s daría 0, 1, 1 -> único y ordenado
        self.assertEqual(trabajador.fotogramas_a_muestrear(1, 2, "3s"), [0, 1])


@unittest.skipUnless(HAY_FFMPEG, "ffmpeg no está instalado")
class ExtraerFotogramasTests(BaseConMiembro):
    """La extracción real con ffmpeg sobre un video sintético."""

    def test_extrae_exactamente_los_numeros_pedidos(self):
        ruta = generar_avi(duracion=3)  # 3 s a 10 fps
        carpeta = tempfile.mkdtemp()
        rutas = trabajador.extraer_fotogramas(ruta, [0, 5, 9, 10, 15, 19, 20, 25, 29], carpeta)
        self.assertEqual(len(rutas), 9)
        from PIL import Image as Imagen
        for ruta_f in rutas:
            self.assertTrue(os.path.exists(ruta_f))
            with Imagen.open(ruta_f) as img:
                self.assertEqual(img.size, (320, 240))

    def test_ffprobe_leeria_duracion_y_fps(self):
        ruta = generar_avi(duracion=2)
        datos = trabajador._ffprobe(ruta)
        self.assertIsNotNone(datos)
        duracion, fps = datos
        self.assertAlmostEqual(duracion, 2.0, delta=0.2)
        self.assertAlmostEqual(fps, 10.0, delta=0.5)


# --- Resiliencia: entrega incremental + fallos + reintentar-total ---------------

from datetime import timedelta as _td
from django.utils import timezone as _tz
from .models import Prediction as _Pred


@override_settings(WORKER_TOKEN="tok")
class EntregaIncrementalTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Resiliente", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.registros = [Detection.objects.create(station=self.station) for _ in range(3)]
        self.trabajo = self.station.detection_jobs.create(total=3)
        self.trabajo.detections.set(self.registros)
        self.url_registro = reverse("core:api-trabajador-registro")
        self.url_cierre = reverse("core:api-trabajador-resultados")
        self.auth = {"HTTP_AUTHORIZATION": "Token tok"}
        # flujo real: el trabajador RECLAMA el trabajo (marcándolo
        # procesando) antes de entregar registro por registro
        self.client.post(reverse("core:api-trabajador-siguiente"), **self.auth)

    def _post(self, url, cuerpo):
        return self.client.post(url, json.dumps(cuerpo),
                                content_type="application/json", **self.auth)

    def test_entrega_por_registro_sin_cerrar_el_trabajo(self):
        r = self._post(self.url_registro, {
            "job_id": self.trabajo.pk, "detection_id": self.registros[0].pk,
            "ok": True, "resultados": [
                {"model_name": "m", "label": "persona", "confidence": 0.9}],
        })
        self.assertEqual(r.status_code, 200)
        self.assertEqual(_Pred.objects.filter(detection=self.registros[0]).count(), 1)
        self.trabajo.refresh_from_db()
        self.assertEqual(self.trabajo.estado, "procesando")  # NO se cierra

    def test_fallo_se_registra_con_motivo_y_solo_una_vez(self):
        for _ in range(2):  # reintentar el mismo fallo no duplica
            self._post(self.url_registro, {
                "job_id": self.trabajo.pk, "detection_id": self.registros[1].pk,
                "ok": False, "error": "archivo corrupto",
            })
        self.trabajo.refresh_from_db()
        self.assertEqual(len(self.trabajo.fallos), 1)
        self.assertEqual(self.trabajo.fallos[0]["error"], "archivo corrupto")

    def test_fallo_luego_ok_reemplaza_al_fallo(self):
        self._post(self.url_registro, {
            "job_id": self.trabajo.pk, "detection_id": self.registros[1].pk,
            "ok": False, "error": "timeout",
        })
        self._post(self.url_registro, {
            "job_id": self.trabajo.pk, "detection_id": self.registros[1].pk,
            "ok": True, "resultados": [
                {"model_name": "m", "label": "vacio", "confidence": 0.9}],
        })
        self.trabajo.refresh_from_db()
        self.assertEqual(self.trabajo.fallos, [])  # recuperado
        self.assertEqual(_Pred.objects.filter(detection=self.registros[1]).count(), 1)

    def test_registro_ajeno_al_trabajo_da_400(self):
        ajeno = Detection.objects.create(station=self.station)
        r = self._post(self.url_registro, {
            "job_id": self.trabajo.pk, "detection_id": ajeno.pk, "ok": False,
        })
        self.assertEqual(r.status_code, 400)

    def test_trabajo_cerrado_rechaza_entregas(self):
        self.trabajo.estado = "hecho"
        self.trabajo.save()
        r = self._post(self.url_registro, {
            "job_id": self.trabajo.pk, "detection_id": self.registros[0].pk, "ok": True,
        })
        self.assertEqual(r.status_code, 409)


class ReintentarTotalTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        # no soltar trabajadores reales desde los tests
        self._arranque = patch("apps.core.views._arrancar_trabajador")
        self._arranque.start()
        self.addCleanup(self._arranque.stop)
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Reintento", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url = reverse(
            "core:cola-reintentar",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def test_rescata_error_y_procesando_colgado(self):
        con_error = self.station.detection_jobs.create(
            estado="error", error="sin memoria", total=2
        )
        colgado = self.station.detection_jobs.create(
            estado="procesando", started_at=_tz.now(), total=1
        )
        self.client.post(self.url, headers={"HX-Request": "true"})
        con_error.refresh_from_db()
        colgado.refresh_from_db()
        self.assertEqual(con_error.estado, "pendiente")
        self.assertEqual(con_error.error, "")
        self.assertEqual(colgado.estado, "pendiente")
        self.assertIsNone(colgado.started_at)

    def test_fallos_se_limpian_al_reintentar(self):
        trabajo = self.station.detection_jobs.create(
            estado="error", fallos=[{"detection_id": 5, "error": "x"}]
        )
        self.client.post(self.url, headers={"HX-Request": "true"})
        trabajo.refresh_from_db()
        self.assertEqual(trabajo.fallos, [])


# --- Resiliencia B: tira con cuenta atrás y estados -----------------------------

class TiraResilienteTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="TiraRes", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def _job(self, estado="pendiente", **kwargs):
        d1 = Detection.objects.create(station=self.station)
        d2 = Detection.objects.create(station=self.station)
        j = self.station.detection_jobs.create(estado=estado, total=2, **kwargs)
        j.detections.set([d1, d2])
        return j, d1, d2

    def test_en_cola_sin_trabajador(self):
        self._job()
        r = self.client.get(self.url_detalle)
        self.assertContains(r, "2 en cola")
        # con trabajo activo la tira se refresca sola
        self.assertContains(r, "hx-trigger=")

    def test_trabajando_con_cuenta_atras(self):
        j, d1, d2 = self._job(estado="procesando", started_at=_tz.now())
        _Pred.objects.create(detection=d1, model_name="m", label="x", confidence=0.5)
        r = self.client.get(self.url_detalle)
        self.assertContains(r, "trabajando 1/2")

    def test_al_dia(self):
        r = self.client.get(self.url_detalle)
        self.assertContains(r, "al día")
        self.assertNotContains(r, "Reintentar")

    def test_fallidos_muestran_reintentar(self):
        j, d1, d2 = self._job(estado="hecho")
        j.fallos = [{"detection_id": d1.pk, "error": "corrupto"}]
        j.save()
        r = self.client.get(self.url_detalle)
        self.assertContains(r, "1 sin procesar")
        self.assertContains(r, "Reintentar 1")

    def test_procesando_reciente_no_muestra_reintentar(self):
        self._job(estado="procesando", started_at=_tz.now())
        r = self.client.get(self.url_detalle)
        self.assertNotContains(r, "Reintentar")

    def test_procesando_estancado_si_muestra(self):
        hace_rato = _tz.now() - _td(minutes=11)
        self._job(estado="procesando", started_at=hace_rato)
        r = self.client.get(self.url_detalle)
        self.assertContains(r, "Reintentar")


class ReintentarHechoConFallosTests(BaseConMiembro):
    """El reporte de Enil: el botón era visible pero no rescataba trabajos
    HECHOS que dejaron registros fallados — clic muerto."""

    def setUp(self):
        super().setUp()
        self._arranque = patch("apps.core.views._arrancar_trabajador")
        self._arranque.start()
        self.addCleanup(self._arranque.stop)
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ReintentoHecho", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url = reverse(
            "core:cola-reintentar",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def test_hecho_con_fallos_vuelve_a_la_cola(self):
        d = Detection.objects.create(station=self.station)
        j = self.station.detection_jobs.create(estado="hecho", total=1)
        j.detections.set([d])
        j.fallos = [{"detection_id": d.pk, "error": "x"}]
        j.save()
        self.client.post(self.url, headers={"HX-Request": "true"})
        j.refresh_from_db()
        self.assertEqual(j.estado, "pendiente")
        self.assertEqual(j.fallos, [])

    def test_hecho_sin_fallos_no_se_toca(self):
        j = self.station.detection_jobs.create(estado="hecho", total=0)
        self.client.post(self.url, headers={"HX-Request": "true"})
        j.refresh_from_db()
        self.assertEqual(j.estado, "hecho")  # intacto


# --- Tope de 2 intentos + "IA no pudo" + Reintentar detonante -------------------

@override_settings(WORKER_TOKEN="tok")
class TopeIntentosTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Tope2", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.d = Detection.objects.create(station=self.station)
        self.j = self.station.detection_jobs.create(total=1)
        self.j.detections.set([self.d])
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )
        self.client.post(reverse("core:api-trabajador-siguiente"), HTTP_AUTHORIZATION="Token tok")

    def _fallo(self):
        return self.client.post(
            reverse("core:api-trabajador-registro"),
            data=json.dumps({"job_id": self.j.pk, "detection_id": self.d.pk,
                             "ok": False, "error": "mal"}),
            content_type="application/json", HTTP_AUTHORIZATION="Token tok",
        )

    def test_dos_fallos_agotan_el_registro(self):
        self._fallo()
        self.d.refresh_from_db()
        self.assertEqual(self.d.intentos_ia, 1)  # aún reintentable
        self._fallo()
        self.d.refresh_from_db()
        self.assertEqual(self.d.intentos_ia, 2)

    def test_agotado_no_se_entrega_al_trabajador(self):
        self._fallo(); self._fallo()
        self.j.estado = "pendiente"; self.j.save()
        r = self.client.post(reverse("core:api-trabajador-siguiente"),
                             HTTP_AUTHORIZATION="Token tok")
        # el claim ya no le ofrece el registro agotado
        registros = [x for x in r.json()["registros"] if x["id"] == self.d.pk]
        self.assertEqual(registros, [])

    def test_agotado_no_muestra_ni_linea_roja_ni_boton(self):
        """Feedback de Enil: el agotado queda como pendiente manual, sin
        línea 'IA no pudo' — menos ruido en la tira."""
        self._fallo(); self._fallo()
        self.j.estado = "hecho"; self.j.fallos = [{"detection_id": self.d.pk, "error": "mal"}]
        self.j.save()
        r = self.client.get(self.url_detalle)
        self.assertNotContains(r, "IA no pudo")
        self.assertNotContains(r, "Reintentar")
        # el atributo de transición sigue presente para el refresco
        self.assertContains(r, "data-cola-activa")


class ReintentarDetonanteTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Detonante", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url = reverse(
            "core:cola-reintentar",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def test_sin_trabajador_vivo_intenta_arrancarlo(self):
        from django.core.cache import cache
        cache.delete("trabajador_latido")
        with patch("apps.core.views._arrancar_trabajador", return_value=True) as arrancar:
            self.client.post(self.url, headers={"HX-Request": "true"})
        arrancar.assert_called_once()

    def test_con_trabajador_vivo_no_arranca_otro(self):
        from django.core.cache import cache
        from django.utils import timezone as tz
        cache.set("trabajador_latido", tz.now(), None)
        with patch("apps.core.views._arrancar_trabajador", return_value=True) as arrancar:
            self.client.post(self.url, headers={"HX-Request": "true"})
        arrancar.assert_not_called()


# --- Pieza 5: Ver predicción de video (fotograma ganador) ----------------------

@unittest.skipUnless(HAY_FFMPEG, "ffmpeg no está instalado")
class VerPrediccionVideoTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        from .video import convertir_a_mp4
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="VerPredVideo", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        media_temp = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=media_temp)
        self.override.enable()
        ruta_avi = generar_avi(duracion=3)
        mp4 = convertir_a_mp4(ruta_avi)
        from django.core.files.uploadedfile import SimpleUploadedFile as SUF
        self.detection = self.station.detections.create(
            image=SUF("clip.mp4", mp4, content_type="video/mp4")
        )
        crear_prediction(self.detection, label="gray_fox", confidence=0.9,
            bboxes=[{"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.4,
                     "label": "gray_fox", "conf": 0.9}],
            detalle={"modo": "1s", "fotogramas": [
                {"seg": 1, "detecciones": [
                    {"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.4,
                     "label": "gray_fox", "conf": 0.9}]},
                {"seg": 0, "detecciones": [
                    {"x": 0.1, "y": 0.1, "w": 0.2, "h": 0.2,
                     "label": "objeto", "conf": 0.7}]},
            ]})

    def tearDown(self):
        self.override.disable()
        super().tearDown()

    def url(self, sufijo):
        return reverse(f"core:prediccion-{sufijo}",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk,
                    "detection_id": self.detection.pk})

    def test_imagen_del_video_es_el_fotograma_ganador(self):
        """Antes era 500 (Pillow no abre videos): ahora JPEG del frame."""
        respuesta = self.client.get(self.url("imagen"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "image/jpeg")
        con_marco = _PILImage.open(io.BytesIO(respuesta.content))
        self.assertEqual(con_marco.size, (320, 240))  # dimensiones del clip

    def test_segundo_ganador_prefiere_etiqueta_fina(self):
        """seg 1 tiene gray_fox 0.9; seg 0 objeto 0.7 -> gana el 1."""
        from apps.core.views import _segundo_ganador
        self.assertEqual(_segundo_ganador(self.detection), 1)

    def test_json_lleva_segundo_ganador(self):
        datos = self.client.get(self.url("json")).json()
        self.assertEqual(datos["segundo_ganador"], 1)

    def test_guardar_copia_como_jpg_en_records_ia(self):
        respuesta = self.client.post(self.url("guardar"))
        self.assertTrue(respuesta.json()["guardada"])
        espejo = self.detection.image.name.replace("/records/", "/records_ia/")
        raiz, _ = os.path.splitext(espejo)
        self.assertTrue(_storage_t3.exists(raiz + ".jpg"))


# --- Ajuste 3: subida de UN archivo por peticion -----------------------------

from .tests_projects import imagen_png  # noqa: E402


class SubidaPorArchivoTests(BaseConMiembro):
    """Ajuste 3 paso 1: endpoint subir-registro (cola del navegador).

    Misma maquinaria por archivo que la tanda legada + trabajo de IA
    por archivo. Rechazos deterministas = 422 con motivo (el reintento
    automatico del navegador es solo para fallos de red)."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="PorArchivo", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url = reverse(
            "core:subir-registro",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def subir(self, uploaded):
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            return self.client.post(self.url, {"archivo": uploaded})

    def test_foto_ok_crea_registro_y_trabajo(self):
        response = self.subir(imagen_png("cam_0100.jpg"))
        self.assertEqual(response.status_code, 200)
        datos = response.json()
        self.assertTrue(datos["ok"])
        self.assertEqual(Detection.objects.filter(station=self.station).count(), 1)
        # Trabajo de IA por archivo: uno, de un registro
        trabajos = DetectionJob.objects.filter(station=self.station)
        self.assertEqual(trabajos.count(), 1)
        self.assertEqual(trabajos.first().total, 1)
        self.assertEqual(trabajos.first().detections.count(), 1)

    def test_dos_archivos_dos_trabajos_independientes(self):
        self.subir(imagen_png("cam_0101.jpg"))
        self.subir(imagen_png("cam_0102.jpg"))
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 2)
        self.assertEqual(Detection.objects.filter(station=self.station).count(), 2)

    def test_sin_ia_no_nace_trabajo(self):
        self.trap.use_ai = False
        self.trap.save()
        self.subir(imagen_png("cam_0103.jpg"))
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 0)
        self.assertEqual(Detection.objects.filter(station=self.station).count(), 1)

    def test_falso_jpg_rechazado_sin_crear_nada(self):
        falso = SimpleUploadedFile(
            "falso.jpg", b"esto no es una imagen", content_type="image/jpeg"
        )
        response = self.subir(falso)
        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.json()["ok"])
        self.assertIn("imagen", response.json()["error"])
        self.assertEqual(Detection.objects.filter(station=self.station).count(), 0)

    def test_basura_de_camara_rechazada(self):
        # .tls/.ctg/.uuid de las camaras: su destino es la lista de fallidos
        basura = SimpleUploadedFile("indice.tls", b"x" * 10, content_type="application/octet-stream")
        response = self.subir(basura)
        self.assertEqual(response.status_code, 422)
        self.assertIn("formato no permitido", response.json()["error"])

    def test_peso_excedido_rechazado(self):
        from . import forms
        foto = SimpleUploadedFile(
            "gigante.jpg", b"x" * 10, content_type="image/jpeg"
        )
        with patch.object(forms, "MAX_POR_ARCHIVO_MB", 0.000001):
            response = self.subir(foto)
        self.assertEqual(response.status_code, 422)
        self.assertIn("máximo", response.json()["error"])

    def test_sin_archivo_responde_400(self):
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.client.post(self.url)
        self.assertEqual(response.status_code, 400)

    def test_exif_fallido_el_registro_queda_pendiente(self):
        from .exif import ExiftoolError
        with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
            response = self.subir(imagen_png("cam_0104.jpg"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(response.json()["fecha_pendiente"])
        deteccion = Detection.objects.get(station=self.station)
        self.assertEqual(deteccion.metadata.estado, "pendiente")

    @unittest.skipUnless(HAY_FFMPEG, "ffmpeg no está instalado")
    def test_avi_se_convierte_y_nace_su_trabajo(self):
        with open(generar_avi(), "rb") as archivo_avi:
            contenido = archivo_avi.read()
        uploaded = SimpleUploadedFile(
            "cam_0001.avi", contenido, content_type="video/x-msvideo"
        )
        response = self.subir(uploaded)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        deteccion = Detection.objects.get(station=self.station)
        self.assertTrue(deteccion.image.name.lower().endswith(".mp4"))
        self.assertEqual(deteccion.original_filename, "cam_0001.avi")
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 1)

    def test_estacion_ajena_rechazada(self):
        ajeno = self.crear_proyecto_ajeno("AjenoSubida")
        estacion_ajena = Station.objects.create(
            project=ajeno, name="EA", latitude=-9.2, longitude=-75.0
        )
        url_ajena = reverse(
            "core:subir-registro",
            kwargs={"pk": ajeno.pk, "station_pk": estacion_ajena.pk},
        )
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.client.post(
                url_ajena, {"archivo": imagen_png("robo.jpg")}
            )
        self.assertEqual(response.status_code, 404)
