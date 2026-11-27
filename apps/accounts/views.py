import logging

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.tokens import default_token_generator
from django.db import transaction
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils.http import urlsafe_base64_decode
from django.views.generic import FormView, TemplateView, View

from .correo import correo_aviso_owner, correo_confirmacion
from .forms import (
    LoginForm,
    RegistroPaso1Form,
    RegistroPaso2Form,
    RegistroPaso3Form,
)
from .models import Profile, SolicitudRegistro

User = get_user_model()
logger = logging.getLogger(__name__)

REGISTRO_WIZARD_KEY = "registro_wizard"

REGISTRO_STEPS = [
    ("paso1", RegistroPaso1Form),
    ("paso2", RegistroPaso2Form),
    ("paso3", RegistroPaso3Form),
]


class LoginView(FormView):
    template_name = "accounts/login.html"
    form_class = LoginForm

    def get(self, request, *args, **kwargs):
        if request.user.is_authenticated:
            return redirect(self.get_success_url())
        return super().get(request, *args, **kwargs)

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs["request"] = self.request
        return kwargs

    def get_success_url(self):
        # Solo rutas internas: evita open redirects tipo ?next=https://...
        next_url = self.request.POST.get("next") or self.request.GET.get("next")
        if next_url and next_url.startswith("/"):
            return next_url
        return str(reverse_lazy("core:home"))

    def form_valid(self, form):
        login(self.request, form.user)
        return super().form_valid(form)


class RegistroWizardView(View):
    """Wizard de registro en 3 pasos (patrón F2.1, acta T4 2026-11-26):

    - cada paso se valida en el servidor y NO se pueden saltar,
    - la cuenta NO nace hasta el paso 3: usuario inactivo + perfil +
      solicitud nacen juntos o no nacen (una transacción),
    - la contraseña JAMÁS entra a la sesión: se usa en el paso 3 y muere,
    - el detector de cuenta existente vive en el paso 1 (correo único).
    """

    # -- GET: mostrar un paso -------------------------------------------------

    def get(self, request, paso=None):
        if request.GET.get("cancelar"):
            request.session.pop(REGISTRO_WIZARD_KEY, None)
            messages.info(request, "Registro cancelado.")
            return redirect("accounts:login")

        if paso is None:
            return redirect("accounts:register-paso", paso=1)

        indice = paso - 1
        if not 0 <= indice < len(REGISTRO_STEPS):
            return redirect("accounts:register-paso", paso=1)

        # Quien ya tiene solicitud pendiente no empieza otra: al velo.
        project = getattr(request, "project", None)
        if request.user.is_authenticated and project:
            tiene_pendiente = request.user.solicitudes_registro.filter(
                project=project, estado=SolicitudRegistro.ESTADO_PENDIENTE
            ).exists()
            if tiene_pendiente:
                messages.info(
                    request, "Ya tienes una solicitud pendiente de veredicto."
                )
                return redirect("accounts:en_revision")

        primer_incompleto = self._primer_incompleto(request)
        if indice > primer_incompleto:
            return redirect("accounts:register-paso", paso=primer_incompleto + 1)

        clave, clase = REGISTRO_STEPS[indice]
        form = self._form(indice, request, initial=self._datos(request).get(clave))
        return self._render(request, indice, form)

    # -- POST: validar y avanzar ----------------------------------------------

    def post(self, request, paso=None):
        # POST en la URL base (sin número) ES el paso 1: redirigirlo
        # perdería los datos del formulario.
        indice = (paso or 1) - 1
        if not 0 <= indice < len(REGISTRO_STEPS):
            return redirect("accounts:register-paso", paso=1)

        primer_incompleto = self._primer_incompleto(request)
        if indice > primer_incompleto:
            return redirect("accounts:register-paso", paso=primer_incompleto + 1)

        clave, clase = REGISTRO_STEPS[indice]
        form = self._form(indice, request, data=request.POST)
        if not form.is_valid():
            return self._render(request, indice, form)

        if indice < len(REGISTRO_STEPS) - 1:
            datos = self._datos(request)
            datos[clave] = form.cleaned_data
            request.session[REGISTRO_WIZARD_KEY] = datos
            request.session.modified = True
            return redirect("accounts:register-paso", paso=indice + 2)

        # El paso 3 NUNCA se guarda en la sesión (la contraseña no vive ahí).
        return self._finalizar(request, form.cleaned_data)

    # -- Creación final ---------------------------------------------------------

    def _finalizar(self, request, claves):
        """Creación atómica del ciclo completo del registro con puerta."""
        datos = self._datos(request)
        paso1 = datos.get("paso1", {})
        paso2 = datos.get("paso2", {})
        project = getattr(request, "project", None)
        if project is None:
            messages.error(
                request,
                "No se pudo resolver la dependencia de este dominio; la solicitud no se envió.",
            )
            return redirect("accounts:login")

        with transaction.atomic():
            # La cuenta nace INACTIVA: solo el enlace de confirmación (o el
            # veredicto del owner) la activa.
            user = User.objects.create_user(
                username=paso1.get("username", ""),
                email=paso1.get("email", ""),
                password=claves.get("password1", ""),
            )
            user.is_active = False
            user.save(update_fields=["is_active"])
            Profile.objects.create(user=user, institucion=paso2.get("institucion", ""))
            solicitud = SolicitudRegistro.objects.create(
                user=user,
                project=project,
                institucion=paso2.get("institucion", ""),
                texto_intencion=paso2.get("texto_intencion", ""),
                pais=paso1.get("pais", ""),
                ciudad=paso1.get("ciudad", ""),
                direccion_institucion=paso2.get("direccion_institucion", ""),
                codigo_postal=paso2.get("codigo_postal", ""),
            )
            correo_confirmacion(user, request)
            correo_aviso_owner(solicitud, request)

        request.session.pop(REGISTRO_WIZARD_KEY, None)
        messages.success(
            request,
            "Solicitud enviada. Te enviamos un correo para confirmar tu dirección; "
            "tu cuenta quedará pendiente de aprobación.",
        )
        return redirect("accounts:login")

    # -- Ayudas ------------------------------------------------------------------

    def _datos(self, request):
        return request.session.get(REGISTRO_WIZARD_KEY, {})

    def _primer_incompleto(self, request):
        datos = self._datos(request)
        for indice, (clave, _) in enumerate(REGISTRO_STEPS[:-1]):
            if clave not in datos:
                return indice
        return len(REGISTRO_STEPS) - 1

    def _form(self, indice, request, **kwargs):
        clave, clase = REGISTRO_STEPS[indice]
        if clave == "paso3":
            return clase(**kwargs, paso1=self._datos(request).get("paso1", {}))
        return clase(**kwargs)

    def _render(self, request, indice, form):
        return render(
            request,
            "accounts/register.html",
            {
                "form": form,
                "paso_actual": indice + 1,
                "total_pasos": len(REGISTRO_STEPS),
                "titulos_pasos": [clase.step_title for _, clase in REGISTRO_STEPS],
            },
        )


