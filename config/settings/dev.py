"""Desarrollo: errores detallados, hosts locales, servidor en puerto 8002."""
from decouple import config

from .base import *  # noqa: F401,F403

DEBUG = True

ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# Inquilino usado en desarrollo (debe existir un Projects con ese name)
DEBUG_PROJECT = config("DEBUG_PROJECT", default="PCWILD")

# Registro con puerta (P1): con contraseña de aplicación en el .env los
# correos de desarrollo salen DE VERDAD por Gmail (para verlos llegar);
# sin ella se imprimen en la consola del runserver, como siempre.
if config("EMAIL_HOST_PASSWORD", default=""):
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
