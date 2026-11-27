import logging

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.tokens import default_token_generator
from django.shortcuts import redirect
from django.urls import reverse_lazy
from django.utils.http import urlsafe_base64_decode
from django.views.generic import FormView, TemplateView, View

from .correo import correo_aviso_owner, correo_confirmacion
from .forms import LoginForm, RegisterForm
from .models import Profile, SolicitudRegistro

User = get_user_model()
logger = logging.getLogger(__name__)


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


class RegisterView(FormView):
    template_name = "accounts/register.html"
    form_class = RegisterForm
    success_url = reverse_lazy("accounts:login")

    def form_valid(self, form):
        project = getattr(self.request, "project", None)
        if project is None:
            messages.error(
                self.request,
                "No se pudo resolver la dependencia de este dominio; la solicitud no se envió.",
            )
            return redirect(self.get_success_url())

        # La cuenta nace INACTIVA: solo el enlace de confirmación (o el
        # veredicto del owner) la activa. La solicitud queda pendiente
        # detrás del velo hasta que un humano decida (acta T4 2026-11-26).
        user = form.save()
        user.is_active = False
        user.save(update_fields=["is_active"])
        Profile.objects.create(user=user, institucion=form.cleaned_data["institucion"])
        solicitud = SolicitudRegistro.objects.create(
            user=user,
            project=project,
            institucion=form.cleaned_data["institucion"],
            texto_intencion=form.cleaned_data["texto_intencion"],
        )
        correo_confirmacion(user, self.request)
        correo_aviso_owner(solicitud, self.request)
        messages.success(
            self.request,
            "Solicitud enviada. Te enviamos un correo para confirmar tu dirección; "
            "tu cuenta quedará pendiente de aprobación.",
        )
        return super().form_valid(form)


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
        return context
