# projectPCWILD

Plataforma web de fototrampeo con IA (sucesor de `projectCWL`, del que trasplanta
modelos, plantillas y lecciones aprendidas). Registro de decisiones de producto y
arquitectura: `../projectCWL/DECISIONES.md`.

## Requisitos

- Conda con el entorno `proyect_django` (Django 5.2, psycopg2-binary, Pillow, python-decouple)
- PostgreSQL en ejecución (la base de datos del proyecto es `pcwild_db`)

## Puesta en marcha

```bash
# 1. Activar el entorno
conda activate proyect_django

# 2. Instalar dependencias (primera vez)
pip install -r requirements.txt

# 3. Crear la base de datos (primera vez; con psql como superusuario)
psql -U postgres -c "CREATE DATABASE pcwild_db;"

# 4. Copiar la configuración local (primera vez)
cp .env.example .env   # y completar SECRET_KEY y contraseñas

# 5. Migraciones (incluye la semilla del inquilino PCWILD y su landing demo)
python manage.py migrate

# 6. Superusuario (primera vez)
python manage.py createsuperuser

# 7. Servidor de desarrollo — puerto fijo 8002
#    (8000 lo usa el POS/FastAPI y 8001 projectCWL en sesiones de trabajo)
python manage.py runserver 127.0.0.1:8002
```

## Verificaciones

```bash
python manage.py test        # suite de tests
python manage.py check --deploy   # chequeo de producción (con settings prod)
```

## Estructura

```
config/            Proyecto Django
  settings/        base.py (común) · dev.py (desarrollo) · prod.py (producción)
apps/
  core/            Núcleo: landing pública, multi-tenant y (Fase 2) cola de detección
  accounts/        Usuarios: login, registro, bloqueo por intentos
templates/
  base.html        Layout con Bootstrap 5.3 local + temas + HTMX
  core/            Landing: home.html compone los parciales de core/landing/
static/            Vendor (bootstrap, icons, htmx) + temas + imágenes fallback
media/pcwild/      Assets semilla del inquilino PCWILD (SÍ van a git; el resto
                   de media/ no)
.env               Secretos y configuración local (no se sube a git)
```

## Rutas principales

| Ruta | Descripción |
|---|---|
| `/` | Landing pública (hero, contenido, carrusel, secciones) |
| `/theme.css` | CSS dinámico con los colores del inquilino |
| `/accounts/login/`, `/accounts/register/` | Autenticación |
| `/admin/` | Administración de Django |

## Fases

- **Fase 0** — Esqueleto limpio (settings por entorno, .env, tests, git) ✅
- **Fase 1** — Trasplante: modelos, middleware multi-tenant, auth con lockout
  corregido, plantillas base ✅
- **Fase 1.2** — Landing pública con parciales por sección, CSS dinámico por
  inquilino y semilla demo ✅ (el editor llega en la Fase 2, reconstruido con
  HTMX + permisos; no se porta el JS viejo)
- **Fase 2** — MVP: cola `DetectionJob`, subida masiva HTMX, confirmación de
  etiquetas, editor de landing y trabajador (basado en `flujo_final.ipynb`)
- **Fase 3** — Video (muestreo de fotogramas con ffmpeg)
- **Fase 4** — Despliegue: PaaS gratuito + Cloudflare R2

## Notas

- El proyecto se llamó `projectWLDCAM` hasta el 2026-10-17; se renombró a
  `projectPCWILD` (carpeta, base `pcwild_db`, inquilino `PCWILD`) antes de
  cualquier push a remoto.
- CSS: **Bootstrap 5.3** con compromiso explícito de no migrar de framework.
