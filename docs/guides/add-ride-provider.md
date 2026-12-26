# Add a ride provider

The task: replace or extend the ride search adapter behind the `RideProvider`
port without changing use cases or Telegram handlers.

## Steps

1. Add an adapter under `src/bus_bot/adapters/providers/` that satisfies
   `RideProvider` from `src/bus_bot/ports/provider.py`. The minimal shape is:

   ```python
   from datetime import date, time

   from bus_bot.domain.models import Ride


   class MyRideProvider:
       @property
       def domain(self) -> str:
           return "example"

       async def search(self, city_from: str, city_to: str, travel_date: date) -> list[Ride]:
           return []

       async def get_free_seats(
           self,
           city_from: str,
           city_to: str,
           travel_date: date,
           departure_time: time,
       ) -> int | None:
           return None

       def build_ticket_url(self, city_from: str, city_to: str, travel_date: date) -> str:
           return "https://example.com"

       async def close(self) -> None:
           return None
   ```

   Raise `InvalidInputError` for unknown city pairs and `ProviderUnavailableError`
   or `InvalidRideDataError` from `src/bus_bot/domain/errors.py` when the
   upstream response cannot be used. `build_ticket_url` must return the public
   page for the route and date.

2. Wire it into `build_container` in `src/bus_bot/bootstrap.py`. The container
   constructs `RouteByRideProvider` today; replace that construction or select
   the adapter from settings. Use cases accept the `RideProvider` protocol, so
   the search and tracking logic does not change. Add settings to
   `src/bus_bot/config/settings.py` if the new adapter needs configuration, and
   document them in the [configuration reference](../reference/configuration.md).

3. Add adapter tests under `tests/` using a local aiohttp test server, following
   `tests/integration/test_provider.py` and `tests/unit/test_atlas_client.py`.
   Cover a successful search, a malformed payload, a timeout or HTTP error, and
   a fallback if the adapter has more than one base URL.

4. Run the checks:

   ```bash
   uv run pytest tests/integration/test_provider.py tests/integration/test_search.py
   uv run mypy src
   uv run ruff check src tests
   ```

## Check

[`/find`](../reference/telegram.md#find) still renders rides, search history is
stored, and the track job can match a departure time through
`get_free_seats`. Learn the concepts in
[Ride search](../learn/ride-search.md#ride-provider) and
[Tracking and reminders](../learn/tracking-and-reminders.md#track-job) before
changing provider behavior.
