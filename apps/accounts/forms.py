"""Formularios de autenticación con las correcciones de la auditoría 2026-10:

- mensajes genéricos (no revelan si el usuario existe),
- bloqueo por nombre de usuario aunque rote la IP,
- registro con los validadores reales de contraseña de Django.

Registro con puerta (acta T4 2026-11-26): el correo pasa a ser OBLIGATORIO,
ÚNICO y verificado — es el detector de identidad ("una cuenta, membresías
por dependencia"). La institución y el texto de intención son la materia
prima del veredicto del owner.
"""
from django import forms
from django.contrib.auth import authenticate, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError

from .models import LoginAttempt

User = get_user_model()


class LoginForm(forms.Form):
    identificador = forms.CharField(label="Usuario o correo", max_length=150)
    password = forms.CharField(label="Contraseña", widget=forms.PasswordInput)

    def __init__(self, *args, request=None, **kwargs):
        self.request = request
        self.user = None
        super().__init__(*args, **kwargs)

    def _resolver(self, identificador):
        """El identificador acepta nombre de usuario O correo."""
        return (
            User.objects.filter(username__iexact=identificador).first()
            or User.objects.filter(email__iexact=identificador).first()
        )

    def clean(self):
        cleaned_data = super().clean()
        identificador = (cleaned_data.get("identificador") or "").strip()
        password = cleaned_data.get("password", "")

        # El bloqueo se ancla a la CUENTA, no a lo tecleado: alternar
        # usuario y correo NO evade el candado (lección de la auditoría
        # 2026-10 — el bloqueo es por persona, aunque rote identificador).
        usuario = self._resolver(identificador)
        clave = (usuario.username if usuario else identificador).lower()

        attempt = LoginAttempt.objects.filter(username_key=clave).first()
        if attempt and attempt.is_locked():
            minutes = max(1, attempt.seconds_remaining() // 60)
            raise forms.ValidationError(
                f"Demasiados intentos fallidos. Cuenta bloqueada "
                f"temporalmente; inténtalo en ~{minutes} minuto(s)."
            )

        self.user = authenticate(
            self.request,
            username=usuario.username if usuario else identificador,
            password=password,
        )
        if self.user is None:
            # Cuenta correcta pero sin activar: mensaje útil SIN contar
            # como intento fallido (la persona legítima no se bloquea sola).
            if (
                usuario is not None
                and not usuario.is_active
                and usuario.check_password(password)
            ):
                raise forms.ValidationError(
                    "Tu cuenta aún no está activada. Abre el enlace que te "
                    "enviamos por correo para confirmar tu dirección."
                )
            if attempt is None:
                attempt = LoginAttempt(username_key=clave)
            attempt.user = usuario
            attempt.register_failure(ip=self._client_ip())
            # Mensaje genérico: igual exista o no la cuenta.
            raise forms.ValidationError("Usuario o contraseña incorrectos.")

        if attempt:
            attempt.reset()
        return cleaned_data

    def _client_ip(self):
        request = self.request
        return request.META.get("REMOTE_ADDR") if request else None


class RegistroPasoForm(forms.Form):
    """Base común del wizard de registro: título del paso y clases Bootstrap.

    Patrón PasoWizardForm de la F2.1 (core/forms.py): cada paso se valida
    por completo en el servidor; el wizard solo avanza con datos limpios.
    """

    step_title = ""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "form-control")


class RegistroPaso1Form(RegistroPasoForm):
    """Paso 1 — Tú: identidad. El detector de cuenta existente vive AQUÍ."""

    step_title = "Tú"

    username = forms.CharField(label="Usuario", max_length=150)
    email = forms.EmailField(label="Correo electrónico")
    pais = forms.CharField(
        label="País",
        max_length=100,
        help_text="País donde resides.",
    )
    ciudad = forms.CharField(
        label="Ciudad",
        max_length=100,
        help_text="Ciudad donde resides.",
    )

    def clean_username(self):
        username = self.cleaned_data["username"]
        if User.objects.filter(username__iexact=username).exists():
            raise forms.ValidationError("El nombre de usuario ya está en uso.")
        return username

    def clean_email(self):
        """El correo es el detector de identidad: si ya existe una cuenta,
        se le dice explícitamente que INICIE SESIÓN en vez de registrar otra
        (jamás se crean cuentas duplicadas del mismo correo)."""
        email = self.cleaned_data["email"].lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError(
                "Ya existe una cuenta con este correo. Inicia sesión con "
                "tus credenciales de siempre y, si es necesario, "
                "solicita acceso a esta dependencia."
            )
        return email


class RegistroPaso2Form(RegistroPasoForm):
    """Paso 2 — Tu institución: la materia prima del veredicto del owner."""

    step_title = "Tu institución"

    institucion = forms.CharField(label="Institución", max_length=150)
    direccion_institucion = forms.CharField(
        label="Dirección de la institución",
        max_length=255,
        help_text="La encuentras en la página web de tu institución.",
    )
    codigo_postal = forms.CharField(
        label="Código postal",
        max_length=10,
    )
    texto_intencion = forms.CharField(
        label="¿Para qué usarás la plataforma?",
        widget=forms.Textarea(attrs={"rows": 4}),
    )


class RegistroPaso3Form(RegistroPasoForm):
    """Paso 3 — Tu contraseña: la ÚLTIMA pieza. La cuenta se crea solo al
    terminar (atómico). Los validadores de Django corren con el usuario y
    correo ya conocidos (paso 1, vía la sesión)."""

    step_title = "Tu contraseña"

    password1 = forms.CharField(
        label="Contraseña",
        widget=forms.PasswordInput,
        help_text="Mínimo 8 caracteres; no puede ser solo numérica ni demasiado común.",
    )
    password2 = forms.CharField(
        label="Repite la contraseña", widget=forms.PasswordInput
    )

    def __init__(self, *args, paso1=None, **kwargs):
        self.paso1 = paso1 or {}
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned_data = super().clean()
        password1 = cleaned_data.get("password1")
        password2 = cleaned_data.get("password2")

        if password1 and password2 and password1 != password2:
            self.add_error("password2", "Las contraseñas no coinciden.")
            return cleaned_data

        if password1:
            prospective_user = User(
                username=self.paso1.get("username", ""),
                email=self.paso1.get("email", ""),
            )
            try:
                validate_password(password1, prospective_user)
            except ValidationError as exc:
                self.add_error("password1", exc)

        return cleaned_data
