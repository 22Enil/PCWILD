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
]
