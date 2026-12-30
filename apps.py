from django.apps import AppConfig


class CmnsdConfig(AppConfig):
    name = 'cmnsd'

    def ready(self):
        from cmnsd import checks  # noqa: F401 - registers system checks
        from cmnsd import login_throttle  # noqa: F401 - counts failed sign-ins (signals)
        from django.db.backends.signals import connection_created
        from cmnsd.models.search import register_sqlite_fold
        connection_created.connect(register_sqlite_fold)   # CMNSD_FOLD(): accent-free search on SQLite
