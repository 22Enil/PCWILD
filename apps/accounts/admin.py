from django.contrib import admin

from .models import LoginAttempt, Profile, UserType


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
