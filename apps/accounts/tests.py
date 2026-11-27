"""Pruebas del registro con puerta (P1, acta T4 2026-11-26) + login/lockout.

La regla quirúrgica del velo se prueba EXPLÍCITAMENTE: los usuarios que
existían antes del cambio (sin solicitud de registro) jamás se velan.
"""
import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.core.models import ProjectMembership, Projects

from .forms import RegisterForm
from .models import LoginAttempt, SolicitudRegistro

User = get_user_model()

CLAVE = "Bosque2026!denso"


class LoginTests(TestCase):
    def setUp(self):
        self.credentials = {"username": "biologa", "password": "Selva2026!verde"}
        self.user = User.objects.create_user(**self.credentials)
        self.url = reverse("accounts:login")

    def test_login_correcto_redirige_y_autentica(self):
        response = self.client.post(self.url, self.credentials, follow=True)
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertRedirects(response, reverse("core:home"))

    def test_password_incorrecto_muestra_error_generico(self):
        response = self.client.post(
            self.url, {"username": "biologa", "password": "mala"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")

    def test_usuario_inexistente_mismo_error_que_password_mala(self):
        """Sin enumeración de usuarios: el mensaje no cambia."""
        response = self.client.post(
            self.url, {"username": "noexiste", "password": "loquesea"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")

    def test_bloqueo_tras_5_intentos_aunque_roten_ip(self):
        """Lección de la auditoría: el bloqueo es por usuario, no por IP."""
        for i in range(5):
            self.client.post(
                self.url,
                {"username": "biologa", "password": f"mala{i}"},
                REMOTE_ADDR=f"10.0.0.{i}",  # IP distinta en cada intento
            )

        # El 6.º intento con la contraseña CORRECTA sigue bloqueado.
        self.client.logout()
        response = self.client.post(
            self.url, self.credentials, REMOTE_ADDR="10.0.1.99", follow=True
        )
        self.assertContains(response, "bloqueada")
        self.assertFalse(response.wsgi_request.user.is_authenticated)

        attempt = LoginAttempt.objects.get(username_key="biologa")
        self.assertTrue(attempt.is_locked())

    def test_login_exitoso_reinicia_el_contador(self):
        self.client.post(self.url, {"username": "biologa", "password": "mala"})
        self.client.post(self.url, self.credentials)
        attempt = LoginAttempt.objects.get(username_key="biologa")
        self.assertEqual(attempt.failed_attempts, 0)
        self.assertFalse(attempt.is_locked())

    def test_cuenta_inactiva_con_clave_correcta_da_mensaje_de_confirmacion(self):
        """Cuenta correcta pero sin confirmar: mensaje útil y SIN contar
        como fallo (la persona legítima no debe bloquearse sola)."""
        User.objects.create_user(
            "nueva", email="nueva@ejemplo.com", password=CLAVE, is_active=False
        )
        response = self.client.post(
            self.url, {"username": "nueva", "password": CLAVE}
        )
        self.assertContains(response, "aún no está activada")
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertFalse(LoginAttempt.objects.filter(username_key="nueva").exists())

    def test_cuenta_inactiva_con_clave_mala_mensaje_generico(self):
        """Con la clave MALA no se revela que la cuenta existe ni su estado."""
        User.objects.create_user(
            "nueva", email="nueva@ejemplo.com", password=CLAVE, is_active=False
        )
        response = self.client.post(
            self.url, {"username": "nueva", "password": "mala"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")
        self.assertNotContains(response, "activada")


class RegisterBase(TestCase):
    """Base con el inquilino PCWILD y su owner (destinatario del aviso)."""

    def setUp(self):
        self.tenant = Projects.objects.get(name="PCWILD")
        self.owner = User.objects.create_user(
            "owner_pcwild", email="owner@pcwild.mx", password=CLAVE
        )
        ProjectMembership.objects.create(
            user=self.owner, project=self.tenant, role="owner"
        )
        self.url = reverse("accounts:register")

    def datos(self, **cambios):
        base = {
            "username": "maria",
            "email": "maria@biologia.unam.mx",
            "institucion": "Universidad Nacional Autónoma de México",
            "texto_intencion": "Etiquetar las fotos de mi proyecto de maestría en la barranca.",
            "password1": CLAVE,
            "password2": CLAVE,
        }
        base.update(cambios)
        return base


class RegisterTests(RegisterBase):
    def test_registro_crea_cuenta_inactiva_y_solicitud_pendiente(self):
        response = self.client.post(self.url, self.datos())
        self.assertRedirects(response, reverse("accounts:login"))
        user = User.objects.get(username="maria")
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password(CLAVE))  # hasheada, no plana
        self.assertTrue(
            user.profile.institucion == "Universidad Nacional Autónoma de México"
        )
        solicitud = user.solicitudes_registro.get()
        self.assertEqual(solicitud.estado, SolicitudRegistro.ESTADO_PENDIENTE)
        self.assertEqual(solicitud.project, self.tenant)

    def test_registro_envia_confirmacion_y_aviso_al_owner(self):
        self.client.post(self.url, self.datos())
        self.assertEqual(len(mail.outbox), 2)
        confirmacion, aviso = mail.outbox
        self.assertIn("maria@biologia.unam.mx", confirmacion.to)
        self.assertIn("/accounts/confirmar/", confirmacion.body)
        self.assertEqual(aviso.to, ["owner@pcwild.mx"])
        self.assertIn("maria", aviso.body)
        self.assertIn("Universidad Nacional Autónoma de México", aviso.body)

    def test_registro_sin_owner_en_el_inquilino_envia_solo_confirmacion(self):
        ProjectMembership.objects.filter(user=self.owner).delete()
        self.client.post(self.url, self.datos())
        self.assertEqual(len(mail.outbox), 1)

    def test_correo_duplicado_no_crea_cuenta_ni_solicitud(self):
        """El correo es el detector de identidad: manda a INICIAR SESIÓN."""
        User.objects.create_user("existente", email="maria@biologia.unam.mx", password=CLAVE)
        total = User.objects.count()
        response = self.client.post(self.url, self.datos(username="otra"))
        self.assertContains(response, "Ya existe una cuenta con este correo")
        self.assertEqual(User.objects.count(), total)
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_registro_requiere_institucion_e_intencion(self):
        response = self.client.post(
            self.url, self.datos(institucion="", texto_intencion="")
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="maria").exists())
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_registro_rechaza_contrasena_debil(self):
        """Lección de la auditoría: los validadores de Django se aplican de verdad."""
        initial = User.objects.count()
        response = self.client.post(
            self.url,
            self.datos(
                username="debil", email="debil@ejemplo.com",
                password1="abc", password2="abc",
            ),
        )
        self.assertEqual(response.status_code, 200)  # vuelve a mostrar el form
        self.assertEqual(User.objects.count(), initial)  # no creó nada

    def test_registro_rechaza_contrasenas_distintas(self):
        response = self.client.post(
            self.url, self.datos(password2="Distinta2026!otra")
        )
        self.assertContains(response, "Las contraseñas no coinciden")
        self.assertFalse(User.objects.filter(username="maria").exists())

    def test_registro_rechaza_usuario_duplicado(self):
        User.objects.create_user("tomado", password=CLAVE)
        response = self.client.post(self.url, self.datos(username="tomado"))
        self.assertContains(response, "ya está en uso")
        self.assertEqual(User.objects.filter(username="tomado").count(), 1)

    def test_form_rechaza_email_sin_formato(self):
        form = RegisterForm(data=self.datos(email="no-es-correo"))
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)


class ConfirmacionTests(RegisterBase):
    def registrar(self, username="maria"):
        self.client.post(self.url, self.datos(username=username))
        enlace = re.search(
            r"http://\S+/accounts/confirmar/\S+", mail.outbox[0].body
        ).group(0)
        ruta = enlace.split("testserver", 1)[1]
        return ruta

    def test_confirmar_activa_la_cuenta_y_entra_al_velo(self):
        ruta = self.registrar()
        response = self.client.get(ruta)
        # El destino (home) a su vez redirige al velo: no se exige 200 allí.
        self.assertRedirects(
            response, reverse("core:home"), fetch_redirect_response=False
        )
        self.assertTrue(User.objects.get(username="maria").is_active)

        # Ya está dentro, pero el velo la retiene: cualquier página lleva
        # a la pantalla en-revisión con el texto acordado.
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(response, reverse("accounts:en_revision"))
        response = self.client.get(reverse("accounts:en_revision"))
        self.assertContains(response, "Tu solicitud está siendo validada")
        self.assertContains(response, "Universidad Nacional Autónoma de México")

    def test_confirmacion_token_invalido_no_activa_ni_entra(self):
        self.client.post(self.url, self.datos())
        ruta_valida = self.registrar()
        partes = ruta_valida.rsplit("/", 2)
        ruta_mala = f"{partes[0]}/token-falsificado/"
        response = self.client.get(ruta_mala)
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertFalse(User.objects.get(username="maria").is_active)

    def test_login_de_cuenta_sin_confirmar_da_mensaje_de_confirmacion(self):
        self.client.post(self.url, self.datos())
        self.client.logout()
        response = self.client.post(
            reverse("accounts:login"),
            {"username": "maria", "password": CLAVE},
        )
        self.assertContains(response, "aún no está activada")
        self.assertFalse(LoginAttempt.objects.filter(username_key="maria").exists())


class VeloTests(RegisterBase):
    """El velo en servidor: la frontera real es que no hay membresía."""

    def registrar_y_confirmar(self, username="maria"):
        self.client.post(self.url, self.datos(username=username))
        enlace = re.search(
            r"http://\S+/accounts/confirmar/\S+", mail.outbox[0].body
        ).group(0)
        self.client.get(enlace.split("testserver", 1)[1])

    def test_usuario_antiguo_sin_solicitud_jamas_se_vela(self):
        """Regla quirúrgica: los usuarios anteriores al cambio (como un
        invitado colaborador sin membresía) siguen viendo la página."""
        viejo = User.objects.create_user("legado", password=CLAVE)
        self.client.force_login(viejo)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Tu solicitud está siendo validada")

    def test_staff_sin_membresia_pasa_por_encima_del_velo(self):
        root = User.objects.create_superuser("root", "root@pcwild.mx", CLAVE)
        self.client.force_login(root)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)

    def test_logout_funciona_desde_el_velo(self):
        self.registrar_y_confirmar()
        self.client.get(reverse("core:home"))  # dentro y velado
        response = self.client.post(reverse("accounts:logout"))
        # Sin LOGOUT_REDIRECT_URL, LogoutView responde 200 con la plantilla
        # de sesión cerrada — lo importante es que la sesión TERMINÓ.
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)
        # La landing es pública: el anónimo la ve de nuevo (sin velo).
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.wsgi_request.user.is_authenticated)

    def test_miembro_del_inquilino_jamas_se_vela(self):
        miembro = User.objects.create_user("miembro", password=CLAVE)
        ProjectMembership.objects.create(
            user=miembro, project=self.tenant, role="member"
        )
        self.client.force_login(miembro)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)


