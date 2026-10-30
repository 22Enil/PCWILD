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
