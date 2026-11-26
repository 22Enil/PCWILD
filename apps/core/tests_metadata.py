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
            "core:subir-registro", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def subir(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            return self.client.post(
                self.url_subida, {"archivo": imagen_png("cam1_0001.jpg")}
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
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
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
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["fecha_pendiente"])
        detection = self.station.detections.get()
        self.assertEqual(detection.metadata.estado, "extraido")
        self.assertIsNone(detection.captured_at)
        self.assertIsNone(detection.captured_at_source)

    def test_fallo_de_exiftool_deja_pendiente_y_no_bloquea(self):
        with patch(
            "apps.core.exif.extraer_fechas", side_effect=ExiftoolError("no existe")
        ):
            response = self.subir()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()["ok"])
        self.assertTrue(response.json()["fecha_pendiente"])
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
        # Un PNG sin EXIF igual trae las fechas del sistema de archivos.
        # file_create_date (birth time) solo existe en filesystems que lo
        # reportan (NTFS sí; overlayfs de contenedores Linux no) —
        # tolerante: se valida solo si el sistema lo entrega.
        self.assertIsNotNone(metadata.file_modify_date)
        if metadata.file_create_date is not None:
            self.assertLess(metadata.file_create_date, timezone.now())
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
        # La barra de acciones se entera al instante (sugerencia corte)
        self.assertEqual(response["HX-Trigger"], "fuente:changed")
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


# --- Pieza 4: cortes y auto-asignación por rango ------------------------------

from datetime import datetime as dt_cls

from .models import Corte, reasignar_cortes


def lima(*args):
    return timezone.make_aware(dt_cls(*args))


class CortesTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConCortes", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )
        self.url_crear = reverse(
            "core:corte-create", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def registro(self, anio, mes, dia, hora):
        return Detection.objects.create(
            station=self.station, captured_at=lima(anio, mes, dia, hora, 0)
        )

    def datos_corte(self, nombre, inicio, fin):
        return {
            "nombre": nombre,
            "fecha_inicio": inicio.strftime("%Y-%m-%dT%H:%M"),
            "fecha_fin": fin.strftime("%Y-%m-%dT%H:%M"),
        }

    def test_crear_corte_captura_registros_del_rango(self):
        dentro = self.registro(2024, 3, 6, 10)
        fuera = self.registro(2024, 4, 1, 8)
        response = self.client.post(
            self.url_crear,
            self.datos_corte("Marzo", lima(2024, 3, 1, 0), lima(2024, 3, 31, 23)),
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        dentro.refresh_from_db(); fuera.refresh_from_db()
        self.assertEqual(dentro.corte.name, "Marzo")
        self.assertIsNone(fuera.corte)

    def test_limites_de_la_ventana_son_inclusivos(self):
        inicio_exacto = self.registro(2024, 3, 1, 0)
        fin_exacto = self.registro(2024, 3, 31, 23)
        Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        reasignar_cortes(self.station)
        inicio_exacto.refresh_from_db(); fin_exacto.refresh_from_db()
        self.assertIsNotNone(inicio_exacto.corte)
        self.assertIsNotNone(fin_exacto.corte)

    def test_editar_ventana_reasigna(self):
        registro = self.registro(2024, 3, 6, 10)
        corte = Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        reasignar_cortes(self.station)
        url = reverse(
            "core:corte-edit",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk, "corte_pk": corte.pk},
        )
        response = self.client.post(
            url,
            self.datos_corte("Marzo corto", lima(2024, 3, 1, 0), lima(2024, 3, 5, 0)),
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        registro.refresh_from_db()
        self.assertIsNone(registro.corte)  # el 6 de marzo ya quedó fuera

    def test_borrar_corte_deja_registros_visibles_sin_corte(self):
        registro = self.registro(2024, 3, 6, 10)
        corte = Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        reasignar_cortes(self.station)
        url = reverse(
            "core:corte-delete",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk, "corte_pk": corte.pk},
        )
        response = self.client.post(url, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 200)
        registro.refresh_from_db()
        self.assertIsNone(registro.corte)
        self.assertEqual(self.station.detections.count(), 1)  # no se borró

    def test_cambiar_fuente_de_fecha_reasigna_el_registro(self):
        registro = Detection.objects.create(station=self.station)
        RecordMetadata.objects.create(
            detection=registro,
            date_time_original=lima(2024, 3, 6, 10),
            file_create_date=lima(2026, 10, 1, 12),
        )
        registro.captured_at = registro.metadata.fecha_de_fuente("DateTimeOriginal")
        registro.captured_at_source = "DateTimeOriginal"
        registro.save()
        corte = Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        reasignar_cortes(self.station)
        url = reverse(
            "core:cambiar-fuente-fecha",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": registro.pk,
            },
        )
        # FileCreateDate (2026) está fuera de la ventana de marzo
        self.client.post(url, {"fuente": "FileCreateDate"}, headers={"HX-Request": "true"})
        registro.refresh_from_db()
        self.assertIsNone(registro.corte)
        # ...y volver a DateTimeOriginal lo regresa al corte
        self.client.post(url, {"fuente": "DateTimeOriginal"}, headers={"HX-Request": "true"})
        registro.refresh_from_db()
        self.assertEqual(registro.corte, corte)

    def test_solapamiento_gana_la_ventana_mas_especifica(self):
        registro = self.registro(2024, 3, 6, 10)
        Corte.objects.create(
            station=self.station, name="Marzo amplio",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        Corte.objects.create(
            station=self.station, name="Semana 2",
            fecha_inicio=lima(2024, 3, 4, 0), fecha_fin=lima(2024, 3, 10, 0),
        )
        reasignar_cortes(self.station)
        registro.refresh_from_db()
        self.assertEqual(registro.corte.name, "Semana 2")

    def test_cortes_no_capturan_registros_de_otra_estacion(self):
        otra = Station.objects.create(
            project=self.trap, name="E2", latitude=-9.19, longitude=-75.02
        )
        ajeno = Detection.objects.create(
            station=otra, captured_at=lima(2024, 3, 6, 10)
        )
        self.client.post(
            self.url_crear,
            self.datos_corte("Marzo", lima(2024, 3, 1, 0), lima(2024, 3, 31, 23)),
            headers={"HX-Request": "true"},
        )
        ajeno.refresh_from_db()
        self.assertIsNone(ajeno.corte)

    def test_nombre_duplicado_rechazado(self):
        Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        response = self.client.post(
            self.url_crear,
            self.datos_corte("marzo", lima(2024, 4, 1, 0), lima(2024, 4, 30, 23)),
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "Ya existe un corte", status_code=200)
        self.assertEqual(self.station.cortes.count(), 1)

    def test_fin_anterior_a_inicio_rechazado(self):
        response = self.client.post(
            self.url_crear,
            self.datos_corte("Raro", lima(2024, 4, 30, 23), lima(2024, 4, 1, 0)),
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "no puede ser anterior", status_code=200)
        self.assertEqual(self.station.cortes.count(), 0)

    def test_boton_y_modal_de_cortes_en_la_pagina(self):
        self.registro(2024, 3, 6, 10)
        self.registro(2024, 4, 1, 8)
        Corte.objects.create(
            station=self.station, name="Marzo",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        reasignar_cortes(self.station)
        response = self.client.get(self.url_detalle)
        # Botón "Corte" (derecha, arriba de Subir registros) que abre el modal
        self.assertContains(response, "bi-scissors")
        self.assertContains(response, "Corte")
        self.assertContains(response, 'id="modalCortes"')
        self.assertContains(response, 'id="cortesCuerpo"')
        # El contenido vive dentro del modal: lista, contador y trigger
        self.assertContains(response, "Marzo")
        self.assertContains(response, "1 sin corte")
        self.assertContains(response, "cortes:changed")
        # El panel fijo anterior desapareció
        self.assertNotContains(response, 'id="cortesPanel"')
        # Chip de corte en el card: texto plano con el nombre del corte
        self.assertContains(response, "chip-corte")
        self.assertContains(response, "Fuera de toda ventana")  # el registro de abril
        # El modal refresca su contenido al abrirse (no muestra datos viejos)
        self.assertContains(response, "shown.bs.modal")

    def test_crear_corte_en_estacion_ajena_da_404(self):
        ajeno = self.crear_proyecto_ajeno("AjenoCortes")
        station_ajena = Station.objects.create(
            project=ajeno, name="E1", latitude=1, longitude=1
        )
        url = reverse(
            "core:corte-create", kwargs={"pk": ajeno.pk, "station_pk": station_ajena.pk}
        )
        response = self.client.post(
            url, self.datos_corte("X", lima(2024, 1, 1, 0), lima(2024, 1, 31, 23))
        )
        self.assertEqual(response.status_code, 404)


# --- Pieza 5: offset de reloj + fuente masiva por corte -----------------------

from datetime import timedelta as td_cls


class OffsetYCorteTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConOffset", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.corte = Corte.objects.create(
            station=self.station, name="Campana 1",
            fecha_inicio=lima(2024, 3, 1, 0), fecha_fin=lima(2024, 3, 31, 23),
        )
        self.url_offset = reverse(
            "core:corte-offset",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk, "corte_pk": self.corte.pk},
        )
        self.url_fuente = reverse(
            "core:corte-fuente",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk, "corte_pk": self.corte.pk},
        )

    def registro(self, anio, mes, dia, hora):
        deteccion = Detection.objects.create(
            station=self.station, captured_at=lima(anio, mes, dia, hora, 0)
        )
        reasignar_cortes(self.station)
        return deteccion

    def test_modo_fecha_por_par(self):
        # La cámara decía 2024-03-05 10:00, en realidad eran las 11:30
        response = self.client.post(self.url_offset, {
            "modo": "fecha",
            "camara_decia": "2024-03-05T10:00",
            "hora_real": "2024-03-05T11:30",
        }, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 200)
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(minutes=90))

    def test_modo_fecha_soporta_correccion_de_anios(self):
        response = self.client.post(self.url_offset, {
            "modo": "fecha",
            "camara_decia": "2024-03-05T10:00",
            "hora_real": "2026-03-05T10:00",
        }, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        # 2024-03-05 → 2026-03-05: el 29-feb-2024 ya pasó, son 730 días
        self.assertEqual(self.corte.offset, td_cls(days=730))
        self.assertIn("730", self.corte.offset_descripcion)

    def test_modo_hora_con_signo(self):
        self.client.post(self.url_offset, {
            "modo": "hora", "cantidad": "-2", "unidad": "horas",
        }, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(hours=-2))
        # y en minutos
        self.client.post(self.url_offset, {
            "modo": "hora", "cantidad": "30", "unidad": "minutos",
        }, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(minutes=30))

    def test_modo_hora_sin_cantidad_rechazado(self):
        response = self.client.post(self.url_offset, {
            "modo": "hora", "unidad": "horas",
        }, headers={"HX-Request": "true"})
        self.assertContains(response, "cuánto sumar o restar", status_code=200)
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(0))

    def test_anclaje_despliegue_se_ancla_al_primer_registro(self):
        # registros del corte: 5-mar 10:00 y 7-mar 08:00 (capturados)
        self.registro(2024, 3, 5, 10)
        self.registro(2024, 3, 7, 8)
        reasignar_cortes(self.station)
        # la dejé funcionando realmente el 5-jun-2026 a las 09:00
        self.client.post(self.url_offset, {
            "modo": "anclaje", "tipo_anclaje": "despliegue",
            "fecha_ancla": "2026-06-05T09:00",
        }, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        esperado = lima(2026, 6, 5, 9) - lima(2024, 3, 5, 10)
        self.assertEqual(self.corte.offset, esperado)

    def test_anclaje_recuperacion_se_ancla_al_ultimo_registro(self):
        self.registro(2024, 3, 5, 10)
        self.registro(2024, 3, 7, 8)
        reasignar_cortes(self.station)
        self.client.post(self.url_offset, {
            "modo": "anclaje", "tipo_anclaje": "recuperacion",
            "fecha_ancla": "2024, 4, 1T12:00".replace("2024, 4, 1", "2024-04-01"),
        }, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, lima(2024, 4, 1, 12) - lima(2024, 3, 7, 8))

    def test_anclaje_sin_registros_con_fecha_rechazado(self):
        response = self.client.post(self.url_offset, {
            "modo": "anclaje", "tipo_anclaje": "despliegue",
            "fecha_ancla": "2026-06-05T09:00",
        }, headers={"HX-Request": "true"})
        self.assertContains(response, "no tiene registros con fecha", status_code=200)
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(0))

    def test_quitar_limpiar_el_offset(self):
        self.corte.offset = td_cls(hours=2)
        self.corte.save()
        self.client.post(self.url_offset, {"modo": "quitar"}, headers={"HX-Request": "true"})
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(0))

    def test_correccion_que_resulta_cero_rechazada(self):
        response = self.client.post(self.url_offset, {
            "modo": "fecha",
            "camara_decia": "2024-03-05T10:00",
            "hora_real": "2024-03-05T10:00",
        }, headers={"HX-Request": "true"})
        self.assertContains(response, "resulta en cero", status_code=200)

    def test_fecha_incompleta_rechazada(self):
        response = self.client.post(self.url_offset, {
            "modo": "fecha", "camara_decia": "2024-03-05T10:00",
        }, headers={"HX-Request": "true"})
        self.assertContains(response, "la fecha que decía la cámara", status_code=200)
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.offset, td_cls(0))

    def test_fecha_efectiva_no_toca_los_exif(self):
        deteccion = self.registro(2024, 3, 6, 10)
        deteccion.refresh_from_db()
        self.assertEqual(deteccion.corte, self.corte)
        self.client.post(self.url_offset, {
            "modo": "fecha",
            "camara_decia": "2024-03-06T10:00",
            "hora_real": "2026-03-06T10:00",
        }, headers={"HX-Request": "true"})
        deteccion.refresh_from_db()
        # captured_at intacto; la efectiva se calcula al vuelo
        self.assertEqual(deteccion.captured_at, lima(2024, 3, 6, 10))
        self.assertEqual(deteccion.fecha_efectiva, lima(2026, 3, 6, 10))
        # y quitar el offset la restaura
        self.corte.refresh_from_db()
        self.corte.offset = td_cls(0)
        self.corte.save()
        deteccion.refresh_from_db()
        self.assertEqual(deteccion.fecha_efectiva, deteccion.captured_at)

    def test_fuente_masiva_aplica_solo_donde_existe_el_campo(self):
        con_original = Detection.objects.create(station=self.station)
        RecordMetadata.objects.create(
            detection=con_original,
            date_time_original=lima(2024, 3, 6, 10),
            create_date=lima(2024, 4, 20, 9),
        )
        con_original.captured_at = lima(2024, 3, 6, 10)
        con_original.captured_at_source = "DateTimeOriginal"
        con_original.save()
        sin_create = Detection.objects.create(station=self.station)
        RecordMetadata.objects.create(
            detection=sin_create,
            date_time_original=lima(2024, 3, 7, 8),
        )
        sin_create.captured_at = lima(2024, 3, 7, 8)
        sin_create.captured_at_source = "DateTimeOriginal"
        sin_create.save()
        reasignar_cortes(self.station)
        self.assertEqual(self.corte.registros.count(), 2)

        response = self.client.post(
            self.url_fuente, {"fuente": "CreateDate"}, headers={"HX-Request": "true"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1 de 2")
        con_original.refresh_from_db()
        sin_create.refresh_from_db()
        # El que tenía CreateDate en abril salió de la ventana de marzo
        self.assertEqual(con_original.captured_at, lima(2024, 4, 20, 9))
        self.assertIsNone(con_original.corte)
        # El otro no cambió: su archivo no trae CreateDate
        self.assertEqual(sin_create.captured_at, lima(2024, 3, 7, 8))
        self.assertEqual(sin_create.corte, self.corte)

    def test_fuente_invalida_rechazada(self):
        response = self.client.post(
            self.url_fuente, {"fuente": "FechaInventada"}, headers={"HX-Request": "true"}
        )
        self.assertContains(response, "no es una de las opciones", status_code=200)

    def test_offset_en_corte_ajeno_da_404(self):
        ajeno = self.crear_proyecto_ajeno("AjenoOffset")
        station_ajena = Station.objects.create(
            project=ajeno, name="E1", latitude=1, longitude=1
        )
        corte_ajeno = Corte.objects.create(
            station=station_ajena, name="X",
            fecha_inicio=lima(2024, 1, 1, 0), fecha_fin=lima(2024, 1, 31, 23),
        )
        url = reverse(
            "core:corte-offset",
            kwargs={"pk": ajeno.pk, "station_pk": station_ajena.pk, "corte_pk": corte_ajeno.pk},
        )
        response = self.client.post(url, {
            "camara_decia": "2024-01-01T00:00", "hora_real": "2024-01-01T01:00",
        })
        self.assertEqual(response.status_code, 404)


# --- T1 ajuste: sugerencia "Aplicar al corte" ---------------------------------

from .models import sugerencias_aplicar_al_corte


class SugerenciaAplicarAlCorteTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="SugerenciaCorte", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.corte = Corte.objects.create(
            station=self.station, name="Corte1",
            fecha_inicio=lima(2026, 6, 1, 0), fecha_fin=lima(2026, 6, 30, 23),
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def registro(self, fuente=None, fecha=None):
        deteccion = Detection.objects.create(
            station=self.station,
            captured_at=fecha or lima(2026, 6, 10, 8),
            captured_at_source=fuente,
        )
        reasignar_cortes(self.station)
        return deteccion

    def test_dos_manuales_sugieren_aplicar_al_corte(self):
        self.registro(fuente="ModifyDate")
        self.registro(fuente="ModifyDate")
        self.registro(fuente="DateTimeOriginal")
        response = self.client.get(self.url_detalle)
        # el ícono del botón es el marcador único (el texto también sale
        # en un comentario del JS de la página)
        self.assertContains(response, "bi-arrow-repeat")
        self.assertContains(response, "ya usan «Modificación EXIF»")

    def test_un_solo_manual_no_sugiere(self):
        self.registro(fuente="FileModifyDate")
        self.registro(fuente="DateTimeOriginal")
        response = self.client.get(self.url_detalle)
        self.assertNotContains(response, "bi-arrow-repeat")

    def test_corte_ya_aplicado_entero_no_sugiere(self):
        self.registro(fuente="ModifyDate")
        self.registro(fuente="ModifyDate")
        self.registro(fuente="ModifyDate")
        sugerencias = sugerencias_aplicar_al_corte(self.station)
        self.assertEqual(sugerencias, [])

    def test_fuentes_automaticas_no_cuentan_como_patron(self):
        self.registro(fuente="CreateDate")
        self.registro(fuente="CreateDate")
        self.registro(fuente="DateTimeOriginal")
        sugerencias = sugerencias_aplicar_al_corte(self.station)
        self.assertEqual(sugerencias, [])

    def test_aplicar_desaparece_la_sugerencia(self):
        self.registro(fuente="ModifyDate", fecha=lima(2026, 6, 5, 8))
        self.registro(fuente="ModifyDate", fecha=lima(2026, 6, 6, 8))
        tercero = self.registro(fuente="DateTimeOriginal", fecha=lima(2026, 6, 7, 8))
        # la acción masiva solo aplica donde el archivo tiene el campo
        RecordMetadata.objects.create(
            detection=tercero, modify_date=lima(2026, 6, 7, 10)
        )
        url = reverse(
            "core:corte-fuente",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk, "corte_pk": self.corte.pk},
        )
        response = self.client.post(
            url, {"fuente": "ModifyDate"}, headers={"HX-Request": "true"}
        )
        self.assertEqual(response.status_code, 200)
        tercero.refresh_from_db()
        self.assertEqual(tercero.captured_at_source, "ModifyDate")
        # Ya no queda nada por aplicar: la sugerencia desaparece
        self.assertEqual(sugerencias_aplicar_al_corte(self.station), [])

    def test_registros_sin_corte_no_generan_sugerencia(self):
        Detection.objects.create(
            station=self.station, captured_at=lima(2026, 8, 1, 8),
            captured_at_source="FileCreateDate",
        )
        Detection.objects.create(
            station=self.station, captured_at=lima(2026, 8, 2, 8),
            captured_at_source="FileCreateDate",
        )
        sugerencias = sugerencias_aplicar_al_corte(self.station)
        self.assertEqual(sugerencias, [])
