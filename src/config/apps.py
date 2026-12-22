from importlib import import_module

from django.contrib.admin import apps


class AdminConfig(apps.AdminConfig):
    def ready(self) -> None:
        super().ready()
        # Every app has registered by now, so this holds whatever the order of INSTALLED_APPS.
        import_module("config.admin")
