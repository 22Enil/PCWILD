"""Suite de ataques — blindaje multi-tenant (2026-11-19).

Cada endpoint de la app recibe visitantes no bienvenidos: el anónimo sin
sesión, el atacante con sesión pero SIN acceso al proyecto de la víctima,
y los ids inventados. La regla de oro (acuerdo con Enil): **404 sin
revelar nada** — ni un byte de datos ajenos, ni pistas en los errores.

Esta suite vive para siempre: cualquier endpoint nuevo que llegue sin
sus pruebas de acceso rompe la compilación de la seguridad.
"""
import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import (
    Detection,
    DetectionJob,
    Prediction,
    ProjectMembership,
    Station,
    TrapProject,
    crear_catalogo_inicial,
)
from .tests_projects import BaseConMiembro

User = get_user_model()


def _png(nombre="x.jpg"):
    buffer = io.BytesIO()
    Image.new("RGB", (6, 6), (90, 90, 90)).save(buffer, format="PNG")
    return SimpleUploadedFile(nombre, buffer.getvalue(), content_type="image/jpeg")


class BlindajeBase(BaseConMiembro):
    """Monta el escenario: una víctima con proyecto rico en datos y un
    atacante autenticado en el MISMO inquilino pero fuera del proyecto."""

    def setUp(self):
        super().setUp()
        self.atacante = User.objects.create_user(
            "atacante", password="Bosque2026!denso"
        )
        ProjectMembership.objects.create(
            user=self.atacante, project=self.tenant, role="member"
        )
        # El atacante tiene SU proyecto (legítimo) en el mismo inquilino:
        # acceso a nada del proyecto de la víctima por el mismo hecho.
        self.proyecto_atacante = TrapProject.objects.create(
            project=self.tenant, created_by=self.atacante,
            name="DelAtacante", project_type="monitoreo",
        )

        self.victima = self.usuario  # el usuario base es la víctima
        self.proyecto = TrapProject.objects.create(
            project=self.tenant, created_by=self.victima,
            name="Secuestrado", project_type="monitoreo", use_ai=True,
        )
        crear_catalogo_inicial(self.proyecto)
        self.estacion = Station.objects.create(
            project=self.proyecto, name="EstacionSecreta",
            latitude=-9.18, longitude=-75.01,
        )
        self.media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=self.media_temp):
            self.deteccion = Detection.objects.create(
                station=self.estacion, original_filename="secreto.jpg",
            )
            self.deteccion.image.save("secreto.jpg", _png("secreto.jpg"))
            Prediction.objects.create(
                detection=self.deteccion, model_name="yolo",
                label="persona", confidence=0.9,
            )
        self.corte = self.proyecto.stations.first().cortes.create(
            name="CorteSecreto",
            fecha_inicio="2026-06-01T12:00:00+00:00",
            fecha_fin="2026-06-30T23:59:00+00:00",
        )
        self.trabajo = DetectionJob.objects.create(
            station=self.estacion, total=1
        )
        self.trabajo.detections.add(self.deteccion)

        self.pk = self.proyecto.pk
        self.st = self.estacion.pk
        self.dt = self.deteccion.pk
        self.co = self.corte.pk

        # Agujas: si ALGUNA aparece en una respuesta ajena, hay fuga.
        self.agujas = ["Secuestrado", "EstacionSecreta", "secreto.jpg", "CorteSecreto"]

    # -- la lista completa de rutas de miembro, con los kwargs de la víctima
    def rutas_miembro(self):
        return [
            ("project-detail", "GET", {"pk": self.pk}, None),
            ("exportar-csv", "GET", {"pk": self.pk}, None),
            ("station-detail", "GET", {"pk": self.pk, "station_pk": self.st}, None),
            ("stations-json", "GET", {"pk": self.pk}, None),
            ("station-records-json", "GET", {"pk": self.pk, "station_pk": self.st}, None),
            ("prediccion-json", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("prediccion-imagen", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("prediccion-descargar", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("estado-video-anotado", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("ver-video-anotado", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("descargar-video-anotado", "GET",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("proyecto-muestreo", "POST", {"pk": self.pk}, {"video_muestreo": "1s"}),
            ("station-create", "POST", {"pk": self.pk}, {"name": "X", "latitude": 1, "longitude": 1}),
            ("station-delete", "POST", {"pk": self.pk, "station_pk": self.st}, None),
            ("add-project-label", "POST", {"pk": self.pk, "station_pk": self.st}, {"global_label_id": 999}),
            ("assign-label", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, {"label_id": "none"}),
            ("eliminar-deteccion", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, {"modo": "liberar"}),
            ("cambiar-fuente-fecha", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, {"fuente": "CreateDate"}),
            ("subir-registro", "POST", {"pk": self.pk, "station_pk": self.st},
             {"archivo": _png("intruso.jpg")}),
            ("bulk-assign-label", "POST", {"pk": self.pk, "station_pk": self.st},
             {"label_id": "none", "detection_ids": str(self.dt)}),
            ("eliminar-lote", "POST", {"pk": self.pk, "station_pk": self.st},
             {"modo": "definitivo", "detection_ids": str(self.dt)}),
            ("corte-create", "POST", {"pk": self.pk, "station_pk": self.st},
             {"name": "Robado", "fecha_inicio": "2026-06-01T12:00",
              "fecha_fin": "2026-06-30T23:59"}),
            ("corte-edit", "POST", {"pk": self.pk, "station_pk": self.st, "corte_pk": self.co},
             {"name": "Robado", "fecha_inicio": "2026-06-01T12:00",
              "fecha_fin": "2026-06-30T23:59"}),
            ("corte-delete", "POST", {"pk": self.pk, "station_pk": self.st, "corte_pk": self.co}, None),
            ("corte-offset", "POST", {"pk": self.pk, "station_pk": self.st, "corte_pk": self.co},
             {"modo": "fecha", "camara_decia": "2026-06-01T12:00", "hora_real": "2026-06-01T12:00"}),
            ("corte-fuente", "POST", {"pk": self.pk, "station_pk": self.st, "corte_pk": self.co},
             {"fuente": "CreateDate"}),
            ("solicitar-video-anotado", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("descartar-video-anotado", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("aceptar-sugerencias-ia", "POST", {"pk": self.pk, "station_pk": self.st},
             {"detection_ids": str(self.dt)}),
            ("aceptar-sugerencia", "POST",
             {"pk": self.pk, "station_pk": self.st, "detection_id": self.dt}, None),
            ("cola-reintentar", "POST", {"pk": self.pk, "station_pk": self.st}, None),
        ]

    def atacar(self, cliente, metodo, url, datos):
        if metodo == "GET":
            return cliente.get(url)
        return cliente.post(url, datos or {})


class AccesosCruzadosTests(BlindajeBase):
    """El corazón del blindaje: atacante autenticado contra TODO."""

    def test_atacante_recibe_404_en_todo_sin_fuga_de_datos(self):
        self.client.force_login(self.atacante)
        with override_settings(MEDIA_ROOT=self.media_temp):
            for nombre, metodo, kwargs, datos in self.rutas_miembro():
                with self.subTest(ruta=nombre):
                    respuesta = self.atacar(
                        self.client, metodo, reverse("core:" + nombre, kwargs=kwargs), datos
                    )
                    self.assertEqual(
                        respuesta.status_code, 404,
                        f"{nombre} no está blindado (devolvió {respuesta.status_code})",
                    )
                    cuerpo = respuesta.content.decode("utf-8", errors="ignore")
                    for aguja in self.agujas:
                        self.assertNotIn(aguja, cuerpo, f"FUGA en {nombre}: {aguja}")

    def test_el_dato_no_cambio_tras_el_ataque(self):
        """El ataque masivo no rompió ni movió nada de la víctima."""
        self.client.force_login(self.atacante)
        with override_settings(MEDIA_ROOT=self.media_temp):
            for nombre, metodo, kwargs, datos in self.rutas_miembro():
                self.atacar(self.client, metodo, reverse("core:" + nombre, kwargs=kwargs), datos)
        self.deteccion.refresh_from_db()
        self.assertIsNone(self.deteccion.eliminado_en)      # no lo borraron
        self.assertEqual(self.deteccion.original_filename, "secreto.jpg")
        self.corte.refresh_from_db()
        self.assertEqual(self.corte.name, "CorteSecreto")   # ni renombraron su corte
        self.assertEqual(self.estacion.name, "EstacionSecreta")
        self.assertTrue(Detection.objects.filter(pk=self.dt).exists())

    def test_anonimo_no_ve_nada_de_miembro(self):
        self.client.logout()
        with override_settings(MEDIA_ROOT=self.media_temp):
            for nombre, metodo, kwargs, datos in self.rutas_miembro():
                with self.subTest(ruta=nombre):
                    respuesta = self.atacar(
                        self.client, metodo, reverse("core:" + nombre, kwargs=kwargs), datos
                    )
                    self.assertEqual(respuesta.status_code, 302, f"{nombre} dejó pasar a un anónimo")
                    self.assertIn("/accounts/login/", respuesta["Location"])

    def test_ids_inventados_rechazados(self):
        """Ids que no existen (o de otros proyectos): 404, sin distinción."""
        self.client.force_login(self.atacante)
        inventados = [
            ("project-detail", "GET", {"pk": 99999}, None),
            ("station-detail", "GET", {"pk": 99999, "station_pk": 99999}, None),
            ("assign-label", "POST",
             {"pk": 99999, "station_pk": 99999, "detection_id": 99999}, {"label_id": "none"}),
        ]
        for nombre, metodo, kwargs, datos in inventados:
            with self.subTest(ruta=nombre):
                respuesta = self.atacar(
                    self.client, metodo, reverse("core:" + nombre, kwargs=kwargs), datos
                )
                self.assertEqual(respuesta.status_code, 404)


class FronterasTests(BlindajeBase):
    """Las otras fronteras: trabajador (token), admin y páginas públicas."""

    def test_api_del_trabajador_cerrada_sin_token(self):
        for nombre in ("api-trabajador-siguiente", "api-trabajador-registro",
                       "api-trabajador-resultados", "api-trabajador-video-anotado"):
            with self.subTest(ruta=nombre):
                respuesta = self.client.post(reverse("core:" + nombre), {})
                self.assertEqual(respuesta.status_code, 403)

    def test_api_con_token_no_encuentra_ids_ajenos_o_inventados(self):
        from unittest.mock import patch
        with override_settings(WORKER_TOKEN="token-cerbero"):
            cabecera = {"HTTP_AUTHORIZATION": "Token token-cerbero"}
            respuesta = self.client.post(
                reverse("core:api-trabajador-video-anotado"),
                data='{"job_id": %d, "ok": true, "ruta": "C:/nada.mp4"}' % self.trabajo.pk,
                content_type="application/json", **cabecera,
            )
            # un trabajo de DETECCIÓN no es trabajo de video_anotado:
            # 404 sin revelar nada (rechazo limpio igual de válido)
            self.assertEqual(respuesta.status_code, 404)
            # y con ids inventados, 404 sin información
            respuesta = self.client.post(
                reverse("core:api-trabajador-video-anotado"),
                data='{"job_id": 987654, "ok": false}', content_type="application/json",
                **cabecera,
            )
            self.assertEqual(respuesta.status_code, 404)

    def test_admin_rechaza_usuarios_normales(self):
        self.client.force_login(self.atacante)
        respuesta = self.client.get("/admin/")
        self.assertIn(respuesta.status_code, (302, 403))

    def test_paginas_publicas_sirven_a_cualquiera(self):
        self.client.logout()
        for url in ("/", "/accounts/login/", "/theme.css"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


class InyeccionesTests(BlindajeBase):
    """Nombres maliciosos no ejecutan nada: Django escapa por defecto."""

    def test_nombre_de_archivo_con_script_no_se_ejecuta(self):
        self.client.force_login(self.victima)
        trapioso = Detection.objects.create(
            station=self.estacion, original_filename="original.jpg",
        )
        trapioso.image.save("trapioso.jpg", _png("trapioso.jpg"))
        # image.save() REESCRIBE original_filename con el nombre guardado
        # (comportamiento registrado): la aguja maliciosa va DESPUÉS, como
        # la dejaría una subida real con nombre malicioso
        Detection.objects.filter(pk=trapioso.pk).update(
            original_filename='<script>alert("x")</script>.jpg'
        )
        url = reverse("core:station-detail",
                      kwargs={"pk": self.pk, "station_pk": self.st})
        respuesta = self.client.get(url)
        self.assertEqual(respuesta.status_code, 200)
        # el nombre viaja ESCAPADO, jamás como etiqueta viva
        self.assertNotIn(b'<script>alert', respuesta.content)
        self.assertIn(b"&lt;script&gt;", respuesta.content)


class EditorLandingAtaquesTests(BlindajeBase):
    """F2.6: el editor de landing es solo para owner/manager (regla: todo
    endpoint nuevo llega con sus pruebas de ataque)."""

    def seccion_victima(self):
        from .models import PageSection
        return PageSection.objects.get_or_create(
            project=self.tenant, title="SeccionSecreta", display_order=1
        )[0]

    def test_atacante_miembro_no_edita_la_landing(self):
        """El atacante es member (mismo inquilino): 403, sin formulario."""
        self.client.force_login(self.atacante)
        rutas = [
            ("landing-hero-editar", {}),
            ("landing-main-editar", {}),
            ("landing-seccion-editar", {"seccion_pk": 0}),
            ("landing-seccion-editar", {"seccion_pk": self.seccion_victima().pk}),
            ("landing-seccion-eliminar", {"seccion_pk": self.seccion_victima().pk}),
            ("landing-seccion-mover", {"seccion_pk": self.seccion_victima().pk, "direccion": "subir"}),
            ("landing-seccion-activar", {"seccion_pk": self.seccion_victima().pk}),
        ]
        for nombre, kwargs in rutas:
            url = reverse("core:" + nombre, kwargs=kwargs)
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 403, nombre)
            respuesta = self.client.post(url, {"title": "Hackeado"})
            self.assertEqual(respuesta.status_code, 403, nombre)
        # y la landing de la víctima no cambió
        landing = self.tenant.landing
        self.assertNotEqual(getattr(landing, "hero_title", None), "Hackeado")
        self.assertNotEqual(getattr(landing, "main_title", None), "Hackeado")

    def test_anonimo_no_alcanza_el_editor(self):
        self.client.logout()
        respuesta = self.client.get(reverse("core:landing-hero-editar"))
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/accounts/login/", respuesta["Location"])

    def test_la_landing_publica_no_muestra_editor_a_extraños(self):
        self.client.force_login(self.atacante)
        respuesta = self.client.get("/")
        self.assertNotContains(respuesta, 'id="modalEditorLanding"')
        self.assertNotContains(respuesta, "landing/editor")
