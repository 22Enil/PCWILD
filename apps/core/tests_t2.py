"""Tests de T2 (F2.4b): predicciones, cola y trabajador.

Pieza 1: modelo Prediction (1:N con el registro, bboxes normalizadas).
"""
import io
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
            "core:subir-registro", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def subir(self, archivos=None):
        """Ajuste 3: la subida es de UN archivo por petición."""
        archivos = archivos or [imagen_png("cam1_0001.jpg"), imagen_png("cam1_0002.jpg")]
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            return [
                self.client.post(self.url_subida, {"archivo": a}) for a in archivos
            ]

    def test_subida_con_ia_crea_un_trabajo_por_archivo(self):
        with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
            self.subir()
        self.assertEqual(self.station.detections.count(), 2)
        trabajos = DetectionJob.objects.filter(station=self.station)
        self.assertEqual(trabajos.count(), 2)  # Ajuste 3: 1 trabajo por archivo
        for trabajo in trabajos:
            self.assertEqual(trabajo.estado, "pendiente")
            self.assertEqual(trabajo.detections.count(), 1)
            self.assertEqual(trabajo.total, 1)
            self.assertEqual(trabajo.intentos, 0)
            self.assertIsNone(trabajo.started_at)

    def test_subida_sin_ia_no_crea_trabajo(self):
        self.trap.use_ai = False
        self.trap.save()
        with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
            self.subir()
        self.assertEqual(DetectionJob.objects.filter(station=self.station).count(), 0)

    def test_subida_rechazada_no_crea_trabajo(self):
        # T3: los videos ya se aceptan; uno FALSO lo caza ffprobe
        falso = SimpleUploadedFile("video.mp4", b"no-imagen", content_type="video/mp4")
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.client.post(self.url_subida, {"archivo": falso})
        self.assertEqual(response.status_code, 422)
        self.assertIn("no es un video válido", response.json()["error"])
        self.assertEqual(DetectionJob.objects.count(), 0)


# --- Pieza 3: endpoints con token del trabajador ------------------------------

import json

from django.test import override_settings
from django.urls import reverse


