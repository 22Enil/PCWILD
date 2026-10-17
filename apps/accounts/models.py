"""Modelos de usuarios: perfiles y control de intentos de acceso.

Trasplantado de projectCWL con las correcciones de la auditoría 2026-10:
el bloqueo se indexa por nombre de usuario (no por pareja usuario+IP),
de modo que un atacante no pueda evadirlo rotando direcciones IP.
"""
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_MINUTES = 15


class LoginAttempt(models.Model):
    """Intentos fallidos de login por nombre de usuario.

    La IP se guarda solo con fines de auditoría, no participa en el bloqueo.
    """

    username_key = models.CharField(max_length=150, unique=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="login_attempts",
    )
    failed_attempts = models.PositiveIntegerField(default=0)
    lockout_until = models.DateTimeField(null=True, blank=True)
    last_ip = models.GenericIPAddressField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "intento de acceso"
        verbose_name_plural = "intentos de acceso"

    def __str__(self):
        return f"{self.username_key} ({self.failed_attempts} fallos)"

    def is_locked(self):
        return self.lockout_until is not None and timezone.now() < self.lockout_until

    def seconds_remaining(self):
        if not self.is_locked():
            return 0
        delta = self.lockout_until - timezone.now()
        return max(0, int(delta.total_seconds()))

    def register_failure(self, ip=None):
        self.failed_attempts += 1
        self.last_ip = ip
        if self.failed_attempts >= MAX_FAILED_ATTEMPTS:
            self.lockout_until = timezone.now() + timedelta(minutes=LOCKOUT_MINUTES)
        self.save()

    def reset(self):
        self.failed_attempts = 0
        self.lockout_until = None
        self.save()


class UserType(models.Model):
    nombre = models.CharField(max_length=50, unique=True)
    descripcion = models.TextField(blank=True)

    def __str__(self):
        return self.nombre


class Profile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    user_types = models.ManyToManyField(UserType, blank=True)
    foto = models.ImageField(upload_to="users_files/", blank=True, null=True)
    nacionalidad = models.CharField(max_length=100, blank=True)
    direccion = models.TextField(blank=True)
    telefono = models.CharField(max_length=20, blank=True)
    institucion = models.CharField(max_length=150, blank=True)

    def __str__(self):
        return f"Perfil de {self.user.username}"