class VeredictoTests(RegisterBase):
    def registrar_y_confirmar(self, username="maria"):
        self.client.post(self.url, self.datos(username=username))
        enlace = re.search(
            r"http://\S+/accounts/confirmar/\S+", mail.outbox[0].body
        ).group(0)
        self.client.get(enlace.split("testserver", 1)[1])

    def admin_aprueba(self):
        root = User.objects.create_superuser("root", "root@pcwild.mx", CLAVE)
        self.client.force_login(root)
        self.client.post(
            reverse("admin:accounts_solicitudregistro_changelist"),
            {
                "action": "aprobar_solicitudes",
                "_selected_action": [
                    str(SolicitudRegistro.objects.get().pk)
                ],
            },
        )
        self.client.logout()

    def test_aprobar_crea_membresia_activa_y_quita_el_velo(self):
        self.registrar_y_confirmar()
        salida = len(mail.outbox)
        self.admin_aprueba()

        solicitud = SolicitudRegistro.objects.get()
        self.assertEqual(solicitud.estado, SolicitudRegistro.ESTADO_APROBADA)
        self.assertIsNotNone(solicitud.veredicto_en)
        membresia = ProjectMembership.objects.filter(
            user__username="maria", project=self.tenant
        ).first()
        self.assertIsNotNone(membresia)
        self.assertEqual(membresia.role, "member")
        self.assertTrue(User.objects.get(username="maria").is_active)

        # Correo de veredicto enviado
        self.assertEqual(len(mail.outbox), salida + 1)
        self.assertIn("aprobada", mail.outbox[-1].subject.lower())

        # El velo desaparece: entra a la página normal
        self.client.force_login(User.objects.get(username="maria"))
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)

    def test_rechazar_deja_velo_de_rechazada_sin_borrar_nada(self):
        self.registrar_y_confirmar()
        root = User.objects.create_superuser("root", "root@pcwild.mx", CLAVE)
        self.client.force_login(root)
        self.client.post(
            reverse("admin:accounts_solicitudregistro_changelist"),
            {
                "action": "rechazar_solicitudes",
                "_selected_action": [str(SolicitudRegistro.objects.get().pk)],
            },
        )
        self.client.logout()

        solicitud = SolicitudRegistro.objects.get()
        self.assertEqual(solicitud.estado, SolicitudRegistro.ESTADO_RECHAZADA)
        self.assertFalse(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )
        self.assertTrue(User.objects.get(username="maria").is_active)  # confirmó; no se borra nada

        self.client.force_login(User.objects.get(username="maria"))
        response = self.client.get(reverse("core:home"))
        self.assertRedirects(response, reverse("accounts:en_revision"))
        response = self.client.get(reverse("accounts:en_revision"))
        self.assertContains(response, "Tu solicitud fue rechazada")

    def test_tras_rechazo_puede_volver_a_solicitar(self):
        """La restricción parcial: pendiente única; rechazada libera el cupo."""
        self.registrar_y_confirmar()
        SolicitudRegistro.objects.get().rechazar()
        nueva = SolicitudRegistro(
            user=User.objects.get(username="maria"),
            project=self.tenant,
            institucion="Otra institución",
            texto_intencion="Segundo intento",
        )
        nueva.full_clean()  # no rompe la unicidad de pendientes
        nueva.save()
        self.assertEqual(
            SolicitudRegistro.objects.filter(user__username="maria").count(), 2
        )

    def test_dos_pendientes_mismo_usuario_violan_unicidad(self):
        self.registrar_y_confirmar()
        duplicada = SolicitudRegistro(
            user=User.objects.get(username="maria"),
            project=self.tenant,
            institucion="Duplicada",
            texto_intencion="No debe existir",
        )
        with self.assertRaises(ValidationError):
            duplicada.full_clean()

    def test_aprobar_activa_incluso_sin_confirmar_el_correo(self):
        """Si el correo de confirmación nunca llegó (fallo de envío), el
        veredicto del owner es la autoridad final: activa la cuenta."""
        self.client.post(self.url, self.datos())  # sin confirmar el enlace
        self.admin_aprueba()
        self.assertTrue(User.objects.get(username="maria").is_active)
        self.assertTrue(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )
