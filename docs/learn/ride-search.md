# Ride search

A user wants to know whether a minibus is available for a date, with the price
and free seats, without opening the Atlasbus website and choosing the same
filters again. Ride search turns that question into a provider request and
renders the result as a Telegram screen.

## Ride

A **Ride** is one search result returned by a ride provider. The domain entity
in `src/bus_bot/domain/models.py` holds:

- departure and arrival times, price, number of free seats, and the vehicle name;
- optional driver name and stop lists;
- provider status text, `ride_id`, and `operator_id`.

A missing departure time is a valid part of a provider payload, but a ride
without a parseable departure or arrival time is skipped. A missing price and a
missing seat count become zero.

## Ride provider

A **Ride provider** is an external source of ride results. The `RideProvider`
port in `src/bus_bot/ports/provider.py` defines five members: `domain`, `search`,
`get_free_seats`, `build_ticket_url`, and `close`.

The default adapter is `RouteByRideProvider` in
`src/bus_bot/adapters/providers/routeby.py`. It requests `GET /api/search` with
`from_id`, `to_id`, `date`, and `passengers=1`. The request goes to
[ROUTEBY_BASE_URL](../reference/configuration.md#routeby_base_url) first and then
to each domain in [ROUTEBY_FALLBACK_URLS](../reference/configuration.md#routeby_fallback_urls)
in order until one returns a JSON object with a `rides` list. The domain that
answered becomes the active domain used by `build_ticket_url`. Both settings are
read at startup; the timeout is
[REQUEST_TIMEOUT_SECONDS](../reference/configuration.md#request_timeout_seconds).

Provider calls emit `provider.request` and `provider.response` log events, and
failed attempts emit `provider.http_error`, `provider.request_failed`, or
`provider.invalid_payload`. Unknown cities and equal origin and destination raise
`InvalidInputError`; an unavailable provider raises `ProviderUnavailableError`.

## Cities

The bot knows four cities in `src/bus_bot/domain/cities.py`:

- Шумилино (`c621986`)
- Витебск (`c620127`)
- Минск (`c625144`)
- Лепель (`c625743`)

The city list is static. A route is a pair of different cities from this list.

## Search rules

`SearchRidesUseCase` rejects a travel date more than 29 days in the future without
calling the provider; the UI shows the no-buses response for that case. A normal
search asks the provider for the route and date, then stores the search in
[search_history](../reference/data-model.md#search_history) only when at least one
ride is returned.

The results screen shows each ride's times, price, free seats, and stops, plus a
ticket link built by the provider. The user can open the provider site or save
the route as a [Favorite route](#favorite-route). The
[`/find`](../reference/telegram.md#find) command and the search menu button open
the date picker; the calendar includes recent searches.

## Natural-language search

An active user can type a route in one message instead of using the menus.
`parse_route_query` in `src/bus_bot/drivers/telegram/nl.py` recognizes a message
that contains exactly two known city names and takes their order as origin and
destination. Examples:

```text
Витебск Минск завтра
Минск Витебск 15.01
Шумилино Минск 2027-01-05
```

Dates may be `сегодня`, `завтра`, `послезавтра`, an ISO date
`YYYY-MM-DD`, or a dotted date `D.M` or `D.M.YYYY`. A dotted date without a year
that falls before today is moved to the next year. If the message names two
cities without a date, the bot asks for a date with the calendar. A message that
does not match the parser receives the ordinary-text fallback message.

## Search history

A **Search history** entry is one route and date that returned rides, stored in
[search_history](../reference/data-model.md#search_history). Repeated searches
increase `use_count` and update `last_used_at`. The date picker shows the three
most recent entries, and older entries are trimmed to keep ten stored per user.
Cleaning runs when the search screen is opened.

## Favorite route

A **Favorite route** is a saved route pair stored in
[favorite_routes](../reference/data-model.md#favorite_routes). A user adds a
favourite from a search result or the favourites screen. Favourites appear as
quick-pick buttons when choosing a route for search or tracking. The data model
has an optional `label` column; the current UI stores no label. Removing a
favourite deletes the row.
