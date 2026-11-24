"""Colaboradores (post-F2.6): invitar / quitar / salir.

Acuerdo con Enil 2026-11: gestiona solo el creador (modal patrón Cortes);
un solo nivel "collaborator" con acceso completo; el invitado puede
salirse solo; invitación por nombre de usuario (correo en Etapa 2).
"""
from django.contrib.auth import get_user_model
from django.urls import reverse

from .models import ProjectMembership, Station, TrapProject, TrapProjectAccess
from .tests_projects import BaseConMiembro

User = get_user_model()


class ColaboradoresBase(BaseConMiembro):
    def setUp(self):
        super().setUp()
        self.trap = TrapProject.objects.create(
            project=self.tenant, created_by=self.usuario,
            name="ConColaboradores", project_type="monitoreo",
        )
        self.station = Station.objects.create(
            project=self.trap, name="E1", latitude=-9.18, longitude=-75.01
        )
        self.url_panel = reverse(
            "core:colaboradores-panel", kwargs={"pk": self.trap.pk}
        )
        # candidato con sesion en la organizacion
        self.maria = User.objects.create_user("maria", password="Bosque2026!denso")
        ProjectMembership.objects.create(
            user=self.maria, project=self.tenant, role="member"
        )


class InvitarTests(ColaboradoresBase):
    def test_creador_ve_el_panel(self):
        response = self.client.get(self.url_panel)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Invitar por nombre de usuario")

    def test_invitar_crea_acceso_y_el_invitado_entra(self):
        response = self.client.post(self.url_panel, {"username": "maria"})
        self.assertContains(response, "ahora es colaborador")
        self.assertTrue(
            TrapProjectAccess.objects.filter(
                user=self.maria, trap_project=self.trap, role="collaborator"
            ).exists()
        )
        # maria ve el proyecto en su lista con la etiqueta Compartido
        self.client.force_login(self.maria)
        lista = self.client.get(reverse("core:project-list"))
        self.assertContains(lista, "ConColaboradores")
        self.assertContains(lista, "Compartido")
        # y puede abrir la estacion (acceso completo)
        detalle = self.client.get(
            reverse("core:station-detail",
                    kwargs={"pk": self.trap.pk, "station_pk": self.station.pk})
        )
        self.assertEqual(detalle.status_code, 200)

    def test_usuario_inexistente_mensaje_claro(self):
        response = self.client.post(self.url_panel, {"username": "fantasma"})
        self.assertContains(response, "No hay nadie con el nombre")
        self.assertFalse(TrapProjectAccess.objects.exists())

    def test_invitar_al_creador_rechazado(self):
        response = self.client.post(self.url_panel, {"username": self.usuario.username})
        self.assertContains(response, "El creador ya tiene acceso")
        self.assertFalse(
            TrapProjectAccess.objects.filter(user=self.usuario).exists()
        )

    def test_duplicado_rechazado(self):
        self.client.post(self.url_panel, {"username": "maria"})
        response = self.client.post(self.url_panel, {"username": "maria"})
        self.assertContains(response, "ya es colaborador")
        self.assertEqual(TrapProjectAccess.objects.count(), 1)

    def test_fuera_de_la_organizacion_rechazado(self):
        externo = User.objects.create_user("externo", password="Bosque2026!denso")
        response = self.client.post(self.url_panel, {"username": "externo"})
        self.assertContains(response, "no pertenece a tu organización")
        self.assertFalse(TrapProjectAccess.objects.filter(user=externo).exists())


class QuitarTests(ColaboradoresBase):
    def setUp(self):
        super().setUp()
        self.acceso = TrapProjectAccess.objects.create(
            user=self.maria, trap_project=self.trap, role="collaborator"
        )
        self.url_quitar = reverse(
            "core:colaborador-quitar",
            kwargs={"pk": self.trap.pk, "user_pk": self.acceso.pk},
        )

    def test_creador_quita_y_el_acceso_muere(self):
        response = self.client.post(self.url_quitar)
        self.assertContains(response, "salió del proyecto")
        self.assertFalse(TrapProjectAccess.objects.filter(pk=self.acceso.pk).exists())
        # maria vuelve a no ver la estacion
        self.client.force_login(self.maria)
        detalle = self.client.get(
            reverse("core:station-detail",
                    kwargs={"pk": self.trap.pk, "station_pk": self.station.pk})
        )
        self.assertEqual(detalle.status_code, 404)

    def test_el_creador_no_se_quita(self):
        from .models import TrapProjectAccess as TPA
        acceso_creator = TPA.objects.create(
            user=self.usuario, trap_project=self.trap, role="creator"
        )
        url = reverse(
            "core:colaborador-quitar",
            kwargs={"pk": self.trap.pk, "user_pk": acceso_creator.pk},
        )
        response = self.client.post(url)
        self.assertEqual(response.status_code, 400)
        self.assertTrue(TPA.objects.filter(pk=acceso_creator.pk).exists())

    def test_colaborador_no_puede_quitar_a_nadie(self):
        self.client.force_login(self.maria)
        response = self.client.post(self.url_quitar)
        self.assertEqual(response.status_code, 403)
        self.assertTrue(TrapProjectAccess.objects.filter(pk=self.acceso.pk).exists())


