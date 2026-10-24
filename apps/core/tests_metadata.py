"""Tests de T1 (F2.4a): metadatos EXIF, fuente de fecha y cortes.

Pieza 1: modelos RecordMetadata (1:1) y captured_at/captured_at_source.
"""
from datetime import datetime, timedelta, timezone as dt_timezone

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


# --- Pieza 2: extracción EXIF en la subida ----------------------------------

import shutil
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from .exif import ExiftoolError, parse_fecha, registrar_metadatos
from .tests_projects import imagen_png


class ParseFechaTests(SimpleTestCase):
    """El parser: valor raw de exiftool -> datetime consciente, o None si es basura."""

    def test_exif_naive_se_interpreta_en_hora_del_estudio(self):
        # Las cámaras escriben EXIF sin zona; la zona es la del estudio
        # (TIME_ZONE), nunca la de la máquina que corre exiftool.
        valor = parse_fecha("2024:03:05 14:32:00")
        self.assertIsNotNone(valor)
        self.assertIsNotNone(valor.tzinfo)
        self.assertEqual(
            (valor.year, valor.month, valor.day, valor.hour, valor.minute),
            (2024, 3, 5, 14, 32),
        )

    def test_exif_con_offset_real_conserva_su_zona(self):
        valor = parse_fecha("2024:03:05 14:32:00-06:00")
        self.assertIsNotNone(valor)
        # 14:32 en zona -06:00 son las 20:32 UTC
        esperado = datetime(2024, 3, 5, 14, 32, tzinfo=dt_timezone.utc) + timedelta(hours=6)
        self.assertEqual(valor, esperado)

    def test_fecha_con_zona_horaria(self):
        valor = parse_fecha("2024-03-05 14:32:00+05:00")
        self.assertIsNotNone(valor)
        esperado = datetime(2024, 3, 5, 14, 32, tzinfo=dt_timezone.utc) - timedelta(hours=5)
        self.assertEqual(valor, esperado)

    def test_fecha_sin_zona_se_interpreta_en_hora_local(self):
        valor = parse_fecha("2024-03-05 14:32:00")
        self.assertIsNotNone(valor)
        self.assertIsNotNone(valor.tzinfo)
        self.assertEqual((valor.year, valor.month, valor.day, valor.hour), (2024, 3, 5, 14))

    def test_subsegundos_se_ignoran(self):
        valor = parse_fecha("2024:03:05 14:32:00.123")
        self.assertEqual((valor.hour, valor.minute, valor.second), (14, 32, 0))

    def test_fecha_cero_exif_devuelve_none(self):
        self.assertIsNone(parse_fecha("0000:00:00 00:00:00"))
        self.assertIsNone(parse_fecha("0000-00-00 00:00:00"))

    def test_texto_basura_o_vacio_devuelve_none(self):
        self.assertIsNone(parse_fecha("NA"))
        self.assertIsNone(parse_fecha(""))
        self.assertIsNone(parse_fecha(None))
        self.assertIsNone(parse_fecha("no es una fecha"))