@override_settings(WORKER_TOKEN="secreto-trabajador")
class EndpointsTrabajadorTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ColaAPI", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_siguiente = reverse("core:api-trabajador-siguiente")
        self.url_resultados = reverse("core:api-trabajador-resultados")
        self.auth = {"HTTP_AUTHORIZATION": "Token secreto-trabajador"}

    def crear_trabajo(self, n=2):
        """Sube n imágenes (con exiftool simulado fallando), UNA por
        petición (Ajuste 3): n trabajos de un registro. Devuelve el más
        viejo (el que el claim tomará primero)."""
        media_temp = tempfile.mkdtemp()
        archivos = [imagen_png(f"cam_{i:03d}.jpg") for i in range(n)]
        url = reverse(
            "core:subir-registro",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        with override_settings(MEDIA_ROOT=media_temp):
            with patch("apps.core.exif.extraer_fechas", side_effect=ExiftoolError("x")):
                for archivo in archivos:
                    self.client.post(url, {"archivo": archivo})
        return DetectionJob.objects.filter(station=self.station).order_by("pk").first()

    def post_json(self, url, cuerpo, auth=True):
        return self.client.post(
            url, json.dumps(cuerpo), content_type="application/json",
            **({} if not auth else self.auth),
        )

    def test_sin_token_da_403(self):
        response = self.client.post(self.url_siguiente)
        self.assertEqual(response.status_code, 403)
        response = self.post_json(self.url_resultados, {"job_id": 1}, auth=False)
        self.assertEqual(response.status_code, 403)

    def test_token_equivalocido_da_403(self):
        response = self.client.post(
            self.url_siguiente, HTTP_AUTHORIZATION="Token incorrecto"
        )
        self.assertEqual(response.status_code, 403)

    def test_sin_trabajos_devuelve_none(self):
        response = self.client.post(self.url_siguiente, **self.auth)
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.json()["trabajo"])

    def test_toma_el_mas_viejo_y_marca_procesando(self):
        trabajo = self.crear_trabajo()
        response = self.client.post(self.url_siguiente, **self.auth)
        datos = response.json()
        self.assertEqual(datos["trabajo"]["id"], trabajo.pk)
        self.assertEqual(datos["trabajo"]["intentos"], 1)
        # Ajuste 3: un trabajo por archivo — este claim entrega SU registro
        self.assertEqual(len(datos["registros"]), 1)
        trabajo.refresh_from_db()
        self.assertEqual(trabajo.estado, "procesando")
        self.assertIsNotNone(trabajo.started_at)
        # cada registro trae id y URL de su imagen
        for registro in datos["registros"]:
            self.assertIn("url", registro)

    def test_el_claim_reintenta_los_exif_fallidos(self):
        self.crear_trabajo()
        with patch(
            "apps.core.exif.extraer_fechas",
            return_value={
                "DateTimeOriginal": timezone.make_aware(
                    __import__("datetime").datetime(2026, 6, 10, 8, 0)
                ),
                "CreateDate": None, "ModifyDate": None,
                "FileModifyDate": None, "FileCreateDate": None,
            },
        ):
            response = self.client.post(self.url_siguiente, **self.auth)
        datos = response.json()
        self.assertEqual(datos["exif_recuperados"], 1)
        deteccion = self.station.detections.first()
        deteccion.refresh_from_db()
        self.assertEqual(deteccion.metadata.estado, "extraido")
        self.assertEqual(deteccion.captured_at_source, "DateTimeOriginal")

    def test_resultados_crean_predicciones_y_cierran_hecho(self):
        trabajo = self.crear_trabajo(n=1)
        self.client.post(self.url_siguiente, **self.auth)
        deteccion = trabajo.detections.first()
        response = self.post_json(self.url_resultados, {
            "job_id": trabajo.pk,
            "estado": "hecho",
            "resultados": [{
                "detection_id": deteccion.pk,
                "model_name": "especies-v1",
                "model_version": "125ep",
                "label": "canis latrans",
                "confidence": 0.88,
                "bboxes": [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4, "extra": "basura"}],
            }],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["predicciones"], 1)
        prediccion = deteccion.predictions.get()
        self.assertEqual(prediccion.label, "canis latrans")
        # el sanitizador dejó solo las claves numéricas de la caja
        self.assertEqual(prediccion.bboxes, [{"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}])
        trabajo.refresh_from_db()
        self.assertEqual(trabajo.estado, "hecho")
        self.assertIsNotNone(trabajo.finished_at)

    def test_resultado_de_registro_ajeno_da_400(self):
        trabajo = self.crear_trabajo(n=1)
        self.client.post(self.url_siguiente, **self.auth)
        ajeno = Detection.objects.create(station=self.station)  # no está en el trabajo
        response = self.post_json(self.url_resultados, {
            "job_id": trabajo.pk,
            "resultados": [{
                "detection_id": ajeno.pk,
                "model_name": "m", "label": "x", "confidence": 0.5,
            }],
        })
        self.assertEqual(response.status_code, 400)

    def test_confianza_fuera_de_rango_da_400_y_no_crea(self):
        trabajo = self.crear_trabajo(n=1)
        self.client.post(self.url_siguiente, **self.auth)
        deteccion = trabajo.detections.first()
        response = self.post_json(self.url_resultados, {
            "job_id": trabajo.pk,
            "resultados": [{
                "detection_id": deteccion.pk,
                "model_name": "m", "label": "x", "confidence": 1.5,
            }],
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(Prediction.objects.count(), 0)

    def test_estado_error_guarda_el_mensaje(self):
        trabajo = self.crear_trabajo(n=1)
        self.client.post(self.url_siguiente, **self.auth)
        response = self.post_json(self.url_resultados, {
            "job_id": trabajo.pk, "estado": "error", "error": "sin memoria",
            "resultados": [],
        })
        self.assertEqual(response.status_code, 200)
        trabajo.refresh_from_db()
        self.assertEqual(trabajo.estado, "error")
        self.assertEqual(trabajo.error, "sin memoria")

    def test_trabajo_cerrado_rechaza_reentrega(self):
        trabajo = self.crear_trabajo(n=1)
        self.client.post(self.url_siguiente, **self.auth)
        deteccion = trabajo.detections.first()
        cuerpo = {
            "job_id": trabajo.pk, "resultados": [{
                "detection_id": deteccion.pk,
                "model_name": "m", "label": "x", "confidence": 0.5,
            }],
        }
        self.post_json(self.url_resultados, cuerpo)
        response = self.post_json(self.url_resultados, cuerpo)
        self.assertEqual(response.status_code, 409)


# --- Pieza 5: badge "Sugerencia IA" + estados de cola -------------------------

from .models import DetectionJob


class SugerenciaIATests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="BadgeIA", project_type="monitoreo", use_ai=True,
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def registro_con_prediccion(self, etiqueta="persona", confianza=0.91, validar=False):
        deteccion = Detection.objects.create(station=self.station)
        crear_prediction(deteccion, label=etiqueta, confidence=confianza)
        if validar:
            deteccion.label = None  # validado con etiqueta aparte en tests de F2.5
        return deteccion

    def test_sugerencia_ia_devuelve_la_mas_reciente(self):
        deteccion = Detection.objects.create(station=self.station)
        vieja = crear_prediction(deteccion, label="objeto", confidence=0.5)
        nueva = crear_prediction(deteccion, label="persona", confidence=0.9)
        Prediction.objects.filter(pk=vieja.pk).update(
            created_at=timezone.now() - timedelta(minutes=5)
        )
        Prediction.objects.filter(pk=nueva.pk).update(created_at=timezone.now())
        self.assertEqual(deteccion.sugerencia_ia.label, "persona")

    def test_tarjeta_muestra_badge_azul_con_porcentaje(self):
        self.registro_con_prediccion("persona", 0.91)
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "sugerencia-badge")
        self.assertContains(response, "IA: persona 91%")

    def test_tarjeta_sin_predicciones_no_muestra_badge(self):
        Detection.objects.create(station=self.station)
        response = self.client.get(self.url_detalle)
        # (el JS de la página menciona .sugerencia-badge; la aguja segura
        # es el markup del badge azul)
        self.assertNotContains(response, "text-truncate sugerencia-badge")

    def test_registro_validado_muestra_badge_gris_atendido(self):
        deteccion = self.registro_con_prediccion("persona", 0.91)
        deteccion.is_validated = True
        deteccion.save()
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "IA ✓")
        self.assertNotContains(response, "IA: persona 91%")

    def test_json_del_modal_lleva_la_sugerencia(self):
        self.registro_con_prediccion("canis latrans", 0.87)
        url = reverse(
            "core:station-records-json",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        response = self.client.get(url)
        sugerencia = response.json()["registros"][0]["sugerencia"]
        self.assertEqual(sugerencia["label"], "canis latrans")
        self.assertEqual(sugerencia["confianza"], 0.87)

    def test_boton_aceptar_ia_con_wrapper_para_refresco(self):
        """El botón vive fuera de la galería: su wrapper es el ancla que
        permite refrescarlo tras cada aceptación (lote o unitario)."""
        self.registro_con_prediccion("persona", 0.9)
        response = self.client.get(self.url_detalle)
        self.assertContains(response, 'id="aceptarIAWrapper"')
        self.assertContains(response, "btnAceptarIA")
        self.assertContains(response, "Aceptar IA")

    def test_tira_de_cola_muestra_pendientes(self):
        job = self.station.detection_jobs.create()
        job.detections.set([Detection.objects.create(station=self.station)])
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "1 en cola")
        self.assertContains(response, "id=\"colaIA\"")

    def test_reintentar_devuelve_errores_a_pendiente(self):
        trabajo = self.station.detection_jobs.create(estado="error", error="sin memoria")
        url = reverse(
            "core:cola-reintentar",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        response = self.client.post(url, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 200)
        trabajo.refresh_from_db()
        self.assertEqual(trabajo.estado, "pendiente")
        self.assertEqual(trabajo.error, "")
        # el botón de reintentar ya no aparece (no quedan errores)
        self.assertNotContains(response, "Reintentar")


# --- Pieza 6: aceptar sugerencia IA -------------------------------------------

from .models import GlobalLabel, Label, etiqueta_desde_sugerencia


class EtiquetaDesdeSugerenciaTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Mapeo", project_type="monitoreo",
        )
        from .models import crear_catalogo_inicial
        crear_catalogo_inicial(self.trap)

    def test_persona_mapea_a_la_excepcion(self):
        etiqueta = etiqueta_desde_sugerencia(self.trap, "persona")
        self.assertEqual(etiqueta.common_name, "Persona")

    def test_vehiculo_cuenta_como_persona(self):
        self.assertEqual(etiqueta_desde_sugerencia(self.trap, "car").common_name, "Persona")

    def test_vacio_mapea_con_y_sin_acento(self):
        self.assertEqual(etiqueta_desde_sugerencia(self.trap, "vacío").common_name, "Vacío")

    def test_especie_del_proyecto_por_nombre(self):
        grupo = self.trap.label_groups.first()
        grupo.labels.create(common_name="Coyote", scientific_name="Canis latrans")
        por_comun = etiqueta_desde_sugerencia(self.trap, "coyote")
        por_cientifico = etiqueta_desde_sugerencia(self.trap, "canis latrans")
        self.assertEqual(por_comun.common_name, "Coyote")
        self.assertEqual(por_cientifico.common_name, "Coyote")

    def test_especie_nueva_del_catalogo_global_se_agrega(self):
        GlobalLabel.objects.get_or_create(
            common_name="Puma concolor", scientific_name="Puma concolor"
        )[0]
        antes = Label.objects.filter(group__project=self.trap).count()
        etiqueta = etiqueta_desde_sugerencia(self.trap, "puma concolor")
        self.assertEqual(etiqueta.common_name, "Puma concolor")
        self.assertEqual(
            Label.objects.filter(group__project=self.trap).count(), antes + 1
        )
        # y una segunda llamada no duplica
        etiqueta_desde_sugerencia(self.trap, "Puma concolor")
        self.assertEqual(Label.objects.filter(group__project=self.trap).count(), antes + 1)

    def test_desconocida_devuelve_none(self):
        self.assertIsNone(etiqueta_desde_sugerencia(self.trap, "aliens"))


class AceptarSugerenciaIATests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="AceptarIA", project_type="monitoreo",
        )
        from .models import crear_catalogo_inicial
        crear_catalogo_inicial(self.trap)
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_lote = reverse(
            "core:aceptar-sugerencias-ia",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def registro(self, etiqueta_ia=None):
        deteccion = Detection.objects.create(station=self.station)
        if etiqueta_ia:
            crear_prediction(deteccion, label=etiqueta_ia, confidence=0.9)
        return deteccion

    def test_lote_acepta_solo_pendientes_con_sugerencia_mapeable(self):
        con_persona = self.registro("persona")
        sin_sugerencia = self.registro()
        no_mapeable = self.registro("aliens")

        response = self.client.post(self.url_lote, {
            "detection_ids": ",".join(str(d.pk) for d in (con_persona, sin_sugerencia, no_mapeable)),
            "page": "1", "estado": "todos",
        }, headers={"HX-Request": "true"})

        self.assertEqual(response.status_code, 200)
        con_persona.refresh_from_db()
        sin_sugerencia.refresh_from_db()
        no_mapeable.refresh_from_db()
        self.assertEqual(con_persona.label.common_name, "Persona")
        self.assertTrue(con_persona.is_validated)
        self.assertFalse(con_persona.is_corrected)  # aceptar IA ≠ corregir
        self.assertIsNone(sin_sugerencia.label)
        self.assertIsNone(no_mapeable.label)
        detalle = response["HX-Trigger"]
        self.assertIn('"aceptadas": 1', detalle)
        self.assertIn('"sin_sugerencia": 1', detalle)
        self.assertIn('"sin_mapeo": 1', detalle)

    def test_lote_ignora_ya_etiquetados_aunque_lleguen_en_los_ids(self):
        deteccion = self.registro("persona")
        deteccion.label = Label.objects.filter(
            group__project=self.trap, common_name="Vacío"
        ).first()
        deteccion.is_validated = True
        deteccion.save()

        self.client.post(self.url_lote, {
            "detection_ids": str(deteccion.pk), "page": "1", "estado": "todos",
        }, headers={"HX-Request": "true"})

        deteccion.refresh_from_db()
        self.assertEqual(deteccion.label.common_name, "Vacío")  # intacta

    def test_aceptar_individual_por_badge(self):
        deteccion = self.registro("vacio")
        url = reverse(
            "core:aceptar-sugerencia",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": deteccion.pk,
            },
        )
        response = self.client.post(url, headers={"HX-Request": "true"})
        self.assertEqual(response.status_code, 200)
        deteccion.refresh_from_db()
        self.assertEqual(deteccion.label.common_name, "Vacío")
        self.assertTrue(deteccion.is_validated)
        self.assertFalse(deteccion.is_corrected)
        # la tarjeta re-renderizada muestra la sugerencia atendida
        self.assertContains(response, "IA ✓")

    def test_etiquetado_manual_cuenta_como_correccion(self):
        deteccion = self.registro("persona")
        url = reverse(
            "core:assign-label",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": deteccion.pk,
            },
        )
        vacio = Label.objects.filter(
            group__project=self.trap, common_name="Vacío"
        ).first()
        self.client.post(url, {"label_id": vacio.pk}, headers={"HX-Request": "true"})
        deteccion.refresh_from_db()
        self.assertTrue(deteccion.is_corrected)  # manual = corregir (acta T2)

    def test_sin_ids_da_400(self):
        response = self.client.post(self.url_lote, {"detection_ids": ""})
        self.assertEqual(response.status_code, 400)


# --- Pieza 7: "Ver predicción" -------------------------------------------------

from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile as _SUF
from PIL import Image as _PILImage


class VerPrediccionTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="VerPred", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        media_temp = tempfile.mkdtemp()
        self.override = override_settings(MEDIA_ROOT=media_temp)
        self.override.enable()
        buffer = io.BytesIO()
        _PILImage.new("RGB", (300, 200), (30, 90, 40)).save(buffer, format="JPEG")
        archivo = _SUF("cam_0001.jpg", buffer.getvalue(), content_type="image/jpeg")
        self.detection = self.station.detections.create(image=archivo)
        crear_prediction(
            self.detection, label="persona", confidence=0.91,
            bboxes=[{"x": 0.2, "y": 0.2, "w": 0.4, "h": 0.5}],
        )

    def tearDown(self):
        self.override.disable()
        super().tearDown()

    def url(self, sufijo, detection_id=None):
        return reverse(
            f"core:prediccion-{sufijo}",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": detection_id or self.detection.pk,
            },
        )

    def test_json_lista_toda_la_cadena(self):
        response = self.client.get(self.url("json"))
        datos = response.json()
        self.assertEqual(datos["archivo"], "cam_0001.jpg")
        self.assertEqual(datos["sugerencia"]["label"], "persona")
        self.assertEqual(len(datos["predicciones"]), 1)
        # "Guardar copia" retirado (acuerdo 2026-11-19): el json ya no
        # reporta copias persistentes — conservar = descargar.
        self.assertNotIn("guardada", datos)

    def test_imagen_se_dibuja_bajo_demanda_con_las_cajas(self):
        response = self.client.get(self.url("imagen"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        # misma dimensión que la original, con contenido anotado
        con_cajas = _PILImage.open(io.BytesIO(response.content))
        self.assertEqual(con_cajas.size, (300, 200))

    def test_descargar_sirve_jpg_con_nombre_convencional(self):
        response = self.client.get(self.url("descargar"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/jpeg")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn(".jpg", response["Content-Disposition"])
        # es la imagen anotada de verdad
        con_cajas = _PILImage.open(io.BytesIO(response.content))
        self.assertEqual(con_cajas.size, (300, 200))
        # y no deja copia en el servidor
        ruta_espejo = self.detection.image.name.replace("/records/", "/records_ia/")
        self.assertFalse(default_storage.exists(ruta_espejo))

    def test_sin_predicciones_da_404(self):
        buffer = io.BytesIO()
        _PILImage.new("RGB", (60, 40)).save(buffer, format="JPEG")
        otra = self.station.detections.create(
            image=_SUF("vacia.jpg", buffer.getvalue(), content_type="image/jpeg")
        )
        response = self.client.get(self.url("json", detection_id=otra.pk))
        self.assertEqual(response.status_code, 404)

    def test_tarjeta_lleva_boton_ojo_solo_con_sugerencia(self):
        url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )
        response = self.client.get(url_detalle)
        self.assertContains(response, "btn-ver-prediccion")


# --- Pieza 8: traducción de las clases del clasificador real ------------------

class SinonimosEspeciesTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Sinonimos", project_type="monitoreo",
        )
        from .models import crear_catalogo_inicial
        crear_catalogo_inicial(self.trap)
        # catálogo global con las especies del clasificador real
        from .models import GlobalLabel as GL
        GL.objects.get_or_create(common_name="Coyote", defaults={"scientific_name": "Canis latrans"})
        GL.objects.get_or_create(common_name="Perro", defaults={"scientific_name": "Canis lupus familiaris"})
        GL.objects.get_or_create(common_name="Zorro gris", defaults={"scientific_name": "Urocyon cinereoargenteus"})

    def test_clases_en_ingles_del_modelo_mapean_y_se_agregan(self):
        for cruda, esperada in [("coyote", "Coyote"), ("dog", "Perro"), ("gray_fox", "Zorro gris")]:
            etiqueta = etiqueta_desde_sugerencia(self.trap, cruda)
            self.assertEqual(etiqueta.common_name, esperada, f"falló {cruda}")

    def test_animal_generico_no_mapea(self):
        self.assertIsNone(etiqueta_desde_sugerencia(self.trap, "animal"))


class OverlayConEtiquetasTests(VerPrediccionTests):
    """Cajas con etiqueta+conf por caja (trabajador real) dibujan su tag."""

    def test_imagen_con_cajas_etiquetadas_renderiza(self):
        from apps.core.models import Prediction as P
        P.objects.all().delete()
        crear_prediction(
            self.detection, label="persona", confidence=0.92,
            bboxes=[
                {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.4, "label": "persona", "conf": 0.92},
                {"x": 0.55, "y": 0.3, "w": 0.2, "h": 0.3},  # sin etiqueta (vieja)
            ],
        )
        response = self.client.get(self.url("imagen"))
        self.assertEqual(response.status_code, 200)
        con_tags = _PILImage.open(io.BytesIO(response.content))
        self.assertEqual(con_tags.size, (300, 200))
