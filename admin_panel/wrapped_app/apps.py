from django.apps import AppConfig


class WrappedAppConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "wrapped_app"
    verbose_name = "Wrapped"
    dpy_package = "wrapped_app.package"
    url_prefix = "wrapped/"
