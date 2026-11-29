"""Tests de la F2.1: lista de proyectos y wizard de creación robusto."""
import io
import tempfile
from datetime import date, datetime

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .forms import Paso1Form
from .models import ProjectMembership, Projects, Station, TrapProject, TrapProjectAccess
from .views import WIZARD_SESSION_KEY

User = get_user_model()


def imagen_png(nombre="portada.png", color=(60, 120, 60)):
    buffer = io.BytesIO()
    Image.new("RGB", (6, 6), color).save(buffer, format="PNG")
    return SimpleUploadedFile(nombre, buffer.getvalue(), content_type="image/png")


class BaseConMiembro(TestCase):
    def setUp(self):
        self.tenant = Projects.objects.get(name="PCWILD")
        self.usuario = User.objects.create_user("creador", password="Bosque2026!denso")
        ProjectMembership.objects.create(
            user=self.usuario, project=self.tenant, role="member"
        )
        self.client.force_login(self.usuario)
        self.url_lista = reverse("core:project-list")

    def crear_proyecto_ajeno(self, nombre="Ajeno"):
        otro = User.objects.create_user(f"dueno_{nombre.lower()}", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=otro, project=self.tenant, role="member")
        return TrapProject.objects.create(
            project=self.tenant, created_by=otro, name=nombre, project_type="monitoreo"
        )


class ListaProyectosTests(BaseConMiembro):
    def test_miembro_ve_sus_proyectos(self):
        TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Siurana", project_type="investigacion",
        )
        response = self.client.get(self.url_lista)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Siurana")

    def test_no_ve_proyectos_de_otros(self):
        self.crear_proyecto_ajeno("SecretoDeOtro")
        response = self.client.get(self.url_lista)
        self.assertNotContains(response, "SecretoDeOtro")

    def test_colaborador_si_ve_el_proyecto(self):
        ajeno = self.crear_proyecto_ajeno("Compartido")
        TrapProjectAccess.objects.create(
            user=self.usuario, trap_project=ajeno, role="collaborator"
        )
        response = self.client.get(self.url_lista)
        self.assertContains(response, "Compartido")

    def test_anonimo_redirige_a_login(self):
        self.client.logout()
        response = self.client.get(self.url_lista)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_sin_membresia_del_inquilino_recibe_403(self):
        intruso = User.objects.create_user("intruso", password="Bosque2026!denso")
        self.client.force_login(intruso)
        response = self.client.get(self.url_lista)
        self.assertEqual(response.status_code, 403)


