import io
import json
import os
import uuid
from datetime import date, timedelta

from django.conf import settings
from django.contrib import messages
from django.core.files import File
from django.core.files.storage import default_storage
from django.db import transaction
from django.core.cache import cache
from django.db.models import F, Prefetch, Q
from django.http import HttpResponse, JsonResponse
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import constant_time_compare
from django.views import View
from django.views.decorators.csrf import csrf_exempt
from django.views.generic import DetailView, ListView, TemplateView
from django.views.decorators.http import require_POST

from .forms import (
    Paso1Form,
    Paso2Form,
    Paso3Form,
    Paso4Form,
    StationForm,
    guardar_portada_temporal,
)
from .exif import reintentar_metadatos, registrar_metadatos
from .video import convertir_a_mp4, es_video_valido, requiere_conversion
from .mixins import (
    MiembroOVeladoRequiredMixin,
    ProjectContextMixin,
    ProjectMemberRequiredMixin,
    project_member_required,
)
from .models import (
    GlobalLabel,
    Label,
    LandingPage,
    PageSection,
    Station,
    TrapProject,
    TrapProjectAccess,
    corte_para_captura,
    crear_catalogo_inicial,
    sugerencias_aplicar_al_corte,
)


class HomeView(ProjectContextMixin, TemplateView):
    """Landing pública: hero, contenido principal, carrusel y secciones.

    El editor de la landing se construye en la Fase 2 con HTMX y permisos;
    por eso cada bloque vive en un parcial (templates/core/landing/) que
    podrá re-renderizarse solo.
    """

    template_name = "core/home.html"

    def dispatch(self, request, *args, **kwargs):
        respuesta = super().dispatch(request, *args, **kwargs)
        # La landing CAMBIA según quién la mira (botones de editor para
        # owner/manager): para usuarios con sesión es privada — jamás se
        # guarda en caché (el "susto del admin sin botones" fue el
        # navegador sirviendo una copia vieja). El anónimo ve siempre lo
        # mismo y SÍ puede cachear.
        if request.user.is_authenticated:
            respuesta["Cache-Control"] = "no-store, must-revalidate"
            respuesta["Pragma"] = "no-cache"
        return respuesta

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        project = context.get("project")

        landing = None
        sections = []
        if project:
            landing = getattr(project, "landing", None)
            sections = project.page_sections.filter(is_active=True).order_by(
                "display_order"
            )

        context["landing"] = landing
        context["sections"] = sections
        # F2.6: los botones de edición solo existen para quien puede editar
        context["puede_editar"] = _puede_editar_landing(self.request)
        return context


def _puede_editar_landing(request):
    """F2.6: editan la landing owner y manager del inquilino (acuerdo con
    Enil 2026-11-19). El candado real es el decorador de la vista; esta
    bandera solo decide si los botones se dibujan."""
    from .mixins import _get_membership

    if not request.user.is_authenticated:
        return False
    membresia = _get_membership(request)
    return membresia is not None and membresia.role in ("owner", "manager")


def _landing_actual(request):
    """La LandingPage del inquilino, creándola si es la primera edición."""
    return LandingPage.objects.get_or_create(project=request.project)[0]


# --- F2.6 pieza 3: secciones (crear/editar/eliminar, orden, activar) ---

def _contexto_secciones(request):
    """Secciones activas (ordenadas) + inactivas para el estante del editor."""
    proyecto = getattr(request, "project", None)
    secciones, inactivas = [], []
    if proyecto:
        base = proyecto.page_sections.order_by("display_order", "id")
        secciones = list(base.filter(is_active=True))
        inactivas = list(base.filter(is_active=False))
    return {"sections": secciones, "secciones_inactivas": inactivas}


def _render_secciones(request, extra=None):
    contexto = _contexto_secciones(request)
    contexto.update({
        "puede_editar": True,
        "project": getattr(request, "project", None),
    })
    contexto.update(extra or {})
    return render(request, "core/landing/_secciones.html", contexto)


@project_member_required(roles=("owner", "manager"))
def landing_seccion_editar(request, seccion_pk):
    """Crear (pk=0) o editar una sección. GET abre el formulario; POST
    válido re-renderiza el contenedor #landingSecciones y cierra el modal."""
    from .forms import SeccionForm
    from .models import PageSection

    seccion = None
    if seccion_pk:
        seccion = get_object_or_404(
            PageSection, pk=seccion_pk, project=request.project
        )

    if request.method == "POST":
        formulario = SeccionForm(request.POST, request.FILES, instance=seccion)
        if formulario.is_valid():
            nueva = formulario.save(commit=False)
            nueva.project = request.project
            if nueva.display_order == 0:
                ultima = (
                    request.project.page_sections.order_by("-display_order").first()
                )
                nueva.display_order = (ultima.display_order + 1) if ultima else 1
            nueva.save()
            respuesta = _render_secciones(request)
            respuesta["HX-Trigger"] = "landing:editada"
            return respuesta
        respuesta = render(
            request,
            "core/landing/editor/_seccion_form.html",
            {"formulario": formulario, "seccion": seccion,
             "project": getattr(request, "project", None)},
        )
        respuesta["HX-Retarget"] = "#modalEditorCuerpo"
        respuesta["HX-Reswap"] = "innerHTML"
        return respuesta

    formulario = SeccionForm(instance=seccion)
    return render(
        request,
        "core/landing/editor/_seccion_form.html",
        {"formulario": formulario, "seccion": seccion,
         "project": getattr(request, "project", None)},
    )


@project_member_required(roles=("owner", "manager"))
@require_POST
def landing_seccion_eliminar(request, seccion_pk):
    """Elimina la sección (y su imagen del disco) — con confirmación previa
    en el propio botón (hx-confirm)."""
    from .models import PageSection

    seccion = get_object_or_404(
        PageSection, pk=seccion_pk, project=request.project
    )
    if seccion.image:
        seccion.image.storage.delete(seccion.image.name)
    seccion.delete()
    return _render_secciones(request)


@project_member_required(roles=("owner", "manager"))
@require_POST
def landing_seccion_mover(request, seccion_pk, direccion):
    """Sube/baja una sección intercambiando su lugar con la vecina. El
    orden se normaliza a 1,2,3… ANTES del intercambio: el zigzag visual de
    la landing alterna por paridad del display_order y no debe romperse."""
    from .models import PageSection

    if direccion not in ("subir", "bajar"):
        return HttpResponse("Dirección inválida", status=400)
    seccion = get_object_or_404(
        PageSection, pk=seccion_pk, project=request.project
    )
    ordenadas = list(
        request.project.page_sections.filter(is_active=True)
        .order_by("display_order", "id")
    )
    for indice, s in enumerate(ordenadas):
        if s.display_order != indice + 1:
            s.display_order = indice + 1
    PageSection.objects.bulk_update(ordenadas, ["display_order"])

    # OJO: `seccion` y su gemela en `ordenadas` son instancias distintas
    # con el mismo pk (index() las da por iguales); el intercambio se
    # hace con la instancia NORMALIZADA de la lista, nunca con la original
    # en caché — si no, la vecina recibe el orden SIN normalizar.
    if seccion in ordenadas:
        i = ordenadas.index(seccion)
        j = i + (1 if direccion == "bajar" else -1)
        if 0 <= j < len(ordenadas):
            objetivo = ordenadas[i]
            vecina = ordenadas[j]
            objetivo.display_order, vecina.display_order = (
                vecina.display_order, objetivo.display_order,
            )
            PageSection.objects.bulk_update([objetivo, vecina], ["display_order"])
    return _render_secciones(request)


@project_member_required(roles=("owner", "manager"))
@require_POST
def landing_seccion_activar(request, seccion_pk):
    """Activa/desactiva una sección: las inactivas NO se pierden — viven
    en el estante del editor hasta reactivarse."""
    from .models import PageSection

    seccion = get_object_or_404(
        PageSection, pk=seccion_pk, project=request.project
    )
    seccion.is_active = not seccion.is_active
    seccion.save(update_fields=["is_active"])
    return _render_secciones(request)


@project_member_required(roles=("owner", "manager"))
def landing_main_editar(request):
    """F2.6 pieza 2: contenido principal + carrusel. Mismo contrato que el
    hero: GET abre el formulario en el modal; POST válido re-renderiza el
    bloque #mainContent en su lugar; inválido vuelve al modal."""
    from .forms import LandingMainForm

    landing = _landing_actual(request)
    if request.method == "POST":
        formulario = LandingMainForm(request.POST, request.FILES, instance=landing)
        if formulario.is_valid():
            formulario.save()
            respuesta = render(
                request,
                "core/landing/_main.html",
                {"landing": landing, "puede_editar": True,
                 "project": getattr(request, "project", None)},
            )
            respuesta["HX-Trigger"] = "landing:editada"
            return respuesta
        respuesta = render(
            request,
            "core/landing/editor/_main_form.html",
            {"formulario": formulario, "landing": landing,
             "project": getattr(request, "project", None)},
        )
        respuesta["HX-Retarget"] = "#modalEditorCuerpo"
        respuesta["HX-Reswap"] = "innerHTML"
        return respuesta

    formulario = LandingMainForm(instance=landing)
    return render(
        request,
        "core/landing/editor/_main_form.html",
        {"formulario": formulario, "landing": landing,
         "project": getattr(request, "project", None)},
    )


@project_member_required(roles=("owner", "manager"))
def landing_hero_editar(request):
    """F2.6 pieza 1: edición del hero. GET abre el formulario en el modal
    del editor; POST valida (incluida la imagen, de verdad) y devuelve el
    hero re-renderizado — el modal se cierra solo con el evento."""
    from .forms import LandingHeroForm

    landing = _landing_actual(request)
    if request.method == "POST":
        formulario = LandingHeroForm(request.POST, request.FILES, instance=landing)
        if formulario.is_valid():
            formulario.save()
            respuesta = render(
                request,
                "core/landing/_hero.html",
                {"landing": landing, "puede_editar": True,
                 "project": getattr(request, "project", None)},
            )
            respuesta["HX-Trigger"] = "landing:editada"
            return respuesta
        # Inválido: el formulario (con errores) regresa al cuerpo del
        # modal — el POST apuntaba al #hero de la página
        respuesta = render(
            request,
            "core/landing/editor/_hero_form.html",
            {"formulario": formulario, "landing": landing,
             "project": getattr(request, "project", None)},
        )
        respuesta["HX-Retarget"] = "#modalEditorCuerpo"
        respuesta["HX-Reswap"] = "innerHTML"
        return respuesta
    else:
        formulario = LandingHeroForm(instance=landing)

    return render(
        request,
        "core/landing/editor/_hero_form.html",
        {"formulario": formulario, "landing": landing,
         "project": getattr(request, "project", None)},
    )


def project_css(request):
    """CSS dinámico del inquilino: variables con los colores del proyecto.

    Puerto de css_first_page de projectCWL. Los colores del modelo están
    validados como HEX (Fase 1), por lo que interpolarlos aquí es seguro.
    """
    project = getattr(request, "project", None)

    primary_color = project.primary_color if project and project.primary_color else "#007bff"
    secondary_color = project.secondary_color if project and project.secondary_color else "#6c757d"
    background_color = project.background_color if project and project.background_color else "#ffffff"
    text_color = project.text_color if project and project.text_color else "#1c1c1c"
    header_color = project.header_color if project and project.header_color else "#ffffff"
    card_color = project.card_color if project and project.card_color else "#ffffff"
    border_color = project.border_color if project and project.border_color else "#e5e5e5"

    # Tripleta RGB del color de card para --bs-tertiary-bg-rgb (HEX validado)
    card_rgb = "{}, {}, {}".format(
        int(card_color[1:3], 16), int(card_color[3:5], 16), int(card_color[5:7], 16)
    )

    css = f"""
    :root {{
        --body-bg: {background_color};
        --text-main: {text_color};
        --text-secondary: {secondary_color};

        --primary-color: {primary_color};
        --link-color: {primary_color};

        --header-bg: {header_color};
        --footer-bg: {header_color};

        --card-bg: {card_color};
        --border-color: {border_color};

        /* Superficie sutil: tripleta RGB del card (lo que bg-body-tertiary
        de Bootstrap lee; el color ya está validado como HEX desde la F1) */
        --sidebar-bg: {card_color};
        --bs-tertiary-bg-rgb: {card_rgb};

        --input-bg: {card_color};
        --input-text: {text_color};
        --placeholder-color: {secondary_color};

        /* La landing también toma los colores del inquilino (Fase 1.3) */
        --landing-bg: {background_color};
        --landing-text: {text_color};

        color-scheme: light;
    }}
    """
    return HttpResponse(css, content_type="text/css")


