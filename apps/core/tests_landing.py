"""F2.6: editor de landing — pieza 1 (hero).

Editan owner y manager (acuerdo con Enil 2026-11-19). El candado real es
el decorador de la vista; los botones solo se dibujan para quien puede.
"""
import io
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from .models import ProjectMembership
from .tests_projects import BaseConMiembro


def _png(nombre="hero.jpg", color=(200, 120, 40)):
    buffer = io.BytesIO()
    Image.new("RGB", (8, 8), color).save(buffer, format="PNG")
    return SimpleUploadedFile(nombre, buffer.getvalue(), content_type="image/jpeg")


class EditorLandingBase(BaseConMiembro):
    def setUp(self):
        super().setUp()
        # el usuario base es member; el dueño se promueve para editar
        self.owner = self.usuario
        ProjectMembership.objects.filter(user=self.owner, project=self.tenant).update(
            role="owner"
        )
        self.url = reverse("core:landing-hero-editar")
        self.media_temp = tempfile.mkdtemp()

    def post_hero(self, cliente, **extras):
        datos = {
            "hero_title": "Nuevo título",
            "hero_subtitle": "Nuevo subtítulo",
            "hero_button_text": "Empieza",
            "hero_button_url": "#contenido",
        }
        datos.update(extras)
        return cliente.post(self.url, datos)


class PermisosEditorTests(EditorLandingBase):
    def test_owner_ve_los_botones_de_edicion(self):
        self.client.force_login(self.owner)
        respuesta = self.client.get("/")
        self.assertContains(respuesta, 'id="modalEditorLanding"')
        self.assertContains(respuesta, "Editar")

    def test_member_no_ve_ningun_boton(self):
        # el rol por defecto de BaseConMiembro se promovió a owner en el
        # setUp; creamos un member de verdad
        from django.contrib.auth import get_user_model
        User = get_user_model()
        socio = User.objects.create_user("socio", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=socio, project=self.tenant, role="member")
        self.client.force_login(socio)
        respuesta = self.client.get("/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'id="modalEditorLanding"')
        self.assertNotContains(respuesta, "landing/editor")

    def test_anonimo_ve_la_landing_normal(self):
        self.client.logout()
        respuesta = self.client.get("/")
        self.assertEqual(respuesta.status_code, 200)
        self.assertNotContains(respuesta, 'id="modalEditorLanding"')

    def test_landing_de_autenticado_no_se_guarda_en_cache(self):
        """El susto del admin: el navegador le servía una copia vieja sin
        botones. Con sesión → encabezados que prohíben el caché."""
        self.client.force_login(self.owner)
        respuesta = self.client.get("/")
        self.assertEqual(respuesta["Cache-Control"], "no-store, must-revalidate")
        self.assertEqual(respuesta["Pragma"], "no-cache")

    def test_landing_de_anonimo_puede_cachearse(self):
        self.client.logout()
        respuesta = self.client.get("/")
        self.assertNotEqual(respuesta.get("Cache-Control", ""), "no-store, must-revalidate")

    def test_member_no_puede_tocar_el_endpoint(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        socio = User.objects.create_user("socio2", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=socio, project=self.tenant, role="member")
        self.client.force_login(socio)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.post_hero(self.client).status_code, 403)

    def test_manager_si_puede(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        manager = User.objects.create_user("manager", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=manager, project=self.tenant, role="manager")
        self.client.force_login(manager)
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_sin_sesion_redirige_a_login(self):
        self.client.logout()
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/accounts/login/", respuesta["Location"])


class EditarHeroTests(EditorLandingBase):
    def test_get_trae_el_formulario_con_valores_actuales(self):
        self.client.force_login(self.owner)
        respuesta = self.client.get(self.url)
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Nueva imagen")

    def test_post_valido_guarda_y_devuelve_el_hero(self):
        self.client.force_login(self.owner)
        with override_settings(MEDIA_ROOT=self.media_temp):
            respuesta = self.post_hero(self.client)
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("landing:editada", respuesta["HX-Trigger"])
        self.assertContains(respuesta, "Nuevo título")
        self.assertContains(respuesta, 'id="hero"')  # el ancla del bloque
        self.tenant.landing.refresh_from_db()
        self.assertEqual(self.tenant.landing.hero_title, "Nuevo título")

    def test_titulo_malicioso_viaja_escapado(self):
        self.client.force_login(self.owner)
        respuesta = self.post_hero(self.client, hero_title='<script>alert("x")</script>')
        self.assertNotIn(b"<script>alert", respuesta.content)
        self.assertIn(b"&lt;script&gt;", respuesta.content)

    def test_imagen_falsa_rechazada_sin_tocar_la_actual(self):
        self.client.force_login(self.owner)
        with override_settings(MEDIA_ROOT=self.media_temp):
            # una imagen real primero
            self.post_hero(self.client, hero_image=_png("buena.jpg"))
            self.tenant.landing.refresh_from_db()
            self.assertTrue(self.tenant.landing.hero_image)
            ruta_actual = self.tenant.landing.hero_image.name

            falsa = SimpleUploadedFile(
                "mala.jpg", b"esto no es una imagen", content_type="image/jpeg"
            )
            respuesta = self.post_hero(self.client, hero_image=falsa)
        self.assertIn("HX-Retarget", respuesta)  # el formulario vuelve al modal
        # la rechaza la validación de ImageField (más mi verificación):
        # el mensaje exacto lo pone Django — la aguja es la palabra clave
        self.assertIn("imagen", respuesta.content.decode())
        self.assertIn("text-danger", respuesta.content.decode())
        self.tenant.landing.refresh_from_db()
        self.assertEqual(self.tenant.landing.hero_image.name, ruta_actual)

    def test_imagen_sobrepeso_rechazada(self):
        from unittest.mock import patch
        from . import forms
        self.client.force_login(self.owner)
        # imagen REAL (pasa la verificación de contenido) pero con el
        # límite parcheado a casi nada: la rechaza MI regla de peso
        with patch.object(forms, "MAX_PORTADA_MB", 0.000001):
            respuesta = self.post_hero(self.client, hero_image=_png("grande.jpg"))
        self.assertIn("HX-Retarget", respuesta)
        self.assertIn("no puede superar", respuesta.content.decode())

    def test_imagen_valida_se_guarda(self):
        self.client.force_login(self.owner)
        with override_settings(MEDIA_ROOT=self.media_temp):
            respuesta = self.post_hero(self.client, hero_image=_png("hermosa.jpg"))
        self.assertEqual(respuesta.status_code, 200)
        self.tenant.landing.refresh_from_db()
        self.assertTrue(self.tenant.landing.hero_image)
        # hero_image_path usa nombre determinista por extensión
        self.assertIn("branding/personalized/hero", self.tenant.landing.hero_image.name)


class EditarMainTests(EditorLandingBase):
    """F2.6 pieza 2: contenido principal + carrusel."""

    def test_get_trae_el_formulario(self):
        self.client.force_login(self.owner)
        respuesta = self.client.get(reverse("core:landing-main-editar"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Mini carrusel")

    def test_post_valido_guarda_y_devuelve_el_bloque(self):
        self.client.force_login(self.owner)
        with override_settings(MEDIA_ROOT=self.media_temp):
            respuesta = self.client.post(
                reverse("core:landing-main-editar"),
                {"main_title": "Ciencia con datos propios",
                 "main_subtitle": "Monitoreo comunitario",
                 "main_content": "Texto nuevo del bloque."},
            )
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("landing:editada", respuesta["HX-Trigger"])
        self.assertContains(respuesta, 'id="mainContent"')
        self.assertContains(respuesta, "Ciencia con datos propios")
        self.tenant.landing.refresh_from_db()
        self.assertEqual(self.tenant.landing.main_title, "Ciencia con datos propios")

    def test_titulo_malicioso_viaja_escapado(self):
        self.client.force_login(self.owner)
        respuesta = self.client.post(
            reverse("core:landing-main-editar"),
            {"main_title": '<script>alert("x")</script>'},
        )
        self.assertNotIn(b"<script>alert", respuesta.content)
        self.assertIn(b"&lt;script&gt;", respuesta.content)

    def test_imagen_principal_falsa_rechazada(self):
        self.client.force_login(self.owner)
        falsa = SimpleUploadedFile(
            "mala.jpg", b"esto no es una imagen", content_type="image/jpeg"
        )
        respuesta = self.client.post(
            reverse("core:landing-main-editar"), {"main_image": falsa}
        )
        self.assertIn("HX-Retarget", respuesta)
        self.assertIn("text-danger", respuesta.content.decode())

    def test_carrusel_acepta_imagen_y_la_guarda(self):
        self.client.force_login(self.owner)
        with override_settings(MEDIA_ROOT=self.media_temp):
            respuesta = self.client.post(
                reverse("core:landing-main-editar"),
                {"carousel_item_2": _png("carru2.jpg", color=(30, 90, 160))},
            )
        self.assertEqual(respuesta.status_code, 200)
        self.tenant.landing.refresh_from_db()
        self.assertIn("carousel_2", self.tenant.landing.carousel_item_2.name)

    def test_carrusel_acepta_mp4_con_tope(self):
        from unittest.mock import patch
        from . import forms
        self.client.force_login(self.owner)
        video = SimpleUploadedFile(
            "clip.mp4", b"0000000000", content_type="video/mp4"
        )
        with override_settings(MEDIA_ROOT=self.media_temp):
            respuesta = self.client.post(
                reverse("core:landing-main-editar"),
                {"carousel_item_1": video},
            )
        self.assertEqual(respuesta.status_code, 200)
        self.tenant.landing.refresh_from_db()
        self.assertTrue(self.tenant.landing.carousel_item_1)

        # ... pero el tope de peso se respeta (límite parcheado a casi nada)
        grande = SimpleUploadedFile("gordo.mp4", b"0" * 10, content_type="video/mp4")
        with patch.object(forms, "MAX_CARRUSEL_VIDEO_MB", 0.000001):
            respuesta = self.client.post(
                reverse("core:landing-main-editar"),
                {"carousel_item_1": grande},
            )
        self.assertIn("HX-Retarget", respuesta)
        self.assertIn("no puede superar", respuesta.content.decode())

    def test_carrusel_formato_inventado_rechazado(self):
        self.client.force_login(self.owner)
        rarito = SimpleUploadedFile("cosa.exe", b"x", content_type="application/octet-stream")
        respuesta = self.client.post(
            reverse("core:landing-main-editar"), {"carousel_item_3": rarito}
        )
        self.assertIn("HX-Retarget", respuesta)
        self.assertIn("Solo JPG/PNG/WebP", respuesta.content.decode())


class SeccionesTests(EditorLandingBase):
    """F2.6 pieza 3: CRUD de secciones + orden + activar/desactivar."""

    def _crear_seccion(self, **extra):
        from .models import PageSection
        datos = {"project": self.tenant, "title": "Sección de prueba",
                 "content": "Contenido", "display_order": 99}
        datos.update(extra)
        return PageSection.objects.create(**datos)

    def url_seccion(self, nombre, seccion=None, **kwargs):
        return reverse("core:" + nombre,
                       kwargs={"seccion_pk": seccion.pk if seccion else 0, **kwargs})

    def test_get_formulario_nueva_seccion(self):
        self.client.force_login(self.owner)
        respuesta = self.client.get(self.url_seccion("landing-seccion-editar"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Nombre interno")

    def test_crear_seccion(self):
        self.client.force_login(self.owner)
        respuesta = self.client.post(self.url_seccion("landing-seccion-editar"), {
            "internal_name": "Mi etiqueta",
            "title": "Nueva sección",
            "content": "Texto de la sección",
            "section_type": "text_image",
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("landing:editada", respuesta["HX-Trigger"])
        self.assertContains(respuesta, 'id="landingSecciones"')
        self.assertContains(respuesta, "Nueva sección")
        self.assertContains(respuesta, "Agregar sección")
        from .models import PageSection
        # la semilla demo ya trae secciones: contar las de ESTE título
        self.assertTrue(
            PageSection.objects.filter(title="Nueva sección").exists()
        )

    def test_editar_seccion_existente(self):
        seccion = self._crear_seccion()
        self.client.force_login(self.owner)
        respuesta = self.client.post(
            self.url_seccion("landing-seccion-editar", seccion), {
                "internal_name": "", "title": "Título cambiado",
                "content": "Nuevo contenido", "section_type": "text",
            }
        )
        self.assertEqual(respuesta.status_code, 200)
        seccion.refresh_from_db()
        self.assertEqual(seccion.title, "Título cambiado")

    def test_titulo_malicioso_escapado(self):
        self._crear_seccion()
        self.client.force_login(self.owner)
        respuesta = self.client.post(self.url_seccion("landing-seccion-editar"), {
            "title": '<script>alert("x")</script>',
            "content": "x", "section_type": "text",
        })
        self.assertNotIn(b"<script>alert", respuesta.content)
        self.assertIn(b"&lt;script&gt;", respuesta.content)

    def test_imagen_falsa_rechazada(self):
        self.client.force_login(self.owner)
        falsa = SimpleUploadedFile(
            "mala.jpg", b"no es imagen", content_type="image/jpeg"
        )
        respuesta = self.client.post(self.url_seccion("landing-seccion-editar"), {
            "title": "X", "content": "x", "section_type": "text",
            "image": falsa,
        })
        self.assertIn("HX-Retarget", respuesta)
        from .models import PageSection
        # nada nuevo se creó (la semilla sigue, lo rechazado no entró)
        self.assertFalse(PageSection.objects.filter(title="X").exists())

    def test_eliminar_borra_seccion_e_imagen(self):
        seccion = self._crear_seccion()
        with override_settings(MEDIA_ROOT=self.media_temp):
            seccion.image.save("sec.jpg", _png("sec.jpg"))
            nombre = seccion.image.name
            self.client.force_login(self.owner)
            respuesta = self.client.post(
                self.url_seccion("landing-seccion-eliminar", seccion)
            )
        self.assertEqual(respuesta.status_code, 200)
        from .models import PageSection
        self.assertFalse(PageSection.objects.filter(pk=seccion.pk).exists())
        from django.core.files.storage import default_storage
        self.assertFalse(default_storage.exists(nombre))

    def test_mover_intercambia_con_la_vecina(self):
        # ordenes altos: quedan vecinas al FINAL, tras la semilla demo
        primera = self._crear_seccion(title="Primera", display_order=90)
        segunda = self._crear_seccion(title="Segunda", display_order=91)
        self.client.force_login(self.owner)
        respuesta = self.client.post(
            self.url_seccion("landing-seccion-mover", primera, direccion="bajar")
        )
        self.assertEqual(respuesta.status_code, 200)
        # relativo (la semilla demo ocupa los primeros lugares): se
        # intercambiaron entre sí
        primera.refresh_from_db(); segunda.refresh_from_db()
        self.assertGreater(primera.display_order, segunda.display_order)
        # el re-render refleja el nuevo orden
        cuerpo = respuesta.content.decode()
        self.assertTrue(
            cuerpo.index("Segunda") < cuerpo.index("Primera"),
            "El orden re-renderizado no cambió",
        )

    def test_mover_primera_hacia_arriba_no_rompe(self):
        primera = self._crear_seccion(display_order=1)
        self.client.force_login(self.owner)
        respuesta = self.client.post(
            self.url_seccion("landing-seccion-mover", primera, direccion="subir")
        )
        self.assertEqual(respuesta.status_code, 200)
        primera.refresh_from_db()
        self.assertEqual(primera.display_order, 1)

    def test_desactivar_esconde_y_el_estante_la_guarda(self):
        seccion = self._crear_seccion(title="Escondible")
        self.client.force_login(self.owner)
        respuesta = self.client.post(
            self.url_seccion("landing-seccion-activar", seccion)
        )
        cuerpo = respuesta.content.decode()
        self.assertIn("Secciones inactivas", cuerpo)   # el estante la lista
        self.assertIn("Escondible", cuerpo)
        seccion.refresh_from_db()
        self.assertFalse(seccion.is_active)
        # y la landing pública ya no la muestra
        pagina = self.client.get("/")
        self.assertNotContains(pagina, "Escondible")

    def test_reactivar_desde_el_estante(self):
        seccion = self._crear_seccion(is_active=False)
        self.client.force_login(self.owner)
        self.client.post(self.url_seccion("landing-seccion-activar", seccion))
        seccion.refresh_from_db()
        self.assertTrue(seccion.is_active)

    def test_seccion_inventada_inaccesible(self):
        self.client.force_login(self.owner)
        respuesta = self.client.get(
            reverse("core:landing-seccion-editar", kwargs={"seccion_pk": 99999})
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_miembro_no_puede_gestionar_secciones(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        socio = User.objects.create_user("socio3", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=socio, project=self.tenant, role="member")
        self.client.force_login(socio)
        for nombre in ("landing-seccion-editar", "landing-seccion-eliminar",
                       "landing-seccion-activar"):
            respuesta = self.client.get(self.url_seccion(nombre))
            self.assertEqual(respuesta.status_code, 403, nombre)
        respuesta = self.client.post(
            self.url_seccion("landing-seccion-mover", None, direccion="subir")
        )
        self.assertEqual(respuesta.status_code, 403)
