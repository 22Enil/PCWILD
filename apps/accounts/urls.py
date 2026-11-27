from django.contrib.auth import views as auth_views
from django.urls import path

from .views import ConfirmarCorreoView, EnRevisionView, LoginView, RegistroWizardView

app_name = "accounts"

urlpatterns = [
    path("login/", LoginView.as_view(), name="login"),
    path("register/", RegistroWizardView.as_view(), name="register"),
    path("register/<int:paso>/", RegistroWizardView.as_view(), name="register-paso"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("confirmar/<uidb64>/<token>/", ConfirmarCorreoView.as_view(), name="confirmar"),
    path("en-revision/", EnRevisionView.as_view(), name="en_revision"),
]