class ExtraccionEnSubidaTests(BaseConMiembro):
    """La subida crea metadatos 1:1 y elige captured_at por prioridad."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConExif", project_type="monitoreo",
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
                self.url_subida, {"imagenes": [imagen_png("cam1_0001.jpg")]}, follow=True
            )

    def test_subida_extrae_y_prefiere_datetime_original(self):
        original = timezone.make_aware(datetime(2024, 3, 5, 14, 30))
        creacion = timezone.make_aware(datetime(2024, 3, 6, 9, 0))
        with patch(
            "apps.core.exif.extraer_fechas",
            return_value={
                "DateTimeOriginal": original,
                "CreateDate": creacion,
                "ModifyDate": None,
                "FileModifyDate": None,
                "FileCreateDate": None,
            },
        ):
            response = self.subir()
        self.assertContains(response, "Se subieron 1 registro.")
        detection = self.station.detections.get()
        self.assertEqual(detection.captured_at, original)
        self.assertEqual(detection.captured_at_source, "DateTimeOriginal")
        self.assertEqual(detection.metadata.estado, "extraido")
        self.assertEqual(detection.metadata.create_date, creacion)

    def test_subida_sin_original_usa_create_date(self):
        creacion = timezone.make_aware(datetime(2024, 3, 6, 9, 0))
        with patch(
            "apps.core.exif.extraer_fechas",
            return_value={
                "DateTimeOriginal": None,
                "CreateDate": creacion,
                "ModifyDate": None,
                "FileModifyDate": None,
                "FileCreateDate": None,
            },
        ):
            self.subir()
        detection = self.station.detections.get()
        self.assertEqual(detection.captured_at, creacion)
        self.assertEqual(detection.captured_at_source, "CreateDate")

    def test_archivo_sin_fechas_queda_extraido_con_captured_at_null(self):
        sin_fechas = {etiqueta: None for etiqueta in (
            "DateTimeOriginal", "CreateDate", "ModifyDate", "FileModifyDate", "FileCreateDate"
        )}
        with patch("apps.core.exif.extraer_fechas", return_value=sin_fechas):
            response = self.subir()
        self.assertContains(response, "Se subieron 1 registro.")
        detection = self.station.detections.get()
        self.assertEqual(detection.metadata.estado, "extraido")
        self.assertIsNone(detection.captured_at)
        self.assertIsNone(detection.captured_at_source)

    def test_fallo_de_exiftool_deja_pendiente_y_no_bloquea(self):
        with patch(
            "apps.core.exif.extraer_fechas", side_effect=ExiftoolError("no existe")
        ):
            response = self.subir()
        self.assertContains(response, "Se subieron 1 registro.")
        self.assertContains(response, "pendiente")
        detection = self.station.detections.get()
        self.assertEqual(detection.metadata.estado, "pendiente")
        self.assertIsNone(detection.captured_at)
        self.assertIsNone(detection.metadata.create_date)


class ExiftoolRealTests(BaseConMiembro):
    """Plomería real con el exiftool del servidor (se omite si no está)."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ExifReal", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )

    @unittest.skipUnless(shutil.which("exiftool"), "exiftool no está instalado")
    def test_png_simple_extrae_fechas_de_archivo(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            detection = self.station.detections.create(image=imagen_png("real_0001.jpg"))
            metadata = registrar_metadatos(detection)
            detection.refresh_from_db()
        self.assertEqual(metadata.estado, "extraido")
        # Un PNG sin EXIF igual trae las fechas del sistema de archivos
        self.assertIsNotNone(metadata.file_modify_date)
        self.assertIsNotNone(metadata.file_create_date)
        # Sin DateTimeOriginal ni CreateDate no se inventa captured_at
        self.assertIsNone(detection.captured_at)


# --- Pieza 3: selector de fuente de fecha en el card -------------------------

from .models import Detection


class SelectorFuenteFechaTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="SelectorFecha", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def crear_con_metadatos(self):
        detection = Detection.objects.create(station=self.station)
        RecordMetadata.objects.create(
            detection=detection,
            date_time_original=timezone.make_aware(datetime(2024, 3, 5, 14, 30)),
            create_date=timezone.make_aware(datetime(2024, 3, 6, 9, 0)),
        )
        detection.captured_at = detection.metadata.fecha_de_fuente("DateTimeOriginal")
        detection.captured_at_source = "DateTimeOriginal"
        detection.save()
        return detection

    def test_tarjeta_muestra_fecha_y_solo_fuentes_disponibles(self):
        self.crear_con_metadatos()
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "05 Mar 2024 14:30")
        self.assertContains(response, "Original EXIF")
        self.assertContains(response, "Creación EXIF")
        # Los campos NULL del archivo no se ofrecen en el selector
        self.assertNotContains(response, "Modif. archivo")
        self.assertNotContains(response, "Creación archivo")

    def test_cambiar_fuente_recalcula_captured_at(self):
        detection = self.crear_con_metadatos()
        url = reverse(
            "core:cambiar-fuente-fecha",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": detection.pk,
            },
        )
        response = self.client.post(url, {"fuente": "CreateDate"}, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 200)
        detection.refresh_from_db()
        self.assertEqual(detection.captured_at_source, "CreateDate")
        self.assertEqual(
            detection.captured_at, detection.metadata.fecha_de_fuente("CreateDate")
        )
        # La respuesta es la tarjeta re-renderizada con la nueva fuente marcada
        self.assertContains(response, "06 Mar 2024 09:00")

    def test_fuente_inexistente_en_el_archivo_da_400(self):
        detection = self.crear_con_metadatos()
        antes = detection.captured_at
        url = reverse(
            "core:cambiar-fuente-fecha",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": detection.pk,
            },
        )
        response = self.client.post(url, {"fuente": "FileModifyDate"})
        self.assertEqual(response.status_code, 400)
        detection.refresh_from_db()
        self.assertEqual(detection.captured_at, antes)

    def test_cambiar_fuente_de_registro_ajeno_da_404(self):
        ajeno = self.crear_proyecto_ajeno("AjenoFecha")
        station_ajena = Station.objects.create(
            project=ajeno, name="E1", latitude=1, longitude=1
        )
        detection = Detection.objects.create(station=station_ajena)
        RecordMetadata.objects.create(
            detection=detection,
            create_date=timezone.make_aware(datetime(2024, 3, 6, 9, 0)),
        )
        url = reverse(
            "core:cambiar-fuente-fecha",
            kwargs={
                "pk": ajeno.pk, "station_pk": station_ajena.pk,
                "detection_id": detection.pk,
            },
        )
        response = self.client.post(url, {"fuente": "CreateDate"})
        self.assertEqual(response.status_code, 404)

    def test_registro_pendiente_muestra_sin_fecha(self):
        Detection.objects.create(station=self.station)
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "Sin fecha")
        # Sin metadatos no hay selector y la galería sigue viva
        self.assertEqual(response.status_code, 200)
