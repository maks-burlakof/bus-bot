# Auto-book

Auto-book books a seat on Atlasbus automatically when a tracked ride gets free seats.
The bot acts through the user's own Atlasbus account and pays on cash terms.
This document is the source of truth for the feature: the user flow, the Atlasbus API it relies on, the data model, configuration, and the pitfalls that matter when changing it.

The feature uses these terms from the repository [glossary](../GLOSSARY.md): **Atlas account**, **Passenger profile**, **Saved Atlas passenger**, **Auto-book permission**, **Auto-book limit**, **Tracked ride**, **Auto-book track**, **Auto-book order**.

## User flow

1. An admin grants **Auto-book permission** and sets the **Auto-book limit** for a user in the admin panel. The default limit is 10 active **Auto-book tracks**; the allowed maximum is 50.
2. In «🤖 Автобронирование» the user links an **Atlas account** and sets a **Passenger profile**.
   - Linking asks for a Belarusian phone number. The user requests the SMS code on `https://atlasbus.by/login` and sends the code to the bot. The bot verifies the code, checks the phone of the resulting account, and stores the encrypted refresh token.
   - The passenger step loads the **Saved Atlas passengers** from Atlasbus and shows them as buttons. The user can pick one or type `First Last`. The profile stores first and last name (up to 64 characters each).
