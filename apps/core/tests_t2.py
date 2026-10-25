"""Tests de T2 (F2.4b): predicciones, cola y trabajador.

Pieza 1: modelo Prediction (1:N con el registro, bboxes normalizadas).
"""
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import models as db_models
from django.utils import timezone

from .models import Detection, Prediction, Station, TrapProject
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
