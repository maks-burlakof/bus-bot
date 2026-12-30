from __future__ import annotations

from aiogram import Router

from bus_bot.drivers.telegram.routers import (
    access,
    admin,
    autobook,
    calendar,
    cities,
    confirm,
    fallback,
    menu,
    notify,
    search,
    settings,
    start,
    tickets,
    track,
)


def build_root_router() -> Router:
    root = Router(name="root")
    root.include_router(access.router)
    root.include_router(menu.router)
    root.include_router(start.router)
    root.include_router(calendar.router)
    root.include_router(cities.router)
    root.include_router(notify.router)
    root.include_router(track.router)
    root.include_router(search.router)
    root.include_router(tickets.router)
    root.include_router(admin.router)
    root.include_router(autobook.router)
    root.include_router(settings.router)
    root.include_router(confirm.router)
    root.include_router(fallback.router)
    return root
