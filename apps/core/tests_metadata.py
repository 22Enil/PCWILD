"""Tests de T1 (F2.4a): metadatos EXIF, fuente de fecha y cortes.

Pieza 1: modelos RecordMetadata (1:1) y captured_at/captured_at_source.
"""
from datetime import datetime

from django.utils import timezone

from .models import Detection, RecordMetadata, Station, TrapProject
from .tests_projects import BaseConMiembro


class ModeloMetadatosTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Metadatos", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )

    def crear_registro(self):
        return Detection.objects.create(station=self.station)

    def test_registro_nace_sin_fecha_y_sin_metadatos(self):
        detection = self.crear_registro()
        self.assertIsNone(detection.captured_at)
        self.assertIsNone(detection.captured_at_source)
        self.assertIsNone(detection.meta)

    def test_metadatos_nacen_todos_null_y_pendientes(self):
        detection = self.crear_registro()
        metadata = RecordMetadata.objects.create(detection=detection)
        for campo in (
            "date_time_original", "create_date", "modify_date",
            "file_modify_date", "file_create_date",
        ):
            self.assertIsNone(getattr(metadata, campo))
        self.assertEqual(metadata.estado, "pendiente")

    def test_relacion_uno_a_uno_por_deteccion(self):
        detection = self.crear_registro()
        metadata = RecordMetadata.objects.create(detection=detection)
        self.assertEqual(detection.metadata, metadata)
        self.assertEqual(metadata.detection, detection)

    def test_borrar_registro_borra_sus_metadatos(self):
        detection = self.crear_registro()
        RecordMetadata.objects.create(detection=detection)
        detection.delete()
        self.assertEqual(RecordMetadata.objects.count(), 0)

    def test_fuentes_disponibles_solo_campos_presentes_y_en_orden(self):
        detection = self.crear_registro()
        metadata = RecordMetadata.objects.create(
            detection=detection,
            file_create_date=timezone.make_aware(datetime(2024, 5, 1, 8, 0)),
            date_time_original=timezone.make_aware(datetime(2024, 3, 5, 14, 30)),
        )
        # Orden de prioridad, sin importar el orden de creación
        self.assertEqual(
            metadata.fuentes_disponibles, ["DateTimeOriginal", "FileCreateDate"]
        )

    def test_fecha_de_fuente_devuelve_valor_o_none(self):
        detection = self.crear_registro()
        fecha = timezone.make_aware(datetime(2024, 3, 5, 14, 30))
        metadata = RecordMetadata.objects.create(
            detection=detection, date_time_original=fecha
        )
        self.assertEqual(metadata.fecha_de_fuente("DateTimeOriginal"), fecha)
        self.assertIsNone(metadata.fecha_de_fuente("CreateDate"))
        self.assertIsNone(metadata.fecha_de_fuente("FuenteInventada"))
