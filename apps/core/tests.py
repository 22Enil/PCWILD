from django.contrib.auth import get_user_model
from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.test import RequestFactory, TestCase
from django.urls import reverse
from django.views import View

from .middleware import ProjectMiddleware
from .mixins import ProjectMemberRequiredMixin
from .models import ProjectMembership, Projects

User = get_user_model()


class HomeViewTests(TestCase):
    def test_home_devuelve_200(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)

    def test_home_usa_plantilla_correcta(self):
        response = self.client.get(reverse("core:home"))
        self.assertTemplateUsed(response, "core/home.html")

    def test_home_recibe_proyecto_del_middleware(self):
        """La semilla crea 'wldcam'; el middleware debe adjuntarla al request."""
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.context["project"].name, "wldcam")


class ProjectMiddlewareTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.middleware = ProjectMiddleware(get_response=lambda r: HttpResponse("ok"))

    def test_en_dev_adjunta_el_proyecto_debug(self):
        request = self.factory.get("/")
        self.middleware(request)
        self.assertEqual(request.project.name, "wldcam")

    def test_proyecto_inexistente_queda_en_none_sin_explotar(self):
        with self.settings(DEBUG_PROJECT="no-existe"):
            request = self.factory.get("/")
            self.middleware(request)
            self.assertIsNone(request.project)


class VistaProtegida(ProjectMemberRequiredMixin, View):
    """CBV mínima para probar el mixin sin necesidad de URLs reales."""

    def get(self, request, *args, **kwargs):
        return HttpResponse("contenido protegido")


class ProjectMemberRequiredMixinTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.project = Projects.objects.get(name="wldcam")
        self.user = User.objects.create_user("miembro", password="Bosque2026!denso")
        self.otro = User.objects.create_user("intruso", password="Bosque2026!denso")

    def _request(self, user):
        request = self.factory.get("/protegido/")
        request.user = user
        request.project = self.project
        return request

    def test_anonimo_redirige_a_login(self):
        request = self._request(AnonymousUser())
        response = VistaProtegida.as_view()(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/", response.url)

    def test_sin_membresia_recibe_403(self):
        """Lección de la auditoría: sin membresía no se pasa ni con sesión."""
        request = self._request(self.otro)
        with self.assertRaises(PermissionDenied):
            VistaProtegida.as_view()(request)

    def test_miembro_accede(self):
        ProjectMembership.objects.create(
            user=self.user, project=self.project, role="member"
        )
        request = self._request(self.user)
        response = VistaProtegida.as_view()(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.membership.role, "member")

    def test_rol_insuficiente_recibe_403(self):
        ProjectMembership.objects.create(
            user=self.user, project=self.project, role="member"
        )
        request = self._request(self.user)
        with self.assertRaises(PermissionDenied):
            SoloOwner.as_view()(request)


class SoloOwner(ProjectMemberRequiredMixin, View):
    required_roles = ("owner",)

    def get(self, request, *args, **kwargs):
        return HttpResponse("solo owners")


class RolOwnerTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.project = Projects.objects.get(name="wldcam")
        self.owner = User.objects.create_user("dueno", password="Bosque2026!denso")
        ProjectMembership.objects.create(
            user=self.owner, project=self.project, role="owner"
        )

    def test_owner_accede_a_vista_de_owners(self):
        request = self.factory.get("/solo-owners/")
        request.user = self.owner
        request.project = self.project
        response = SoloOwner.as_view()(request)
        self.assertEqual(response.status_code, 200)