class TrapProjectListView(MiembroOVeladoRequiredMixin, ProjectContextMixin, ListView):
    """Proyectos de fototrampeo del usuario en el inquilino actual.

    Solo se listan los creados por el usuario o donde tiene acceso
    (patrón probado de projectCWL); el resto no existe para esta vista.
    """

    template_name = "core/projects/list.html"
    context_object_name = "trap_projects"

    def get_queryset(self):
        return (
            TrapProject.objects.filter(project=self.request.project)
            .filter(
                Q(created_by=self.request.user)
                | Q(accesses__user=self.request.user)
            )
            .distinct()
            .order_by("-created_at")
        )


# --- Wizard de creación (4 pasos) -----------------------------------------

WIZARD_SESSION_KEY = "trap_project_wizard"

WIZARD_STEPS = [
    ("paso1", Paso1Form),
    ("paso2", Paso2Form),
    ("paso3", Paso3Form),
    ("paso4", Paso4Form),
]


class TrapProjectWizardView(ProjectMemberRequiredMixin, View):
    """Wizard robusto de 4 pasos:

    - cada paso se valida en el servidor antes de avanzar,
    - no se pueden saltar pasos: se redirige al primero incompleto,
    - el proyecto y su acceso de creator se crean al final en UNA transacción
      (o se crea todo, o no se crea nada),
    - la portada se valida (imagen real, máx. 5 MB) y se guarda en
      media/temp/ con nombre controlado; se limpia al finalizar, cancelar
      o reemplazar.
    """

    # -- GET: mostrar un paso -------------------------------------------------

    def get(self, request, step, *args, **kwargs):
        if request.GET.get("cancelar"):
            self._limpiar_sesion(request)
            messages.info(request, "Creación de proyecto cancelada.")
            return redirect("core:project-list")

        indice = step - 1
        if not 0 <= indice < len(WIZARD_STEPS):
            return redirect("core:project-create-step", step=1)

        primer_incompleto = self._primer_paso_incompleto(request)
        if indice > primer_incompleto:
            return redirect("core:project-create-step", step=primer_incompleto + 1)

        form = self._form_de(indice, initial=self._datos(request).get(WIZARD_STEPS[indice][0]))
        return self._render(request, indice, form)

    # -- POST: validar y avanzar ----------------------------------------------

    def post(self, request, step, *args, **kwargs):
        indice = step - 1
        if not 0 <= indice < len(WIZARD_STEPS):
            return redirect("core:project-create-step", step=1)

        primer_incompleto = self._primer_paso_incompleto(request)
        if indice > primer_incompleto:
            # Intento de saltar pasos: se devuelve al primer paso pendiente.
            return redirect("core:project-create-step", step=primer_incompleto + 1)

        form = self._form_de(indice, data=request.POST, files=request.FILES)
        if not form.is_valid():
            return self._render(request, indice, form)

        clave, _ = WIZARD_STEPS[indice]
        datos = self._datos(request)
        limpios = form.cleaned_data.copy()

        if indice == 0:
            imagen = limpios.pop("cover_image", None)
            if imagen:
                self._reemplazar_portada_temporal(datos, imagen)
            # La sesión se serializa a JSON: las fechas viajan como texto.
            for campo in ("start_date", "end_date"):
                if limpios.get(campo):
                    limpios[campo] = limpios[campo].isoformat()

        datos[clave] = limpios
        request.session[WIZARD_SESSION_KEY] = datos
        request.session.modified = True

        if indice < len(WIZARD_STEPS) - 1:
            return redirect("core:project-create-step", step=indice + 2)
        return self._finalizar(request, datos)

    # -- Creación final --------------------------------------------------------

    def _finalizar(self, request, datos):
        paso1 = datos.get("paso1", {})
        paso2 = datos.get("paso2", {})
        paso3 = datos.get("paso3", {})
        paso4 = datos.get("paso4", {})

        with transaction.atomic():
            trap_project = TrapProject.objects.create(
                project=request.project,
                created_by=request.user,
                name=paso1.get("name", ""),
                organization=paso1.get("organization") or "",
                description=paso1.get("description") or "",
                project_type=paso1.get("project_type"),
                start_date=self._fecha(paso1.get("start_date")),
                end_date=self._fecha(paso1.get("end_date")),
                country=paso2.get("country") or "",
                state=paso2.get("state") or "",
                region=paso2.get("region") or "",
                site_description=paso2.get("site_description") or "",
                ecosystem=paso2.get("ecosystem") or "",
                sampling_type=paso3.get("sampling_type") or "",
                stations_count=paso3.get("stations_count"),
                check_interval=paso3.get("check_interval"),
                study_objective=paso3.get("study_objective") or "",
                use_ai=paso4.get("use_ai", False),
                allow_bulk_upload=paso4.get("allow_bulk_upload", False),
                formato_fecha=paso4.get("formato_fecha", "dd-mm-aaaa"),
                formato_hora=paso4.get("formato_hora", "24h"),
                formato_mes=paso4.get("formato_mes", "letra"),
                zona_horaria=paso4.get("zona_horaria", "America/Mexico_City"),
                notes=paso4.get("notes") or "",
            )
            TrapProjectAccess.objects.create(
                user=request.user, trap_project=trap_project, role="creator"
            )
            # F2.5: catálogo inicial con las etiquetas de excepción
            # (Vacío, Persona); las especies las elige el usuario.
            crear_catalogo_inicial(trap_project)

        # La portada se mueve del temporal a su ubicación definitiva.
        temp_path = datos.get("cover_temp")
        if temp_path and default_storage.exists(temp_path):
            with default_storage.open(temp_path, "rb") as f:
                trap_project.cover_image.save(
                    datos.get("cover_name", "portada.jpg"), File(f), save=True
                )
            default_storage.delete(temp_path)

        request.session.pop(WIZARD_SESSION_KEY, None)
        messages.success(
            request, f'Proyecto "{trap_project.name}" creado con éxito.'
        )
        return redirect("core:project-list")

    # -- Ayudantes -------------------------------------------------------------

    @staticmethod
    def _fecha(valor):
        """Convierte 'YYYY-MM-DD' (u objeto date) de vuelta a date."""
        if not valor:
            return None
        if isinstance(valor, date):
            return valor
        return date.fromisoformat(valor)

    def _datos(self, request):
        return request.session.get(WIZARD_SESSION_KEY, {})

    def _primer_paso_incompleto(self, request):
        datos = self._datos(request)
        for indice, (clave, _) in enumerate(WIZARD_STEPS):
            if clave not in datos:
                return indice
        return len(WIZARD_STEPS) - 1

    def _form_de(self, indice, **kwargs):
        _, form_class = WIZARD_STEPS[indice]
        if form_class is Paso1Form:
            return form_class(tenant=self.request.project, **kwargs)
        return form_class(**kwargs)

    def _reemplazar_portada_temporal(self, datos, imagen):
        anterior = datos.get("cover_temp")
        if anterior:
            default_storage.delete(anterior)
        ruta, nombre = guardar_portada_temporal(imagen)
        datos["cover_temp"] = ruta
        datos["cover_name"] = nombre

    def _limpiar_sesion(self, request):
        datos = self._datos(request)
        temp_path = datos.get("cover_temp")
        if temp_path:
            default_storage.delete(temp_path)
        request.session.pop(WIZARD_SESSION_KEY, None)

    def _render(self, request, indice, form):
        return render(
            request,
            "core/projects/wizard_step.html",
            {
                "form": form,
                "project": getattr(request, "project", None),
                "paso_actual": indice + 1,
                "total_pasos": len(WIZARD_STEPS),
                "titulos_pasos": [fc.step_title for _, fc in WIZARD_STEPS],
            },
        )


# --- F2.2: Detalle del proyecto + estaciones + mapa ------------------------


def _trap_project_con_acceso(request, pk):
    """Proyecto visible para el usuario o 404 (no revela su existencia)."""
    return get_object_or_404(
        TrapProject.objects.filter(project=request.project)
        .filter(Q(created_by=request.user) | Q(accesses__user=request.user))
        .distinct(),
        pk=pk,
    )


