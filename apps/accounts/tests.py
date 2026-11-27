"""Pruebas del registro con puerta (P1, acta T4 2026-11-26) + login/lockout.

El registro es un wizard de 3 pasos (patrón F2.1): la cuenta NO nace hasta
el paso 3. La regla quirúrgica del velo se prueba EXPLÍCITAMENTE: los
usuarios que existían antes del cambio (sin solicitud de registro) jamás
se velan.
"""
import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.core.models import ProjectMembership, Projects

from .forms import RegistroPaso1Form
from .models import LoginAttempt, SolicitudRegistro

User = get_user_model()

CLAVE = "Bosque2026!denso"
INSTITUCION = "Universidad Nacional Autónoma de México"
INTENCION = "Etiquetar las fotos de mi proyecto de maestría en la barranca."


class LoginTests(TestCase):
    def setUp(self):
        self.credentials = {
            "identificador": "biologa",
            "password": "Selva2026!verde",
        }
        self.user = User.objects.create_user(
            "biologa", email="biologa@instituto.mx", password="Selva2026!verde"
        )
        self.url = reverse("accounts:login")

    def test_login_correcto_redirige_y_autentica(self):
        response = self.client.post(self.url, self.credentials, follow=True)
        self.assertTrue(response.wsgi_request.user.is_authenticated)
        self.assertRedirects(response, reverse("core:home"))

    def test_login_con_correo(self):
        """El identificador acepta usuario O correo."""
        response = self.client.post(
            self.url,
            {"identificador": "biologa@instituto.mx", "password": "Selva2026!verde"},
            follow=True,
        )
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_login_con_correo_en_mayusculas(self):
        response = self.client.post(
            self.url,
            {"identificador": "BIOLOGA@Instituto.mx", "password": "Selva2026!verde"},
            follow=True,
        )
        self.assertTrue(response.wsgi_request.user.is_authenticated)

    def test_password_incorrecto_muestra_error_generico(self):
        response = self.client.post(
            self.url, {"identificador": "biologa", "password": "mala"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")

    def test_usuario_inexistente_mismo_error_que_password_mala(self):
        """Sin enumeración: el mensaje no cambia con identificador o correo."""
        response = self.client.post(
            self.url, {"identificador": "noexiste", "password": "loquesea"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")
        response = self.client.post(
            self.url, {"identificador": "nadie@ejemplo.mx", "password": "loquesea"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")

    def test_bloqueo_tras_5_intentos_aunque_roten_ip(self):
        """Lección de la auditoría: el bloqueo es por usuario, no por IP."""
        for i in range(5):
            self.client.post(
                self.url,
                {"identificador": "biologa", "password": f"mala{i}"},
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

    def test_el_bloqueo_no_se_evade_alternando_usuario_y_correo(self):
        """El candado se ancla a la CUENTA: fallar 5 veces con el nombre de
        usuario y probar con el CORREO y la clave correcta sigue bloqueado
        (regresión del hoyo de rotar identificador)."""
        for i in range(5):
            self.client.post(
                self.url,
                {"identificador": "biologa", "password": f"mala{i}"},
            )
        self.client.logout()
        response = self.client.post(
            self.url,
            {"identificador": "biologa@instituto.mx", "password": "Selva2026!verde"},
            follow=True,
        )
        self.assertContains(response, "bloqueada")
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        # Un solo candado para la cuenta, no uno por identificador
        self.assertEqual(LoginAttempt.objects.filter(user=self.user).count(), 1)

    def test_login_exitoso_reinicia_el_contador(self):
        self.client.post(self.url, {"identificador": "biologa", "password": "mala"})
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
            self.url, {"identificador": "nueva@ejemplo.com", "password": CLAVE}
        )
        self.assertContains(response, "aún no está activada")
        self.assertFalse(response.wsgi_request.user.is_authenticated)
        self.assertFalse(
            LoginAttempt.objects.filter(
                username_key__in=["nueva", "nueva@ejemplo.com"]
            ).exists()
        )

    def test_cuenta_inactiva_con_clave_mala_mensaje_generico(self):
        """Con la clave MALA no se revela que la cuenta existe ni su estado."""
        User.objects.create_user(
            "nueva", email="nueva@ejemplo.com", password=CLAVE, is_active=False
        )
        response = self.client.post(
            self.url, {"identificador": "nueva@ejemplo.com", "password": "mala"}
        )
        self.assertContains(response, "Usuario o contraseña incorrectos")
        self.assertNotContains(response, "activada")


class RegisterBase(TestCase):
    """Base con el inquilino PCWILD, su owner y el caminador de pasos."""

    def setUp(self):
        self.tenant = Projects.objects.get(name="PCWILD")
        self.owner = User.objects.create_user(
            "owner_pcwild", email="owner@pcwild.mx", password=CLAVE
        )
        ProjectMembership.objects.create(
            user=self.owner, project=self.tenant, role="owner"
        )
        self.url = reverse("accounts:register")

    def url_paso(self, n):
        return reverse("accounts:register-paso", args=[n])

    def paso1(self, username="maria", email="maria@biologia.unam.mx",
              pais="México", ciudad="Morelia"):
        return self.client.post(
            self.url,
            {"username": username, "email": email, "pais": pais, "ciudad": ciudad},
        )

    def paso2(
        self,
        institucion=INSTITUCION,
        intencion=INTENCION,
        direccion="Av. Universidad 1200, Ciudad Universitaria",
        cp="58040",
    ):
        return self.client.post(
            self.url_paso(2),
            {
                "institucion": institucion,
                "direccion_institucion": direccion,
                "codigo_postal": cp,
                "texto_intencion": intencion,
            },
        )

    def paso3(self, password=CLAVE, password2=None):
        return self.client.post(
            self.url_paso(3),
            {
                "password1": password,
                "password2": password2 if password2 is not None else password,
            },
        )

    def registrar(self, username="maria", email="maria@biologia.unam.mx",
                  institucion=INSTITUCION, intencion=INTENCION, password=CLAVE):
        """Camina los 3 pasos y devuelve la respuesta del último."""
        self.paso1(username=username, email=email)
        self.paso2(institucion=institucion, intencion=intencion)
        return self.paso3(password=password)


class RegisterTests(RegisterBase):
    def test_registro_crea_cuenta_inactiva_y_solicitud_pendiente(self):
        response = self.registrar()
        self.assertRedirects(response, reverse("accounts:login"))
        user = User.objects.get(username="maria")
        self.assertFalse(user.is_active)
        self.assertTrue(user.check_password(CLAVE))  # hasheada, no plana
        self.assertEqual(user.profile.institucion, INSTITUCION)
        solicitud = user.solicitudes_registro.get()
        self.assertEqual(solicitud.estado, SolicitudRegistro.ESTADO_PENDIENTE)
        self.assertEqual(solicitud.project, self.tenant)
        self.assertEqual(solicitud.pais, "México")
        self.assertEqual(solicitud.ciudad, "Morelia")
        self.assertEqual(solicitud.codigo_postal, "58040")
        # La contraseña jamás quedó en la sesión
        self.assertNotIn("registro_wizard", self.client.session)

    def test_registro_envia_confirmacion_y_aviso_al_owner(self):
        self.registrar()
        self.assertEqual(len(mail.outbox), 2)
        confirmacion, aviso = mail.outbox
        self.assertIn("maria@biologia.unam.mx", confirmacion.to)
        self.assertIn("/accounts/confirmar/", confirmacion.body)
        self.assertEqual(aviso.to, ["owner@pcwild.mx"])
        self.assertIn("maria", aviso.body)
        self.assertIn(INSTITUCION, aviso.body)
        self.assertIn("México / Morelia", aviso.body)
        self.assertIn("58040", aviso.body)

    def test_registro_sin_owner_en_el_inquilino_envia_solo_confirmacion(self):
        ProjectMembership.objects.filter(user=self.owner).delete()
        self.registrar()
        self.assertEqual(len(mail.outbox), 1)

    def test_correo_duplicado_en_el_paso_1_no_avanza_nada(self):
        """El correo es el detector de identidad: manda a INICIAR SESIÓN
        desde el primer paso y no se crea NADA."""
        User.objects.create_user(
            "existente", email="maria@biologia.unam.mx", password=CLAVE
        )
        total = User.objects.count()
        response = self.paso1(username="otra")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ya existe una cuenta con este correo")
        self.assertEqual(User.objects.count(), total)
        self.assertFalse(SolicitudRegistro.objects.exists())
        # El paso 1 inválido no se guarda en la sesión
        self.assertNotIn("registro_wizard", self.client.session)

    def test_usuario_duplicado_en_el_paso_1(self):
        User.objects.create_user("tomado", password=CLAVE)
        response = self.paso1(username="tomado")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "ya está en uso")
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_paso_1_requiere_pais_y_ciudad(self):
        response = self.paso1(pais="", ciudad="")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("registro_wizard", self.client.session)

    def test_paso_2_requiere_institucion_direccion_cp_e_intencion(self):
        """Los cuatro campos del paso 2 son obligatorios (acuerdo Enil:
        la dirección institucional se encuentra en internet en segundos)."""
        self.paso1()
        response = self.paso2(direccion="", cp="")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="maria").exists())
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_paso_3_rechaza_contrasena_debil(self):
        """Lección de la auditoría: los validadores de Django se aplican de
        verdad; la cuenta NO nace con una contraseña débil."""
        self.paso1()
        self.paso2()
        response = self.paso3(password="abc")
        self.assertEqual(response.status_code, 200)
        self.assertFalse(User.objects.filter(username="maria").exists())
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_paso_3_rechaza_contrasenas_distintas(self):
        self.paso1()
        self.paso2()
        response = self.paso3(password=CLAVE, password2="Distinta2026!otra")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Las contraseñas no coinciden")
        self.assertFalse(User.objects.filter(username="maria").exists())

    def test_paso_3_valida_similitud_con_usuario_y_correo(self):
        """La contraseña se valida contra los datos del paso 1 (vía sesión)."""
        self.paso1(username="pruebavelo", email="pruebavelo@ejemplo.mx")
        self.paso2()
        response = self.paso3(password="Pruebavelo2026")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "demasiado similar")
        self.assertFalse(User.objects.filter(username="pruebavelo").exists())

    def test_no_se_pueden_saltarse_los_pasos(self):
        """Patrón F2.1: sin sesión, cualquier paso manda al primero."""
        self.assertEqual(
            self.client.get(self.url_paso(2)).status_code, 302
        )
        response = self.client.get(self.url_paso(3))
        self.assertRedirects(response, self.url_paso(1))

        response = self.client.post(
            self.url_paso(3), {"password1": CLAVE, "password2": CLAVE}
        )
        self.assertRedirects(response, self.url_paso(1))
        # Solo existe el owner del setUp: el intento de salto no creó nada.
        self.assertEqual(User.objects.count(), 1)
        self.assertFalse(SolicitudRegistro.objects.exists())

    def test_cancelar_limpia_la_sesion(self):
        self.paso1()
        self.assertIn("registro_wizard", self.client.session)
        response = self.client.get(self.url + "?cancelar=1")
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertNotIn("registro_wizard", self.client.session)

    def test_con_solicitud_pendiente_el_registro_lleva_al_velo(self):
        """Quien ya tiene solicitud pendiente no empieza otra: a Mis
        proyectos (velado)."""
        pendiente = User.objects.create_user(
            "velo2", email="velo2@ejemplo.mx", password=CLAVE, is_active=True
        )
        SolicitudRegistro.objects.create(
            user=pendiente,
            project=self.tenant,
            institucion="X",
            texto_intencion="Y",
        )
        self.client.force_login(pendiente)
        response = self.client.get(self.url)
        self.assertRedirects(response, reverse("core:project-list"))

    def test_form_paso1_rechaza_email_sin_formato(self):
        form = RegistroPaso1Form(data={"username": "x", "email": "no-es-correo"})
        self.assertFalse(form.is_valid())
        self.assertIn("email", form.errors)

    def test_paso_1_sin_sesion_previa_arranca_limpio(self):
        """GET al registro sin sesión: la URL base lleva al paso 1."""
        response = self.client.get(self.url, follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Paso 1 de 3")
        self.assertContains(response, "Tú")


class ConfirmacionTests(RegisterBase):
    def registrar(self, username="maria"):
        super().registrar(username=username)
        enlace = re.search(
            r"http://\S+/accounts/confirmar/\S+", mail.outbox[0].body
        ).group(0)
        return enlace.split("testserver", 1)[1]

    def test_confirmar_activa_y_lleva_a_mis_proyectos_velada(self):
        ruta = self.registrar()
        response = self.client.get(ruta)
        # Confirmar lleva DIRECTO a Mis proyectos (la página real), que
        # renderiza detrás de la capa del velo.
        self.assertRedirects(response, reverse("core:project-list"))
        self.assertTrue(User.objects.get(username="maria").is_active)

        response = self.client.get(reverse("core:project-list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tu solicitud está siendo validada")
        self.assertContains(response, INSTITUCION)
        self.assertContains(response, "velo-tarjeta")  # la capa existe

        # La capa vive en base.html: cualquier página se ve velada.
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tu solicitud está siendo validada")

    def test_confirmacion_token_invalido_no_activa_ni_entra(self):
        ruta_valida = self.registrar()
        partes = ruta_valida.rsplit("/", 2)
        ruta_mala = f"{partes[0]}/token-falsificado/"
        response = self.client.get(ruta_mala)
        self.assertRedirects(response, reverse("accounts:login"))
        self.assertFalse(User.objects.get(username="maria").is_active)

    def test_login_de_cuenta_sin_confirmar_da_mensaje_de_confirmacion(self):
        self.registrar()
        self.client.logout()
        response = self.client.post(
            reverse("accounts:login"),
            {"identificador": "maria@biologia.unam.mx", "password": CLAVE},
        )
        self.assertContains(response, "aún no está activada")
        self.assertFalse(
            LoginAttempt.objects.filter(
                username_key__in=["maria", "maria@biologia.unam.mx"]
            ).exists()
        )


class VeloTests(RegisterBase):
    """El velo en servidor: la frontera real es que no hay membresía."""

    def registrar_y_confirmar(self, username="maria"):
        super().registrar(username=username)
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

    def test_aprobada_sin_membresia_no_se_vela(self):
        """Lección de la prueba real de Enil (1prueba, 2026-11-27): si el
        estado quedó 'aprobada' sin correr la Acción (sin membresía), a esa
        persona NO se le muestra el velo — no se le dice "siendo validada"
        a quien ya fue aprobada."""
        aprobado = User.objects.create_user(
            "aprobado_a_mano", password=CLAVE, is_active=True
        )
        SolicitudRegistro.objects.create(
            user=aprobado,
            project=self.tenant,
            institucion="X",
            texto_intencion="Y",
            estado=SolicitudRegistro.ESTADO_APROBADA,
        )
        self.client.force_login(aprobado)
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "Tu solicitud está siendo validada")

    def test_pendiente_ve_mis_proyectos_velada(self):
        """La vista real ("Mis proyectos", su lista vacía) se sirve detrás
        de la capa que bloquea clics — el candado sigue siendo el servidor."""
        pendiente = User.objects.create_user(
            "velo_mp", email="velomp@ejemplo.mx", password=CLAVE, is_active=True
        )
        SolicitudRegistro.objects.create(
            user=pendiente,
            project=self.tenant,
            institucion="UMSNH",
            texto_intencion="Probar el velo vivo",
        )
        self.client.force_login(pendiente)
        response = self.client.get(reverse("core:project-list"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tu solicitud está siendo validada")
        self.assertContains(response, "UMSNH")

    def test_anonimo_en_mis_proyectos_va_al_login(self):
        response = self.client.get(reverse("core:project-list"))
        self.assertRedirects(
            response, reverse("accounts:login") + "?next=/proyectos/"
        )

    def test_sin_membresia_ni_solicitud_no_ve_mis_proyectos(self):
        """Un usuario cualquiera (sin membresía NI solicitud) sigue sin
        entrar a Mis proyectos: la puerta para el velado no abre la general."""
        cualquiera = User.objects.create_user("cualquiera", password=CLAVE)
        self.client.force_login(cualquiera)
        response = self.client.get(reverse("core:project-list"))
        self.assertEqual(response.status_code, 403)

    def test_logout_funciona_desde_el_velo(self):
        self.registrar_y_confirmar()
        self.client.get(reverse("core:project-list"))  # dentro y velado
        response = self.client.post(reverse("accounts:logout"))
        # LOGOUT_REDIRECT_URL: el logout termina en la LANDING, no en la
        # plantilla "Sesión terminada" del admin.
        self.assertRedirects(response, reverse("core:home"))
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
        self.assertNotContains(response, "Tu solicitud está siendo validada")
        response = self.client.get(reverse("core:project-list"))
        self.assertEqual(response.status_code, 200)
        # Sin tarjeta del velo (el CSS de la capa vive siempre en base.html:
        # lo que no debe existir es la tarjeta, no la clase).
        self.assertNotContains(response, "Solicitud en revisión")


class VeredictoTests(RegisterBase):
    def registrar_y_confirmar(self, username="maria"):
        super().registrar(username=username)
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
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tu solicitud fue rechazada")
        response = self.client.get(reverse("core:project-list"))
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

    def test_reabrir_retira_la_membresia_y_el_velo_regresa(self):
        """Reabrir corrige un veredicto: sin membresía, pendiente de nuevo,
        y la persona vuelve detrás del velo (sin borrar su cuenta)."""
        self.registrar_y_confirmar()
        SolicitudRegistro.objects.get().aprobar()
        self.client.force_login(User.objects.get(username="maria"))
        self.assertEqual(self.client.get(reverse("core:home")).status_code, 200)

        SolicitudRegistro.objects.get().reabrir()
        solicitud = SolicitudRegistro.objects.get()
        self.assertEqual(solicitud.estado, SolicitudRegistro.ESTADO_PENDIENTE)
        self.assertIsNone(solicitud.veredicto_en)
        self.assertFalse(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )
        self.assertTrue(User.objects.get(username="maria").is_active)  # intacta

        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Tu solicitud está siendo validada")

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
        self.registrar()  # sin confirmar el enlace
        self.admin_aprueba()
        self.assertTrue(User.objects.get(username="maria").is_active)
        self.assertTrue(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )


class AdminDetalleTests(RegisterBase):
    """Los botones de veredicto del DETALLE usan la misma única puerta."""

    def setUp(self):
        super().setUp()
        self.root = User.objects.create_superuser(
            "root", "root@pcwild.mx", CLAVE
        )
        self.client.force_login(self.root)
        self.pk = None

    def solicitud(self):
        return SolicitudRegistro.objects.get(pk=self.pk)

    def test_el_detalle_muestra_botones_segun_el_estado(self):
        self.registrar()
        self.pk = SolicitudRegistro.objects.get().pk
        response = self.client.get(
            reverse("admin:accounts_solicitudregistro_change", args=[self.pk])
        )
        self.assertContains(response, "Aprobar solicitud")
        self.assertContains(response, "Rechazar")

    def test_boton_aprobar_del_detalle_hace_el_ciclo_completo(self):
        self.registrar()
        self.pk = SolicitudRegistro.objects.get().pk
        response = self.client.post(
            reverse("admin:accounts_solicitudregistro_aprobar", args=[self.pk])
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.solicitud().estado, SolicitudRegistro.ESTADO_APROBADA)
        self.assertTrue(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )
        self.assertTrue(User.objects.get(username="maria").is_active)
        # Con veredicto, el detalle ofrece Reabrir (no Aprobar de nuevo)
        response = self.client.get(
            reverse("admin:accounts_solicitudregistro_change", args=[self.pk])
        )
        self.assertContains(response, "Reabrir")
        self.assertNotContains(response, "Aprobar solicitud")

    def test_boton_rechazar_y_reabrir_del_detalle(self):
        self.registrar()
        self.pk = SolicitudRegistro.objects.get().pk
        self.client.post(
            reverse("admin:accounts_solicitudregistro_rechazar", args=[self.pk])
        )
        self.assertEqual(self.solicitud().estado, SolicitudRegistro.ESTADO_RECHAZADA)

        self.client.post(
            reverse("admin:accounts_solicitudregistro_reabrir", args=[self.pk])
        )
        self.assertEqual(self.solicitud().estado, SolicitudRegistro.ESTADO_PENDIENTE)
        self.assertFalse(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).exists()
        )

    def test_boton_que_no_aplica_al_estado_no_hace_nada(self):
        """Aprobar dos veces: la segunda queda en aviso, sin doble membresía."""
        self.registrar()
        self.pk = SolicitudRegistro.objects.get().pk
        self.client.post(
            reverse("admin:accounts_solicitudregistro_aprobar", args=[self.pk])
        )
        response = self.client.post(
            reverse("admin:accounts_solicitudregistro_aprobar", args=[self.pk]),
            follow=True,
        )
        self.assertContains(response, "no aplica al estado actual")
        self.assertEqual(
            ProjectMembership.objects.filter(
                user__username="maria", project=self.tenant
            ).count(),
            1,
        )
