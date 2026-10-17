from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import LoginAttempt

User = get_user_model()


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


class RegisterTests(TestCase):
    def setUp(self):
        self.url = reverse("accounts:register")

    def test_registro_exitoso_crea_usuario_con_contrasena_hasheada(self):
        response = self.client.post(
            self.url,
            {
                "username": "nuevo",
                "email": "nuevo@ejemplo.com",
                "password1": "Bosque2026!denso",
                "password2": "Bosque2026!denso",
            },
        )
        self.assertRedirects(response, reverse("accounts:login"))
        user = User.objects.get(username="nuevo")
        self.assertNotEqual(user.password, "Bosque2026!denso")  # hasheada
        self.assertTrue(user.check_password("Bosque2026!denso"))

    def test_registro_rechaza_contrasena_debil(self):
        """Lección de la auditoría: los validadores de Django se aplican de verdad."""
        initial = User.objects.count()
        response = self.client.post(
            self.url,
            {
                "username": "debil",
                "email": "",
                "password1": "abc",
                "password2": "abc",
            },
        )
        self.assertEqual(response.status_code, 200)  # vuelve a mostrar el form
        self.assertEqual(User.objects.count(), initial)  # no creó nada
        self.assertFalse(User.objects.filter(username="debil").exists())

    def test_registro_rechaza_contrasenas_distintas(self):
        response = self.client.post(
            self.url,
            {
                "username": "otro",
                "password1": "Bosque2026!denso",
                "password2": "Distinta2026!otra",
            },
        )
        self.assertContains(response, "Las contraseñas no coinciden")
        self.assertFalse(User.objects.filter(username="otro").exists())

    def test_registro_rechaza_usuario_duplicado(self):
        User.objects.create_user("tomado", password="Bosque2026!denso")
        response = self.client.post(
            self.url,
            {
                "username": "tomado",
                "password1": "Bosque2026!denso",
                "password2": "Bosque2026!denso",
            },
        )
        self.assertContains(response, "ya está en uso")
        self.assertEqual(User.objects.filter(username="tomado").count(), 1)
