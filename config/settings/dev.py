"""Desarrollo: errores detallados, hosts locales, servidor en puerto 8002."""
from decouple import config

from .base import *  # noqa: F401,F403

DEBUG = True

ALLOWED_HOSTS = ["localhost", "127.0.0.1"]

# Inquilino usado en desarrollo (debe existir un Projects con ese name)
DEBUG_PROJECT = config("DEBUG_PROJECT", default="PCWILD")