class WizardTests(BaseConMiembro):
    def url_paso(self, paso):
        return reverse("core:project-create-step", kwargs={"step": paso})

    def post_paso(self, paso, datos, **extra):
        return self.client.post(self.url_paso(paso), datos, **extra)

    def test_flujo_completo_crea_proyecto_y_acceso(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            respuesta1 = self.post_paso(
                1,
                {
                    "name": "Quebrada",
                    "organization": "Instituto de Ecología",
                    "description": "Bosque nublado, 2600 msnm",
                    "project_type": "investigacion",
                    "start_date": "2026-01-10",
                    "end_date": "2026-06-30",
                    "cover_image": imagen_png(),
                },
            )
            self.assertRedirects(respuesta1, self.url_paso(2))
            self.assertTrue(default_storage.exists("temp/"))

            respuesta2 = self.post_paso(
                2,
                {
                    "country": "Perú",
                    "state": "Cusco",
                    "region": "Valle Sagrado",
                    "site_description": "Quebrada húmeda",
                    "ecosystem": "bosque",
                },
            )
            self.assertRedirects(respuesta2, self.url_paso(3))

            respuesta3 = self.post_paso(
                3,
                {
                    "sampling_type": "sistematico",
                    "stations_count": "8",
                    "check_interval": "30",
                    "study_objective": "Abundancia de mamíferos medianos",
                },
            )
            self.assertRedirects(respuesta3, self.url_paso(4))

            respuesta4 = self.post_paso(
                4,
                {
                    "use_ai": "on",
                    "formato_fecha": "dd-mm-aaaa",
                    "formato_hora": "24h",
                    "formato_mes": "letra",
                    "zona_horaria": "America/Mexico_City",
                    "notes": "Primer ciclo",
                },
                follow=True,
            )
            self.assertRedirects(respuesta4, self.url_lista)

        trap = TrapProject.objects.get(name="Quebrada")
        self.assertEqual(trap.project, self.tenant)
        self.assertEqual(trap.created_by, self.usuario)
        self.assertEqual(trap.start_date, date(2026, 1, 10))
        self.assertEqual(trap.end_date, date(2026, 6, 30))
        self.assertEqual(trap.country, "Perú")
        self.assertEqual(trap.stations_count, 8)
        self.assertTrue(trap.use_ai)
        self.assertFalse(trap.allow_bulk_upload)

        acceso = TrapProjectAccess.objects.get(trap_project=trap)
        self.assertEqual(acceso.user, self.usuario)
        self.assertEqual(acceso.role, "creator")

        # La portada quedó en su ruta definitiva y el temporal se limpió
        self.assertIn("quebrada", trap.cover_image.name)
        self.assertNotIn("temp/", trap.cover_image.name)

        # La sesión del wizard quedó limpia
        self.assertNotIn(WIZARD_SESSION_KEY, self.client.session)

        # El mensaje de éxito fue visible al llegar a la lista
        self.assertContains(respuesta4, "creado con éxito")

    def test_no_se_pueden_saltar_pasos(self):
        response = self.client.get(self.url_paso(3))
        self.assertRedirects(response, self.url_paso(1))

        # Y por POST tampoco
        response = self.post_paso(4, {"use_ai": "on"})
        self.assertRedirects(response, self.url_paso(1))
        self.assertEqual(TrapProject.objects.count(), 0)

    def test_paso1_invalido_no_avanza_ni_crea(self):
        response = self.post_paso(1, {"project_type": "investigacion"})
        self.assertEqual(response.status_code, 200)  # vuelve a mostrar el form
        self.assertContains(response, "Este campo es obligatorio")
        self.assertEqual(TrapProject.objects.count(), 0)
        self.assertNotIn("paso1", self.client.session.get(WIZARD_SESSION_KEY, {}))

    def test_paso1_rechaza_nombre_duplicado_en_el_inquilino(self):
        self.crear_proyecto_ajeno("Ocupado")
        response = self.post_paso(
            1, {"name": "ocupado", "project_type": "monitoreo"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ya existe un proyecto con ese nombre")

    def test_paso1_rechaza_fechas_invertidas(self):
        response = self.post_paso(
            1,
            {
                "name": "Fechas",
                "project_type": "monitoreo",
                "start_date": "2026-05-01",
                "end_date": "2026-01-01",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "anterior a la de inicio")

    def test_portada_que_excede_tamano_es_rechazada(self):
        """La regla de tamaño vive en el formulario (validación de servidor)."""
        portada = imagen_png()
        portada.size = 6 * 1024 * 1024  # simula 6 MB
        form = Paso1Form(
            tenant=self.tenant,
            data={"name": "PortadaGrande", "project_type": "monitoreo"},
            files={"cover_image": portada},
        )
        self.assertFalse(form.is_valid())
        self.assertIn("no puede superar", str(form.errors["cover_image"]))

    def test_volver_a_un_paso_completado_muestra_sus_datos(self):
        self.post_paso(1, {"name": "Revisable", "project_type": "monitoreo"})
        response = self.client.get(self.url_paso(1))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Revisable")

    def test_cancelar_limpia_la_sesion_del_wizard(self):
        self.post_paso(1, {"name": "Cancelable", "project_type": "monitoreo"})
        self.assertIn("paso1", self.client.session[WIZARD_SESSION_KEY])
        response = self.client.get(self.url_paso(1) + "?cancelar=1")
        self.assertRedirects(response, self.url_lista)
        self.assertNotIn(WIZARD_SESSION_KEY, self.client.session)
        self.assertEqual(TrapProject.objects.count(), 0)

    def test_sin_membresia_recibe_403(self):
        intruso = User.objects.create_user("curioso", password="Bosque2026!denso")
        self.client.force_login(intruso)
        response = self.client.get(self.url_paso(1))
        self.assertEqual(response.status_code, 403)

    def test_form_paso1_valida_tenant_correcto(self):
        form = Paso1Form(
            tenant=self.tenant,
            data={"name": "Siurana", "project_type": "investigacion"},
        )
        self.assertTrue(form.is_valid())


class EstacionesTests(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConMapa", project_type="monitoreo",
        )
        self.url_detalle = reverse("core:project-detail", kwargs={"pk": self.trap.pk})
        self.url_crear = reverse("core:station-create", kwargs={"pk": self.trap.pk})
        self.url_json = reverse("core:stations-json", kwargs={"pk": self.trap.pk})

    # -- Accesos ------------------------------------------------------------

    def test_detalle_del_creador(self):
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ConMapa")

    def test_detalle_de_otro_sin_acceso_da_404(self):
        """No basta ser miembro del inquilino: sin acceso al proyecto, 404."""
        self.crear_proyecto_ajeno()  # asegura contexto
        response = self.client.get(
            reverse(
                "core:project-detail",
                kwargs={"pk": self.crear_proyecto_ajeno("AjenoDetalle").pk},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_detalle_anonimo_redirige(self):
        self.client.logout()
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 302)

    def test_colaborador_ve_el_detalle(self):
        TrapProjectAccess.objects.create(
            user=self.usuario, trap_project=self.trap, role="collaborator"
        )
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)

    # -- Crear estación (HTMX) ----------------------------------------------

    def test_crear_estacion_htmx(self):
        response = self.client.post(
            self.url_crear,
            {"name": "Estación Quebrada", "latitude": "-13.141700", "longitude": "-72.541900"},
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Estación Quebrada")
        self.assertIn("stations:changed", response["HX-Trigger"])
        self.assertIn("station:created", response["HX-Trigger"])
        # Regresion: el parcial trae su propio ancla para sobrevivir swaps consecutivos
        self.assertContains(response, 'id="stationsColumn"')
        self.assertTrue(
            Station.objects.filter(project=self.trap, name="Estación Quebrada").exists()
        )

    def test_crear_estacion_sin_htmx_redirige(self):
        response = self.client.post(
            self.url_crear,
            {"name": "Clásica", "latitude": "10.5", "longitude": "-75.0"},
        )
        self.assertRedirects(response, self.url_detalle)
        self.assertTrue(Station.objects.filter(name="Clásica").exists())

    def test_latitud_fuera_de_rango_rechazada(self):
        response = self.client.post(
            self.url_crear,
            {"name": "Rara", "latitude": "95", "longitude": "-75.0"},
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "La latitud no puede superar 90°.")
        self.assertFalse(Station.objects.filter(name="Rara").exists())

    def test_longitud_fuera_de_rango_rechazada(self):
        response = self.client.post(
            self.url_crear,
            {"name": "Rara", "latitude": "10.0", "longitude": "200"},
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "La longitud no puede superar 180°.")
        self.assertFalse(Station.objects.filter(name="Rara").exists())

    def test_nombre_duplicado_rechazado(self):
        Station.objects.create(
            project=self.trap, name="Puesto 1", latitude=1, longitude=1
        )
        response = self.client.post(
            self.url_crear,
            {"name": "puesto 1", "latitude": "2", "longitude": "2"},
            headers={"HX-Request": "true"},
        )
        self.assertContains(response, "Ya existe una estación con ese nombre")
        self.assertEqual(Station.objects.filter(project=self.trap).count(), 1)

    def test_otro_usuario_no_puede_crear(self):
        intruso = User.objects.create_user("intruso2", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=intruso, project=self.tenant, role="member")
        self.client.force_login(intruso)
        response = self.client.post(
            self.url_crear, {"name": "Hack", "latitude": "1", "longitude": "1"}
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(Station.objects.filter(name="Hack").exists())

    # -- Borrar y JSON --------------------------------------------------------

    def test_borrar_estacion_htmx(self):
        station = Station.objects.create(
            project=self.trap, name="Efímera", latitude=-9, longitude=-75
        )
        response = self.client.post(
            reverse(
                "core:station-delete",
                kwargs={"pk": self.trap.pk, "station_pk": station.pk},
            ),
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertIn("stations:changed", response["HX-Trigger"])
        self.assertIn("station:deleted", response["HX-Trigger"])
        # Regresion: el parcial trae su propio ancla para sobrevivir swaps consecutivos
        self.assertContains(response, 'id="stationsColumn"')
        self.assertNotContains(response, "Efímera")
        self.assertFalse(Station.objects.filter(pk=station.pk).exists())

    def test_borrar_estacion_de_otro_proyecto_da_404(self):
        ajeno = self.crear_proyecto_ajeno("ConEstaciones")
        station = Station.objects.create(
            project=ajeno, name="DeOtro", latitude=1, longitude=1
        )
        response = self.client.post(
            reverse(
                "core:station-delete",
                kwargs={"pk": ajeno.pk, "station_pk": station.pk},
            )
        )
        self.assertEqual(response.status_code, 404)
        self.assertTrue(Station.objects.filter(pk=station.pk).exists())

    def test_json_de_estaciones(self):
        Station.objects.create(
            project=self.trap, name="JsonPoint", latitude="-9.19", longitude="-75.01"
        )
        response = self.client.get(self.url_json)
        self.assertEqual(response.status_code, 200)
        contenido = response.json()
        self.assertEqual(contenido["stations"][0]["name"], "JsonPoint")
        self.assertEqual(contenido["stations"][0]["lat"], -9.19)


class SubidaRegistrosTests(BaseConMiembro):
    """F2.3: página de estación y subida de registros con validación real."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConRegistros", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )
        self.url_subida = reverse(
            "core:subir-registro", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )

    def subir(self, uploaded):
        """Ajuste 3: un archivo por petición (como la cola del navegador)."""
        return self.client.post(self.url_subida, {"archivo": uploaded})

    # -- Página de estación ---------------------------------------------------

    def test_detalle_de_estacion_del_creador(self):
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "E1")
        self.assertContains(response, "Subir registros")

    def test_detalle_de_estacion_sin_acceso_da_404(self):
        ajeno = self.crear_proyecto_ajeno("AjenoConEstacion")
        station_ajena = Station.objects.create(
            project=ajeno, name="Secreta", latitude=1, longitude=1
        )
        response = self.client.get(
            reverse(
                "core:station-detail",
                kwargs={"pk": ajeno.pk, "station_pk": station_ajena.pk},
            )
        )
        self.assertEqual(response.status_code, 404)

    def test_detalle_anonimo_redirige(self):
        self.client.logout()
        response = self.client.get(self.url_detalle)
        self.assertEqual(response.status_code, 302)

    # -- Subida ----------------------------------------------------------------

    def test_subida_dos_imagenes_validas(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            self.subir(imagen_png("cam1_0001.jpg"))
            self.subir(imagen_png("cam1_0002.jpg"))
        self.assertEqual(self.station.detections.count(), 2)
        nombres = set(
            self.station.detections.values_list("original_filename", flat=True)
        )
        self.assertEqual(nombres, {"cam1_0001.jpg", "cam1_0002.jpg"})
        # Las imágenes quedaron guardadas bajo la ruta del proyecto/estación
        for detection in self.station.detections.all():
            self.assertIn("records/", detection.image.name)

    def test_sin_limite_de_cantidad(self):
        """Ajuste 3: los topes de cantidad desaparecieron (la cola no se
        cansa) — 25 archivos seguidos, todos admitidos."""
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            for i in range(25):
                response = self.subir(imagen_png(f"tanda_{i:02d}.jpg"))
                self.assertEqual(response.status_code, 200, f"falló el archivo {i}")
        self.assertEqual(self.station.detections.count(), 25)

    def test_video_falso_rechazado_por_ffprobe(self):
        """T3: los videos YA se aceptan; uno FALSO se detecta con ffprobe."""
        video = SimpleUploadedFile("corte.avi", b"no-es-un-video", content_type="video/x-msvideo")
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.subir(video)
        self.assertEqual(response.status_code, 422)
        self.assertIn("no es un video válido", response.json()["error"])
        self.assertEqual(self.station.detections.count(), 0)

    def test_extension_no_permitida_rechazada(self):
        gif = SimpleUploadedFile("foto.gif", b"gif", content_type="image/gif")
        response = self.subir(gif)
        self.assertEqual(response.status_code, 422)
        self.assertIn("formato no permitido", response.json()["error"])
        self.assertEqual(self.station.detections.count(), 0)

    def test_archivo_falso_rechazado_por_pillow(self):
        falso = SimpleUploadedFile("trucho.jpg", b"esto no es una imagen", content_type="image/jpeg")
        response = self.subir(falso)
        self.assertEqual(response.status_code, 422)
        self.assertIn("no es una imagen válida", response.json()["error"])
        self.assertEqual(self.station.detections.count(), 0)

    def test_subida_sin_acceso_da_404(self):
        intruso = User.objects.create_user("intruso3", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=intruso, project=self.tenant, role="member")
        self.client.force_login(intruso)
        with override_settings(MEDIA_ROOT=tempfile.mkdtemp()):
            response = self.subir(imagen_png("x.jpg"))
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.station.detections.count(), 0)

    def test_validador_rechaza_sobretamano(self):
        """La regla de tamaño vive en el validador (unidad). El tope subió
        a 30 MB en el Ajuste 3 — se prueba parcheando la constante, no
        fabricando el peso exacto del día."""
        from unittest.mock import patch
        from . import forms
        from .forms import validar_registro_imagen
        grande = imagen_png("grande.jpg")
        grande.size = forms.MAX_POR_ARCHIVO_MB * 1024 * 1024 + 1
        with patch.object(forms, "MAX_POR_ARCHIVO_MB", 1):
            error = validar_registro_imagen(grande)
        self.assertIsNotNone(error)
        self.assertIn("1 MB", error)

    def test_validador_acepta_imagen_correcta(self):
        from .forms import validar_registro_imagen
        self.assertIsNone(validar_registro_imagen(imagen_png("buena.jpg")))

    # -- Paginación -------------------------------------------------------------

    def test_galeria_pagina_de_12(self):
        for i in range(14):
            self.station.detections.create(
                image=None, original_filename=f"foto_{i:03d}.jpg"
            )
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "foto_013.jpg")  # la más nueva, página 1
        response_pag2 = self.client.get(self.url_detalle + "?page=2")
        self.assertContains(response_pag2, "foto_000.jpg")


class CatalogoEtiquetasTests(BaseConMiembro):
    """F2.5 Pieza A: catálogo global, catálogo por proyecto y selector."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConEtiquetas", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail", kwargs={"pk": self.trap.pk, "station_pk": self.station.pk}
        )
        self.url_agregar = reverse(
            "core:add-project-label",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def test_catalogo_global_sembrado(self):
        from .models import GlobalLabel
        nombres = set(GlobalLabel.objects.values_list("common_name", flat=True))
        self.assertIn("Vacío", nombres)
        self.assertIn("Persona", nombres)
        self.assertIn("Mazama americana", nombres)
        self.assertEqual(GlobalLabel.objects.filter(is_exception=True).count(), 2)

    def test_proyecto_nuevo_nace_con_excepciones(self):
        from .models import Label, crear_catalogo_inicial
        crear_catalogo_inicial(self.trap)
        nombres = set(
            Label.objects.filter(group__project=self.trap).values_list(
                "common_name", flat=True
            )
        )
        self.assertEqual(nombres, {"Vacío", "Persona"})

    def test_wizard_crea_catalogo_con_excepciones(self):
        """El flujo completo del wizard deja el proyecto con Vacío/Persona."""
        url_paso = lambda n: reverse("core:project-create-step", kwargs={"step": n})
        self.client.post(url_paso(1), {"name": "ConCatalogo", "project_type": "monitoreo"})
        self.client.post(url_paso(2), {})
        self.client.post(url_paso(3), {})
        self.client.post(
            url_paso(4),
            {
                "formato_fecha": "dd-mm-aaaa",
                "formato_hora": "24h",
                "formato_mes": "letra",
                "zona_horaria": "America/Mexico_City",
            },
            follow=True,
        )
        from .models import Label
        trap = TrapProject.objects.get(name="ConCatalogo")
        nombres = set(
            Label.objects.filter(group__project=trap).values_list("common_name", flat=True)
        )
        self.assertEqual(nombres, {"Vacío", "Persona"})

    def test_agregar_especie_del_catalogo_global(self):
        from .models import GlobalLabel, Label
        especie = GlobalLabel.objects.get(common_name="Puma concolor")
        response = self.client.post(
            self.url_agregar, {"global_label_id": especie.pk}, follow=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(
            Label.objects.filter(
                group__project=self.trap, global_label=especie
            ).exists()
        )
        # El sidebar de la estación ya la muestra
        self.assertContains(response, "Puma concolor")

    def test_agregar_especie_dos_veces_no_duplica(self):
        from .models import GlobalLabel, Label
        especie = GlobalLabel.objects.get(common_name="Puma concolor")
        self.client.post(self.url_agregar, {"global_label_id": especie.pk})
        self.client.post(self.url_agregar, {"global_label_id": especie.pk})
        self.assertEqual(
            Label.objects.filter(
                group__project=self.trap, global_label=especie
            ).count(),
            1,
        )

    def test_agregar_sin_acceso_da_404(self):
        from .models import GlobalLabel
        especie = GlobalLabel.objects.get(common_name="Puma concolor")
        intruso = User.objects.create_user("intruso4", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=intruso, project=self.tenant, role="member")
        self.client.force_login(intruso)
        response = self.client.post(self.url_agregar, {"global_label_id": especie.pk})
        self.assertEqual(response.status_code, 404)

    def test_sidebar_y_selector_en_estacion(self):
        from .models import crear_catalogo_inicial
        crear_catalogo_inicial(self.trap)
        response = self.client.get(self.url_detalle)
        self.assertContains(response, 'id="sidebarEtiquetas"')
        self.assertContains(response, "Sin etiqueta")
        self.assertContains(response, "Vacío")
        # El selector muestra las especies aún no agregadas
        self.assertContains(response, "Tayassu pecari")


class AsignarEtiquetasTests(BaseConMiembro):
    """F2.5 Pieza B: asignar/ciclar etiquetas con la base como verdad."""

    def setUp(self):
        super().setUp()
        from .models import Detection, Label, crear_catalogo_inicial
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Etiquetado", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        grupo = self.trap.label_groups.first()
        especie = Label.objects.create(
            group=grupo, common_name="Puma concolor",
            scientific_name="Puma concolor",
        )
        self.estacion = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.detection = Detection.objects.create(
            station=self.estacion, original_filename="foto_001.jpg"
        )
        self.especie = especie
        self.url = reverse(
            "core:assign-label",
            kwargs={
                "pk": self.trap.pk,
                "station_pk": self.estacion.pk,
                "detection_id": self.detection.pk,
            },
        )

    def test_asignar_etiqueta_valida_el_registro(self):
        response = self.client.post(
            self.url, {"label_id": self.especie.pk}, headers={"HX-Request": "true"}
        )
        self.assertEqual(response.status_code, 200)
        # La tarjeta devuelta se re-renderiza desde la base
        self.assertContains(response, "Puma concolor")
        self.assertContains(response, 'id="det-%d"' % self.detection.pk)

        self.detection.refresh_from_db()
        self.assertEqual(self.detection.label, self.especie)
        self.assertTrue(self.detection.is_validated)
        self.assertEqual(self.detection.validated_by, self.usuario)

    def test_asignar_none_limpia_y_desvalida(self):
        self.detection.label = self.especie
        self.detection.is_validated = True
        self.detection.save()
        self.client.post(self.url, {"label_id": "none"}, headers={"HX-Request": "true"})
        self.detection.refresh_from_db()
        self.assertIsNone(self.detection.label)
        self.assertFalse(self.detection.is_validated)
        self.assertContains(self.client.post(self.url, {"label_id": "none"}, headers={"HX-Request": "true"}), "Pendiente")

    def test_etiqueta_de_otro_proyecto_rechazada(self):
        from .models import GlobalLabel, Label, crear_catalogo_inicial
        otro = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="OtroEtiquetado", project_type="monitoreo",
        )
        crear_catalogo_inicial(otro)
        global_especie = GlobalLabel.objects.get(common_name="Mazama americana")
        etiqueta_ajena = Label.objects.create(
            group=otro.label_groups.first(),
            common_name="Mazama americana",
            global_label=global_especie,
        )
        response = self.client.post(
            self.url, {"label_id": etiqueta_ajena.pk}, headers={"HX-Request": "true"}
        )
        self.assertEqual(response.status_code, 404)
        self.detection.refresh_from_db()
        self.assertIsNone(self.detection.label)

    def test_deteccion_de_otro_proyecto_da_404(self):
        from .models import Detection
        ajena = self.crear_proyecto_ajeno("AjenaDeteccion")
        estacion_ajena = Station.objects.create(
            project=ajena, name="EA", latitude=1, longitude=1
        )
        det_ajena = Detection.objects.create(
            station=estacion_ajena, original_filename="x.jpg"
        )
        response = self.client.post(
            reverse(
                "core:assign-label",
                kwargs={
                    "pk": ajena.pk,
                    "station_pk": estacion_ajena.pk,
                    "detection_id": det_ajena.pk,
                },
            ),
            {"label_id": self.especie.pk},
        )
        self.assertEqual(response.status_code, 404)
        det_ajena.refresh_from_db()
        self.assertIsNone(det_ajena.label)

    def test_tarjeta_en_galeria_tiene_ancla_y_url(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            self.detection.image = imagen_png("foto_001.jpg")
            self.detection.save()
            url_detalle = reverse(
                "core:station-detail",
                kwargs={"pk": self.trap.pk, "station_pk": self.estacion.pk},
            )
            response = self.client.get(url_detalle)
        self.assertContains(response, 'id="det-%d"' % self.detection.pk)
        self.assertContains(response, 'data-detection-id="%d"' % self.detection.pk)
        self.assertContains(response, "etiquetar/")
        self.assertContains(response, 'class="zoom-lens"')
        self.assertContains(response, 'class="image-container"')
        # Sidebar propio del modo pantalla completa (Pieza D)
        self.assertContains(response, 'id="sidebarModal"')
        self.assertContains(response, 'id="listaEtiquetasModal"')
        # Ajuste 1: flecha ‹ pegada al badge (rejilla y modal de pantalla completa)
        self.assertContains(response, 'class="badge-unit"')
        self.assertContains(response, "badge-atras")
        self.assertContains(response, 'title="Etiqueta anterior"')
        self.assertContains(response, 'id="modalBadgeAtras"')


class LoteEtiquetasTests(BaseConMiembro):
    """F2.5 Pieza B.5: asignación en lote a la selección."""

    def setUp(self):
        super().setUp()
        from .models import Detection, Label, crear_catalogo_inicial
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Lotes", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        grupo = self.trap.label_groups.first()
        self.vacio = Label.objects.get(group=grupo, common_name="Vacío")
        self.estacion = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.dets = [
            Detection.objects.create(station=self.estacion, original_filename=f"f{i}.jpg")
            for i in range(3)
        ]
        self.url = reverse(
            "core:bulk-assign-label",
            kwargs={"pk": self.trap.pk, "station_pk": self.estacion.pk},
        )

    def test_lote_asigna_y_valida_todos(self):
        ids = ",".join(str(d.pk) for d in self.dets)
        response = self.client.post(
            self.url,
            {"label_id": self.vacio.pk, "detection_ids": ids, "page": "1"},
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="galeriaRegistros"')
        for d in self.dets:
            d.refresh_from_db()
            self.assertEqual(d.label, self.vacio)
            self.assertTrue(d.is_validated)
            self.assertEqual(d.validated_by, self.usuario)

    def test_lote_none_limpia(self):
        for d in self.dets:
            d.label = self.vacio
            d.is_validated = True
            d.save()
        ids = ",".join(str(d.pk) for d in self.dets)
        self.client.post(
            self.url, {"label_id": "none", "detection_ids": ids},
            headers={"HX-Request": "true"},
        )
        for d in self.dets:
            d.refresh_from_db()
            self.assertIsNone(d.label)
            self.assertFalse(d.is_validated)

    def test_lote_con_registro_ajeno_da_404(self):
        ajena = self.crear_proyecto_ajeno("AjenaLote")
        estacion_ajena = Station.objects.create(
            project=ajena, name="EA", latitude=1, longitude=1
        )
        from .models import Detection
        det_ajena = Detection.objects.create(
            station=estacion_ajena, original_filename="x.jpg"
        )
        ids = f"{self.dets[0].pk},{det_ajena.pk}"
        response = self.client.post(
            self.url, {"label_id": self.vacio.pk, "detection_ids": ids},
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 404)
        self.dets[0].refresh_from_db()
        self.assertIsNone(self.dets[0].label)

    def test_lote_sin_ids_redirige(self):
        response = self.client.post(self.url, {"label_id": self.vacio.pk})
        self.assertEqual(response.status_code, 302)


class TiraEstacionesTests(BaseConMiembro):
    """F2.5 Pieza C.5: navegación entre estaciones dentro de una estación."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConTira", project_type="monitoreo",
        )
        self.est_a = Station.objects.create(
            project=self.trap, name="Alpha", latitude=-9.1, longitude=-75.0
        )
        self.est_b = Station.objects.create(
            project=self.trap, name="Beta", latitude=-9.2, longitude=-75.1
        )
        self.url_a = reverse(
            "core:station-detail",
            kwargs={"pk": self.trap.pk, "station_pk": self.est_a.pk},
        )

    def test_tira_muestra_todas_y_resalta_la_actual(self):
        response = self.client.get(self.url_a)
        self.assertContains(response, "Estaciones del proyecto")
        self.assertContains(response, "Alpha")
        self.assertContains(response, "Beta")
        self.assertContains(response, "estacion-nav-link actual")
        # El enlace lleva a la otra estación
        url_b = reverse(
            "core:station-detail",
            kwargs={"pk": self.trap.pk, "station_pk": self.est_b.pk},
        )
        self.assertContains(response, f'href="{url_b}"')

    def test_tira_no_muestra_estaciones_de_otro_proyecto(self):
        ajeno = self.crear_proyecto_ajeno("AjenoTira")
        Station.objects.create(project=ajeno, name="SecretaX", latitude=1, longitude=1)
        response = self.client.get(self.url_a)
        self.assertNotContains(response, "SecretaX")


class RegistrosJsonTests(BaseConMiembro):
    """F2.5 Pieza D: endpoint JSON que alimenta el modal de pantalla completa."""

    def setUp(self):
        super().setUp()
        from .models import Detection, Label, crear_catalogo_inicial
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConJson", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        vacio = Label.objects.get(
            group__project=self.trap, common_name="Vacío"
        )
        self.estacion = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        d1 = Detection.objects.create(station=self.estacion, original_filename="a.jpg")
        d1.label = vacio
        d1.is_validated = True
        d1.save()
        Detection.objects.create(station=self.estacion, original_filename="b.jpg")
        self.url = reverse(
            "core:station-records-json",
            kwargs={"pk": self.trap.pk, "station_pk": self.estacion.pk},
        )

    def test_json_estructura_y_etiquetas(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        datos = response.json()
        self.assertEqual(datos["count"], 2)
        self.assertEqual(len(datos["registros"]), 2)
        primero = datos["registros"][0]
        self.assertIn("id", primero)
        self.assertIn("url", primero)
        self.assertIn("label_id", primero)
        self.assertIn("validado", primero)
        etiquetado = next(r for r in datos["registros"] if r["filename"] == "a.jpg")
        self.assertEqual(etiquetado["label"], "Vacío")
        self.assertTrue(etiquetado["validado"])
        pendiente = next(r for r in datos["registros"] if r["filename"] == "b.jpg")
        self.assertEqual(pendiente["label_id"], "none")

    def test_json_sin_acceso_da_404(self):
        intruso = User.objects.create_user("intruso5", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=intruso, project=self.tenant, role="member")
        self.client.force_login(intruso)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 404)


class EstadosYColoresTests(BaseConMiembro):
    """F2.5 Pieza E: colores por etiqueta, progreso y filtro por estado."""

    def setUp(self):
        super().setUp()
        from .models import Detection, Label, crear_catalogo_inicial
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConEstados", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        grupo = self.trap.label_groups.first()
        self.vacio = Label.objects.get(group=grupo, common_name="Vacío")
        self.estacion = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.d_pendiente = Detection.objects.create(
            station=self.estacion, original_filename="pend.jpg"
        )
        self.d_validada = Detection.objects.create(
            station=self.estacion, original_filename="ok.jpg"
        )
        self.d_validada.label = self.vacio
        self.d_validada.is_validated = True
        self.d_validada.save()
        self.url = reverse(
            "core:station-detail",
            kwargs={"pk": self.trap.pk, "station_pk": self.estacion.pk},
        )

    def test_colores_semillados(self):
        from .models import GlobalLabel, Label
        self.assertEqual(
            GlobalLabel.objects.get(common_name="Vacío").color, "#0d6efd"
        )
        # La etiqueta de excepción copió el color al proyecto
        self.assertEqual(self.vacio.color, "#0d6efd")
        self.assertNotEqual(
            Label.objects.get(group__project=self.trap, common_name="Persona").color, ""
        )

    def test_tarjeta_pinta_color_de_su_etiqueta(self):
        media_temp = tempfile.mkdtemp()
        with override_settings(MEDIA_ROOT=media_temp):
            self.d_validada.image = imagen_png("ok.jpg")
            self.d_validada.save()
            response = self.client.get(self.url)
        self.assertContains(response, "border: 2px solid #0d6efd")
        self.assertContains(response, "background: #0d6efd")

    def test_progreso_en_barra(self):
        response = self.client.get(self.url)
        self.assertContains(response, "1 de 2 validados")

    def test_indicador_por_estacion_en_tira(self):
        response = self.client.get(self.url)
        self.assertContains(response, "1/2")

    def test_filtro_pendientes(self):
        response = self.client.get(self.url + "?estado=pendientes")
        self.assertContains(response, "pend.jpg")
        self.assertNotContains(response, "ok.jpg")

    def test_filtro_validados(self):
        response = self.client.get(self.url + "?estado=validados")
        self.assertContains(response, "ok.jpg")
        self.assertNotContains(response, "pend.jpg")

    def test_lote_respeta_filtro_al_re_renderizar(self):
        url_lote = reverse(
            "core:bulk-assign-label",
            kwargs={"pk": self.trap.pk, "station_pk": self.estacion.pk},
        )
        response = self.client.post(
            url_lote,
            {
                "label_id": self.vacio.pk,
                "detection_ids": str(self.d_pendiente.pk),
                "page": "1",
                "estado": "pendientes",
            },
            headers={"HX-Request": "true"},
        )
        # La rejilla re-renderizada ya no contiene el registro recién validado
        self.assertNotContains(response, "pend.jpg")
        self.d_pendiente.refresh_from_db()
        self.assertTrue(self.d_pendiente.is_validated)


class EliminarRegistroTests(BaseConMiembro):
    """Ajuste 2 (E1): eliminación individual — dos modos, congelado y
    contadores de pantalla solo con vivos (acuerdo con Enil 2026-10-30)."""

    def setUp(self):
        super().setUp()
        from .models import Detection, Label, crear_catalogo_inicial
        self.Detection = Detection
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Eliminar", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        grupo = self.trap.label_groups.first()
        self.persona = Label.objects.get(group=grupo, common_name="Persona")
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_detalle = reverse(
            "core:station-detail",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        self.media_temp = tempfile.mkdtemp()

    def url_eliminar(self, deteccion):
        return reverse(
            "core:eliminar-deteccion",
            kwargs={
                "pk": self.trap.pk,
                "station_pk": self.station.pk,
                "detection_id": deteccion.pk,
            },
        )

    def crear_deteccion(self, validada=True, nombre="foto_001.jpg"):
        """Crea la deteccion con su archivo en el MEDIA_ROOT temporal."""
        with override_settings(MEDIA_ROOT=self.media_temp):
            deteccion = self.Detection.objects.create(
                station=self.station, original_filename=nombre
            )
            deteccion.image = imagen_png(nombre)
            if validada:
                deteccion.label = self.persona
                deteccion.is_validated = True
                deteccion.is_corrected = True
            deteccion.save()
        return deteccion

    def test_liberar_borra_archivo_y_sella_el_dato(self):
        from .models import Prediction
        with override_settings(MEDIA_ROOT=self.media_temp):
            deteccion = self.crear_deteccion()
            Prediction.objects.create(
                detection=deteccion, model_name="yolo", label="persona",
                confidence=0.9,
            )
            ruta = deteccion.image.name
            self.assertTrue(default_storage.exists(ruta))

            response = self.client.post(
                self.url_eliminar(deteccion), {"modo": "liberar"},
                headers={"HX-Request": "true"},
            )
            self.assertEqual(response.status_code, 200)

            deteccion.refresh_from_db()
            self.assertIsNotNone(deteccion.eliminado_en)   # sellado
            self.assertFalse(deteccion.image)               # archivo fuera
            self.assertFalse(default_storage.exists(ruta))  # disco liberado
            # El dato científico queda intacto para estadísticas/CSV
            self.assertEqual(deteccion.label, self.persona)
            self.assertTrue(deteccion.is_validated)
            self.assertTrue(Prediction.objects.filter(detection=deteccion).exists())

    def test_definitivo_borra_todo(self):
        with override_settings(MEDIA_ROOT=self.media_temp):
            deteccion = self.crear_deteccion(nombre="error_carga.jpg")
            ruta = deteccion.image.name
            pk = deteccion.pk

            response = self.client.post(
                self.url_eliminar(deteccion), {"modo": "definitivo"},
                headers={"HX-Request": "true"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertFalse(self.Detection.objects.filter(pk=pk).exists())
            self.assertFalse(default_storage.exists(ruta))

    def test_modo_invalido_rechazado(self):
        deteccion = self.crear_deteccion()
        response = self.client.post(
            self.url_eliminar(deteccion), {"modo": "otra-cosa"},
            headers={"HX-Request": "true"},
        )
        self.assertEqual(response.status_code, 400)

    def test_deteccion_de_otra_estacion_rechazada(self):
        otra = Station.objects.create(
            project=self.trap, name="E2", latitude=-9.2, longitude=-75.0
        )
        deteccion = self.Detection.objects.create(
            station=otra, original_filename="ajena.jpg"
        )
        response = self.client.post(self.url_eliminar(deteccion), {"modo": "liberar"})
        self.assertEqual(response.status_code, 404)
        deteccion.refresh_from_db()
        self.assertIsNone(deteccion.eliminado_en)

    def test_liberado_queda_congelado(self):
        deteccion = self.crear_deteccion()
        self.client.post(self.url_eliminar(deteccion), {"modo": "liberar"})

        url_etiquetar = reverse(
            "core:assign-label",
            kwargs={
                "pk": self.trap.pk, "station_pk": self.station.pk,
                "detection_id": deteccion.pk,
            },
        )
        response = self.client.post(url_etiquetar, {"label_id": "none"})
        self.assertEqual(response.status_code, 404)
        deteccion.refresh_from_db()
        self.assertEqual(deteccion.label, self.persona)  # intacto

        url_lote = reverse(
            "core:bulk-assign-label",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )
        response = self.client.post(
            url_lote,
            {"label_id": "none", "detection_ids": str(deteccion.pk)},
        )
        self.assertEqual(response.status_code, 404)

    def test_galeria_y_contadores_solo_con_vivos(self):
        with override_settings(MEDIA_ROOT=self.media_temp):
            self.crear_deteccion(validada=True, nombre="queda.jpg")
            pendiente = self.crear_deteccion(validada=False, nombre="sale.jpg")
            self.client.post(self.url_eliminar(pendiente), {"modo": "liberar"})

        response = self.client.get(self.url_detalle)
        self.assertContains(response, "queda.jpg")
        self.assertNotContains(response, "sale.jpg")
        # Contadores de pantalla: solo vivos (las estadísticas científicas
        # son otra cosa y consultan todos los tiempos)
        self.assertContains(response, "1 de 1 validados")
        # El botón de eliminar existe en la mini-barra del card
        self.assertContains(response, "btn-eliminar")
        self.assertContains(response, 'title="Eliminar registro"')
        # E2: botón de eliminación en lote en la barra (oculto sin selección)
        self.assertContains(response, 'id="btnEliminarLote"')

    def test_claim_no_entrega_liberados(self):
        from .models import DetectionJob
        deteccion = self.Detection.objects.create(
            station=self.station, original_filename="huerfano.jpg"
        )
        trabajo = DetectionJob.objects.create(station=self.station, total=1)
        trabajo.detections.add(deteccion)
        self.client.post(self.url_eliminar(deteccion), {"modo": "liberar"})

        with override_settings(WORKER_TOKEN="token-prueba"):
            response = self.client.post(
                reverse("core:api-trabajador-siguiente"),
                headers={"Authorization": "Token token-prueba"},
            )
        datos = response.json()
        self.assertIsNotNone(datos["trabajo"])
        self.assertEqual(datos["registros"], [])

    # --- E2: eliminación masiva sobre la selección ---------------------------

    def url_lote(self):
        return reverse(
            "core:eliminar-lote",
            kwargs={"pk": self.trap.pk, "station_pk": self.station.pk},
        )

    def test_lote_liberar_sella_todos_y_devuelve_evento(self):
        with override_settings(MEDIA_ROOT=self.media_temp):
            d1 = self.crear_deteccion(nombre="lote1.jpg")
            d2 = self.crear_deteccion(validada=False, nombre="lote2.jpg")
            rutas = [d1.image.name, d2.image.name]

            response = self.client.post(
                self.url_lote(),
                {"modo": "liberar", "detection_ids": f"{d1.pk},{d2.pk}"},
                headers={"HX-Request": "true"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertIn("registros:eliminados", response["HX-Trigger"])
            self.assertIn('"n": 2', response["HX-Trigger"])

            for deteccion in (d1, d2):
                deteccion.refresh_from_db()
                self.assertIsNotNone(deteccion.eliminado_en)
                self.assertFalse(deteccion.image)
            for ruta in rutas:
                self.assertFalse(default_storage.exists(ruta))

    def test_lote_definitivo_borra_todo(self):
        with override_settings(MEDIA_ROOT=self.media_temp):
            d1 = self.crear_deteccion(nombre="lote3.jpg")
            d2 = self.crear_deteccion(nombre="lote4.jpg")
            pks = [d1.pk, d2.pk]

            response = self.client.post(
                self.url_lote(),
                {"modo": "definitivo", "detection_ids": f"{d1.pk},{d2.pk}"},
                headers={"HX-Request": "true"},
            )
            self.assertEqual(response.status_code, 200)
            self.assertFalse(self.Detection.objects.filter(pk__in=pks).exists())

    def test_lote_con_id_liberado_rechazado(self):
        with override_settings(MEDIA_ROOT=self.media_temp):
            d1 = self.crear_deteccion(nombre="vieja.jpg")
            d2 = self.crear_deteccion(nombre="nueva.jpg")
            self.client.post(self.url_eliminar(d1), {"modo": "liberar"})

            response = self.client.post(
                self.url_lote(),
                {"modo": "liberar", "detection_ids": f"{d1.pk},{d2.pk}"},
                headers={"HX-Request": "true"},
            )
            self.assertEqual(response.status_code, 404)
            d2.refresh_from_db()
            self.assertIsNone(d2.eliminado_en)  # el lote no se aplicó a medias

    def test_lote_sin_ids_o_modo_malo_rechazado(self):
        deteccion = self.crear_deteccion()
        for datos in (
            {"modo": "liberar", "detection_ids": ""},
            {"modo": "otra-cosa", "detection_ids": str(deteccion.pk)},
            {"modo": "liberar", "detection_ids": "abc"},
        ):
            response = self.client.post(
                self.url_lote(), datos, headers={"HX-Request": "true"}
            )
            self.assertEqual(response.status_code, 400)
        deteccion.refresh_from_db()
        self.assertIsNone(deteccion.eliminado_en)


class TaxonomiaCatalogoTests(BaseConMiembro):
    """Ajuste 2 (pieza taxonomía): orden/familia/género viven SOLO en el
    catálogo global; los proyectos las leen vía global_label FK."""

    def test_semilla_llena_las_especies_conocidas(self):
        from .models import GlobalLabel
        persona = GlobalLabel.objects.get(scientific_name="Homo sapiens")
        self.assertEqual(persona.orden, "Primates")
        self.assertEqual(persona.familia, "Hominidae")
        self.assertEqual(persona.genero, "Homo")

        mazama = GlobalLabel.objects.get(scientific_name="Mazama americana")
        self.assertEqual(mazama.orden, "Artiodactyla")
        self.assertEqual(mazama.familia, "Cervidae")
        self.assertEqual(mazama.genero, "Mazama")

        # Vacío no tiene especie: queda sin taxonomía
        vacio = GlobalLabel.objects.get(common_name="Vacío", is_exception=True)
        self.assertIsNone(vacio.orden)
        self.assertIsNone(vacio.familia)
        self.assertIsNone(vacio.genero)

    def test_proyecto_le_la_taxonoma_por_fk_sin_copiarla(self):
        from .models import GlobalLabel, Label, crear_catalogo_inicial
        trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="Taxonomia", project_type="monitoreo",
        )
        crear_catalogo_inicial(trap)
        grupo = trap.label_groups.first()
        mazama_global = GlobalLabel.objects.get(scientific_name="Mazama americana")
        grupo.labels.create(
            common_name=mazama_global.common_name,
            scientific_name=mazama_global.scientific_name,
            global_label=mazama_global,
        )
        etiqueta = Label.objects.get(group=grupo, common_name="Mazama americana")
        # La etiqueta del proyecto NO copia la taxonomía: la lee del global
        self.assertFalse(hasattr(etiqueta, "orden"))
        self.assertEqual(etiqueta.global_label.familia, "Cervidae")
        # Corregir el global repara la vista de todos los proyectos a la vez
        mazama_global.genero = "Mazama (corregido)"
        mazama_global.save()
        etiqueta.refresh_from_db()
        self.assertEqual(etiqueta.global_label.genero, "Mazama (corregido)")


class ExportarCSVTests(BaseConMiembro):
    """Ajuste 2 (pieza final): base de datos CSV descargable. La fila de
    ejemplo de Enil (acta 2026-10-30) es la especificación exacta."""

    def setUp(self):
        super().setUp()
        from decimal import Decimal
        from .models import Detection, Label, crear_catalogo_inicial
        self.Detection = Detection
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="PNBC", project_type="monitoreo",
        )
        crear_catalogo_inicial(self.trap)
        grupo = self.trap.label_groups.first()
        self.persona = Label.objects.get(group=grupo, common_name="Persona")
        self.vacio = Label.objects.get(group=grupo, common_name="Vacío")
        self.station = Station.objects.create(
            project=self.trap, name="BC_8_T1",
            latitude=Decimal("19.428803"), longitude=Decimal("-102.110930"),
        )
        self.url = reverse("core:exportar-csv", kwargs={"pk": self.trap.pk})

    def _crear(self, etiqueta, nombre="IMG_0001.AVI", fecha=None):
        return self.Detection.objects.create(
            station=self.station, original_filename=nombre,
            label=etiqueta,
            is_validated=etiqueta is not None,
            is_corrected=False if etiqueta else None,
            captured_at=fecha,
        )

    def test_fila_coincide_con_el_ejemplo_acordado(self):
        from zoneinfo import ZoneInfo
        fecha = datetime(
            2026, 4, 22, 12, 38, 44, tzinfo=ZoneInfo("America/Mexico_City")
        )
        self._crear(self.persona, "IMG_0001.AVI", fecha)

        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "text/csv; charset=utf-8")
        self.assertTrue(response.content.startswith(b"\xef\xbb\xbf"))  # BOM Excel

        lineas = response.content.decode("utf-8-sig").splitlines()
        self.assertEqual(
            lineas[0],
            "Estación,Localidad,Latitud,Longitud,Fecha y Hora,Fecha,Hora,"
            "Orden,Familia,Género,Especie,Tipo de Archivo,new_filename",
        )
        self.assertEqual(
            lineas[1],
            "BC_8_T1,PNBC,19°25'43.691'',-102°6'39.348'',"
            "22-04-2026 12:38:44,22/04/2026,12:38:44,"
            "Primates,Hominidae,Homo,Homo sapiens,Video (AVI),"
            "BC8T1__20260422__123844__homosapiens.avi",        )

    def test_liberados_cuentan_pendientes_y_borrados_no(self):
        from zoneinfo import ZoneInfo
        from django.utils import timezone as tz
        fecha = datetime(
            2026, 4, 23, 6, 31, 42, tzinfo=ZoneInfo("America/Mexico_City")
        )
        liberado = self._crear(self.vacio, "IMG_0002.JPG", fecha)
        liberado.eliminado_en = tz.now()
        liberado.image = None
        liberado.save()
        self._crear(None, "IMG_0003.JPG", fecha)      # pendiente: sin etiqueta
        definitivo = self._crear(self.persona, "IMG_0004.JPG", fecha)
        definitivo.delete()                            # error de carga: sin rastro

        response = self.client.get(self.url)
        lineas = response.content.decode("utf-8-sig").splitlines()
        # Encabezado + solo el liberado (pendiente y definitivo fuera)
        self.assertEqual(len(lineas), 2)
        fila = lineas[1].split(",")
        self.assertEqual(fila[0], "BC_8_T1")
        self.assertEqual(fila[8], "")   # Vacío: sin familia
        self.assertEqual(fila[10], "")  # Vacío: sin especie
        self.assertEqual(fila[11], "Foto (JPG)")
        self.assertEqual(fila[12], "BC8T1__20260423__063142__vacio.jpg")

    def test_registro_sin_fecha_deja_celdas_vacias(self):
        self._crear(self.persona, "IMG_0005.AVI", None)
        response = self.client.get(self.url)
        fila = response.content.decode("utf-8-sig").splitlines()[1].split(",")
        self.assertEqual(fila[4], "")   # Fecha y Hora
        self.assertEqual(fila[5], "")   # Fecha
        self.assertEqual(fila[6], "")   # Hora
        self.assertEqual(fila[12], "")  # new_filename necesita fecha
        self.assertEqual(fila[11], "Video (AVI)")  # el tipo sí se sabe

    def test_sin_acceso_al_proyecto_rechazado(self):
        ajeno = self.crear_proyecto_ajeno("SecretoCSV")
        url_ajena = reverse("core:exportar-csv", kwargs={"pk": ajeno.pk})
        response = self.client.get(url_ajena)
        self.assertEqual(response.status_code, 404)


class FormatoFechaProyectoTests(BaseConMiembro):
    """Preferencias de presentación de fechas (solo pantalla; CSV fijo)."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant,
            created_by=self.usuario,
            name="ProyectoFormatos",
            project_type="monitoreo",
        )

    def test_filtro_combinaciones(self):
        from datetime import datetime

        from .templatetags.formatos_fecha import fecha_proyecto

        momento = datetime(2026, 10, 29, 22, 29)
        casos = {
            ("dd-mm-aaaa", "24h", "letra"): "29 Oct 2026 22:29",
            ("dd-mm-aaaa", "24h", "numero"): "29-10-2026 22:29",
            ("dd-mm-aaaa", "12h", "letra"): "29 Oct 2026 10:29",
            ("dd-mm-aaaa", "12h", "numero"): "29-10-2026 10:29",
            ("mm-dd-aaaa", "24h", "letra"): "Oct 29 2026 22:29",
            ("mm-dd-aaaa", "24h", "numero"): "10-29-2026 22:29",
            ("mm-dd-aaaa", "12h", "letra"): "Oct 29 2026 10:29",
            ("mm-dd-aaaa", "12h", "numero"): "10-29-2026 10:29",
        }
        for (fecha_fmt, hora_fmt, mes_fmt), esperado in casos.items():
            self.trap.formato_fecha = fecha_fmt
            self.trap.formato_hora = hora_fmt
            self.trap.formato_mes = mes_fmt
            resultado = fecha_proyecto(momento, self.trap)
            self.assertTrue(
                resultado.startswith(esperado),
                f"{fecha_fmt}+{hora_fmt}+{mes_fmt} dio «{resultado}», se esperaba «{esperado}…»",
            )

    def test_filtro_sin_fecha_devuelve_vacio(self):
        from .templatetags.formatos_fecha import fecha_proyecto

        self.assertEqual(fecha_proyecto(None, self.trap), None)

    def test_wizard_guarda_las_preferencias(self):
        url_paso = lambda n: reverse("core:project-create-step", kwargs={"step": n})
        self.client.post(url_paso(1), {"name": "Americano", "project_type": "monitoreo"})
        self.client.post(url_paso(2), {})
        self.client.post(url_paso(3), {})
        self.client.post(
            url_paso(4),
            {
                "formato_fecha": "mm-dd-aaaa",
                "formato_hora": "12h",
                "formato_mes": "numero",
                "zona_horaria": "America/Bogota",
            },
            follow=True,
        )
        trap = TrapProject.objects.get(name="Americano")
        self.assertEqual(trap.formato_fecha, "mm-dd-aaaa")
        self.assertEqual(trap.formato_hora, "12h")
        self.assertEqual(trap.formato_mes, "numero")
        self.assertEqual(trap.zona_horaria, "America/Bogota")

    def test_zona_horaria_default_mexico_gmt_menos_6(self):
        """El default es la zona GMT-06:00 (Ciudad de México) y hoy es
        dormante: nada la lee, solo se guarda (decisión de datos)."""
        self.assertEqual(self.trap.zona_horaria, "America/Mexico_City")

    def test_proyectos_existentes_por_defecto_internacional(self):
        self.assertEqual(self.trap.formato_fecha, "dd-mm-aaaa")
        self.assertEqual(self.trap.formato_hora, "24h")

    def test_panel_de_cortes_respeta_el_estilo(self):
        """El panel (que sirve corte-create por HTMX) muestra la ventana
        con el orden y reloj del proyecto — y NO con el otro estilo."""
        estacion = Station.objects.create(
            project=self.trap, name="FmtStation", latitude=19.4, longitude=-102.1
        )
        self.trap.formato_fecha = "mm-dd-aaaa"
        self.trap.formato_hora = "12h"
        self.trap.save()

        url = reverse(
            "core:corte-create", kwargs={"pk": self.trap.pk, "station_pk": estacion.pk}
        )
        response = self.client.post(
            url,
            {
                "nombre": "CorteFmt",
                "fecha_inicio": "2026-10-29T10:00",
                "fecha_fin": "2026-11-05T18:00",
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertContains(response, "Oct 29 2026")
        self.assertNotContains(response, "29 Oct 2026")


def geojson_prueba(nombre="anp_prueba.geojson"):
    """GeoJSON mínimo y válido: un polígono alrededor de Morelia."""
    import json

    from django.core.files.uploadedfile import SimpleUploadedFile

    contenido = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"nombre": "ANP de prueba"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [
                        [
                            [-102.10, 19.38],
                            [-102.05, 19.38],
                            [-102.05, 19.45],
                            [-102.10, 19.45],
                            [-102.10, 19.38],
                        ]
                    ],
                },
            }
        ],
    }
    return SimpleUploadedFile(
        nombre, json.dumps(contenido).encode(), content_type="application/geo+json"
    )


class CapasMapaTests(BaseConMiembro):
    """B1: subir/listar/editar/borrar/ojear capas GeoJSON por proyecto."""

    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant,
            created_by=self.usuario,
            name="ProyectoCapas",
            project_type="monitoreo",
        )
        self.url_detalle = reverse("core:project-detail", kwargs={"pk": self.trap.pk})
        self.url_cuerpo = reverse("core:capas-cuerpo", kwargs={"pk": self.trap.pk})

    def test_crear_capa_valida_con_color_de_paleta(self):
        response = self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "ANP Barranca", "archivo": geojson_prueba()},
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(response.status_code, 200)
        capa = self.trap.capas_mapa.get()
        self.assertEqual(capa.nombre, "ANP Barranca")
        self.assertTrue(capa.archivo)
        self.assertTrue(capa.visible)
        from .models import PALETA_CAPAS

        self.assertIn(capa.color, PALETA_CAPAS)
        # El cuerpo trae la capa listada con su puntito de color
        self.assertContains(response, capa.nombre)
        self.assertContains(response, capa.color)

    def test_dos_capas_reciben_colores_distintos(self):
        from .models import CapaMapa

        for nombre in ("Capa Uno", "Capa Dos"):
            self.client.post(
                reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
                {"nombre": nombre, "archivo": geojson_prueba()},
            )
        colores = set(CapaMapa.objects.values_list("color", flat=True))
        self.assertEqual(len(colores), 2)

    def test_archivo_no_geojson_rechazado(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        # JSON válido pero sin estructura GeoJSON
        falso = SimpleUploadedFile(
            "falso.geojson", b'{"type": "Tabla", "datos": []}', content_type="application/json"
        )
        inicial = self.trap.capas_mapa.count()
        response = self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "Falsa", "archivo": falso},
        )
        self.assertContains(response, "No parece GeoJSON")
        self.assertEqual(self.trap.capas_mapa.count(), inicial)

    def test_extension_incorrecta_rechazada(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        respuesta_csv = SimpleUploadedFile("anp.csv", b"a,b\n1,2", content_type="text/csv")
        response = self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "CSV", "archivo": respuesta_csv},
        )
        self.assertContains(response, "Solo archivos .geojson")

    def test_editar_renombra_y_conserva_archivo_sin_nuevo(self):
        self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "Original", "archivo": geojson_prueba()},
        )
        capa = self.trap.capas_mapa.get()
        ruta = capa.archivo.name
        self.client.post(
            reverse("core:capa-editar", kwargs={"pk": self.trap.pk, "capa_pk": capa.pk}),
            {"nombre": "Renombrada"},
        )
        capa.refresh_from_db()
        self.assertEqual(capa.nombre, "Renombrada")
        self.assertEqual(capa.archivo.name, ruta)  # sin archivo nuevo, conserva

    def test_toggle_y_borrar(self):
        from .models import CapaMapa

        self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "Efimera", "archivo": geojson_prueba()},
        )
        capa = self.trap.capas_mapa.get()
        self.client.post(
            reverse("core:capa-toggle", kwargs={"pk": self.trap.pk, "capa_pk": capa.pk})
        )
        capa.refresh_from_db()
        self.assertFalse(capa.visible)

        self.client.post(
            reverse("core:capa-borrar", kwargs={"pk": self.trap.pk, "capa_pk": capa.pk})
        )
        self.assertFalse(CapaMapa.objects.exists())

    def test_detalle_muestra_boton_y_chips(self):
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "🗺 Capas")
        # Sin capas no hay chips (pero el contenedor existe para el refresh)
        self.assertContains(response, 'id="capasChips"')

    def test_chips_tras_crear(self):
        self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "VisibleEnChip", "archivo": geojson_prueba()},
        )
        response = self.client.get(
            reverse("core:capas-chips", kwargs={"pk": self.trap.pk})
        )
        self.assertContains(response, "VisibleEnChip")
        # El chip es de dos botones: zoom (data-zoom) + ojito, con divisor
        self.assertContains(response, 'data-zoom=')
        self.assertContains(response, "Acercar a esta capa")
        self.assertContains(response, "capa-chip-div")
        self.assertContains(response, "Ocultar del mapa")

    # -- La regla de la casa: cada endpoint nuevo, su trío hostil ----------

    def test_accesos_hostiles(self):
        atacante = User.objects.create_user("atacante_capas", password="Bosque2026!denso")
        ProjectMembership.objects.create(
            user=atacante, project=self.tenant, role="member"
        )
        urls = [
            self.url_cuerpo,
            reverse("core:capas-chips", kwargs={"pk": self.trap.pk}),
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            reverse("core:capa-editar", kwargs={"pk": self.trap.pk, "capa_pk": 999}),
            reverse("core:capa-borrar", kwargs={"pk": self.trap.pk, "capa_pk": 999}),
            reverse("core:capa-toggle", kwargs={"pk": self.trap.pk, "capa_pk": 999}),
        ]
        # Anónimo → login
        self.client.logout()
        for url in urls:
            respuesta = self.client.get(url)
            self.assertEqual(respuesta.status_code, 302, url)
            respuesta = self.client.post(url, {})
            self.assertEqual(respuesta.status_code, 302, url)
        # Atacante autenticado con SU proyecto → 404 (no revela)
        ajeno = TrapProject.objects.create(
            project=self.tenant,
            created_by=atacante,
            name="AjenoCapas",
            project_type="monitoreo",
        )
        self.client.force_login(atacante)
        self.assertEqual(
            self.client.get(self.url_cuerpo).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                reverse("core:capa-crear", kwargs={"pk": ajeno.pk + 100}), {}
            ).status_code,
            404,
        )

    def test_capas_json_solo_visibles_con_geometria(self):
        """B2: el endpoint alimenta el mapa — solo capas visibles, con su
        color y su GeoJSON parseado."""
        import json as _json

        from .models import CapaMapa

        self.client.post(
            reverse("core:capa-crear", kwargs={"pk": self.trap.pk}),
            {"nombre": "Visible", "archivo": geojson_prueba()},
        )
        capa = self.trap.capas_mapa.get()
        self.client.post(
            reverse("core:capa-toggle", kwargs={"pk": self.trap.pk, "capa_pk": capa.pk})
        )
        # Oculta → el mapa no la recibe
        respuesta = self.client.get(
            reverse("core:capas-json", kwargs={"pk": self.trap.pk})
        )
        self.assertEqual(respuesta.json()["capas"], [])

        self.client.post(
            reverse("core:capa-toggle", kwargs={"pk": self.trap.pk, "capa_pk": capa.pk})
        )
        respuesta = self.client.get(
            reverse("core:capas-json", kwargs={"pk": self.trap.pk})
        )
        datos = respuesta.json()["capas"]
        self.assertEqual(len(datos), 1)
        self.assertEqual(datos[0]["nombre"], "Visible")
        self.assertIn(capa.color, [d["color"] for d in datos])
        self.assertEqual(datos[0]["geojson"]["type"], "FeatureCollection")

    def test_capas_json_archivo_corrupto_no_tumba_el_mapa(self):
        """Un archivo ilegible se salta; el resto del mapa vive."""
        from django.core.files.base import ContentFile

        from .models import CapaMapa

        rota = CapaMapa(trap_project=self.trap, nombre="Rota", color="#000000")
        rota.archivo.save("rota.geojson", ContentFile(b"esto no es json"), save=True)
        respuesta = self.client.get(
            reverse("core:capas-json", kwargs={"pk": self.trap.pk})
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta.json()["capas"], [])

    def test_capas_json_hostil(self):
        atacante = User.objects.create_user("atacante_json", password="Bosque2026!denso")
        ProjectMembership.objects.create(
            user=atacante, project=self.tenant, role="member"
        )
        url = reverse("core:capas-json", kwargs={"pk": self.trap.pk})
        self.client.logout()
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(atacante)
        self.assertEqual(self.client.get(url).status_code, 404)

    def test_dibujar_zona_valida_crea_capa(self):
        """A: una zona dibujada ES una capa (mismo modelo, color de paleta,
        archivo GeoJSON nacido del mouse)."""
        from .models import CapaMapa

        import json as _json

        poligono = {
            "type": "Polygon",
            "coordinates": [[
                [-102.10, 19.38], [-102.05, 19.38], [-102.05, 19.45],
                [-102.10, 19.45], [-102.10, 19.38],
            ]],
        }
        response = self.client.post(
            reverse("core:capa-dibujar", kwargs={"pk": self.trap.pk}),
            data=_json.dumps({"nombre": "Zona núcleo", "geojson": poligono}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        capa = self.trap.capas_mapa.get()
        self.assertEqual(capa.nombre, "Zona núcleo")
        from .models import PALETA_CAPAS

        self.assertIn(capa.color, PALETA_CAPAS)
        # El archivo guardado es GeoJSON FeatureCollection válido
        with capa.archivo.open("r") as f:
            guardado = _json.load(f)
        self.assertEqual(guardado["type"], "FeatureCollection")
        self.assertEqual(guardado["features"][0]["geometry"], poligono)

    def test_dibujar_rechaza_geometria_no_poligono(self):
        import json as _json

        response = self.client.post(
            reverse("core:capa-dibujar", kwargs={"pk": self.trap.pk}),
            data=_json.dumps({"nombre": "Rota", "geojson": {"type": "Point", "coordinates": [1, 2]}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(self.trap.capas_mapa.exists())

    def test_dibujar_sin_nombre_rechazado(self):
        import json as _json

        response = self.client.post(
            reverse("core:capa-dibujar", kwargs={"pk": self.trap.pk}),
            data=_json.dumps({"nombre": "", "geojson": {"type": "Polygon", "coordinates": [[]]}}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 400)

    def test_dibujar_hostil(self):
        atacante = User.objects.create_user("atacante_dib", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=atacante, project=self.tenant, role="member")
        url = reverse("core:capa-dibujar", kwargs={"pk": self.trap.pk})
        self.client.logout()
        self.assertEqual(
            self.client.post(url, data="{}", content_type="application/json").status_code, 302
        )
        self.client.force_login(atacante)
        self.assertEqual(
            self.client.post(url, data="{}", content_type="application/json").status_code, 404
        )

    def test_detalle_muestra_boton_dibujar(self):
        response = self.client.get(self.url_detalle)
        self.assertContains(response, "🖍 Dibujar zona")
        self.assertContains(response, "leaflet-geoman")