class SalirTests(ColaboradoresBase):
    def setUp(self):
        super().setUp()
        TrapProjectAccess.objects.create(
            user=self.maria, trap_project=self.trap, role="collaborator"
        )
        self.url_salir = reverse(
            "core:colaborador-salir", kwargs={"pk": self.trap.pk}
        )

    def test_colaborador_se_sale_solo(self):
        self.client.force_login(self.maria)
        response = self.client.post(self.url_salir)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(
            TrapProjectAccess.objects.filter(user=self.maria).exists()
        )

    def test_el_creador_no_puede_usar_salir(self):
        response = self.client.post(self.url_salir)
        self.assertEqual(response.status_code, 400)

    def test_header_adaptativo(self):
        # el creador ve su boton; el colaborador ve el suyo
        detalle = self.client.get(
            reverse("core:project-detail", kwargs={"pk": self.trap.pk})
        )
        self.assertContains(detalle, "Colaboradores")
        self.assertNotContains(detalle, "Salir del proyecto")
        self.client.force_login(self.maria)
        detalle = self.client.get(
            reverse("core:project-detail", kwargs={"pk": self.trap.pk})
        )
        # el colaborador ve su salida y el ver-equipo (solo lectura)
        self.assertContains(detalle, 'id="modalColaboradores"')
        self.assertContains(detalle, "Salir del proyecto")
        self.assertContains(detalle, "Ver el equipo")


class ColaboradoresAtaquesTests(ColaboradoresBase):
    """Regla de la casa: todo endpoint nuevo estrena sus pruebas de ataque."""

    def test_atacante_sin_acceso_no_alcanza_los_endpoints(self):
        intruso = User.objects.create_user("intruso4", password="Bosque2026!denso")
        ProjectMembership.objects.create(user=intruso, project=self.tenant, role="member")
        self.client.force_login(intruso)
        self.assertEqual(self.client.get(self.url_panel).status_code, 404)
        self.assertEqual(
            self.client.post(self.url_panel, {"username": "maria"}).status_code, 404
        )
        url_salir = reverse("core:colaborador-salir", kwargs={"pk": self.trap.pk})
        self.assertEqual(self.client.post(url_salir).status_code, 404)
        url_quitar = reverse(
            "core:colaborador-quitar", kwargs={"pk": self.trap.pk, "user_pk": 9999}
        )
        self.assertEqual(self.client.post(url_quitar).status_code, 404)

    def test_colaborador_ve_el_equipo_en_solo_lectura(self):
        """Idea de Enil: el invitado puede ver quién más anda en el equipo
        y quién es el dueño — sin invitar ni quitar."""
        # como el wizard: la fila creator del dueño
        TrapProjectAccess.objects.get_or_create(
            user=self.usuario, trap_project=self.trap, role="creator"
        )
        self.client.post(self.url_panel, {"username": "maria"})
        self.client.force_login(self.maria)
        response = self.client.get(self.url_panel)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "solo lectura")
        self.assertContains(response, "Creador")          # ve quién manda
        self.assertContains(response, self.usuario.username)
        self.assertNotContains(response, "Invitar por nombre")  # sin formulario
        self.assertNotContains(response, ">Quitar<")           # sin botones
        # e invitar por la fuerza le sale caro
        self.assertEqual(
            self.client.post(self.url_panel, {"username": "admin"}).status_code, 403
        )

    def test_anonimo_redirigido_a_login(self):
        self.client.logout()
        respuesta = self.client.get(self.url_panel)
        self.assertEqual(respuesta.status_code, 302)
        self.assertIn("/accounts/login/", respuesta["Location"])

    def test_ids_inventados_404(self):
        url_quitar = reverse(
            "core:colaborador-quitar", kwargs={"pk": self.trap.pk, "user_pk": 9999}
        )
        self.assertEqual(self.client.post(url_quitar).status_code, 404)