class ConfirmarCorreoView(View):
    """Enlace de un solo uso que activa la dirección y entra a la cuenta.

    Quedar dentro NO da acceso: el velo del middleware muestra el estado
    pendiente hasta el veredicto del owner.
    """

    def get(self, request, uidb64, token):
        user = self._usuario(uidb64)
        if user is None or not default_token_generator.check_token(user, token):
            messages.error(
                request,
                "El enlace de confirmación no es válido o ya expiró. Inicia sesión para continuar.",
            )
            return redirect("accounts:login")
        if not user.is_active:
            user.is_active = True
            user.save(update_fields=["is_active"])
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        messages.success(
            request, "Correo confirmado. Tu solicitud está siendo validada."
        )
        return redirect("core:home")

    @staticmethod
    def _usuario(uidb64):
        try:
            uid = urlsafe_base64_decode(uidb64).decode()
            return User.objects.get(pk=uid)
        except (TypeError, ValueError, OverflowError, User.DoesNotExist):
            return None


class EnRevisionView(LoginRequiredMixin, TemplateView):
    """La pantalla del velo: estado de la solicitud sin veredicto."""

    template_name = "accounts/en_revision.html"

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = getattr(self.request, "project", None)
        context["solicitud"] = (
            SolicitudRegistro.objects.filter(
                user=self.request.user, project=project
            ).first()
            if project
            else None
        )
        # El velo es LITERAL: la landing (contenido público) se ve tras una
        # capa translúcida — la sensación de estar a un paso de entrar.
        landing = getattr(project, "landing", None)
        if landing is not None and landing.hero_image:
            context["hero_url"] = landing.hero_image.url
        return context
