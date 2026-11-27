"""Desarrollo: errores detallados, hosts locales, servidor en puerto 8002."""
from decouple import config

from .base import *  # noqa: F401,F403

DEBUG = True

ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# Inquilino usado en desarrollo (debe existir un Projects con ese name)
DEBUG_PROJECT = config("DEBUG_PROJECT", default="PCWILD")

# Registro con puerta (P1): en desarrollo los correos se IMPRIMEN en la
# consola del runserver — ahí vive el enlace de confirmación para probar
# el flujo. En producción se configura Gmail SMTP en el .env del server.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
