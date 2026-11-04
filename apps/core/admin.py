from django.contrib import admin

from .models import (
    Camera,
    ClassroomSession,
    Detection,
    GlobalLabel,
    Label,
    LabelGroup,
    LandingPage,
    PageSection,
    ProjectMembership,
    Projects,
    Station,
    TrapProject,
    TrapProjectAccess,
)


@admin.register(Projects)
class ProjectsAdmin(admin.ModelAdmin):
    list_display = ("name", "slug", "domain", "theme", "is_active")
    search_fields = ("name", "domain")
    prepopulated_fields = {"slug": ("name",)}


@admin.register(ProjectMembership)
class ProjectMembershipAdmin(admin.ModelAdmin):
    list_display = ("user", "project", "role", "created_at")
    list_filter = ("role",)


@admin.register(TrapProject)
class TrapProjectAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "created_by", "project_type", "created_at")
    list_filter = ("project", "project_type")
    search_fields = ("name",)


@admin.register(TrapProjectAccess)
class TrapProjectAccessAdmin(admin.ModelAdmin):
    list_display = ("user", "trap_project", "role")


@admin.register(LandingPage)
class LandingPageAdmin(admin.ModelAdmin):
    list_display = ("project",)


@admin.register(PageSection)
class PageSectionAdmin(admin.ModelAdmin):
    list_display = ("project", "title", "section_type", "display_order", "is_active")
    list_filter = ("project", "section_type")


@admin.register(Station)
class StationAdmin(admin.ModelAdmin):
    list_display = ("name", "project", "latitude", "longitude", "is_active")
    search_fields = ("name",)


@admin.register(Camera)
class CameraAdmin(admin.ModelAdmin):
    list_display = ("name", "station", "brand", "is_active")


@admin.register(GlobalLabel)
class GlobalLabelAdmin(admin.ModelAdmin):
    list_display = ("common_name", "scientific_name", "orden", "familia", "genero")
    search_fields = ("common_name", "scientific_name", "orden", "familia", "genero")


@admin.register(LabelGroup)
class LabelGroupAdmin(admin.ModelAdmin):
    list_display = ("name", "project")


@admin.register(Label)
class LabelAdmin(admin.ModelAdmin):
    list_display = ("common_name", "scientific_name", "group")
    search_fields = ("common_name",)


@admin.register(Detection)
class DetectionAdmin(admin.ModelAdmin):
    list_display = (
        "id",
        "station",
        "label_ia",
        "confidence",
        "label",
        "is_validated",
        "created_at",
    )
    list_filter = ("station__project", "is_validated")


@admin.register(ClassroomSession)
class ClassroomSessionAdmin(admin.ModelAdmin):
    list_display = ("teacher", "token", "is_active")
