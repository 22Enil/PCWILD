from urllib.parse import unquote

from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import path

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
        "pais",
        "ciudad",
        "institucion",
        "direccion_institucion",
        "codigo_postal",
        "texto_intencion",
        "estado",
        "created_at",
        "veredicto_en",
    )
    list_display = ("user", "project", "institucion", "ciudad", "estado", "created_at", "veredicto_en")
    list_filter = ("estado", "project")
    search_fields = ("user__username", "user__email", "institucion")
    actions = ("aprobar_solicitudes", "rechazar_solicitudes", "reabrir_solicitudes")

    # -- Botones de veredicto en el DETALLE (misma única puerta) ----------

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<path:object_id>/aprobar/",
                self.admin_site.admin_view(self.aprobar_vista),
                name="accounts_solicitudregistro_aprobar",
            ),
            path(
                "<path:object_id>/rechazar/",
                self.admin_site.admin_view(self.rechazar_vista),
                name="accounts_solicitudregistro_rechazar",
            ),
            path(
                "<path:object_id>/reabrir/",
                self.admin_site.admin_view(self.reabrir_vista),
                name="accounts_solicitudregistro_reabrir",
            ),
        ]
        return custom + urls

    def _desde_el_detalle(self, request, object_id, accion):
        """Ejecuta el veredicto pedido por el botón del detalle — la misma
        única puerta de las Acciones (métodos del modelo), nunca a mano."""
        solicitud = self.get_object(request, unquote(object_id))
        if solicitud is None:
            self.message_user(request, "La solicitud no existe.", messages.ERROR)
            return HttpResponseRedirect("../../../")

        if request.method != "POST":
            return HttpResponseRedirect("../")

        if (
            accion == "aprobar"
            and solicitud.estado == SolicitudRegistro.ESTADO_PENDIENTE
        ):
            solicitud.aprobar()
            self.message_user(
                request,
                "Solicitud aprobada: membresía creada, cuenta activada y correo de veredicto enviado.",
                messages.SUCCESS,
            )
        elif (
            accion == "rechazar"
            and solicitud.estado == SolicitudRegistro.ESTADO_PENDIENTE
        ):
            solicitud.rechazar()
            self.message_user(
                request,
                "Solicitud rechazada: correo de veredicto enviado.",
                messages.SUCCESS,
            )
        elif (
            accion == "reabrir"
            and solicitud.estado != SolicitudRegistro.ESTADO_PENDIENTE
        ):
            solicitud.reabrir()
            self.message_user(
                request,
                "Solicitud reabierta: sin membresía y pendiente de nuevo.",
                messages.SUCCESS,
            )
        else:
            self.message_user(
                request,
                "Esa acción no aplica al estado actual de la solicitud.",
                messages.WARNING,
            )
        return HttpResponseRedirect("../")

    def aprobar_vista(self, request, object_id):
        return self._desde_el_detalle(request, object_id, "aprobar")

    def rechazar_vista(self, request, object_id):
        return self._desde_el_detalle(request, object_id, "rechazar")

    def reabrir_vista(self, request, object_id):
        return self._desde_el_detalle(request, object_id, "reabrir")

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