3. On a **Tracked ride** the user enables auto-book (the 🤖 button). The bot checks: the track is active, the user has **Auto-book permission**, the **Auto-book limit** is not exceeded, the **Atlas account** is active, and the **Passenger profile** exists. If the account or profile is missing, the bot runs the setup flow and resumes enabling the track afterwards.
4. The track job runs every `TRACK_INTERVAL_SECONDS` (default 60 seconds). For each active **Auto-book track** it searches Atlasbus. When the departure appears with free seats, the bot sends the usual seats-available notification, with an added line that auto-book is enabled and the bot is trying to book a ticket.
5. `AutoBookTicketUseCase` books the **Auto-book order** (see [Booking flow](#booking-flow)). A progress message is sent immediately and edited in place every `AUTOBOOK_PROGRESS_INTERVAL_SECONDS` (default 15 seconds) with the elapsed time. After two minutes it adds a note that Atlasbus is taking longer than usual.
6. On success the progress message is replaced with the ticket details: route, date and time, pickup and discharge stops, passenger, price, ticket number, order number, and buttons «🚌 Открыть заказ» and «❌ Отменить бронь». The **Tracked ride** becomes `booked`.
7. On failure the progress message is replaced with the error description. When the seats-available notification was delivered, the **Tracked ride** becomes `found`, so it is not retried automatically; the user can add it again.
8. If the bot booked a ticket, the user can press «❌ Отменить бронь». `CancelAutoBookOrderUseCase` cancels the **Auto-book order** on Atlasbus and sets its local status to `cancelled`. The **Tracked ride** stays `booked`; cancelling the order does not reactivate tracking.

```mermaid
sequenceDiagram
  participant Job as Track job
  participant UC as AutoBookTicketUseCase
  participant Atlas as Atlasbus API
  participant TG as Telegram

  Job->>Atlas: GET /api/search
  Atlas-->>Job: rides with freeSeats > 0
  Job->>TG: seats available (+ auto-book note)
  Job->>UC: book track and ride
  UC->>Atlas: GET /api/rides/{id}/ride-info
  UC->>Atlas: GET /api/rides/{id}/book-params
  UC->>Atlas: GET /api/user/documents
  UC->>Atlas: POST /api/orders
  loop until ticket appears or timeout
    UC->>Atlas: POST /api/v2/orders/{id}/verify
    UC->>Atlas: GET /api/v2/orders/{id}
  end
  UC->>Atlas: POST /api/orders/{id}/confirm (cash)
  UC->>Atlas: POST /api/orders/{id}/updateStatus/waiting_confirmation
  UC->>Atlas: GET /api/v2/orders/{id}
  UC->>TG: success message with ticket details
```

## Atlasbus API

All requests go to `ATLAS_BASE_URL` (default `https://atlasbus.by`) except the Firebase token calls.
The client imitates the Atlasbus web app:

- `User-Agent` is a desktop Chrome user agent; the request carries `sec-ch-ua*`, `Sec-Fetch-Dest`, `Sec-Fetch-Mode`, `Sec-Fetch-Site`, `Origin`, `Referer`;
- `X-Application-Source: web`, `X-Application-Version: <ATLAS_APP_VERSION>` (default `2.72.0`), `X-SAAS-Partner-Id: atlas`;
- authenticated calls send the raw Firebase id token in `Authorization` (no `Bearer` prefix);
- `Referer` is `/login` for auth endpoints and `/` otherwise.

Keep `ATLAS_APP_VERSION` aligned with the Atlasbus web app. `ATLAS_APP_SALT` in `src/bus_bot/domain/constants.py` is part of the web auth signature; changing the version or endpoint contract can invalidate auth if the site changes its protocol.

### Endpoints used by auto-book

| Method | Path | Purpose | Payload / parameters |
|---|---|---|---|
| `POST` | `/api/auth` | Exchange the SMS code for an Atlasbus custom token | `{"smsToken": "<code>", "phoneNumber": "<digits>", "source": {"name": "direct", "referrer": ""}}` |
| `POST` | `https://identitytoolkit.googleapis.com/v1/accounts:signInWithCustomToken?key=<firebase_key>` | Exchange the custom token for Firebase tokens | `{"token": "<accessToken>", "returnSecureToken": true}` |
| `POST` | `https://securetoken.googleapis.com/v1/token?key=<firebase_key>` | Refresh the Firebase id token and refresh token | form data `grant_type=refresh_token&refresh_token=<token>` |
| `GET` | `/api/user` | Read the Atlasbus account id and phone | — |
| `GET` | `/api/user/documents` | List **Saved Atlas passengers** | — |
| `GET` | `/api/rides/{ride_id}/ride-info` | Ride stops, book fields, payment types, seating flag, price | query `from_id`, `to_id`, `date` (YYYY-MM-DD), `operatorId` |
| `GET` | `/api/rides/{ride_id}/book-params` | Free seats, ticket types, ticket price | query as above plus `fromStopId`, `toStopId` |
| `POST` | `/api/orders` | Create an order | JSON body described below |
| `POST` | `/api/v2/orders/{order_id}/verify` | Trigger / confirm operator booking; **mandatory** | empty body |
| `GET` | `/api/v2/orders/{order_id}` | Read order status, price, tickets | — |
| `POST` | `/api/orders/{order_id}/confirm` | Confirm payment type | `{"paymentType": "cash"}` |
| `POST` | `/api/orders/{order_id}/updateStatus/waiting_confirmation` | Move the order to the confirmed flow and update tickets | `{"updateTickets": true}` |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel the booking | empty body |

The client also implements `GET /api/auth/provider/{phone}` and `POST /api/auth/code` (SMS code request signed with `md5(phone:ts:ATLAS_APP_SALT:ATLAS_APP_VERSION)`). The current Telegram UI does not call them: Atlasbus protects the SMS code request with reCAPTCHA on the website, so the user requests the code on `atlasbus.by/login` and sends it to the bot. Do not mention reCAPTCHA in user-facing texts.

### Order creation payload

`POST /api/orders` sends:

```json
{
  "passengers": [
    {
      "id": 0,
      "dischargeStopId": "<stop uuid>",
      "firstName": "Иван",
      "lastName": "Иванов",
      "phone": "375XXXXXXXXX",
      "pickupStopId": "<stop uuid>",
      "seatCode": 0,
      "ticketTypeCode": "<ticket type uuid>",
      "subject": "",
      "baggageCount": 0
    }
  ],
  "rideId": "ims4:<uuid>:1:<from_id>:<to_id>",
  "savePersonalData": true,
  "seatCodes": [],
  "isRoundTrip": false,
  "attribution": {"touches": [{"ts": "<ISO UTC>", "landingPath": "/"}]},
  "cookieConsent": {"state": "necessary_only", "at": "<ISO UTC>"}
}
```

The client returns `{"orderId": "..."}` with HTTP 201.

## Booking flow

The implementation is `AutoBookTicketUseCase` in `src/bus_bot/use_cases/auto_book.py`.

1. **Validate prerequisites.** The user needs **Auto-book permission**, a **Passenger profile**, an active **Atlas account**, a ride id and operator id, and a supported route.
2. **Refresh the id token.** `GetAtlasIdTokenUseCase` decrypts the stored refresh token, calls Firebase, persists the rotated refresh token, and returns the id token. A failed refresh or decrypt marks the **Atlas account** `expired`; the user must link it again.
3. **Read booking info.** `ride-info` supplies stops, book fields, payment types, the seating flag, and price. `book-params` supplies seats, ticket types, and the default ticket type. The bot validates:
   - `bookFields` contains only `phone`, `name`, `surname`; otherwise it refuses with «дополнительные данные пассажира»;
   - `paymentTypes` contains `cash`; otherwise it refuses;
   - pickup and discharge stops exist, and a default ticket type exists;
   - when `seatingRequired` is true, at least one seat is available; the first seat is used.
4. **Choose stops.** The bot uses the same default stop selection as the Atlasbus website (see [Stop selection](#stop-selection)).
5. **Match the passenger.** The bot loads `/api/user/documents` and matches the **Passenger profile** by case-insensitive first and last name. A match supplies the saved passenger `id`; otherwise the bot sends `id: 0` and capitalized profile names. The phone comes from the **Atlas account**.
6. **Create the order.** `POST /api/orders` returns `orderId`. The **Auto-book order** does not exist locally yet.
7. **Wait for the ticket.** `_wait_for_order_ready` loops until a ticket number appears or the timeout expires:
   - call `POST /api/v2/orders/{order_id}/verify`;
   - treat `bookingFailed: true` or statuses `booking-refused`, `booking-failed`, `error`, `cancelled`, `expired` as a failure;
   - call `GET /api/v2/orders/{order_id}`;
   - if `tickets` is non-empty, take the first ticket `id` (fall back to `tickets[0].data.number`) and return;
   - fail on order status `error`, `cancelled`, or `expired`;
   - sleep `AUTOBOOK_ORDER_READY_POLL_INTERVAL_SECONDS`, bounded by the remaining timeout.
   Defaults: timeout 300 seconds, poll interval 5 seconds.
8. **Confirm cash.** `POST /api/orders/{order_id}/confirm` with `{"paymentType": "cash"}`.
9. **Mark waiting confirmation.** `POST /api/orders/{order_id}/updateStatus/waiting_confirmation` with `{"updateTickets": true}`.
10. **Store the result.** The final `GET /api/v2/orders/{order_id}` gives the ticket number, price, and `active` status. The bot creates an **Auto-book order** row with status `booked`, the passenger name, pickup and discharge stop names, price, ticket number, and Atlasbus order id. Price falls back to the `ride-info` price if the summary has none.
11. **Clean up failures.** If anything fails after the order id is known, the bot calls `POST /api/orders/{order_id}/cancel`. If cleanup also fails, it only logs `autobook.cleanup_failed` and re-raises the original error.

Cancellation (`CancelAutoBookOrderUseCase`) works only for an **Auto-book order** with local status `booked`. It calls `POST /api/orders/{order_id}/cancel`, then sets the local status to `cancelled`. Atlasbus errors are shown to the user as an alert; an expired session marks the **Atlas account** `expired`.

### Observed timings

The critical discovery is that `verify` is required. Without `verify`, an order stays `unknown` with an empty `tickets` list for minutes; `confirm` returns HTTP 400 with `{"message":[{"message":"Order is invalid"}]}`. The Atlasbus website calls `verify` in a loop before expecting tickets.

With `verify`, a live run on 2026-12-26 for app version `2.72.0` produced: order created at 2.1 s, `verify` returned `booked` at 3.5 s, ticket visible at 3.7 s, `confirm` returned 201 at 4.5 s, order `active` at 4.9 s. Treat these numbers as an observation, not a guarantee.

## Stop selection

`AtlasApiClient.get_booking_info` mirrors the default stop selection from the Atlasbus web app (`pickupStops` / `dischargeStops` in `ride-info`):

- Sort stops by `datetime` ascending, keeping the original order on ties.
- **Pickup:** choose the first `important` stop; if none is important, choose the first stop in the original array. If the chosen stop has `boardingAvailable: false`, move to the next stop with `datetime >= chosen.datetime` and `boardingAvailable` not `false`; if none exists, keep the chosen stop.
- **Discharge:** choose the last `important` stop; if none is important, choose the last stop in the original array. If the chosen stop has `alightingAvailable: false`, move to the previous stop with `datetime <= chosen.datetime` and `alightingAvailable` not `false`; if none exists, keep the chosen stop.

The chosen pickup is placed first in `pickup_stops`, and the chosen discharge is placed last in `discharge_stops`. The same ids are sent as `fromStopId` and `toStopId` to `book-params`, and later as `pickupStopId` and `dischargeStopId` in the order.

The bot does not read the user's saved stops from the website's localStorage. It always uses the website's default selection. A wrong stop choice changes the price and may make booking fail, so keep this logic aligned with the site.

## Data model

SQLite migrations in `src/bus_bot/adapters/db/migrations.py` create the same model that MongoDB implements in `src/bus_bot/adapters/db/mongodb.py`.

- `users`: `auto_book_enabled` (default off) and `auto_book_track_limit` (default 10).
- `atlas_accounts`: one row per user: `user_id`, `phone`, `atlas_user_id`, encrypted `refresh_token`, `status` (`active` / `expired`), timestamps, `verified_at`.
- `passenger_profiles`: one row per user: `user_id`, `first_name`, `last_name`, timestamps.
- `auto_book_orders`: one row per booked order: `id`, `user_id`, `track_id` (nullable), unique `atlas_order_id`, `ride_id`, `status` (`booked` / `cancelled` / `failed`), `city_from`, `city_to`, `travel_date`, `departure_time`, `passenger_name`, `pickup_stop`, `discharge_stop`, `price`, `ticket_number`, `error`, timestamps.
- `tracked_rides.auto_book`: the **Auto-book track** flag. A partial unique index prevents duplicate active tracks with the same user, date, cities, and departure time.

Notes:

- The refresh token is encrypted with `ATLAS_TOKEN_KEY` (Fernet). Refresh tokens rotate; always store the returned token.
- Only `booked` and `cancelled` orders are written by the current flows. The `failed` status exists in the schema for completeness.
- The admin settings use case disables excess **Auto-book tracks** when **Auto-book permission** is turned off or the **Auto-book limit** is lowered: when disabled, all active auto-book tracks are disabled; when enabled, tracks are kept by id order up to the new limit, and the rest are disabled. The user is notified.

## Admin test

The «Тест» screen in the admin panel has two modes: «Track + Autobook» (default) and «Только Track». Autobook test requires **Auto-book permission**, an active **Atlas account**, and a **Passenger profile**; otherwise the admin sees a warning and the test does not start.

`TestTrackUseCase` picks a test ride for Витебск → Минск:

- it searches from today through the next 30 days (`TEST_TRACK_SEARCH_DAYS = 30`);
- it skips dates where the admin already has a **Tracked ride** for the same cities, and skips rides with no free seats;
- it creates a new **Tracked ride** for the first matching ride, and when the test runs with autobook it marks that track as an **Auto-book track**;
- if nothing is found in the window, the bot shows the «не нашел рейсов» message.

With autobook enabled, `run_autobook_test` runs the real user flow: seats-available notification, progress updates, and the success or failure message. It books a real ticket with cash payment; the test does not cancel the order automatically. The admin should cancel it from the message button or in Atlasbus. The created test track stays in the database.

## Configuration

Settings live in `src/bus_bot/config/settings.py`:

| Variable | Default | Purpose |
|---|---|---|
| `ATLAS_BASE_URL` | `https://atlasbus.by` | Atlasbus API base URL |
| `ATLAS_FIREBASE_API_KEY` | Atlasbus web key | Firebase Web API key |
| `ATLAS_APP_VERSION` | `2.72.0` | Web app version header and auth signature |
| `ATLAS_TOKEN_KEY` | development default | Secret that encrypts stored refresh tokens; set a long random value in production |
| `REQUEST_TIMEOUT_SECONDS` | `20.0` | HTTP timeout for Atlasbus and provider requests |
| `AUTOBOOK_ORDER_READY_TIMEOUT_SECONDS` | `300.0` | How long to wait for the ticket after `create_order` |
| `AUTOBOOK_ORDER_READY_POLL_INTERVAL_SECONDS` | `5.0` | Delay between `verify` / summary polls |
| `AUTOBOOK_PROGRESS_INTERVAL_SECONDS` | `15.0` | Telegram progress message update interval |
| `TRACK_INTERVAL_SECONDS` | `60` | Track job interval |

## Pitfalls and invariants

1. **Always call `verify`.** `POST /api/v2/orders/{id}/verify` starts the operator booking and resolves the order. Without it the order stays `unknown`, has no ticket, and `confirm` returns 400 «Order is invalid». The website polls `verify` every second, up to 600 times.
2. **Do not confirm before a ticket exists.** Wait for `tickets` in `GET /api/v2/orders/{id}` after `verify` returns a booked status. The order-ready loop does this.
3. **`verify` response shapes.** Treat `bookingFailed: true` or refusal/error statuses as failure. Treat HTTP 401/403 as an expired **Atlas account** and ask the user to link it again.
4. **`rideId` differs between endpoints.** Search, `ride-info`, and `POST /api/orders` use the full id with the `:1:` segment, for example `ims4:<uuid>:1:<from_id>:<to_id>`. The `GET /api/v2/orders/{id}` response returns the canonical `ims4:<uuid>:<from_id>:<to_id>` without `:1:`. Do not compare or rewrite these ids blindly.
5. **Stop selection must match the site.** Use the `important` stops and availability flags as described above, and send the same stops to `book-params` and the order. The first/last array element is not the site default.
6. **Web-like headers matter.** Keep the browser-like headers, `X-Application-Source: web`, `X-SAAS-Partner-Id: atlas`, and `ATLAS_APP_VERSION` current. Requests that do not look like the website risk rejection or unexpected behaviour.
7. **Only cash is supported.** Auto-book refuses rides without `cash` in `paymentTypes`. `bookFields` must be a subset of `phone`, `name`, `surname`. Seating-required rides need a free seat.
8. **User obtains the SMS code on the website.** Atlasbus requires reCAPTCHA for the SMS code request; the bot's UI therefore opens `atlasbus.by/login` for the user and verifies the code they send back. Do not mention reCAPTCHA in Telegram texts. The website can rate-limit code requests («попробуйте еще раз через 10 минут»); the bot cannot bypass that.
9. **Token storage is sensitive.** Do not log tokens, phone numbers, or personal data. URL logging masks long digit sequences. The refresh token is stored encrypted and rotates on every refresh.
10. **Failures after order creation cancel the order.** The cleanup calls `/cancel`; cancellation can itself fail with 412 «has no tickets to cancel» when the order never received a ticket. Log the cleanup failure and keep the original error.
11. **Failed booking is not retried automatically.** On failure, when the seats-available notification was delivered, the **Tracked ride** is marked `found` and the user receives the failure message; a new track is needed to try again. On success it becomes `booked`. Cancelling the **Auto-book order** does not reactivate the track.
12. **Async progress is separate from booking.** Progress updates run in a background task, so long operator confirmation does not block other Telegram users. Stop the task on success or failure and edit the same message.
13. **Admin test side effects.** The test creates a real **Auto-book track** and can create a real cash **Auto-book order** on the admin's account. The current test does not cancel the order or remove the test track.
14. **Test ride search is bounded by a month and existing tracks.** `TestTrackUseCase` searches 30 days and skips dates where the admin already has a track for Витебск → Минск and rides with zero free seats. If all available dates are occupied, the test reports no rides.
15. **Orders without tickets cannot be cancelled.** An order stuck in `unknown` has no tickets, so `/cancel` returns 412. Verify first; if the site never creates the ticket, the order may remain unusable until it is cleaned up on the Atlasbus side.

## Troubleshooting

- **«Order is invalid» (HTTP 400) on confirm** — `verify` was not called or the ticket had not appeared yet. Check that `_wait_for_order_ready` calls `verify_order` before each summary poll.
- **Booking takes minutes with no ticket** — look for `atlas.request` / `atlas.response` events for `/verify` and `GET /api/v2/orders/{id}`. Check `bookingFailed` and statuses returned by `verify`. Without `verify`, the order stays `unknown`.
- **SMS code is not received or the site says to wait 10 minutes** — Atlasbus rate-limits SMS requests on the website; the user must wait and request a new code on `atlasbus.by/login`.
- **«Аккаунт Atlasbus не привязан» / «Сессия Atlasbus истекла»** — re-link the **Atlas account** in «🤖 Автобронирование». A failed refresh sets the account status to `expired`.
- **«Место уже заняли»** — Atlasbus returned 409; the order is cancelled by cleanup and the user sees the error. Add the track again to retry later.
- **Admin test shows «не нашел рейсов»** — the 30-day search window found no ride with free seats after skipping dates with existing tracks; check Atlasbus search for Витебск → Минск and the admin's existing **Tracked rides**.
- **Admin test books a ticket unexpectedly** — the test runs the real user flow and books cash tickets; cancel from the success message button or in Atlasbus.

## Code map

| File | Responsibility |
|---|---|
| `src/bus_bot/ports/atlas.py` | Atlasbus client protocol and data objects (`AtlasOrderRequest`, `AtlasOrderSummary`, `AtlasOrderVerification`, stops, tokens, passengers) |
| `src/bus_bot/adapters/atlas/client.py` | HTTP client: auth, Firebase, ride info, stop selection, orders, verify, confirm, cancel; web headers and error mapping |
| `src/bus_bot/use_cases/atlas_auth.py` | Link account, request/verify code use cases, refresh id token, expire account |
| `src/bus_bot/use_cases/auto_book.py` | `AutoBookTicketUseCase`, `SetTrackAutoBookUseCase`, `CancelAutoBookOrderUseCase`, saved passengers, passenger profile, error descriptions |
| `src/bus_bot/use_cases/tracking.py` | `TrackRidesJobUseCase` and `TestTrackUseCase` (admin test ride search) |
| `src/bus_bot/use_cases/users.py` | `SetAutoBookSettingsUseCase` (permission, limit, disabling excess tracks) |
| `src/bus_bot/bootstrap.py` | Container wiring, `run_track_job`, `run_autobook_test`, progress loop |
| `src/bus_bot/drivers/telegram/routers/autobook.py` | User UI: account linking, passenger choice, track toggle, order cancellation |
| `src/bus_bot/drivers/telegram/routers/track.py` | Track list/toggle and admin test execution |
| `src/bus_bot/drivers/telegram/routers/admin.py` | Admin test settings and admin actions |
| `src/bus_bot/adapters/telegram/notifier.py`, `src/bus_bot/drivers/telegram/formatters.py`, `src/bus_bot/drivers/telegram/keyboards.py` | Notifications, progress/success/failure texts, cancel/open-order buttons |
| `src/bus_bot/adapters/db/migrations.py`, `src/bus_bot/adapters/db/sqlite.py`, `src/bus_bot/adapters/db/mongodb.py` | Persistence of accounts, passenger profiles, and **Auto-book orders** |
| `src/bus_bot/config/settings.py` | Configuration values listed above |

## Tests

Relevant automated tests:

- `tests/unit/test_atlas_client.py` — payloads, headers, auth errors, stop selection, verify/confirm/cancel calls.
- `tests/integration/test_autobook.py` — auto-book success, order-ready polling, failures and cleanup, passenger matching, toggle checks, cancellation, account expiry.
- `tests/integration/test_telegram_flows.py` — user flow messages including account linking, saved passenger selection, track toggle, progress edits, cancellation, admin test settings and admin test run.
- `tests/integration/test_tracking.py` — track job and `TestTrackUseCase` search window.

Run the checks with:

```bash
uv run pytest -q
uv run ruff check src tests
uv run mypy src
```
