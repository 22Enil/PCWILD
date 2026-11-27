from django.contrib import admin, messages

from .models import LoginAttempt, Profile, SolicitudRegistro, UserType

# El veredicto en /admin es la vía MÍNIMA de la P1; el panel del owner con
# HTMX es la P2 (acta T4 2026-11-26).


@admin.register(UserType)
class UserTypeAdmin(admin.ModelAdmin):
    list_display = ("nombre",)


@admin.register(Profile)
class ProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "institucion")
    search_fields = ("user__username",)


@admin.register(LoginAttempt)
class LoginAttemptAdmin(admin.ModelAdmin):
    list_display = ("username_key", "failed_attempts", "lockout_until", "last_ip")
    search_fields = ("username_key",)


@admin.register(SolicitudRegistro)
class SolicitudRegistroAdmin(admin.ModelAdmin):
    # El registro es un DOCUMENTO: se consulta, no se edita a mano. El
    # veredicto (membresía + activación + correo) SOLO se emite con las
    # Acciones — editar "estado" a mano deja la solicitud aprobada SIN
    # membresía (lección de la prueba real de Enil con 1prueba, 2026-11-27).
    readonly_fields = (
        "user",
        "project",
        "institucion",
        "texto_intencion",
        "estado",
        "created_at",
        "veredicto_en",
    )
    list_display = ("user", "project", "institucion", "estado", "created_at", "veredicto_en")
    list_filter = ("estado", "project")
    search_fields = ("user__username", "user__email", "institucion")
    actions = ("aprobar_solicitudes", "rechazar_solicitudes", "reabrir_solicitudes")

    @admin.action(description="Aprobar solicitudes seleccionadas")
    def aprobar_solicitudes(self, request, queryset):
        aprobadas = 0
        for solicitud in queryset.filter(estado=SolicitudRegistro.ESTADO_PENDIENTE):
            solicitud.aprobar()
            aprobadas += 1
        if aprobadas:
            self.message_user(
                request,
                f"{aprobadas} solicitud(es) aprobada(s): membresía creada, cuenta activada y correo de veredicto enviado.",
                messages.SUCCESS,
            )
        else:
            self.message_user(request, "Ninguna solicitud pendiente en la selección.", messages.WARNING)

    @admin.action(description="Rechazar solicitudes seleccionadas")
    def rechazar_solicitudes(self, request, queryset):
        rechazadas = 0
        for solicitud in queryset.filter(estado=SolicitudRegistro.ESTADO_PENDIENTE):
            solicitud.rechazar()
            rechazadas += 1
        if rechazadas:
            self.message_user(
                request,
                f"{rechazadas} solicitud(es) rechazada(s): correo de veredicto enviado.",
                messages.SUCCESS,
            )
        else:
            self.message_user(request, "Ninguna solicitud pendiente en la selección.", messages.WARNING)

    @admin.action(description="Reabrir solicitudes (volver a pendiente, retirando la membresía)")
    def reabrir_solicitudes(self, request, queryset):
        reabiertas = 0
        for solicitud in queryset.exclude(estado=SolicitudRegistro.ESTADO_PENDIENTE):
            solicitud.reabrir()
            reabiertas += 1
        if reabiertas:
            self.message_user(
                request,
                f"{reabiertas} solicitud(es) reabierta(s): sin membresía y pendientes de nuevo.",
                messages.SUCCESS,
            )
        else:
            self.message_user(request, "Ninguna solicitud con veredicto en la selección.", messages.WARNING)
