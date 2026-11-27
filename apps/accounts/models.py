"""Modelos de usuarios: perfiles y control de intentos de acceso.

Trasplantado de projectCWL con las correcciones de la auditoría 2026-10:
el bloqueo se indexa por nombre de usuario (no por pareja usuario+IP),
de modo que un atacante no pueda evadirlo rotando direcciones IP.
"""
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.db.models import Q, UniqueConstraint
from django.utils import timezone

from .correo import correo_veredicto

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


class SolicitudRegistro(models.Model):
    """Solicitud de cuenta que el owner del inquilino aprueba o rechaza.

    Pieza 1 del registro con puerta (acta T4 2026-11-26): la cuenta nace con
    contraseña y correo confirmable, pero queda PENDIENTE detrás del velo
    hasta el veredicto. Aprobar crea la membresía member; rechazar deja una
    cuenta inerte (jamás borra datos). La cola no expira: pendiente por
    siempre hasta que un humano decida.
    """

    ESTADO_PENDIENTE = "pendiente"
    ESTADO_APROBADA = "aprobada"
    ESTADO_RECHAZADA = "rechazada"
    ESTADO_CHOICES = [
        (ESTADO_PENDIENTE, "Pendiente"),
        (ESTADO_APROBADA, "Aprobada"),
        (ESTADO_RECHAZADA, "Rechazada"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="solicitudes_registro",
    )
    project = models.ForeignKey(
        "core.Projects",
        on_delete=models.CASCADE,
        related_name="solicitudes_registro",
    )
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default=ESTADO_PENDIENTE
    )
    institucion = models.CharField(max_length=150)
    texto_intencion = models.TextField()
    # Instantánea del formulario (la puerta que exige los datos es el
    # wizard, no el modelo): blank=True para filas previas y re-solicitudes.
    pais = models.CharField(max_length=100, default="", blank=True)
    ciudad = models.CharField(max_length=100, default="", blank=True)
    direccion_institucion = models.CharField(max_length=255, default="", blank=True)
    codigo_postal = models.CharField(max_length=10, default="", blank=True)
    veredicto_en = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "solicitud de registro"
        verbose_name_plural = "solicitudes de registro"
        ordering = ("-created_at",)
        indexes = [models.Index(fields=["user", "project"])]
        constraints = [
            # Una solicitud PENDIENTE por persona y dependencia: tras un
            # rechazo puede volver a solicitar (condición parcial). El valor
            # va como literal porque Meta no ve las constantes de la clase.
            UniqueConstraint(
                fields=["user", "project"],
                condition=Q(estado="pendiente"),
                name="solicitud_pendiente_unica_por_inquilino",
            )
        ]

    def __str__(self):
        return f"{self.user} → {self.project} ({self.estado})"

    def aprobar(self):
        """Veredicto positivo: crea la membresía member y activa al usuario.

        Activa la cuenta aunque el correo no se haya confirmado (si el envío
        falló, el veredicto del owner es la autoridad final — la puerta no
        depende del correo).
        """
        from apps.core.models import ProjectMembership

        ProjectMembership.objects.get_or_create(
            user=self.user, project=self.project, defaults={"role": "member"}
        )
        self.estado = self.ESTADO_APROBADA
        self.veredicto_en = timezone.now()
        self.save(update_fields=["estado", "veredicto_en"])
        if not self.user.is_active:
            self.user.is_active = True
            self.user.save(update_fields=["is_active"])
        correo_veredicto(self)

    def rechazar(self):
        """Veredicto negativo: la cuenta queda inerte, sin borrar nada."""
        self.estado = self.ESTADO_RECHAZADA
        self.veredicto_en = timezone.now()
        self.save(update_fields=["estado", "veredicto_en"])
        correo_veredicto(self)

    def reabrir(self):
        """Retira el veredicto: vuelve a pendiente y quita la membresía
        otorgada (corrige una aprobación equivocada o repite la prueba).
        Silencioso: no envía correo ni borra la cuenta."""
        from apps.core.models import ProjectMembership

        ProjectMembership.objects.filter(
            user=self.user, project=self.project
        ).delete()
        self.estado = self.ESTADO_PENDIENTE
        self.veredicto_en = None
        self.save(update_fields=["estado", "veredicto_en"])
