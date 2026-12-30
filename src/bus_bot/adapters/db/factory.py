from bus_bot.adapters.db.sqlite import SqliteDatabase
from bus_bot.config.settings import Settings
from bus_bot.ports.database import Database


def build_database(settings: Settings) -> Database:
    if settings.db_backend == "mongodb":
        from bus_bot.adapters.db.mongodb import MongoDatabase

        return MongoDatabase(settings.mongodb_url, settings.mongodb_database)
    return SqliteDatabase(
        settings.database_path,
        timezone=settings.timezone,
        auto_migrate=settings.auto_migrate,
    )
