from django.test import TestCase
from django.urls import reverse


class HomeViewTests(TestCase):
    def test_home_devuelve_200(self):
        response = self.client.get(reverse("core:home"))
        self.assertEqual(response.status_code, 200)

    def test_home_usa_plantilla_correcta(self):
        response = self.client.get(reverse("core:home"))
        self.assertTemplateUsed(response, "core/home.html")
