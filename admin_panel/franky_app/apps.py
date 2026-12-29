from django.apps import AppConfig


class FrankyAppConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "franky_app"
    verbose_name = "Franky"
    dpy_package = "franky_app.package"
