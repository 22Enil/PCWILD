"""Settings comunes a todos los entornos de projectPCWILD.

Los secretos y valores que cambian por entorno viven en el archivo .env
(raíz del proyecto), que NO se sube a git. Ver .env.example.
"""
from pathlib import Path

from decouple import AutoConfig, Csv

# Busca el .env en la raíz del proyecto (dos niveles arriba de este archivo).
BASE_DIR = Path(__file__).resolve().parent.parent.parent
config = AutoConfig(search_path=BASE_DIR)

# Seguridad
SECRET_KEY = config("DJANGO_SECRET_KEY")
DEBUG = config("DJANGO_DEBUG", default=False, cast=bool)
ALLOWED_HOSTS = config("DJANGO_ALLOWED_HOSTS", default="", cast=Csv())

# Aplicaciones
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Apps propias
    "apps.core",
    "apps.accounts",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Multi-tenant: resuelve el proyecto (inquilino) de cada request
    "apps.core.middleware.ProjectMiddleware",
    # Velo del registro con puerta: solicitudes sin veredicto ven la
    # pantalla en-revisión en lugar de cualquier otra página
    "apps.core.middleware.PendingMembershipMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                # Velo del registro: expone el estado a base.html
                "apps.accounts.context_processors.velo",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Base de datos (PostgreSQL)
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": config("DB_NAME"),
        "USER": config("DB_USER"),
        "PASSWORD": config("DB_PASSWORD"),
        "HOST": config("DB_HOST", default="localhost"),
        "PORT": config("DB_PORT", default="5432"),
    }
}

# Validación de contraseñas (se aplican en los formularios de registro)
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internacionalización
LANGUAGE_CODE = "es"
TIME_ZONE = config("TIME_ZONE", default="America/Lima")
USE_I18N = True
USE_TZ = True

LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:home"
# Al cerrar sesión se regresa a la landing: la plantilla de default de
# LogoutView es la de "Sesión terminada" del admin, que confunde.
LOGOUT_REDIRECT_URL = "core:home"

# Archivos estáticos y media
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Cabeceras de seguridad válidas también en desarrollo
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

# T3 (Reintentar detonante): python del env Yolov para que el servidor
# pueda arrancar el trabajador (solo aplica en la etapa local).
RUTA_PYTHON_TRABAJADOR = config(
    "RUTA_PYTHON_TRABAJADOR",
    default="C:/Users/HUAWEI/.conda/envs/Yolov/python.exe",
)

# T2: token del trabajador (proceso aparte que consulta la cola por HTTP).
# Vacío = los endpoints del trabajador quedan cerrados (403 siempre).
WORKER_TOKEN = config("WORKER_TOKEN", default="")

# T1: exiftool extrae las fechas EXIF al subir cada registro. Si no está
# disponible, los registros quedan "pendientes" para el trabajador (T2).
EXIFTOOL_PATH = config("EXIFTOOL_PATH", default="exiftool")

# Correo saliente (registro con puerta, T4): Gmail SMTP con contraseña de
# aplicación en el .env. Sin credenciales el flujo NO se rompe — los envíos
# fallan en silencio (log) y el veredicto del owner activa igual.
EMAIL_HOST = config("EMAIL_HOST", default="smtp.gmail.com")
EMAIL_PORT = config("EMAIL_PORT", default=587, cast=int)
EMAIL_HOST_USER = config("EMAIL_HOST_USER", default="")
EMAIL_HOST_PASSWORD = config("EMAIL_HOST_PASSWORD", default="")
EMAIL_USE_TLS = config("EMAIL_USE_TLS", default=True, cast=bool)
DEFAULT_FROM_EMAIL = config("DEFAULT_FROM_EMAIL", default=EMAIL_HOST_USER or "webmaster@localhost")
