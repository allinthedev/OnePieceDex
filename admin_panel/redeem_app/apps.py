from django.apps import AppConfig


class RedeemAppConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "redeem_app"
    verbose_name = "Redeem codes"
    dpy_package = "redeem_app.package"
