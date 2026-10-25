"""Tests de T2 (F2.4b): predicciones, cola y trabajador.

Pieza 1: modelo Prediction (1:N con el registro, bboxes normalizadas).
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models as db_models
from django.utils import timezone

from unittest.mock import patch

from .exif import ExiftoolError
from .models import Detection, DetectionJob, Prediction, Station, TrapProject
from .tests_projects import BaseConMiembro


def crear_prediction(detection, **kwargs):
    datos = dict(
        model_name="detector-prueba",
        model_version="v1",
        label="persona",
        confidence=0.92,
        bboxes=[{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}],
    )
    datos.update(kwargs)
    return Prediction.objects.create(detection=detection, **datos)


class PredictionModeloTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConIA", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.detection = Detection.objects.create(station=self.station)

    def test_prediccion_basica(self):
        prediccion = crear_prediction(self.detection)
        self.assertEqual(prediccion.label, "persona")
        self.assertEqual(prediccion.confidence, 0.92)
        self.assertEqual(
            prediccion.bboxes, [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}]
        )
        self.assertIn("persona", str(prediccion))
        self.assertIn("detector-prueba", str(prediccion))

    def test_bboxes_por_defecto_lista_vacia(self):
        prediccion = Prediction.objects.create(
            detection=self.detection,
            model_name="m", label="vacio", confidence=0.8,
        )
        self.assertEqual(prediccion.bboxes, [])

    def test_varias_predicciones_y_la_ultima_gana(self):
        primera = crear_prediction(self.detection, label="objeto", confidence=0.6)
        segunda = crear_prediction(self.detection, label="canis latrans", confidence=0.88)
        # created_at con auto_now_add puede empatar al microsegundo:
        # se fijan fechas explícitas para que el orden sea determinista
        Prediction.objects.filter(pk=primera.pk).update(
            created_at=timezone.now() - timedelta(minutes=5)
        )
        Prediction.objects.filter(pk=segunda.pk).update(created_at=timezone.now())
        self.assertEqual(self.detection.predictions.count(), 2)
        ultima = self.detection.predictions.latest("created_at")
        self.assertEqual(ultima.label, "canis latrans")

    def test_confianza_fuera_de_rango_rechazada(self):
        prediccion = Prediction(
            detection=self.detection,
            model_name="m", label="x", confidence=1.5,
        )
        with self.assertRaises(ValidationError):
            prediccion.full_clean()

    def test_borrar_registro_borra_sus_predicciones(self):
        crear_prediction(self.detection)
        self.detection.delete()
        self.assertEqual(Prediction.objects.count(), 0)


# --- Pieza 2: la cola nace con la subida --------------------------------------

import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from .models import DetectionJob
from .tests_projects import imagen_png


class ColaNaceConLaSubidaTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConCola", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_subida = reverse(
            "core:detection-upload", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def subir(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            return self.client.post(
                self.url_subida,
                {"imagenes": [imagen_png("cam1_0001.jpg"), imagen_png("cam1_0002.jpg")]},
                follow=True,
            )

    def test_subida_con_ia_crea_trabajo_pendiente_con_los_registros(self):
        with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
            self.subir()
        self.assertEqual(self.station.detections.count(), 2)
        trabajo = DetectionJob.objects.get(station=self.station)
        self.assertEqual(trabajo.estado, "pendiente")
        self.assertEqual(trabajo.detections.count(), 2)
        self.assertEqual(trabajo.intentos, 0)
        self.assertIsNone(trabajo.started_at)

    def test_subida_sin_ia_no_crea_trabajo(self):
        self.trap.use_ai = False
        self.trap.save()
        with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
            self.subir()
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 0)

    def test_subida_rechazada_no_crea_trabajo(self):
        falso = SimpleUploadedFile("video.mp4", b"no-imagen", content_type="video/mp4")
        response = self.client.post(self.url_subida, {"imagenes": [falso]}, follow=True)
        self.assertContains(response, "Fase 3")
        self.assertEqual(DetectionJob.objects.count(), 0)
