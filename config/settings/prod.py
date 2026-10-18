"""Producción: sin DEBUG, solo HTTPS, cookies seguras.

Los hosts permitidos se definen en el .env del servidor
(DJANGO_ALLOWED_HOSTS=pcwild.example.com,www.pcwild.example.com).
"""
from decouple import Csv, config

from .base import *  # noqa: F401,F403

DEBUG = False
ALLOWED_HOSTS = config("DJANGO_ALLOWED_HOSTS", cast=Csv())

# HTTPS
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True

# HSTS (se activa cuando el certificado y el dominio ya estén estables)
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True
