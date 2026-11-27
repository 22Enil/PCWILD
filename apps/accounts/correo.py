"""Correos del registro con puerta (P1, acta T4 2026-11-26).

Regla de seguridad de costo: solo tres eventos envían correo (confirmación,
aviso al owner, veredicto) — no existe ningún ciclo que pueda dispararse en
bucle. Un fallo de envío JAMÁS bloquea el flujo: queda en el log (patrón de
red de seguridad como el de los EXIF). Gmail SMTP no tiene mecanismo de
cobro: el peor caso posible es el throttle diario, nunca una factura.
"""
import logging

from django.conf import settings
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import send_mail
from django.urls import reverse
from django.utils.encoding import force_bytes
from django.utils.http import urlsafe_base64_encode

logger = logging.getLogger(__name__)


def _enviar_seguro(asunto, mensaje, destinatarios):
    if not destinatarios:
        return False
    try:
        send_mail(
            asunto,
            mensaje,
            settings.DEFAULT_FROM_EMAIL,
            list(destinatarios),
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception(
            "No se pudo enviar el correo '%s' a %s", asunto, destinatarios
        )
        return False


def correo_confirmacion(user, request):
    """Enlace de un solo uso con vencimiento — el mismo mecanismo que
    'recuperar contraseña' (default_token_generator). El enlace activa la
    dirección y entra a la cuenta, que queda pendiente detrás del velo."""
    uid = urlsafe_base64_encode(force_bytes(user.pk))
    token = default_token_generator.make_token(user)
    esquema = "https" if request.is_secure() else "http"
    enlace = (
        f"{esquema}://{request.get_host()}"
        + reverse("accounts:confirmar", args=[uid, token])
    )
    mensaje = (
        f"Hola {user.username},\n\n"
        "Confirma tu dirección de correo para activar tu cuenta:\n"
        f"{enlace}\n\n"
        "El enlace es de un solo uso y expira en 3 días.\n"
        "Tras confirmar, tu solicitud de registro quedará pendiente de\n"
        "aprobación por parte de la dependencia.\n"
    )
    return _enviar_seguro(
        "Confirma tu correo para activar tu cuenta", mensaje, [user.email]
    )


def correo_aviso_owner(solicitud, request=None):
    """Aviso al owner del inquilino: llegó una solicitud a su cola."""
    owners = solicitud.project.memberships.filter(
        role="owner"
    ).select_related("user")
    correos = [m.user.email for m in owners if m.user.email]
    mensaje = (
        "Hay una nueva solicitud de registro pendiente de veredicto.\n\n"
        f"Usuario: {solicitud.user.username}\n"
        f"Correo: {solicitud.user.email}\n"
        f"País / Ciudad: {solicitud.pais} / {solicitud.ciudad}\n"
        f"Institución: {solicitud.institucion}\n"
        f"Dirección: {solicitud.direccion_institucion} — CP {solicitud.codigo_postal}\n"
        "Intención:\n"
        f"{solicitud.texto_intencion}\n\n"
        "Revísala en el panel de administración (Solicitudes de registro)."
    )
    return _enviar_seguro(
        "Nueva solicitud de registro pendiente", mensaje, correos
    )


def correo_veredicto(solicitud):
    """Notifica al solicitante el veredicto del owner."""
    if solicitud.estado == solicitud.ESTADO_APROBADA:
        asunto = "Tu solicitud fue aprobada"
        mensaje = (
            f"Hola {solicitud.user.username},\n\n"
            f"Tu solicitud para {solicitud.project.name} fue aprobada.\n"
            "Ya puedes iniciar sesión con tu cuenta.\n"
        )
    else:
        asunto = "Tu solicitud fue rechazada"
        mensaje = (
            f"Hola {solicitud.user.username},\n\n"
            f"Tu solicitud para {solicitud.project.name} fue rechazada.\n"
            "Si crees que se trata de un error, contacta al administrador\n"
            "de tu dependencia.\n"
        )
    return _enviar_seguro(asunto, mensaje, [solicitud.user.email])
