from django.apps import AppConfig


class AnticheatAppConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "anticheat_app"
    verbose_name = "Cheating"

    def ready(self) -> None:
        # the Suspicions page belongs to the panel itself; without it the cases still sit in their own admin list
        try:
            from admin_panel.suspicions import register_source
        except ImportError:
            return
        from .source import open_cases

        register_source("anticheat", open_cases)
