# Add a Telegram flow

The task: add a Telegram screen, button, or callback to the bot.

## Steps

1. Define callback data in `src/bus_bot/drivers/telegram/callbacks.py` if the
   flow needs a new button prefix. Each class subclasses `CallbackData` and has
   a unique `prefix`, for example `MenuCB` has prefix `menu`.

2. Add or edit a router in `src/bus_bot/drivers/telegram/routers/`. A router
   starts with a `Router(name="...")`, guards active users with
   `AllowedUserFilter()` or `ensure_active_callback(...)`, and guards admin
   callbacks with `ensure_admin_callback(...)`. Handlers receive the `Container`
   from the dispatcher and call use cases on it, for example:

   ```python
   from aiogram import Router
   from aiogram.types import CallbackQuery

   from bus_bot.bootstrap import Container
   from bus_bot.drivers.telegram.callbacks import MenuCB
   from bus_bot.drivers.telegram.screen import show_screen

   router = Router(name="example")


   @router.callback_query(MenuCB.filter())
   async def example_callback(callback: CallbackQuery, callback_data: MenuCB, container: Container) -> None:
       await callback.answer()
       await show_screen(callback, container, "Example")
   ```

   Use `show_screen`, `Screen`, or `show_state_screen` instead of raw
   `message.answer` for navigation screens. They edit the previous screen in
   place, replace it when editing fails, and remember the screen in FSM state.
   Build keyboards in `keyboards.py` and user-facing text in `texts.py`; add FSM
   states in `states.py` when the flow waits for user input.

3. Register the router in `build_root_router()` in
   `src/bus_bot/drivers/telegram/router.py`. Order matters: specific routers run
   before the catch-all `fallback` router, which must stay last.

4. Add a Telegram flow test in `tests/integration/test_telegram_flows.py`. These
   tests use aiogram 3.34's `aiogram.test` toolkit with a real dispatcher, real
   filters and FSM, and a fake in-memory Telegram client. Run:

   ```bash
   uv run pytest tests/integration/test_telegram_flows.py
   uv run mypy src
   ```

5. If the flow introduces a new use case, keep it in `use_cases/` with no
   aiogram imports and wire it into `Container` in `bootstrap.py`. Update the
   [data model reference](../reference/data-model.md) if it adds persistence.

## Check

The new screen opens from its entry point, callbacks update the same message,
and the Telegram flow test passes. Existing navigation still reaches
[`/menu`](../reference/telegram.md#menu) and the admin panel; see
[Architecture](../learn/architecture.md#layers) and
[Admin and feedback](../learn/admin.md#admin-panel) for the surrounding
concepts. Add a [Telegram commands](../reference/telegram.md) entry only when the
flow adds a new command.
