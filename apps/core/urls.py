from django.urls import path

from . import views
from .views import HomeView

app_name = "core"

urlpatterns = [
    path("", HomeView.as_view(), name="home"),
    path("theme.css", views.project_css, name="project-css"),
    path("proyectos/", views.TrapProjectListView.as_view(), name="project-list"),
    path(
        "proyectos/crear/<int:step>/",
        views.TrapProjectWizardView.as_view(),
        name="project-create-step",
    ),
    path(
        "proyectos/<int:pk>/",
        views.TrapProjectDetailView.as_view(),
        name="project-detail",
    ),
    path(
        "proyectos/<int:pk>/estaciones/crear/",
        views.station_create,
        name="station-create",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/borrar/",
        views.station_delete,
        name="station-delete",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/",
        views.StationDetailView.as_view(),
        name="station-detail",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/subir/",
        views.detection_upload,
        name="detection-upload",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/etiquetas/agregar/",
        views.add_project_label,
        name="add-project-label",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/registros/<int:detection_id>/etiquetar/",
        views.assign_detection_label,
        name="assign-label",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/registros/<int:detection_id>/fuente-fecha/",
        views.cambiar_fuente_fecha,
        name="cambiar-fuente-fecha",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/registros/etiquetar-lote/",
        views.bulk_assign_label,
        name="bulk-assign-label",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/registros.json",
        views.station_records_json,
        name="station-records-json",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cortes/crear/",
        views.corte_create,
        name="corte-create",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cortes/<int:corte_pk>/editar/",
        views.corte_edit,
        name="corte-edit",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cortes/<int:corte_pk>/borrar/",
        views.corte_delete,
        name="corte-delete",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cortes/<int:corte_pk>/offset/",
        views.corte_offset,
        name="corte-offset",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cortes/<int:corte_pk>/fuente/",
        views.corte_fuente,
        name="corte-fuente",
    ),
    path(
        "api/trabajador/siguiente-trabajo/",
        views.trabajador_siguiente_trabajo,
        name="api-trabajador-siguiente",
    ),
    path(
        "api/trabajador/resultados/",
        views.trabajador_resultados,
        name="api-trabajador-resultados",
    ),
    path(
        "proyectos/<int:pk>/estaciones/<int:station_pk>/cola/reintentar/",
        views.cola_reintentar,
        name="cola-reintentar",
    ),
    path(
        "proyectos/<int:pk>/estaciones.json",
        views.stations_json,
        name="stations-json",
    ),
]