class TrapProjectDetailView(ProjectMemberRequiredMixin, ProjectContextMixin, DetailView):
    """Detalle del proyecto: mapa de estaciones, alta y baja de estaciones."""

    template_name = "core/projects/detail.html"
    context_object_name = "trap_project"
    model = TrapProject

    def get_object(self, queryset=None):
        return _trap_project_con_acceso(self.request, self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        trap = context["trap_project"]
        context["stations"] = trap.stations.all().order_by("id")
        context["form"] = StationForm(trap_project=trap)
        # B1: chips de capas bajo el encabezado del mapa
        context["capas"] = trap.capas_mapa.all()
        # Colaboradores: encabezado adaptativo (creador gestiona, invitado sale)
        context["es_creador"] = trap.created_by == self.request.user
        context["es_colaborador"] = (
            not context["es_creador"]
            and trap.accesses.filter(user=self.request.user).exists()
        )
        return context


def _render_columna_estaciones(request, trap, form):
    return render(
        request,
        "core/projects/_stations_column.html",
        {
            "trap_project": trap,
            "stations": trap.stations.all().order_by("id"),
            "form": form,
            "project": getattr(request, "project", None),
        },
    )


# --- Colaboradores (post-F2.6): invitar / quitar / salir --------------------
# Acuerdo con Enil 2026-11: gestiona SOLO el creador (modal en la página
# del proyecto, patrón Cortes); un solo nivel "collaborator" con acceso
# completo; el invitado puede salirse solo; invitación por nombre de
# usuario (por correo será Etapa 2). La BD ya exige una fila por persona.


@project_member_required()
def colaboradores_panel(request, pk):
    """GET: el equipo del proyecto — el creador lo GESTIONA (formulario de
    invitar + quitar) y el colaborador lo VE (solo lectura: nombres y
    quién es el dueño — idea de Enil 2026-11-23). POST (invitar): solo
    el creador."""
    from .models import TrapProjectAccess

    trap = _trap_project_con_acceso(request, pk)
    es_creador = trap.created_by == request.user

    if request.method == "POST" and not es_creador:
        return HttpResponse("Solo el creador gestiona colaboradores", status=403)

    mensaje, tipo = None, "success"
    if request.method == "POST" and es_creador:
        nombre = request.POST.get("username", "").strip()
        from django.contrib.auth import get_user_model
        invitado = get_user_model().objects.filter(username=nombre).first()
        if not nombre:
            mensaje, tipo = "Escribe el nombre de usuario de la persona.", "danger"
        elif invitado is None:
            mensaje, tipo = f'No hay nadie con el nombre «{nombre}».', "danger"
        elif invitado == trap.created_by:
            mensaje, tipo = "El creador ya tiene acceso (no necesita invitación).", "warning"
        elif trap.accesses.filter(user=invitado).exists():
            mensaje, tipo = f'«{nombre}» ya es colaborador de este proyecto.', "warning"
        elif not invitado.project_memberships.filter(project=request.project).exists():
            mensaje, tipo = (
                f'«{nombre}» existe pero no pertenece a tu organización; '
                "no podría entrar a nada.", "danger"
            )
        else:
            TrapProjectAccess.objects.get_or_create(
                user=invitado, trap_project=trap,
                defaults={"role": "collaborator"},
            )
            mensaje = f'«{nombre}» ahora es colaborador.'

    colaboradores = trap.accesses.select_related("user").order_by("created_at")
    return render(
        request,
        "core/projects/_colaboradores.html",
        {"trap_project": trap, "colaboradores": colaboradores,
         "es_creador": es_creador,
         "mensaje": mensaje, "tipo_mensaje": tipo},
    )


@project_member_required()
@require_POST
def colaborador_quitar(request, pk, user_pk):
    """El creador retira a un colaborador. El creador mismo no se quita
    (para eso está borrar el proyecto)."""
    from .models import TrapProjectAccess

    trap = _trap_project_con_acceso(request, pk)
    if trap.created_by != request.user:
        return HttpResponse("Solo el creador gestiona colaboradores", status=403)

    acceso = get_object_or_404(
        TrapProjectAccess, pk=user_pk, trap_project=trap,
    )
    if acceso.role == "creator" or acceso.user == trap.created_by:
        return HttpResponse("El creador no se quita de su proyecto", status=400)
    acceso.delete()
    colaboradores = trap.accesses.select_related("user").order_by("created_at")
    return render(
        request,
        "core/projects/_colaboradores.html",
        {"trap_project": trap, "colaboradores": colaboradores,
         "mensaje": f'«{acceso.user.username}» salió del proyecto.',
         "tipo_mensaje": "success"},
    )


@project_member_required()
@require_POST
def colaborador_salir(request, pk):
    """Un colaborador se retira a sí mismo. El creador no puede usar esto
    (su salida sería borrar el proyecto)."""
    from .models import TrapProjectAccess

    trap = _trap_project_con_acceso(request, pk)
    if trap.created_by == request.user:
        return HttpResponse(
            "Eres el creador: tu salida sería borrar el proyecto", status=400
        )
    trap.accesses.filter(user=request.user).delete()
    if request.headers.get("HX-Request"):
        respuesta = HttpResponse(status=200)
        respuesta["HX-Redirect"] = reverse("core:project-list")
        return respuesta
    return redirect("core:project-list")


@project_member_required()
@require_POST
def proyecto_muestreo(request, pk):
    """Selector de muestreo de video por proyecto (T3, acuerdos 2026-10-25)."""
    trap = _trap_project_con_acceso(request, pk)
    modo = request.POST.get("video_muestreo", "")
    if modo in dict(TrapProject.VIDEO_MUESTREO_CHOICES):
        trap.video_muestreo = modo
        trap.save()
        messages.success(
            request,
            f"Muestreo de video: {dict(TrapProject.VIDEO_MUESTREO_CHOICES)[modo]}.",
        )
    else:
        messages.error(request, "Modo de muestreo inválido.")
    return redirect("core:project-detail", pk=trap.pk)


@project_member_required()
@require_POST
def station_create(request, pk):
    """Alta de estación (HTMX): devuelve la columna actualizada."""
    trap = _trap_project_con_acceso(request, pk)
    form = StationForm(trap_project=trap, data=request.POST)

    if form.is_valid():
        Station.objects.create(
            project=trap,
            name=form.cleaned_data["name"],
            latitude=form.cleaned_data["latitude"],
            longitude=form.cleaned_data["longitude"],
        )
        if request.headers.get("HX-Request"):
            response = _render_columna_estaciones(
                request, trap, StationForm(trap_project=trap)
            )
            response["HX-Trigger"] = "stations:changed, station:created"
            return response
        messages.success(request, "Estación agregada.")
        return redirect("core:project-detail", pk=trap.pk)

    if request.headers.get("HX-Request"):
        return _render_columna_estaciones(request, trap, form)

    for errores in form.errors.values():
        for error in errores:
            messages.error(request, error)
    return redirect("core:project-detail", pk=trap.pk)


@project_member_required()
@require_POST
def station_delete(request, pk, station_pk):
    """Baja de estación (HTMX): devuelve la columna actualizada."""
    trap = _trap_project_con_acceso(request, pk)
    station = get_object_or_404(Station, pk=station_pk, project=trap)
    station.delete()

    if request.headers.get("HX-Request"):
        response = _render_columna_estaciones(request, trap, StationForm(trap_project=trap))
        response["HX-Trigger"] = "stations:changed, station:deleted"
        return response

    messages.success(request, f'Estación "{station.name}" eliminada.')
    return redirect("core:project-detail", pk=trap.pk)


@project_member_required()
def stations_json(request, pk):
    """Marcadores para el mapa (también refresca tras crear/borrar por HTMX)."""
    trap = _trap_project_con_acceso(request, pk)
    estaciones = [
        {
            "id": s.id,
            "name": s.name,
            "lat": float(s.latitude),
            "lon": float(s.longitude),
            "url": reverse("core:station-detail", kwargs={"pk": trap.pk, "station_pk": s.pk}),
        }
        for s in trap.stations.all().order_by("id")
    ]
    return JsonResponse({"stations": estaciones})


@project_member_required()
def capas_json(request, pk):
    """B2: capas VISIBLES para pintar sobre el mapa (id, color, GeoJSON).

    Un archivo corrupto no tumba el mapa: la capa se salta con su motivo.
    """
    import json as _json

    trap = _trap_project_con_acceso(request, pk)
    capas = []
    for capa in trap.capas_mapa.filter(visible=True).order_by("created_at"):
        try:
            with capa.archivo.open("r") as f:
                geojson = _json.load(f)
        except (ValueError, OSError):
            continue
        capas.append(
            {"id": capa.pk, "nombre": capa.nombre, "color": capa.color, "geojson": geojson}
        )
    return JsonResponse({"capas": capas})


# --- F2.3: Detalle de estación + subida de registros ------------------------


def _estacion_con_acceso(request, pk, station_pk):
    """Estación visible para el usuario (proyecto con acceso) o 404."""
    trap = _trap_project_con_acceso(request, pk)
    return get_object_or_404(Station, pk=station_pk, project=trap)


def _detections_con_sugerencia(station):
    """Galería: tarjetas con etiqueta, corte, metadatos y predicciones
    precargadas (la sugerencia IA sin consultas extra por tarjeta).

    Solo registros VIVOS: los liberados (borrado lógico) desaparecen
    de toda pantalla; su historial queda en la base para estadísticas.
    """
    return station.detections.filter(eliminado_en__isnull=True).select_related(
        "label", "corte", "metadata"
    ).prefetch_related(
        Prefetch(
            "predictions",
            queryset=Prediction.objects.order_by("-created_at", "-pk"),
            to_attr="predicciones_ordenadas",
        )
    ).order_by("-created_at", "-pk")


def _contexto_cola(station):
    """Estado de la cola para la tira (resiliencia, diseño de Enil).

    Nada corre tras el telón: siempre se ve en cola / trabajando con
    cuenta atrás / al día / sin procesar. El botón Reintentar aparece
    con fallos o errores, o si un trabajo en proceso lleva más de
    10 minutos estancado (un video largo legítimo no debe parecer muerto).
    """
    trabajos = list(
        station.detection_jobs.exclude(tipo="video_anotado").order_by("-created_at")[:50]
    )
    en_proceso = [t for t in trabajos if t.estado == "procesando"]
    # Ajuste 3: los trabajos ahora nacen por archivo — puede haber cientos
    # activos. El conteo mira TODOS los activos; los últimos 50 listados
    # solo alimentan fallos/errores del panel. Los de video anotado no
    # cuentan aquí: son visualización bajo demanda, no detección.
    ids_activos = list(
        station.detection_jobs.filter(estado__in=("pendiente", "procesando"))
        .exclude(tipo="video_anotado")
        .values_list("pk", flat=True)
    )

    restantes = 0
    lote_en_proceso = 0
    if ids_activos:
        base = Detection.objects.filter(
            jobs__in=ids_activos, eliminado_en__isnull=True
        ).distinct()
        restantes = base.filter(predictions__isnull=True).distinct().count()
        # el "X/Y" es el lote que el trabajador tiene entre manos (los
        # hechos de jobs zombis no inflan la cuenta)
        ids_proceso = list(
            station.detection_jobs.filter(estado="procesando")
            .exclude(tipo="video_anotado")
            .values_list("pk", flat=True)
        )
        lote_en_proceso = (
            Detection.objects.filter(
                jobs__in=ids_proceso, eliminado_en__isnull=True
            ).distinct().count()
            if ids_proceso else restantes
        )
    total = max(lote_en_proceso, restantes)

    # fallidos reintentables (sin predicción y con intentos disponibles)
    # vs "IA no pudo" (agotó su tope de 2 intentos: etiquetado manual)
    sin_prediccion = Detection.objects.filter(
        station=station, predictions__isnull=True, eliminado_en__isnull=True
    ).values_list("pk", "intentos_ia")
    nopudo = sum(1 for _pk, intentos in sin_prediccion if intentos >= TOPE_INTENTOS_IA)
    fallidos_reportados = {
        f.get("detection_id")
        for t in trabajos for f in t.fallos
    }
    fallidos = sum(
        1 for pk, intentos in sin_prediccion
        if intentos < TOPE_INTENTOS_IA and pk in fallidos_reportados
    )
    errores = sum(1 for t in trabajos if t.estado == "error")

    LIMITE_ESTANCADO_SEG = 600
    estancado = any(
        t.started_at
        and (timezone.now() - t.started_at).total_seconds() > LIMITE_ESTANCADO_SEG
        for t in en_proceso
    )
    return {
        "cola_activa": bool(ids_activos),
        "cola_procesando": bool(en_proceso),
        "cola_total": total,
        "cola_restantes": restantes,
        "cola_fallidos": fallidos,
        "cola_errores": errores,
        "cola_mostrar_reintentar": errores > 0 or fallidos > 0 or estancado,
        "cola_nopudo": nopudo,
    }


class StationDetailView(ProjectMemberRequiredMixin, ProjectContextMixin, DetailView):
    """Página de una estación: datos, subida de registros y galería.

    El etiquetado (catálogo, confirmar/corregir, lupa, modal) llega en F2.5;
    aquí los registros se muestran en su estado inicial ("Pendiente").
    """

    template_name = "core/stations/detail.html"
    context_object_name = "station"
    model = Station

    def get_object(self, queryset=None):
        return _estacion_con_acceso(
            self.request, self.kwargs["pk"], self.kwargs["station_pk"]
        )

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        station = context["station"]

        # F2.5 E: filtro por estado (fuente de verdad: el servidor)
        estado = self.request.GET.get("estado", "todos")
        if estado not in ("todos", "pendientes", "validados"):
            estado = "todos"
        # "-pk" desempata created_at idénticos (tanda subida en el mismo
        # milisegundo): sin él, la paginación no es determinista.
        detections = _detections_con_sugerencia(station)
        if estado == "pendientes":
            detections = detections.filter(is_validated=False)
        elif estado == "validados":
            detections = detections.filter(is_validated=True)
        context["estado"] = estado

        # F2.5 E: progreso (contra el total de la estación, no del filtro).
        # Contadores de pantalla = solo vivos (acuerdo Ajuste 2): los
        # liberados cuentan en estadísticas, no en lo que falta etiquetar.
        vivos = station.detections.filter(eliminado_en__isnull=True)
        total = vivos.count()
        context["total_estacion"] = total
        context["validados_estacion"] = vivos.filter(is_validated=True).count()

        paginator = Paginator(detections, 12)
        context["detections"] = paginator.get_page(self.request.GET.get("page"))
        context["trap_project"] = station.project
        # F2.5 C.5: tira con mini-indicador de avance por estación
        context["stations"] = (
            station.project.stations.annotate(
                total=Count(
                    "detections", filter=Q(detections__eliminado_en__isnull=True)
                ),
                validados=Count(
                    "detections",
                    filter=Q(detections__eliminado_en__isnull=True)
                    & Q(detections__is_validated=True),
                ),
            ).order_by("id")
        )

        # T1: panel de cortes (ventanas que agrupan registros por rango)
        context["cortes"] = station.cortes.annotate(
            n_registros=Count(
                "registros", filter=Q(registros__eliminado_en__isnull=True)
            )
        ).order_by("fecha_inicio")
        context["sin_corte"] = station.detections.filter(
            corte__isnull=True, eliminado_en__isnull=True
        ).count()
        context["form_corte"] = CorteForm(station=station)
        context["fuentes_choices"] = FUENTES_FECHA
        context["modos_reloj"] = CorreccionRelojForm.MODOS
        # T1: sugerencia "Aplicar al corte" cuando 2+ registros de un mismo
        # corte comparten una fuente puesta a mano y queda algo por aplicar
        context["sugerencias_corte"] = sugerencias_aplicar_al_corte(station)
        context.update(_contexto_cola(station))
        # T2: cuántos de ESTA página son pendientes con sugerencia (botón)
        context["sugeribles_pagina"] = sum(
            1
            for d in context["detections"]
            if d.label_id is None and d.sugerencia_ia is not None
        )

        # F2.5: etiquetas del proyecto (sidebar) y especies del catálogo
        # global aún no elegidas (selector).
        trap = station.project
        context["labels"] = Label.objects.filter(group__project=trap).select_related(
            "global_label"
        )
        en_proyecto = Label.objects.filter(group__project=trap).values_list(
            "global_label_id", flat=True
        )
        context["catalogo_disponible"] = GlobalLabel.objects.filter(
            is_exception=False
        ).exclude(pk__in=en_proyecto)
        return context


def _procesar_registro_subida(station, archivo):
    """Procesa UN archivo subido (Ajuste 3: lo comparten la subida de
    tanda legada y la nueva subida de uno por uno). Devuelve
    (detection, error, fecha_pendiente); error != None = rechazado y
    sin registro.

    La maquinaria es la de siempre, intacta: validación (extensiones,
    pesos, Pillow/ffprobe contra archivos falsos), EXIF del ORIGINAL
    antes de cualquier conversión (las 5 fechas van a la base; si falla
    queda pendiente y lo rescata el trabajador), y AVI/MKV/MOV→MP4
    guardando SOLO el MP4 con la fecha estampada y el nombre original
    conservado en el registro.
    """
    from .forms import EXTENSIONES_VIDEO, validar_registro
    from .video import convertir_a_mp4, es_video_valido, requiere_conversion

    error = validar_registro(archivo)
    if error:
        return None, error, False

    detection = station.detections.create(image=archivo)
    metadata = registrar_metadatos(detection)

    es_video = os.path.splitext(archivo.name)[1].lower() in EXTENSIONES_VIDEO
    if es_video and not es_video_valido(detection.image.path):
        detection.delete()
        return None, f'"{archivo.name}": el archivo no es un video válido.', False

    if requiere_conversion(archivo.name):
        ruta_original = detection.image.path
        fecha_iso = (
            detection.captured_at.isoformat() if detection.captured_at else None
        )
        mp4 = convertir_a_mp4(ruta_original, fecha_iso=fecha_iso)
        if mp4 is None:
            detection.delete()
            return None, f'"{archivo.name}": no se pudo convertir a MP4 (¿ffmpeg?).', False
        nombre_mp4 = os.path.splitext(os.path.basename(archivo.name))[0] + ".mp4"
        ruta_vieja = detection.image.name
        detection.image.save(nombre_mp4, ContentFile(mp4), save=True)
        detection.image.storage.delete(ruta_vieja)
        # detection_path reescribe original_filename con el nombre MP4:
        # el registro conserva el nombre ORIGINAL del archivo subido
        Detection.objects.filter(pk=detection.pk).update(
            original_filename=os.path.basename(archivo.name)
        )
        detection.original_filename = os.path.basename(archivo.name)

    return detection, None, metadata.estado == "pendiente"


@project_member_required()
@require_POST
def subir_registro(request, pk, station_pk):
    """Subida moderna (Ajuste 3): UN archivo por petición.

    El navegador lleva una cola y manda los archivos de a uno; la
    respuesta es JSON para pintar el estado en el panel (ok + pk del
    registro, o el motivo del rechazo). Los rechazos son deterministas
    (extensión, peso, archivo falso) — el reintento automático del
    navegador aplica solo a fallos de red, no a estos. El trabajo de IA
    nace con el archivo ("sube y se va"): un trabajo es solo una fila;
    el trabajador los come de a uno, sin dormir mientras haya pendiente.
    """
    from django.http import JsonResponse  # noqa: E402

    station = _estacion_con_acceso(request, pk, station_pk)
    archivo = request.FILES.get("archivo")
    if archivo is None:
        return JsonResponse(
            {"ok": False, "error": "No se recibió ningún archivo."}, status=400
        )

    detection, error, pendiente = _procesar_registro_subida(station, archivo)
    if error:
        return JsonResponse({"ok": False, "error": error}, status=422)

    if station.project.use_ai:
        trabajo = station.detection_jobs.create(total=1)
        trabajo.detections.add(detection)

    return JsonResponse(
        {"ok": True, "registro": detection.pk, "fecha_pendiente": pendiente}
    )

# --- F2.5 Pieza A: catálogo de etiquetas del proyecto -----------------------


@project_member_required()
@require_POST
def add_project_label(request, pk, station_pk):
    """Agrega una especie del catálogo global a las etiquetas del proyecto."""
    trap = _trap_project_con_acceso(request, pk)
    global_label = get_object_or_404(GlobalLabel, pk=request.POST.get("global_label_id"))

    ya_esta = Label.objects.filter(
        group__project=trap, global_label=global_label
    ).exists()
    if not ya_esta:
        grupo = crear_catalogo_inicial(trap)  # crea el grupo si falta
        grupo.labels.create(
            common_name=global_label.common_name,
            scientific_name=global_label.scientific_name,
            global_label=global_label,
            color=global_label.color,
        )

    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


# --- F2.5 Pieza B: asignación de etiquetas (fuente de verdad: la base) -------

from .models import Detection  # noqa: E402


@project_member_required()
@require_POST
def assign_detection_label(request, pk, station_pk, detection_id):
    """Asigna (o limpia con "none") la etiqueta de un registro.

    La base de datos es la única fuente de verdad: la respuesta es la
    tarjeta re-renderizada desde la base, que reemplaza a la actual.
    Asignar una etiqueta manual valida el registro (palabra humana final).
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    # eliminado_en__isnull=True congela el registro liberado (Ajuste 2):
    # sus endpoints responden 404, como si ya no existiera en la pantalla.
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )

    label_id = request.POST.get("label_id", "none")
    if label_id == "none":
        detection.label = None
        detection.is_validated = False
        detection.is_corrected = None
    else:
        label = get_object_or_404(
            Label, pk=label_id, group__project=station.project
        )
        detection.label = label
        detection.is_validated = True
        detection.validated_by = request.user
        # Manual = palabra humana que reemplaza la sugerencia (T2):
        # True distingue "corregí/decidí yo" del "acepté la IA" (False)
        detection.is_corrected = True
    detection.save()

    if request.headers.get("HX-Request"):
        return render(
            request,
            "core/stations/_detection_card.html",
            {
                "detection": detection,
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )

    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def cambiar_fuente_fecha(request, pk, station_pk, detection_id):
    """Cambia la fuente de la fecha de captura de un registro (T1).

    Solo acepta fuentes presentes en los metadatos del archivo (el
    selector no ofrece campos NULL); captured_at se recalcula desde la
    columna elegida y la tarjeta se re-renderiza desde la base.
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    # eliminado_en__isnull=True congela el registro liberado (Ajuste 2):
    # sus endpoints responden 404, como si ya no existiera en la pantalla.
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )

    metadata = detection.meta
    if metadata is None:
        return HttpResponse("Sin metadatos para este registro", status=404)

    fuente = request.POST.get("fuente", "")
    valor = metadata.fecha_de_fuente(fuente)
    if valor is None:
        return HttpResponse("Esa fuente de fecha no existe en este archivo", status=400)

    detection.captured_at = valor
    detection.captured_at_source = fuente
    # La nueva fecha puede mover el registro a otro corte (o sacarlo)
    detection.corte = corte_para_captura(station, detection.captured_at)
    detection.save()

    if request.headers.get("HX-Request"):
        response = render(
            request,
            "core/stations/_detection_card.html",
            {
                "detection": detection,
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )
        # La barra de acciones puede ganar/perder la sugerencia
        # "Aplicar al corte" con este cambio de fuente
        response["HX-Trigger"] = "fuente:changed"
        return response

    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def eliminar_deteccion(request, pk, station_pk, detection_id):
    """Elimina un registro de la galería (Ajuste 2, E1). Dos modos:

    - liberar: borra el archivo físico y sella ``eliminado_en``. La
      fila queda congelada (sus endpoints responden 404) y cuenta en
      las estadísticas/CSV para siempre — el caso "vacíos": liberar
      almacenamiento sin perder el dato científico.
    - definitivo: error de carga — se borra TODO (archivo, fila,
      predicciones, metadatos) y no deja rastro en la base.
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )

    modo = request.POST.get("modo", "")
    if modo not in ("liberar", "definitivo"):
        return HttpResponse("Modo inválido", status=400)

    nombre = detection.original_filename or "registro"
    _borrar_archivos_registro(detection)

    if modo == "liberar":
        detection.eliminado_en = timezone.now()
        # El archivo ya no existe; el nombre original se conserva para
        # el CSV (tipo de archivo y extensión de new_filename).
        detection.image = None
        detection.save(update_fields=["eliminado_en", "image"])
        mensaje = "Archivo liberado: el dato queda en la base del proyecto"
    else:
        detection.delete()
        mensaje = f"«{nombre}» eliminado definitivamente"

    if request.headers.get("HX-Request"):
        page = request.POST.get("page") or "1"
        estado = request.POST.get("estado", "todos")
        queryset = _detections_con_sugerencia(station)
        if estado == "pendientes":
            queryset = queryset.filter(is_validated=False)
        elif estado == "validados":
            queryset = queryset.filter(is_validated=True)
        paginator = Paginator(queryset, 12)
        response = render(
            request,
            "core/stations/_gallery_grid.html",
            {
                "detections": paginator.get_page(page),
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )
        # Un pendiente puede haber desaparecido: el botón IA se refresca
        response["HX-Trigger"] = "registro:eliminado"
        return response

    messages.success(request, mensaje)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


def _borrar_archivos_registro(detection):
    """Borra del disco el archivo del registro (las copias anotadas ya no
    existen: todo se dibuja al vuelo o es temporal — acuerdo 2026-11-19)."""
    if not detection.image:
        return
    detection.image.storage.delete(detection.image.name)


# --- Ajuste 2 (pieza final): base de datos CSV descargable ------------------
# Las 13 columnas acordadas con Enil (acta 2026-10-30); SU fila de ejemplo
# es la especificación:
#   BC_8_T1, PNBC, 19°25'43.692'', -102°6'39.348'', 22-04-2026 12:38:44,
#   22/04/2026, 12:38:44, Primates, Hominidae, Homo, Homo sapiens,
#   Video (AVI), BC8T1__20260422__123844__homosapiens.avi
# Incluye los LIBERADOS (borrado lógico: el dato científico cuenta aunque
# el archivo ya no exista); los eliminados definitivamente jamás aparecen;
# los pendientes sin etiqueta tampoco — sin especie no hay fila.

import csv as _csv  # noqa: E402
import os as _os  # noqa: E402
import unicodedata as _unicodedata  # noqa: E402

from django.utils.text import slugify as _slugify  # noqa: E402

COLUMNAS_CSV = [
    "Estación", "Localidad", "Latitud", "Longitud", "Fecha y Hora", "Fecha",
    "Hora", "Orden", "Familia", "Género", "Especie", "Tipo de Archivo",
    "new_filename",
]

_EXTENSIONES_VIDEO = {".mp4", ".avi", ".mov", ".webm", ".mkv", ".m4v"}


def _grados_sexagesimales(valor):
    """19.428803 → "19°25'43.692''" (signo en los grados, como su ejemplo)."""
    signo = "-" if valor < 0 else ""
    valor = abs(float(valor))
    grados = int(valor)
    minutos_dec = (valor - grados) * 60
    minutos = int(minutos_dec)
    segundos = (minutos_dec - minutos) * 60
    return f"{signo}{grados}°{minutos}'{segundos:.3f}''"


def _especie_para_archivo(label):
    """Parte especie del new_filename: minúsculas, sin espacios ni
    acentos (Homo sapiens → homosapiens; Vacío → vacio)."""
    nombre = label.scientific_name
    if not nombre and label.global_label:
        nombre = label.global_label.scientific_name
    if not nombre:
        nombre = label.common_name
    descompuesto = _unicodedata.normalize("NFD", nombre.lower())
    sin_acentos = "".join(c for c in descompuesto if not _unicodedata.combining(c))
    return sin_acentos.replace(" ", "")


def _tipo_y_extension(detection):
    """('Video (AVI)', 'avi') — desde el nombre ORIGINAL (los liberados
    ya no tienen archivo, y un AVI se guardó como MP4 pero siguió siendo
    'Video (AVI)' para la ciencia)."""
    nombre = detection.original_filename or ""
    if not nombre and detection.image:
        nombre = detection.image.name
    extension = _os.path.splitext(nombre)[1].lower()
    tipo = "Video" if extension in _EXTENSIONES_VIDEO else "Foto"
    if not extension:
        return tipo, ""
    return f"{tipo} ({extension.lstrip('.').upper()})", extension.lstrip(".")


@project_member_required()
def exportar_csv(request, pk):
    """Descarga la base de datos del proyecto (registros etiquetados,
    incluidos los liberados) como CSV con las 13 columnas acordadas."""
    trap = _trap_project_con_acceso(request, pk)
    registros = (
        Detection.objects.filter(station__project=trap, label__isnull=False)
        .select_related("station", "label", "label__global_label", "corte")
        .order_by("station__name", "captured_at", "pk")
    )

    respuesta = HttpResponse(content_type="text/csv; charset=utf-8")
    respuesta["Content-Disposition"] = (
        'attachment; filename="' + _slugify(trap.name) + '_base_datos.csv"'
    )
    respuesta.write("\ufeff")  # BOM: Excel abre el UTF-8 sin mojibake
    escritor = _csv.writer(respuesta)
    escritor.writerow(COLUMNAS_CSV)

    for deteccion in registros:
        estacion = deteccion.station
        etiqueta = deteccion.label
        global_etiqueta = etiqueta.global_label
        especie = (
            etiqueta.scientific_name
            or (global_etiqueta.scientific_name if global_etiqueta else "")
            or ""
        )
        tipo, extension = _tipo_y_extension(deteccion)
        # Estación limpia para el nombre de archivo (BC_8_T1 → BC8T1):
        # sin guiones ni espacios, para no confundir los separadores.
        estacion_limpia = estacion.name.replace("_", "").replace(" ", "")

        # Fecha real = la elegida + corrección del reloj del corte si la
        # hay (fecha_efectiva), en hora del estudio y con sus formatos.
        fecha_real = deteccion.fecha_efectiva
        if fecha_real is not None:
            local = timezone.localtime(fecha_real)
            fecha_hora = local.strftime("%d-%m-%Y %H:%M:%S")
            fecha = local.strftime("%d/%m/%Y")
            hora = local.strftime("%H:%M:%S")
            sello = local.strftime("%Y%m%d") + "__" + local.strftime("%H%M%S")
        else:
            fecha_hora = fecha = hora = sello = ""

        nuevo_nombre = (
            f"{estacion_limpia}__{sello}__{_especie_para_archivo(etiqueta)}.{extension}"
            if sello and extension
            else ""
        )

        escritor.writerow([
            estacion.name,
            trap.name,                      # Localidad (decisión de Enil)
            _grados_sexagesimales(estacion.latitude),
            _grados_sexagesimales(estacion.longitude),
            fecha_hora,
            fecha,
            hora,
            global_etiqueta.orden if global_etiqueta else "",
            global_etiqueta.familia if global_etiqueta else "",
            global_etiqueta.genero if global_etiqueta else "",
            especie,
            tipo,
            nuevo_nombre,
        ])
    return respuesta


@project_member_required()
@require_POST
def eliminar_lote(request, pk, station_pk):
    """Elimina VARIOS registros a la vez (Ajuste 2, E2: la selección).

    Mismas dos intenciones que el individual (liberar espacio /
    definitivo) aplicadas a todos los ids enviados. Solo registros
    vivos: un id liberado rompe la cuenta → 404 (regla del lote de
    etiquetado). La respuesta es la rejilla re-renderizada + evento
    con el resumen para el toast.
    """
    station = _estacion_con_acceso(request, pk, station_pk)

    modo = request.POST.get("modo", "")
    if modo not in ("liberar", "definitivo"):
        return HttpResponse("Modo inválido", status=400)

    ids_crudos = [x for x in request.POST.get("detection_ids", "").split(",") if x]
    if not ids_crudos:
        return HttpResponse("No se recibieron registros", status=400)
    try:
        ids = [int(x) for x in ids_crudos]
    except ValueError:
        return HttpResponse("Ids inválidos", status=400)

    detections = Detection.objects.filter(
        station=station, pk__in=ids, eliminado_en__isnull=True
    )
    if detections.count() != len(set(ids)):
        return HttpResponse("Registro no encontrado", status=404)

    detections = list(detections)
    for detection in detections:
        _borrar_archivos_registro(detection)

    if modo == "liberar":
        sello = timezone.now()
        for detection in detections:
            detection.eliminado_en = sello
            detection.image = None
        Detection.objects.bulk_update(detections, ["eliminado_en", "image"])
    else:
        for detection in detections:
            detection.delete()

    if request.headers.get("HX-Request"):
        page = request.POST.get("page") or "1"
        estado = request.POST.get("estado", "todos")
        queryset = _detections_con_sugerencia(station)
        if estado == "pendientes":
            queryset = queryset.filter(is_validated=False)
        elif estado == "validados":
            queryset = queryset.filter(is_validated=True)
        paginator = Paginator(queryset, 12)
        response = render(
            request,
            "core/stations/_gallery_grid.html",
            {
                "detections": paginator.get_page(page),
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )
        response["HX-Trigger"] = json.dumps(
            {"registros:eliminados": {"n": len(detections), "modo": modo}}
        )
        return response

    messages.success(request, f"{len(detections)} registro(s) eliminados ({modo})")
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def bulk_assign_label(request, pk, station_pk):
    """Asigna una etiqueta a varios registros a la vez (selección múltiple).

    Un solo POST; la respuesta es la rejilla de la página actual
    re-renderizada desde la base (fuente única de verdad).
    """
    station = _estacion_con_acceso(request, pk, station_pk)

    label_id = request.POST.get("label_id", "none")
    ids_crudos = [x for x in request.POST.get("detection_ids", "").split(",") if x]
    if not ids_crudos:
        messages.error(request, "No se recibieron registros seleccionados.")
        return redirect("core:station-detail", pk=pk, station_pk=station_pk)

    try:
        ids = [int(x) for x in ids_crudos]
    except ValueError:
        return HttpResponse("Ids inválidos", status=400)

    # Solo vivos: un id liberado en el lote rompe la cuenta → 404 (congelado)
    detections = Detection.objects.filter(
        station=station, pk__in=ids, eliminado_en__isnull=True
    )
    if detections.count() != len(set(ids)):
        # Algún registro no pertenece a esta estación: no revela nada más
        return HttpResponse("Registro no encontrado", status=404)

    if label_id == "none":
        detections.update(
            label=None, is_validated=False, is_corrected=None, validated_by=None
        )
    else:
        label = get_object_or_404(Label, pk=label_id, group__project=station.project)
        detections.update(
            label=label,
            is_validated=True,
            is_corrected=True,
            validated_by=request.user,
        )

    if request.headers.get("HX-Request"):
        page = request.POST.get("page") or "1"
        estado = request.POST.get("estado", "todos")
        queryset = _detections_con_sugerencia(station)
        if estado == "pendientes":
            queryset = queryset.filter(is_validated=False)
        elif estado == "validados":
            queryset = queryset.filter(is_validated=True)
        paginator = Paginator(queryset, 12)
        return render(
            request,
            "core/stations/_gallery_grid.html",
            {
                "detections": paginator.get_page(page),
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )

    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


# --- T2 Pieza 3: endpoints con token para el trabajador ----------------------
# Frontera del acta (2026-10-14 #4): la vista JAMÁS ejecuta detección;
# el trabajador (proceso aparte) consulta la cola por HTTP. No es "la
# API completa": 2 endpoints mínimos, autenticados por token, sin sesión.
# WORKER_TOKEN vacío en .env = endpoints cerrados (403 siempre).

from .models import TOPE_INTENTOS_IA, DetectionJob, Prediction  # noqa: E402


def _trabajador_autorizado(request):
    token = getattr(settings, "WORKER_TOKEN", "")
    if not token:
        return False
    recibido = request.headers.get("Authorization", "")
    candidato = (
        recibido[6:].strip() if recibido.lower().startswith("token ") else recibido.strip()
    )
    return bool(candidato) and constant_time_compare(candidato, token)


def _json_body(request):
    try:
        return json.loads(request.body.decode("utf-8")), None
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None, JsonResponse({"detalle": "cuerpo JSON inválido"}, status=400)


def _sanitizar_bboxes(crudas, maximo=50):
    """Cajas del trabajador -> lista limpia: flotantes en 0..1 más la
    etiqueta y confianza OPCIONALES por caja (para el overlay de
    "Ver predicción")."""
    if not isinstance(crudas, list):
        return []
    limpias = []
    for caja in crudas[:maximo]:
        if not isinstance(caja, dict):
            continue
        try:
            limpia = {k: float(caja[k]) for k in ("x", "y", "w", "h") if k in caja}
        except (TypeError, ValueError):
            continue
        if not 0 < len(limpia) <= 4:
            continue
        if caja.get("label") is not None:
            limpia["label"] = str(caja["label"])[:40]
        try:
            conf = float(caja.get("conf"))
            if 0.0 <= conf <= 1.0:
                limpia["conf"] = conf
        except (TypeError, ValueError):
            pass
        limpias.append(limpia)
    return limpias


def _sanitizar_detalle(crudo):
    """Detalle por fotograma del trabajador (T3) -> estructura limpia.

    {"modo": "1s", "fotogramas": [{"seg": n, "detecciones": [cajas]}]}.
    Solo fotogramas con detecciones, acotado en cantidad (un clip de 90
    fotogramas no debería excederlo; el recorte protege la base).
    """
    if not isinstance(crudo, dict):
        return {}
    limpio = {}
    modo = crudo.get("modo")
    if isinstance(modo, str) and len(modo) <= 3:
        limpio["modo"] = modo
    fotogramas = crudo.get("fotogramas")
    if isinstance(fotogramas, list):
        salida = []
        for fotograma in fotogramas[:200]:
            if not isinstance(fotograma, dict):
                continue
            try:
                segundo = round(float(fotograma.get("seg", 0)), 2)
            except (TypeError, ValueError):
                continue
            detecciones = _sanitizar_bboxes(fotograma.get("detecciones", []), maximo=50)
            if detecciones:
                salida.append({"seg": segundo, "detecciones": detecciones})
        if salida:
            limpio["fotogramas"] = salida
    return limpio


@csrf_exempt
@require_POST
def trabajador_siguiente_trabajo(request):
    """El trabajador pide trabajo: se le entrega el más viejo pendiente.

    Se marca procesando (con candado de fila: dos trabajadores jamás
    toman el mismo) y se reintentan los EXIF que hayan fallado en la
    subida — milisegundos en el servidor. Devuelve los registros del
    trabajo que aún no tienen predicción (un reintento salta hechos).
    """
    if not _trabajador_autorizado(request):
        return JsonResponse({"detalle": "token de trabajador inválido"}, status=403)
    cache.set("trabajador_latido", timezone.now(), None)

    with transaction.atomic():
        trabajo = (
            DetectionJob.objects.select_for_update()
            .filter(estado="pendiente")
            .order_by("created_at")
            .first()
        )
        if trabajo is None:
            return JsonResponse({"trabajo": None})
        trabajo.estado = "procesando"
        trabajo.intentos += 1
        if trabajo.started_at is None:
            trabajo.started_at = timezone.now()
        trabajo.save()

    recuperados = 0
    # El reintento de EXIF solo aplica a detección; el video anotado
    # trabaja sobre un registro ya procesado.
    if trabajo.tipo == "deteccion":
        for deteccion in trabajo.detections.select_related("metadata"):
            if not deteccion.image:
                continue
            metadata = deteccion.meta
            if metadata is None or metadata.estado == "pendiente":
                metadata = reintentar_metadatos(deteccion)
                if metadata is not None and metadata.estado == "extraido":
                    recuperados += 1

    if trabajo.tipo == "video_anotado":
        # Ajuste 3: render denso de UN video — la copia se escribe directo
        # en el servidor (misma máquina, Etapa 1) en la ruta "destino".
        deteccion = trabajo.detections.first()
        registros = [{"id": deteccion.pk, "url": deteccion.image.url}] if deteccion else []
        destino = _ruta_video_anotado(deteccion) if deteccion else ""
    else:
        registros = [
            {"id": d.pk, "url": d.image.url if d.image else None}
            for d in trabajo.detections.filter(
                predictions__isnull=True, eliminado_en__isnull=True
            )  # liberados jamás vuelven a la cola (Ajuste 2)
            .exclude(intentos_ia__gte=TOPE_INTENTOS_IA)  # "IA no pudo": agotado
            .order_by("id")
        ]
        destino = ""
    return JsonResponse(
        {
            "trabajo": {
                "id": trabajo.pk,
                "estacion": trabajo.station.name,
                "intentos": trabajo.intentos,
                "tipo": trabajo.tipo,
                "destino": destino,
                "video_muestreo": trabajo.station.project.video_muestreo,
            },
            "exif_recuperados": recuperados,
            "registros": registros,
        }
    )


def _registrar_predicciones(trabajo, resultados):
    """Crea las Prediction de una entrega (parcial o final) del trabajador.

    Devuelve (creadas, respuesta_error). El registro debe pertenecer al
    trabajo (los ajenos no revelan nada: 400).
    """
    ids_del_trabajo = set(trabajo.detections.values_list("pk", flat=True))
    if not isinstance(resultados, list):
        return 0, JsonResponse({"detalle": "resultados debe ser lista"}, status=400)

    creadas = 0
    for item in resultados:
        if not isinstance(item, dict):
            return 0, JsonResponse({"detalle": "resultado inválido"}, status=400)
        if item.get("detection_id") not in ids_del_trabajo:
            return 0, JsonResponse({"detalle": "registro no pertenece al trabajo"}, status=400)
        etiqueta = str(item.get("label", "")).strip()[:100]
        nombre_modelo = str(item.get("model_name", "")).strip()[:50]
        if not etiqueta or not nombre_modelo:
            return 0, JsonResponse({"detalle": "falta label o model_name"}, status=400)
        try:
            confianza = float(item.get("confidence"))
        except (TypeError, ValueError):
            return 0, JsonResponse({"detalle": "confidence inválida"}, status=400)
        if not 0.0 <= confianza <= 1.0:
            return 0, JsonResponse({"detalle": "confidence fuera de rango"}, status=400)
        Prediction.objects.create(
            detection_id=item["detection_id"],
            model_name=nombre_modelo,
            model_version=str(item.get("model_version", ""))[:20],
            label=etiqueta,
            confidence=confianza,
            bboxes=_sanitizar_bboxes(item.get("bboxes")),
            detalle=_sanitizar_detalle(item.get("detalle")),
        )
        creadas += 1

    return creadas, None


@csrf_exempt
@require_POST
def trabajador_resultados(request):
    """El trabajador entrega predicciones y cierra el trabajo.

    Cada resultado: {detection_id, model_name, model_version?, label,
    confidence, bboxes?}. El registro debe pertenecer al trabajo (los
    ajenos no revelan nada: 400). estado final: "hecho" | "error".
    """
    if not _trabajador_autorizado(request):
        return JsonResponse({"detalle": "token de trabajador inválido"}, status=403)
    cache.set("trabajador_latido", timezone.now(), None)

    cuerpo, respuesta_error = _json_body(request)
    if respuesta_error:
        return respuesta_error

    trabajo = DetectionJob.objects.filter(pk=cuerpo.get("job_id")).first()
    if trabajo is None:
        return JsonResponse({"detalle": "trabajo no encontrado"}, status=404)
    if trabajo.estado == "hecho":
        return JsonResponse({"detalle": "trabajo ya cerrado"}, status=409)

    ids_del_trabajo = set(trabajo.detections.values_list("pk", flat=True))
    resultados = cuerpo.get("resultados", [])
    if not isinstance(resultados, list):
        return JsonResponse({"detalle": "resultados debe ser lista"}, status=400)

    creadas, respuesta_error = _registrar_predicciones(trabajo, resultados)
    if respuesta_error:
        return respuesta_error

    estado_final = cuerpo.get("estado", "hecho")
    if estado_final not in ("hecho", "error"):
        estado_final = "hecho"
    trabajo.estado = estado_final
    trabajo.error = str(cuerpo.get("error", ""))[:2000] if estado_final == "error" else ""
    trabajo.finished_at = timezone.now()
    trabajo.save()

    return JsonResponse({"detalle": "ok", "predicciones": creadas, "estado": estado_final})


# --- T1 Pieza 4: cortes de la estación (auto-asignación por rango) ----------

from .forms import CorreccionRelojForm, CorteForm, FuenteCorteForm  # noqa: E402
from .models import (  # noqa: E402
    Corte,
    FUENTES_FECHA,
    etiqueta_desde_sugerencia,
    reasignar_cortes,
)


def _render_cortes(
    request, station, form=None, editando_pk=None,
    form_offset=None, form_fuente=None, accion_mensaje=None,
):
    return render(
        request,
        "core/stations/_cortes_panel.html",
        {
            "station": station,
            "trap_project": station.project,
            "project": getattr(request, "project", None),
            "cortes": station.cortes.annotate(
                n_registros=Count("registros")
            ).order_by("fecha_inicio"),
            "sin_corte": station.detections.filter(corte__isnull=True).count(),
            "form": form or CorteForm(station=station),
            "fuentes_choices": FUENTES_FECHA,
            "modos_reloj": CorreccionRelojForm.MODOS,
            "editando_pk": editando_pk,
            "form_offset": form_offset,
            "form_fuente": form_fuente,
            "accion_mensaje": accion_mensaje,
        },
    )


@project_member_required()
@require_POST
def corte_create(request, pk, station_pk):
    """Alta de corte (HTMX): la ventana captura registros por rango."""
    station = _estacion_con_acceso(request, pk, station_pk)
    form = CorteForm(station=station, data=request.POST)

    if form.is_valid():
        # DateTimeField del form ya entregó fechas conscientes (USE_TZ)
        Corte.objects.create(
            station=station,
            name=form.cleaned_data["nombre"],
            fecha_inicio=form.cleaned_data["fecha_inicio"],
            fecha_fin=form.cleaned_data["fecha_fin"],
        )
        reasignar_cortes(station)
        if request.headers.get("HX-Request"):
            response = _render_cortes(request, station)
            response["HX-Trigger"] = "cortes:changed"
            return response
        messages.success(request, "Corte agregado.")
        return redirect("core:station-detail", pk=pk, station_pk=station_pk)

    if request.headers.get("HX-Request"):
        return _render_cortes(request, station, form=form)

    for errores_valor in form.errors.values():
        for error in errores_valor:
            messages.error(request, error)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def corte_edit(request, pk, station_pk, corte_pk):
    """Edición de corte (HTMX): cambia nombre/rango y reasigna registros."""
    station = _estacion_con_acceso(request, pk, station_pk)
    corte = get_object_or_404(Corte, pk=corte_pk, station=station)
    form = CorteForm(station=station, instancia=corte, data=request.POST)

    if form.is_valid():
        corte.name = form.cleaned_data["nombre"]
        corte.fecha_inicio = form.cleaned_data["fecha_inicio"]
        corte.fecha_fin = form.cleaned_data["fecha_fin"]
        corte.save()
        reasignar_cortes(station)
        if request.headers.get("HX-Request"):
            response = _render_cortes(request, station)
            response["HX-Trigger"] = "cortes:changed"
            return response
        messages.success(request, "Corte actualizado.")
        return redirect("core:station-detail", pk=pk, station_pk=station_pk)

    if request.headers.get("HX-Request"):
        return _render_cortes(request, station, form=form, editando_pk=corte.pk)

    for errores_valor in form.errors.values():
        for error in errores_valor:
            messages.error(request, error)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def corte_delete(request, pk, station_pk, corte_pk):
    """Baja de corte (HTMX): sus registros quedan "sin corte", no se borran."""
    station = _estacion_con_acceso(request, pk, station_pk)
    corte = get_object_or_404(Corte, pk=corte_pk, station=station)
    corte.delete()  # los registros quedan sin corte (SET_NULL)

    if request.headers.get("HX-Request"):
        response = _render_cortes(request, station)
        response["HX-Trigger"] = "cortes:changed"
        return response

    messages.success(request, f'Corte "{corte.name}" eliminado.')
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def corte_offset(request, pk, station_pk, corte_pk):
    """Corrección del reloj de un corte por wizard (T1/T2, diseño de Enil).

    Tres modos (fecha / hora / anclaje) más quitar: todos terminan en el
    mismo Corte.offset no destructivo — fecha_efectiva se calcula al
    vuelo y los EXIF quedan intactos. La fecha del anclaje se compara
    con el primer (despliegue) o último (recuperación) registro con
    fecha del corte.
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    corte = get_object_or_404(Corte, pk=corte_pk, station=station)
    form = CorreccionRelojForm(corte=corte, data=request.POST)

    if form.is_valid():
        corte.offset = form.offset_final
        corte.save()
        if request.headers.get("HX-Request"):
            response = _render_cortes(request, station)
            response["HX-Trigger"] = "cortes:changed"
            return response
        messages.success(request, "Corrección del reloj aplicada.")
        return redirect("core:station-detail", pk=pk, station_pk=station_pk)

    if request.headers.get("HX-Request"):
        return _render_cortes(request, station, form_offset=form, editando_pk=corte.pk)

    for errores_valor in form.errors.values():
        for error in errores_valor:
            messages.error(request, error)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def corte_fuente(request, pk, station_pk, corte_pk):
    """Aplica una fuente de fecha a todos los registros del corte (masiva).

    Solo cambia los registros cuyo archivo tenga ese campo presente. La
    nueva fecha puede mover registros entre cortes: se reasigna por rango.
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    corte = get_object_or_404(Corte, pk=corte_pk, station=station)
    form = FuenteCorteForm(data=request.POST)

    if form.is_valid():
        fuente = form.cleaned_data["fuente"]
        # Solo vivos: los liberados están congelados con su última fuente
        registros = corte.registros.filter(eliminado_en__isnull=True)
        total = registros.count()
        actualizados = []
        for deteccion in registros.select_related("metadata").iterator():
            metadata = deteccion.meta
            if metadata is None:
                continue
            valor = metadata.fecha_de_fuente(fuente)
            if valor is None:
                continue
            deteccion.captured_at = valor
            deteccion.captured_at_source = fuente
            actualizados.append(deteccion)
        Detection.objects.bulk_update(
            actualizados, ["captured_at", "captured_at_source"]
        )
        reasignar_cortes(station)
        mensaje = (
            f"{fuente} aplicada a {len(actualizados)} de {total} "
            "registro(s) del corte."
        )
        if request.headers.get("HX-Request"):
            response = _render_cortes(request, station, accion_mensaje=mensaje)
            response["HX-Trigger"] = "cortes:changed"
            return response
        messages.success(request, mensaje)
        return redirect("core:station-detail", pk=pk, station_pk=station_pk)

    if request.headers.get("HX-Request"):
        return _render_cortes(request, station, form_fuente=form, editando_pk=corte.pk)

    for errores_valor in form.errors.values():
        for error in errores_valor:
            messages.error(request, error)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


def _aplicar_sugerencia(detection, user):
    """Acepta la sugerencia IA de UN registro. Devuelve:
    'aceptadas', 'sin_sugerencia', 'sin_mapeo' o 'ya_etiquetadas'."""
    if detection.label_id is not None:
        return "ya_etiquetada"
    sugerencia = detection.sugerencia_ia
    if sugerencia is None:
        return "sin_sugerencia"
    etiqueta = etiqueta_desde_sugerencia(detection.station.project, sugerencia.label)
    if etiqueta is None:
        return "sin_mapeo"
    detection.label = etiqueta
    detection.is_validated = True
    detection.validated_by = user
    detection.is_corrected = False  # aceptar la IA no es corregirla
    detection.save()
    return "aceptadas"


@project_member_required()
@require_POST
def aceptar_sugerencias_ia(request, pk, station_pk):
    """Acepta en lote las sugerencias IA de registros pendientes.

    Solo toca los pendientes (label NULL) de la página actual con el
    filtro activo — la lista de ids la manda el navegador, pero la
    verdad la re-verifica el servidor. Respuesta: rejilla re-renderizada
    + evento "ia:aceptada" con el resumen para el toast.
    """
    station = _estacion_con_acceso(request, pk, station_pk)

    ids_crudos = [x for x in request.POST.get("detection_ids", "").split(",") if x]
    if not ids_crudos:
        return HttpResponse("No se recibieron registros", status=400)
    try:
        ids = [int(x) for x in ids_crudos]
    except ValueError:
        return HttpResponse("Ids inválidos", status=400)

    conteo = {"aceptadas": 0, "sin_sugerencia": 0, "sin_mapeo": 0, "ya_etiquetadas": 0}
    # Solo vivos: los liberados están congelados, no aceptan sugerencia
    detections = station.detections.filter(
        pk__in=ids, label__isnull=True, eliminado_en__isnull=True
    )
    for detection in detections:
        conteo[_aplicar_sugerencia(detection, request.user)] += 1

    if request.headers.get("HX-Request"):
        page = request.POST.get("page") or "1"
        estado = request.POST.get("estado", "todos")
        queryset = _detections_con_sugerencia(station)
        if estado == "pendientes":
            queryset = queryset.filter(is_validated=False)
        elif estado == "validados":
            queryset = queryset.filter(is_validated=True)
        paginator = Paginator(queryset, 12)
        response = render(
            request,
            "core/stations/_gallery_grid.html",
            {
                "detections": paginator.get_page(page),
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
                "sugeribles_pagina": 0,
            },
        )
        response["HX-Trigger"] = json.dumps({"ia:aceptada": conteo})
        return response

    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
@require_POST
def aceptar_sugerencia(request, pk, station_pk, detection_id):
    """Acepta la sugerencia IA de UN registro (clic en el badge gris)."""
    station = _estacion_con_acceso(request, pk, station_pk)
    # eliminado_en__isnull=True congela el registro liberado (Ajuste 2):
    # sus endpoints responden 404, como si ya no existiera en la pantalla.
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )

    resultado = _aplicar_sugerencia(detection, request.user)
    if resultado not in ("aceptadas", "ya_etiquetadas"):
        return HttpResponse(
            {"sin_sugerencia": "El registro no tiene sugerencia IA",
             "sin_mapeo": "La etiqueta sugerida no existe en el catálogo"}[resultado],
            status=400,
        )

    if request.headers.get("HX-Request"):
        return render(
            request,
            "core/stations/_detection_card.html",
            {
                "detection": detection,
                "station": station,
                "trap_project": station.project,
                "project": getattr(request, "project", None),
            },
        )
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


# --- T2 Pieza 7: "Ver predicción" ---------------------------------------------
# La imagen con recuadros se dibuja BAJO DEMANDA con Pillow desde las
# bboxes guardadas — el modelo nunca se vuelve a correr (acta). La copia
# persistente vive en la estructura espejo .../records_ia/ y solo se
# escribe con "Guardar"; sin guardar, nada toca disco.

from django.core.files.base import ContentFile  # noqa: E402
from django.core.files.storage import default_storage as _storage  # noqa: E402


def _fuente_anotacion(dibujo, ancho, alto):
    """Fuente para los tags: Arial bold si está, la de PIL si no."""
    from PIL import ImageFont

    tamano = max(14, min(ancho, alto) // 28)
    for nombre in ("arialbd.ttf", "arial.ttf", "seguisb.ttf"):
        try:
            return ImageFont.truetype(nombre, tamano)
        except OSError:
            continue
    return ImageFont.load_default()


def _segundo_ganador(detection):
    """Segundo del fotograma ganador de un video (desde el detalle).

    Repite la regla de agregación sobre lo guardado: gana la detección
    de mayor confianza, prefiriendo etiqueta fina sobre "objeto".
    Sin detalle (o foto): 0.
    """
    sugerencia = detection.sugerencia_ia
    if sugerencia is None:
        return 0
    mejor = (0.0, 0)  # (confianza, segundo)
    for fotograma in (sugerencia.detalle or {}).get("fotogramas", []):
        for deteccion in fotograma.get("detecciones", []):
            confianza = float(deteccion.get("conf", 0))
            es_fina = deteccion.get("label") != "objeto"
            if es_fina or not mejor[1]:
                if confianza > mejor[0] or (es_fina and mejor[0] == 0):
                    mejor = (confianza, int(fotograma.get("seg", 0)))
    return mejor[1]


def _dibujar_sobre(ruta_imagen, cajas):
    """Núcleo del overlay: JPEG anotado (bytes) sobre una imagen arbitraria."""
    from PIL import Image, ImageDraw

    class _SugerenciaFalsa:
        bboxes = cajas

    return _dibujar_prediccion(None, imagen=ruta_imagen,
                               sugerencia_falsa=_SugerenciaFalsa())


def _dibujar_prediccion(detection, imagen=None, sugerencia_falsa=None):
    """JPEG anotado (bytes en memoria) con las cajas de la sugerencia.

    Fotos: sobre el propio archivo. Videos (T3 Pieza 5): sobre el
    FOTOGRAMA GANADOR extraído con ffmpeg — el modelo no se re-corre,
    el segundo ganador sale del detalle guardado.
    Cada caja lleva su tag "etiqueta XX%" arriba, anclado a la derecha
    (estilo clásico de detección); sin etiqueta guardada (predicciones
    viejas) se dibuja solo el recuadro."""
    import tempfile as _tempfile
    from PIL import Image, ImageDraw
    from .video import extraer_fotograma

    if detection is not None and detection.es_video:
        # fotograma ganador a temporal, dibujo sobre él
        carpeta = _tempfile.mkdtemp(prefix="pred_")
        ruta_fotograma = os.path.join(carpeta, "fotograma.jpg")
        try:
            if not extraer_fotograma(detection.image.path,
                                     _segundo_ganador(detection), ruta_fotograma):
                return b""
            return _dibujar_prediccion(
                None, imagen=ruta_fotograma,
                sugerencia_falsa=detection.sugerencia_ia,
            )
        finally:
            import shutil as _shutil
            _shutil.rmtree(carpeta, ignore_errors=True)

    if sugerencia_falsa is None:
        sugerencia = detection.sugerencia_ia
        ruta_origen = detection.image.path
    else:
        sugerencia = sugerencia_falsa
        ruta_origen = imagen
    cajas_sugerencia = sugerencia.bboxes if sugerencia else []

    with Image.open(ruta_origen) as original:
        imagen = original.convert("RGB")
        if cajas_sugerencia:
            dibujo = ImageDraw.Draw(imagen)
            ancho, alto = imagen.size
            grosor = max(2, min(ancho, alto) // 300)
            fuente = _fuente_anotacion(dibujo, ancho, alto)
            for caja in cajas_sugerencia:
                x = float(caja.get("x", 0)) * ancho
                y = float(caja.get("y", 0)) * alto
                w = float(caja.get("w", 0)) * ancho
                h = float(caja.get("h", 0)) * alto
                dibujo.rectangle([x, y, x + w, y + h], outline="#00E676", width=grosor)

                texto = caja.get("label")
                if texto:
                    texto = f"{texto} {round(float(caja.get('conf', 0)) * 100)}%"
                    caja_texto = dibujo.textbbox((0, 0), texto, font=fuente)
                    tw, th = caja_texto[2] - caja_texto[0], caja_texto[3] - caja_texto[1]
                    pad = grosor * 2
                    # tag anclado a la derecha de la caja, encima; si no
                    # cabe arriba, dentro de la caja (convención YOLO)
                    tx = x + w - tw - pad
                    ty = y - th - pad * 1.5
                    if ty < 0:
                        ty = y + pad
                    dibujo.rectangle(
                        [tx - pad, ty - pad // 2, tx + tw + pad, ty + th + pad // 2],
                        fill="#00B25D",
                    )
                    dibujo.text((tx, ty), texto, fill="#FFFFFF", font=fuente)
        buffer = io.BytesIO()
        imagen.save(buffer, format="JPEG", quality=85)
        return buffer.getvalue()


def _prediccion_o_404(request, pk, station_pk, detection_id):
    station = _estacion_con_acceso(request, pk, station_pk)
    # eliminado_en__isnull=True congela el registro liberado (Ajuste 2):
    # sus endpoints responden 404, como si ya no existiera en la pantalla.
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )
    if not detection.predictions.exists() or not detection.image:
        return None, None, HttpResponse("Sin predicciones", status=404)
    return station, detection, None


@project_member_required()
def prediccion_json(request, pk, station_pk, detection_id):
    """Todas las predicciones del registro (auditoría de la cascada)."""
    station, detection, error = _prediccion_o_404(request, pk, station_pk, detection_id)
    if error:
        return error

    return JsonResponse(
        {
            "archivo": detection.original_filename,
            "es_video": detection.es_video,  # Ajuste 3: muestra "Ver todo el video"
            "sugerencia": (lambda s: {"label": s.label, "confianza": s.confidence})(
                detection.sugerencia_ia
            ),
            "segundo_ganador": (
                _segundo_ganador(detection) if detection.es_video else None
            ),
            "predicciones": [
                {
                    "modelo": p.model_name,
                    "version": p.model_version,
                    "etiqueta": p.label,
                    "confianza": p.confidence,
                    "cajas": len(p.bboxes),
                    "fecha": p.created_at.isoformat(),
                }
                for p in detection.predictions.order_by("created_at", "pk")
            ],
        }
    )


@project_member_required()
def prediccion_imagen(request, pk, station_pk, detection_id):
    """Imagen anotada, dibujada al vuelo desde las bboxes guardadas
    (el modelo nunca se vuelve a correr — sin copias persistentes)."""
    station, detection, error = _prediccion_o_404(request, pk, station_pk, detection_id)
    if error:
        return error
    return HttpResponse(_dibujar_prediccion(detection), content_type="image/jpeg")


@project_member_required()
def prediccion_descargar(request, pk, station_pk, detection_id):
    """Descarga la imagen anotada con el new_filename convencional.
    Se dibuja al vuelo: nada se acumula en el servidor (acuerdo con Enil
    2026-11-19 — "Guardar copia" retirado: conservar = descargar)."""
    station, detection, error = _prediccion_o_404(request, pk, station_pk, detection_id)
    if error:
        return error
    respuesta = HttpResponse(
        _dibujar_prediccion(detection), content_type="image/jpeg"
    )
    respuesta["Content-Disposition"] = (
        'attachment; filename="' + _nombre_descarga(detection, "jpg") + '"'
    )
    return respuesta


# --- Ajuste 3 (pieza 2): video anotado bajo demanda -------------------------
# Flujo acordado con Enil: el modal de predicción ofrece "Ver todo el
# video" → nace un trabajo especial en la cola (el trabajador analiza
# TODOS los fotogramas y dibuja recuadros+etiquetas) → la copia se
# reproduce y se puede descargar (con el new_filename convencional) →
# al cerrar el modal SE BORRA la copia; el original jamás se toca y la
# detección científica muestreada no se combina con este modo aparte.


def _ruta_video_anotado(detection):
    """Copia temporal del video anotado (media/videos_anotados/det_<pk>.mp4)."""
    return os.path.join(settings.MEDIA_ROOT, "videos_anotados", f"det_{detection.pk}.mp4")


def _nombre_descarga(detection, extension):
    """Nombre de DESCARGA con la convención new_filename (acta CSV): el
    archivo del servidor nunca se renombra — el usuario lo recibe así."""
    fecha_real = detection.fecha_efectiva
    etiqueta = detection.label
    if fecha_real is None or etiqueta is None:
        return f"anotado_{detection.pk}.{extension}"
    local = timezone.localtime(fecha_real)
    sello = local.strftime("%Y%m%d") + "__" + local.strftime("%H%M%S")
    estacion_limpia = detection.station.name.replace("_", "").replace(" ", "")
    return f"{estacion_limpia}__{sello}__{_especie_para_archivo(etiqueta)}.{extension}"


def _nombre_descarga_video(detection):
    return _nombre_descarga(detection, "mp4")


def _trabajo_video_anotado(detection):
    """El último trabajo de video anotado de este registro (o None)."""
    return (
        DetectionJob.objects.filter(tipo="video_anotado", detections=detection)
        .order_by("-pk")
        .first()
    )


def _video_anotado_o_404(request, pk, station_pk, detection_id):
    station = _estacion_con_acceso(request, pk, station_pk)
    detection = get_object_or_404(
        Detection, pk=detection_id, station=station, eliminado_en__isnull=True
    )
    return station, detection


@project_member_required()
@require_POST
def video_anotado_solicitar(request, pk, station_pk, detection_id):
    """Encola el análisis denso del video (o reusa la copia vigente)."""
    from django.http import JsonResponse  # noqa: E402

    _, detection = _video_anotado_o_404(request, pk, station_pk, detection_id)
    if not (detection.image and detection.es_video):
        return JsonResponse(
            {"estado": "error", "error": "Solo los videos pueden anotarse."}, status=400
        )

    ruta = _ruta_video_anotado(detection)
    trabajo = _trabajo_video_anotado(detection)
    if trabajo and trabajo.estado in ("pendiente", "procesando"):
        estado = "generando"
    elif trabajo and trabajo.estado == "hecho" and os.path.exists(ruta):
        estado = "listo"  # copia vigente sin descartar: se reusa
    else:
        if trabajo:
            trabajo.delete()  # job viejo (error o copia ya borrada): reemplazo
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        trabajo = detection.station.detection_jobs.create(
            tipo="video_anotado", total=1
        )
        trabajo.detections.add(detection)
        estado = "generando"
        # Detonante (mismo principio que Reintentar): sin trabajador
        # vivo, el clic arranca uno local que muere con la cola vacía.
        if not _hay_trabajador_vivo():
            _arrancar_trabajador()
    return JsonResponse({"estado": estado})


@project_member_required()
def video_anotado_estado(request, pk, station_pk, detection_id):
    """Sondeo del frontend: generando | listo | error | ninguno."""
    from django.http import JsonResponse  # noqa: E402

    _, detection = _video_anotado_o_404(request, pk, station_pk, detection_id)
    ruta = _ruta_video_anotado(detection)
    trabajo = _trabajo_video_anotado(detection)
    if trabajo and trabajo.estado == "hecho" and os.path.exists(ruta):
        return JsonResponse({
            "estado": "listo",
            "url": reverse(
                "core:ver-video-anotado",
                kwargs={"pk": pk, "station_pk": station_pk, "detection_id": detection.pk},
            ),
            "url_descarga": reverse(
                "core:descargar-video-anotado",
                kwargs={"pk": pk, "station_pk": station_pk, "detection_id": detection.pk},
            ),
        })
    if trabajo and trabajo.estado in ("pendiente", "procesando"):
        return JsonResponse({"estado": "generando"})
    if trabajo and trabajo.estado == "error":
        return JsonResponse({"estado": "error", "error": trabajo.error})
    return JsonResponse({"estado": "ninguno"})


@project_member_required()
def video_anotado_archivo(request, pk, station_pk, detection_id, descargar=False):
    """Sirve la copia anotada: en línea (reproductor) o como descarga
    con el new_filename convencional (el nombre del servidor no cambia).

    Nota: se lee a bytes y se responde con HttpResponse — la copia es
    temporal y de un usuario a la vez; el streaming fino es asunto de
    la Etapa 2 (y evita handles abiertos bajo Windows).
    """
    _, detection = _video_anotado_o_404(request, pk, station_pk, detection_id)
    ruta = _ruta_video_anotado(detection)
    trabajo = _trabajo_video_anotado(detection)
    if not (trabajo and trabajo.estado == "hecho" and os.path.exists(ruta)):
        return HttpResponse("El video anotado no está disponible", status=404)
    with open(ruta, "rb") as copia:
        contenido = copia.read()
    respuesta = HttpResponse(contenido, content_type="video/mp4")
    if descargar:
        respuesta["Content-Disposition"] = (
            'attachment; filename="' + _nombre_descarga_video(detection) + '"'
        )
    return respuesta


@project_member_required()
@require_POST
def video_anotado_descartar(request, pk, station_pk, detection_id):
    """Al cerrar el modal: la copia se elimina y el trabajo con ella
    (el original jamás se tocó)."""
    from django.http import JsonResponse  # noqa: E402

    _, detection = _video_anotado_o_404(request, pk, station_pk, detection_id)
    ruta = _ruta_video_anotado(detection)
    if os.path.exists(ruta):
        os.remove(ruta)
    trabajo = _trabajo_video_anotado(detection)
    if trabajo:
        trabajo.delete()
    return JsonResponse({"descartado": True})


@csrf_exempt
@require_POST
def trabajador_video_anotado(request):
    """Entrega del trabajador: la copia renderizada ya está en el disco
    (misma máquina, Etapa 1) — se valida que sea la ruta esperada y se
    cierra el trabajo. Etapa 2: el trabajador subirá el archivo."""
    if not _trabajador_autorizado(request):
        return JsonResponse({"detalle": "token de trabajador inválido"}, status=403)

    cuerpo = json.loads(request.body or b"{}")
    trabajo = DetectionJob.objects.filter(
        pk=cuerpo.get("job_id"), tipo="video_anotado"
    ).first()
    if trabajo is None:
        return JsonResponse({"detalle": "trabajo no encontrado"}, status=404)

    if not cuerpo.get("ok"):
        trabajo.estado = "error"
        trabajo.error = (cuerpo.get("error") or "fallo del trabajador")[:500]
        trabajo.save()
        return JsonResponse({"ok": False})

    deteccion = trabajo.detections.first()
    esperada = _ruta_video_anotado(deteccion) if deteccion else ""
    recibida = cuerpo.get("ruta", "")
    if not esperada or recibida != esperada or not os.path.exists(recibida):
        trabajo.estado = "error"
        trabajo.error = "la copia no llegó al servidor"
        trabajo.save()
        return JsonResponse({"detalle": "ruta inesperada"}, status=400)

    trabajo.estado = "hecho"
    trabajo.error = ""
    trabajo.finished_at = timezone.now()
    trabajo.save()
    return JsonResponse({"ok": True})


@csrf_exempt
@require_POST
def trabajador_registro(request):
    """Entrega INCREMENTAL del trabajador (resiliencia, propuesta de Enil).

    Un registro a la vez: ok=true con sus predicciones, u ok=false con
    el motivo del fallo (queda en job.fallos para "N sin procesar").
    El trabajo NO se cierra aquí; el cierre sigue siendo trabajador_resultados.
    """
    if not _trabajador_autorizado(request):
        return JsonResponse({"detalle": "token de trabajador inválido"}, status=403)
    cache.set("trabajador_latido", timezone.now(), None)

    cuerpo, respuesta_error = _json_body(request)
    if respuesta_error:
        return respuesta_error

    trabajo = DetectionJob.objects.filter(pk=cuerpo.get("job_id")).first()
    if trabajo is None:
        return JsonResponse({"detalle": "trabajo no encontrado"}, status=404)
    if trabajo.estado == "hecho":
        return JsonResponse({"detalle": "trabajo ya cerrado"}, status=409)

    deteccion = trabajo.detections.filter(pk=cuerpo.get("detection_id")).first()
    if deteccion is None:
        return JsonResponse({"detalle": "registro no pertenece al trabajo"}, status=400)

    if cuerpo.get("ok", True):
        resultados = cuerpo.get("resultados", [])
        if not isinstance(resultados, list):
            return JsonResponse({"detalle": "resultados debe ser lista"}, status=400)
        # el contrato masivo lleva detection_id en cada resultado; aquí el
        # registro ya se validó arriba y se inyecta a cada item
        resultados = [dict(item, detection_id=deteccion.pk)
                      for item in resultados if isinstance(item, dict)]
        creadas, respuesta_error = _registrar_predicciones(trabajo, resultados)
        if respuesta_error:
            return respuesta_error
        # un registro que falló y luego entrega: recuperado, su fallo se va
        if trabajo.fallos:
            trabajo.fallos = [f for f in trabajo.fallos
                              if f.get("detection_id") != deteccion.pk]
            trabajo.save(update_fields=["fallos"])
        return JsonResponse({"detalle": "ok", "predicciones": creadas})

    # fallo reportado: se salta, queda anotado y consume un intento
    # (tope 2: agotado = "IA no pudo", etiquetado manual)
    deteccion.intentos_ia = F("intentos_ia") + 1
    deteccion.save(update_fields=["intentos_ia"])
    deteccion.refresh_from_db(fields=["intentos_ia"])
    fallos = [f for f in trabajo.fallos if f.get("detection_id") != deteccion.pk]
    fallos.append({
        "detection_id": deteccion.pk,
        "error": str(cuerpo.get("error", ""))[:300],
    })
    trabajo.fallos = fallos
    trabajo.save(update_fields=["fallos"])
    return JsonResponse({"detalle": "fallo registrado"})


def _render_cola(request, station):
    return render(
        request,
        "core/stations/_cola_ia.html",
        {
            "station": station,
            "trap_project": station.project,
            "project": getattr(request, "project", None),
            **_contexto_cola(station),
        },
    )


def _hay_trabajador_vivo():
    """True si algún trabajador dio señales de vida hace <20 s (su
    consulta periódica sirve de latido)."""
    latido = cache.get("trabajador_latido")
    return latido is not None and (timezone.now() - latido).total_seconds() < 20


def _arrancar_trabajador():
    """Arranca un trabajador local (Reintentar detonante, Enil 2026-10-30).

    Proceso aparte con el env Yolov, bitácora en logs/trabajador.log,
    modo --auto: procesa lo pendiente y muere solo cuando la cola vacía.
    Si ya hay uno vivo (latido reciente) no hace nada — y si dos llegan
    a correrse a la vez, el candado de fila del claim evita doble trabajo.
    """
    import subprocess
    from django.conf import settings as _settings

    if not getattr(_settings, "WORKER_TOKEN", ""):
        return False
    ruta_python = getattr(_settings, "RUTA_PYTHON_TRABAJADOR", "")
    if not ruta_python or not os.path.exists(ruta_python):
        return False
    os.makedirs("logs", exist_ok=True)
    try:
        with open("logs/trabajador.log", "ab") as bitacora:
            subprocess.Popen(
                [ruta_python, "-u", "scripts/trabajador.py",
                 "--token", _settings.WORKER_TOKEN, "--auto"],
                stdout=bitacora, stderr=subprocess.STDOUT,
                cwd=os.path.dirname(os.path.abspath("manage.py")),
                creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
            )
        return True
    except OSError:
        return False


@project_member_required()
@require_POST
def cola_reintentar(request, pk, station_pk):
    """Reintento total (resiliencia, Enil): errores, trabajos colgados en
    procesando Y trabajos hechos con fallos sin resolver vuelven a la
    cola; solo se re-analizan registros sin predicción (los hechos se
    saltan solos al reclamar el trabajo)."""
    station = _estacion_con_acceso(request, pk, station_pk)
    detecciones = station.detection_jobs.exclude(tipo="video_anotado")
    (detecciones.filter(estado__in=["error", "procesando"])
     | detecciones.exclude(fallos=[])).update(
        estado="pendiente", error="", fallos=[], started_at=None, finished_at=None
    )
    # Detonante (Enil): sin trabajador vivo, el clic lo arranca — un solo
    # clic y de ahí todo solo; muere al vaciarse la cola
    if not _hay_trabajador_vivo():
        _arrancar_trabajador()

    if request.headers.get("HX-Request"):
        return _render_cola(request, station)
    return redirect("core:station-detail", pk=pk, station_pk=station_pk)


@project_member_required()
def station_records_json(request, pk, station_pk):
    """Página de registros en JSON para el modal de pantalla completa (F2.5 D).

    Misma fuente de verdad que la galería: el mismo queryset y paginador;
    el modal lee de aquí y nunca inventa estado.
    """
    station = _estacion_con_acceso(request, pk, station_pk)
    estado = request.GET.get("estado", "todos")
    queryset = _detections_con_sugerencia(station)
    if estado == "pendientes":
        queryset = queryset.filter(is_validated=False)
    elif estado == "validados":
        queryset = queryset.filter(is_validated=True)
    paginator = Paginator(queryset, 12)
    page = paginator.get_page(request.GET.get("page") or "1")

    registros = [
        {
            "id": d.pk,
            "url": d.image.url if d.image else None,
            "video": d.es_video,
            "filename": d.original_filename or "",
            "label_id": str(d.label_id) if d.label_id else "none",
            "label": (
                d.label.display_common_name if d.label
                else (d.label_ia or None)
            ),
            "validado": d.is_validated,
            "sugerencia": (
                {"label": s.label, "confianza": s.confidence}
                if (s := d.sugerencia_ia) is not None else None
            ),
        }
        for d in page.object_list
    ]
    return JsonResponse({
        "page": page.number,
        "num_pages": paginator.num_pages,
        "count": paginator.count,
        "start_index": page.start_index(),
        "registros": registros,
    })


# --- B1 (acta T4 2026-11-28): capas GeoJSON sobre el mapa del proyecto -------

from .forms import CapaMapaForm  # noqa: E402
from .models import CapaMapa, clean_name  # noqa: E402


def _render_capas(request, trap, form=None, editando_pk=None):
    """Cuerpo del modal de capas: formulario + lista (patrón cortes)."""
    return render(
        request,
        "core/projects/_capas_cuerpo.html",
        {
            "trap_project": trap,
            "capas": trap.capas_mapa.all(),
            "form": form or CapaMapaForm(),
            "editando_pk": editando_pk,
        },
    )


def _respuesta_capas(request, trap, form=None, editando_pk=None):
    respuesta = _render_capas(request, trap, form, editando_pk)
    respuesta["HX-Trigger"] = "capas:changed"
    return respuesta


@project_member_required()
def capas_cuerpo(request, pk):
    """GET: cuerpo del modal (lo carga el shown.bs.modal, patrón cortes)."""
    trap = _trap_project_con_acceso(request, pk)
    return _render_capas(request, trap)


@project_member_required()
def capas_chips(request, pk):
    """GET: los chips bajo el encabezado del mapa (refresh por evento)."""
    trap = _trap_project_con_acceso(request, pk)
    return render(
        request,
        "core/projects/_capas_chips.html",
        {"trap_project": trap, "capas": trap.capas_mapa.all()},
    )


@project_member_required()
def capa_crear(request, pk):
    """POST: alta de capa con validación real y color de la paleta."""
    trap = _trap_project_con_acceso(request, pk)
    form = CapaMapaForm(data=request.POST, files=request.FILES)
    if form.is_valid():
        capa = CapaMapa.objects.create(
            trap_project=trap,
            nombre=form.cleaned_data["nombre"],
            archivo=form.cleaned_data["archivo"],
            color=CapaMapa.siguiente_color(trap),
        )
        return _respuesta_capas(request, trap)
    return _render_capas(request, trap, form=form)


@project_member_required()
def capa_editar(request, pk, capa_pk):
    """POST: renombrar y, si trae archivo, reemplazarlo (patrón hero)."""
    trap = _trap_project_con_acceso(request, pk)
    capa = get_object_or_404(CapaMapa, pk=capa_pk, trap_project=trap)
    form = CapaMapaForm(data=request.POST, files=request.FILES, requiere_archivo=False)
    if form.is_valid():
        capa.nombre = form.cleaned_data["nombre"]
        if form.cleaned_data.get("archivo"):
            # El archivo viejo sale del disco: la capa tiene uno solo.
            capa.archivo.delete(save=False)
            capa.archivo = form.cleaned_data["archivo"]
        capa.save()
        return _respuesta_capas(request, trap)
    return _render_capas(request, trap, form=form, editando_pk=capa_pk)


@project_member_required()
def capa_borrar(request, pk, capa_pk):
    """POST: capa fuera (archivo + fila), con confirmación previa."""
    trap = _trap_project_con_acceso(request, pk)
    capa = get_object_or_404(CapaMapa, pk=capa_pk, trap_project=trap)
    capa.archivo.delete(save=False)
    capa.delete()
    return _respuesta_capas(request, trap)


@project_member_required()
def capa_toggle(request, pk, capa_pk):
    """POST: el ojito — mostrar/ocultar en el mapa (persistente)."""
    trap = _trap_project_con_acceso(request, pk)
    capa = get_object_or_404(CapaMapa, pk=capa_pk, trap_project=trap)
    capa.visible = not capa.visible
    capa.save(update_fields=["visible"])
    return _respuesta_capas(request, trap)


@project_member_required()
def capa_dibujar(request, pk):
    """A: guardar una zona DIBUJADA en el mapa como capa.

    El polígono llega como GeoJSON en el cuerpo; se guarda como archivo de
    capa vía ContentFile (misma única puerta que las subidas: CapaMapa +
    color de paleta). Una zona dibujada es una capa que nació del mouse.
    """
    import json as _json
    from django.core.files.base import ContentFile

    trap = _trap_project_con_acceso(request, pk)
    try:
        datos = _json.loads(request.body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return JsonResponse({"error": "Cuerpo no válido"}, status=400)

    nombre = (datos.get("nombre") or "").strip()[:150]
    geometria = datos.get("geojson")
    if not nombre:
        return JsonResponse({"error": "La zona necesita un nombre"}, status=400)
    tipo = geometria.get("type") if isinstance(geometria, dict) else None
    if tipo not in ("Polygon", "MultiPolygon") or "coordinates" not in geometria:
        return JsonResponse(
            {"error": "La geometría dibujada no es un polígono válido"}, status=400
        )

    contenido = _json.dumps(
        {
            "type": "FeatureCollection",
            "features": [
                {"type": "Feature", "properties": {"nombre": nombre}, "geometry": geometria}
            ],
        }
    )
    capa = CapaMapa(
        trap_project=trap,
        nombre=nombre,
        color=CapaMapa.siguiente_color(trap),
    )
    capa.archivo.save(
        f"zona_{clean_name(nombre)}.geojson",
        ContentFile(contenido.encode("utf-8")),
        save=True,
    )
    return JsonResponse({"detalle": "ok", "id": capa.pk, "nombre": capa.nombre})
