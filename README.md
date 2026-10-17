# projectWLDCAM

Plataforma web de fototrampeo con IA (sucesor de `projectCWL`, del que trasplanta
modelos, plantillas y lecciones aprendidas). Registro de decisiones de producto y
arquitectura: `../projectCWL/DECISIONES.md`.

## Requisitos

- Conda con el entorno `proyect_django` (Django 5.2, psycopg2-binary, Pillow, python-decouple)
- PostgreSQL en ejecución (la base de datos del proyecto es `wldcam_db`)

## Puesta en marcha

```bash
# 1. Activar el entorno
conda activate proyect_django

# 2. Instalar dependencias (primera vez)
pip install -r requirements.txt

# 3. Crear la base de datos (primera vez; con psql como superusuario)
psql -U postgres -c "CREATE DATABASE wldcam_db;"

# 4. Copiar la configuración local (primera vez)
cp .env.example .env   # y completar SECRET_KEY y contraseñas

# 5. Migraciones
python manage.py migrate

# 6. Servidor de desarrollo — puerto fijo 8002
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
  core/            Núcleo: landing, proyectos y (Fase 2) cola de detección
  accounts/        Usuarios: login, registro, bloqueo por intentos
templates/         Plantillas globales (base.html carga HTMX)
static/            Estáticos propios (js/vendor/htmx.min.js)
media/             Subidas de usuarios (no se sube a git)
.env               Secretos y configuración local (no se sube a git)
```

## Fases

- **Fase 0** — Esqueleto limpio (settings por entorno, .env, tests, git) ✅
- **Fase 1** — Trasplante: modelos, middleware multi-tenant, auth, plantillas y temas
- **Fase 2** — MVP: cola `DetectionJob`, subida masiva HTMX, confirmación de
  etiquetas y script trabajador (basado en `flujo_final.ipynb`)
- **Fase 3** — Video (muestreo de fotogramas con ffmpeg)
- **Fase 4** — Despliegue: PaaS gratuito + Cloudflare R2
