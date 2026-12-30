# Auto-book

Auto-book books a seat on Atlasbus automatically when a tracked ride gets free seats.
The bot acts through the user's own Atlasbus account and pays on cash terms.
This document is the source of truth for auto-book: the user flow, the Atlasbus API it relies on, the data model, configuration, and the pitfalls that matter when changing it. The «🎫 Мои билеты» screen, built on the same account and permission, has its own Learn page: [My tickets](learn/my-tickets.md).

The feature uses these terms from the repository [glossary](reference/glossary.md): **Atlas account**, **Passenger profile**, **Saved Atlas passenger**, **Auto-book permission**, **Auto-book limit**, **Atlas order**, **Atlas ticket**, **My tickets**, **Tracked ride**, **Auto-book track**, **Auto-book order**.

## Concepts

### Atlas account

An **Atlas account** is a linked Atlasbus account that lets the bot act on
behalf of a user. It stores the Belarusian phone number, the Atlasbus user id,
and an encrypted rotating refresh token.

### Passenger profile

A **Passenger profile** is the default passenger first and last name stored for
a user, used when Atlasbus has no matching **Saved Atlas passenger**.

### Saved Atlas passenger

A **Saved Atlas passenger** is a passenger record already stored in the user's
Atlasbus account and returned by `/api/user/documents`. The bot shows these
records as buttons during setup.

### Auto-book permission

**Auto-book permission** is an administrator-controlled grant that enables all
auto-booking surfaces for a user: «🤖 Автобронирование», «🎫 Мои билеты», the
auto-book buttons on tracked rides, ticket cancellation, booking attempts, and
the admin auto-book test. Without it the bot says auto-book features are
unavailable and does not call Atlasbus.

Turning the permission off keeps the linked **Atlas account**, **Passenger
profile**, and `auto_book` flags on **Tracked rides**. The track job then sends
the usual seats-available notification without attempting to book. Turning the
permission back on restores those tracks as **Auto-book tracks** automatically,
subject to the current **Auto-book limit**; see [Data model](#data-model).

### Auto-book limit

An **Auto-book limit** is the maximum number of active **Auto-book tracks** a
user may have. The default is 10 and the maximum is 50; an administrator sets it
per user.

### Auto-book track

An **Auto-book track** is a **Tracked ride** whose `auto_book` flag is on. When
the track job finds free seats, it hands the track to the booking flow instead
of leaving it at `found`.

### Auto-book order

An **Auto-book order** is a local record of a cash [Atlas order](learn/my-tickets.md#atlas-order)
created automatically for an **Auto-book track**. The local row stores the
Atlasbus order id, ride, passenger, stops, price, ticket number, status, and
departure reminder timestamp. Other Atlasbus orders and tickets are not stored
locally; see [My tickets](learn/my-tickets.md).

## User flow

1. An admin grants **Auto-book permission** and sets the **Auto-book limit** for a user in the admin panel. The default limit is 10 active **Auto-book tracks**; the allowed maximum is 50.
2. In «🤖 Автобронирование» the user links an **Atlas account** and sets a **Passenger profile**.
   - Linking asks for a Belarusian phone number. The user requests the SMS code on `https://atlasbus.by/login` and sends the code to the bot. The bot verifies the code, checks the phone of the resulting account, and stores the encrypted refresh token.
   - The passenger step loads the **Saved Atlas passengers** from Atlasbus and shows them as buttons. The user can pick one or type `First Last`. The profile stores first and last name (up to 64 characters each).
3. Every new **Tracked ride** starts as an ordinary tracked ride with `auto_book` off, even when the user has **Auto-book permission**; tracking works without linking an **Atlas account**. The user opts in to an **Auto-book track** with the 🤖 button in «Мои маршрутки». Enabling checks the **Auto-book limit**, active **Atlas account**, and **Passenger profile**. If the account or profile is missing, the bot shows a short description of auto-book together with the setup guide; «❌ Отмена» returns to «Мои маршрутки». After setup completes, the bot resumes enabling the track.
4. The track job runs every [TRACK_INTERVAL_SECONDS](reference/configuration.md#track_interval_seconds) (default 60 seconds). For each active **Auto-book track** it searches Atlasbus. When the departure appears with free seats, the bot sends the usual seats-available notification, with an added line that auto-book is enabled and the bot is trying to book a ticket.
5. `AutoBookTicketUseCase` books the **Auto-book order** (see [Booking flow](#booking-flow)). A progress message is sent immediately and edited in place every [AUTOBOOK_PROGRESS_INTERVAL_SECONDS](reference/configuration.md#autobook_progress_interval_seconds) (default 15 seconds) with the elapsed time. After two minutes it adds a note that Atlasbus is taking longer than usual.
6. On success the progress message is replaced with the booking details: route, date and time, pickup and discharge stops, passenger, price, and buttons «🚌 Открыть заказ», «❌ Отменить бронь», and «🔄 Вернуть в отслеживание». Ticket numbers and order ids are system identifiers and are not shown in user-facing messages. The **Tracked ride** becomes `booked`.
7. On failure the progress message is replaced with the error description. The **Tracked ride** stays `active` (or returns to `active`), and the bot schedules an auto-book retry with a five-minute pause (`AUTO_BOOK_RETRY_PAUSE_SECONDS`). During the pause the track job skips the track. When seats appear again, the notification says «Место снова появилось — пробую забронировать билет» and auto-book is attempted again; this repeats until departure or a successful booking. This applies to any auto-book failure, including `409` «Место уже заняли». The full retry and cutoff rules live in [Tracking and reminders](learn/tracking-and-reminders.md#track-job).
8. If the bot booked a ticket, the user can press «❌ Отменить бронь». The bot asks for confirmation first: the success message changes to «Отменить бронь?» with «✅ Да, отменить» and «❌ Нет, оставить»; only the confirming press checks the live order and cancels the **Auto-book order** on Atlasbus; see [Cancelling an auto-book order](#cancelling-an-auto-book-order). The **Tracked ride** stays `booked`; the cancelled order message and [My tickets](learn/my-tickets.md) order card offer «🔄 Вернуть в отслеживание» to resume tracking before departure.
9. One hour before departure, an active **Auto-book track** that still has no free seats loses its `auto_book` flag once with a notice and a «🤖 Включить автобронирование» button; see [Auto-book before departure](learn/tracking-and-reminders.md#auto-book-before-departure).
10. After booking, the bot sends a [Departure reminder](learn/tracking-and-reminders.md#departure-reminder) at the user's chosen lead time (default 3 hours); the user changes it in «⚙️ Ещё» → «⚙️ Настройки» → «⏰ Напоминание перед выездом».

When **Auto-book permission** is on, the main menu also shows «🎫 Мои билеты». It lists live **Atlas orders** and **Atlas tickets** and offers cancellation of eligible cash orders; the rules live on [My tickets](learn/my-tickets.md).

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

All requests go to [ATLAS_BASE_URL](reference/configuration.md#atlas_base_url) (default `https://atlasbus.by`) except the Firebase token calls.
The client imitates the Atlasbus web app:

- `User-Agent` is a desktop Chrome user agent; the request carries `sec-ch-ua*`, `Sec-Fetch-Dest`, `Sec-Fetch-Mode`, `Sec-Fetch-Site`, `Origin`, `Referer`;
- `X-Application-Source: web`, `X-Application-Version: <`[ATLAS_APP_VERSION](reference/configuration.md#atlas_app_version)`>` (default `2.72.0`), `X-SAAS-Partner-Id: atlas`;
- authenticated calls send the raw Firebase id token in `Authorization` (no `Bearer` prefix);
- `Referer` is `/login` for auth endpoints and `/` otherwise.

Keep [ATLAS_APP_VERSION](reference/configuration.md#atlas_app_version) aligned with the Atlasbus web app. `ATLAS_APP_SALT` in `src/bus_bot/domain/constants.py` is part of the web auth signature; changing the version or endpoint contract can invalidate auth if the site changes its protocol.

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
| `GET` | `/api/v2/orders/{order_id}` | Read order status, price, and tickets; used by booking, the order card, and cancellation checks | — |
| `GET` | `/api/v2/orders` | List the user's orders for «Мои билеты» | query `limit`, `offset`, `type` (`upcoming` or `all`), `orderBy` (`asc` for upcoming, `desc` for history) |
| `GET` | `/api/v2/orders/{order_id}/ride` | Ride details for the order card | — |
| `POST` | `/api/orders/{order_id}/confirm` | Confirm payment type | `{"paymentType": "cash"}` |
| `POST` | `/api/orders/{order_id}/updateStatus/waiting_confirmation` | Move the order to the confirmed flow and update tickets | `{"updateTickets": true}` |
| `POST` | `/api/orders/{order_id}/cancel` | Cancel a single-ticket order in «Мои билеты» or clean up a failed booking | empty body |
| `GET` | `/api/tickets/{ticket_id}/calc-refund` | Refund quote before cancelling a ticket | — (response `available` and `amount[]` with `price`, `paymentType`) |
| `POST` | `/api/tickets/{ticket_id}/cancel` | Cancel one ticket in a multi-ticket order | empty body |

The client also implements `GET /api/auth/provider/{phone}` and `POST /api/auth/code` (SMS code request signed with md5 of the phone, timestamp, `ATLAS_APP_SALT`, and [ATLAS_APP_VERSION](reference/configuration.md#atlas_app_version)). The current Telegram UI does not call them: Atlasbus protects the SMS code request with reCAPTCHA on the website, so the user requests the code on `atlasbus.by/login` and sends it to the bot. Do not mention reCAPTCHA in user-facing texts.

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
   - sleep [AUTOBOOK_ORDER_READY_POLL_INTERVAL_SECONDS](reference/configuration.md#autobook_order_ready_poll_interval_seconds), bounded by the remaining timeout.
   Defaults: timeout 300 seconds, poll interval 5 seconds.
8. **Confirm cash.** `POST /api/orders/{order_id}/confirm` with `{"paymentType": "cash"}`.
9. **Mark waiting confirmation.** `POST /api/orders/{order_id}/updateStatus/waiting_confirmation` with `{"updateTickets": true}`.
10. **Store the result.** The final `GET /api/v2/orders/{order_id}` gives the ticket number, price, and `active` status. In one database transaction the bot creates an **Auto-book order** with status `booked`, the passenger name, pickup and discharge stop names, price, ticket number, and Atlasbus order id, and marks the track `booked`. Price falls back to the `ride-info` price if the summary has none.
11. **Clean up failures.** If anything fails after the order id is known, the bot calls `POST /api/orders/{order_id}/cancel`. If cleanup also fails, it only logs `autobook.cleanup_failed` and re-raises the original error.

### Cancelling an auto-book order

Cancellation (`CancelAutoBookOrderUseCase`, also used by the success-message
button) works only for an **Auto-book order** whose local status is `booked` and
only while **Auto-book permission** is on. Pressing «❌ Отменить бронь» on the
success message asks for confirmation with «✅ Да, отменить» and «❌ Нет,
оставить»; only the confirming press calls the use case, which prevents
accidental cancellation. It reads the live order and requires
`is_order_cancellable`: cash payment, upcoming status, at least one active
ticket, and all active tickets unpaid (`paid <= 0`). Otherwise it raises
«Отмена этого заказа доступна на сайте», shown as an alert. On success it calls
`POST /api/orders/{order_id}/cancel`, then sets the local status to `cancelled`.
Atlasbus errors are shown to the user as an alert; an expired session marks the
**Atlas account** `expired`. [My tickets](learn/my-tickets.md#cancellation-and-refunds)
applies the same live eligibility rules, additionally checks the refund quote
before offering a button, and cancels individual tickets of multi-ticket orders
with `POST /api/tickets/{ticket_id}/cancel`.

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

MongoDB (the default backend) implements the model in `src/bus_bot/adapters/db/mongodb.py` with collections, indexes, and transactions; SQLite migrations under `src/bus_bot/adapters/db/migrations/` create the same model for legacy imports and tests.

- `users`: `auto_book_enabled` (default off), `auto_book_track_limit` (default 10), and `reminder_hours` (default 3; allowed choices 1, 3, 6, 12, 24).
- `atlas_accounts`: one row per user: `user_id`, `phone`, `atlas_user_id`, encrypted `refresh_token`, `status` (`active` / `expired`), timestamps, `verified_at`.
- `passenger_profiles`: one row per user: `user_id`, `first_name`, `last_name`, timestamps.
- `auto_book_orders`: one row per booked order: `id`, `user_id`, `track_id` (nullable), unique `atlas_order_id`, `ride_id`, `status` (`booked` / `cancelled` / `failed`), `city_from`, `city_to`, `travel_date`, `departure_time`, `passenger_name`, `pickup_stop`, `discharge_stop`, `price`, `ticket_number`, `error`, timestamps, and `reminder_sent_at` (nullable; set when the departure reminder is delivered).
- `tracked_rides.auto_book`: the **Auto-book track** flag; `retry_at` stores the next allowed check after a failed auto-book attempt, and `auto_book_disabled_at` stores the one-time before-departure cutoff. A partial unique index prevents duplicate active tracks with the same user, date, cities, and departure time.

Notes:

- The refresh token is encrypted with [ATLAS_TOKEN_KEY](reference/configuration.md#atlas_token_key) (Fernet). Refresh tokens rotate; always store the returned token.
- Only `booked` and `cancelled` orders are written by the current flows. The `failed` status exists in the schema for completeness.
- Turning **Auto-book permission** off hides every auto-book surface, including [My tickets](learn/my-tickets.md), and makes the use cases refuse auto-book work, but it does not change the linked **Atlas account**, **Passenger profile**, or `tracked_rides.auto_book` flags. The track job sends a normal seats-available notification without booking while permission is off.
- Turning permission back on restores those tracks automatically and applies the current **Auto-book limit**. While permission is on, `SetAutoBookSettingsUseCase` applies the limit by keeping active auto-book tracks in id order up to the limit and disabling the rest; lowering the limit does the same. The user is notified only when tracks are disabled. Turning permission off disables no tracks.
- `auto_book_orders` is the only local order table. Ordinary **Atlas orders** and **Atlas tickets** are read live and never cached; only a matching **Auto-book order** is synchronised to `cancelled` when a ticket cancellation removes it.

## Admin test

The «Тест» screen in the admin panel has two modes: «Track + Autobook» (default) and «Только Track». Autobook test requires **Auto-book permission**, an active **Atlas account**, and a **Passenger profile**; otherwise the admin sees a warning and the test does not start.

`TestTrackUseCase` picks a test ride for Витебск → Минск:

- it searches from today through the next 30 days (`TEST_TRACK_SEARCH_DAYS = 30`);
- it skips dates where the admin already has a **Tracked ride** for the same cities, and skips rides with no free seats;
- it creates a new **Tracked ride** for the first matching ride, and when the test runs with autobook it marks that track as an **Auto-book track**;
- if nothing is found in the window, the bot shows the «не нашел рейсов» message.

With autobook enabled, `run_autobook_test` (a thin delegate to `AutoBookTestWorkflow`) runs the real user flow: seats-available notification, progress updates, and the success or failure message. It books a real ticket with cash payment; the test does not cancel the order automatically. The admin should cancel it from the message button or in Atlasbus. The created test track stays in the database.

## Configuration

Settings live in `src/bus_bot/config/settings.py`. Auto-book uses [ATLAS_BASE_URL](reference/configuration.md#atlas_base_url), [ATLAS_FIREBASE_API_KEY](reference/configuration.md#atlas_firebase_api_key), [ATLAS_APP_VERSION](reference/configuration.md#atlas_app_version), and [ATLAS_TOKEN_KEY](reference/configuration.md#atlas_token_key). HTTP requests use [REQUEST_TIMEOUT_SECONDS](reference/configuration.md#request_timeout_seconds). The order-ready wait and progress edits use [AUTOBOOK_ORDER_READY_TIMEOUT_SECONDS](reference/configuration.md#autobook_order_ready_timeout_seconds), [AUTOBOOK_ORDER_READY_POLL_INTERVAL_SECONDS](reference/configuration.md#autobook_order_ready_poll_interval_seconds), and [AUTOBOOK_PROGRESS_INTERVAL_SECONDS](reference/configuration.md#autobook_progress_interval_seconds). The track job runs every [TRACK_INTERVAL_SECONDS](reference/configuration.md#track_interval_seconds). Defaults and constraints are listed in the [configuration reference](reference/configuration.md).

## Pitfalls and invariants

1. **Always call `verify`.** `POST /api/v2/orders/{id}/verify` starts the operator booking and resolves the order. Without it the order stays `unknown`, has no ticket, and `confirm` returns 400 «Order is invalid». The website polls `verify` every second, up to 600 times.
2. **Do not confirm before a ticket exists.** Wait for `tickets` in `GET /api/v2/orders/{id}` after `verify` returns a booked status. The order-ready loop does this.
3. **`verify` response shapes.** Treat `bookingFailed: true` or refusal/error statuses as failure. Treat HTTP 401/403 on an authenticated call, or an invalid Firebase refresh token, as an expired **Atlas account** and ask the user to link it again.
4. **`rideId` differs between endpoints.** Search, `ride-info`, and `POST /api/orders` use the full id with the `:1:` segment, for example `ims4:<uuid>:1:<from_id>:<to_id>`. The `GET /api/v2/orders/{id}` response returns the canonical `ims4:<uuid>:<from_id>:<to_id>` without `:1:`. Do not compare or rewrite these ids blindly.
5. **Stop selection must match the site.** Use the `important` stops and availability flags as described above, and send the same stops to `book-params` and the order. The first/last array element is not the site default.
6. **Web-like headers matter.** Keep the browser-like headers, `X-Application-Source: web`, `X-SAAS-Partner-Id: atlas`, and [ATLAS_APP_VERSION](reference/configuration.md#atlas_app_version) current. Requests that do not look like the website risk rejection or unexpected behaviour.
7. **Only cash is supported.** Auto-book refuses rides without `cash` in `paymentTypes`. `bookFields` must be a subset of `phone`, `name`, `surname`. Seating-required rides need a free seat.
8. **User obtains the SMS code on the website.** Atlasbus requires reCAPTCHA for the SMS code request; the bot's UI therefore opens `atlasbus.by/login` for the user and verifies the code they send back. Do not mention reCAPTCHA in Telegram texts. The website can rate-limit code requests («попробуйте еще раз через 10 минут»); the bot cannot bypass that.
9. **Token storage is sensitive.** Do not log tokens, phone numbers, or personal data. URL logging masks long digit sequences. The refresh token is stored encrypted and rotates on every refresh.
10. **Failures after order creation cancel the order.** The cleanup calls `POST /api/orders/{order_id}/cancel`; cancellation can itself fail with 412 «has no tickets to cancel» when the order never received a ticket. Log the cleanup failure and keep the original error.
11. **Failed booking is retried with a pause.** On failure, including `409` seat taken, the **Tracked ride** remains `active` with `retry_at` set five minutes (`AUTO_BOOK_RETRY_PAUSE_SECONDS`) ahead; the track job skips it until then. When a seat appears again, the bot sends «Место снова появилось — пробую забронировать билет» and retries until departure or success. On success the track becomes `booked`. Cancelling the **Auto-book order** from the success message or [My tickets](learn/my-tickets.md) leaves the track `booked`; the cancelled order surfaces show «🔄 Вернуть в отслеживание» to reactivate it before departure. One hour before departure, an active auto-book track with no seats is disabled once with a notice and re-enable button; see [Auto-book before departure](learn/tracking-and-reminders.md#auto-book-before-departure).
12. **Async progress is separate from booking.** `AutoBookWorkflow` runs progress updates in a background task, so long operator confirmation does not block other Telegram users. Stop the task on success or failure and edit the same message.
13. **Admin test side effects.** The test creates a real **Auto-book track** and can create a real cash **Auto-book order** on the admin's account. The current test does not cancel the order or remove the test track.
14. **Test ride search is bounded by a month and existing tracks.** `TestTrackUseCase` searches 30 days and skips dates where the admin already has a track for Витебск → Минск and rides with zero free seats. If all available dates are occupied, the test reports no rides.
15. **Orders without tickets cannot be cancelled.** An order stuck in `unknown` has no tickets, so `POST /api/orders/{order_id}/cancel` returns 412. Verify first; if the site never creates the ticket, the order may remain unusable until it is cleaned up on the Atlasbus side.
16. **Orders and tickets are live.** [My tickets](learn/my-tickets.md) reads `GET /api/v2/orders` and `GET /api/v2/orders/{id}` on every open and refresh; there is no local order cache. Only **Auto-book orders** live in the database. Do not add eager caching or require a local row to display or cancel an order.
17. **Cancellation eligibility is checked live.** `is_order_cancellable` requires cash payment, an upcoming order status, at least one active ticket, and every active ticket `paid <= 0`. The screen additionally offers a button only when `calc-refund` returns `available: true` with non-empty amounts. One active ticket cancels through `POST /api/orders/{id}/cancel`; several tickets require per-ticket `POST /api/tickets/{id}/cancel`. Paid or non-cash orders are cancelled on Atlasbus; re-check eligibility right before cancelling because the order can change while the confirmation screen is open.
18. **Permission off does not clear auto-book.** Do not disable `tracked_rides.auto_book` or delete the **Atlas account** or **Passenger profile** when an administrator turns **Auto-book permission** off. The screens and use cases are blocked, track notifications continue without booking, and granting permission again restores the **Auto-book tracks** within the current limit.
19. **Departure reminders apply to booked Auto-book orders.** The departure reminder job reads `auto_book_orders` with status `booked` and a future departure; manual Atlas orders from «Мои билеты» are live data and are not cached, so they do not receive reminders. Mark `reminder_sent_at` only after successful Telegram delivery.
20. **User-facing messages hide system identifiers.** Ticket numbers and order ids are kept in the API and database models for actions but are never shown in Telegram messages; the order card shows the driver phone returned by Atlasbus instead. Cancellation always asks for confirmation before calling Atlasbus.

## Troubleshooting

- **«Order is invalid» (HTTP 400) on confirm** — `verify` was not called or the ticket had not appeared yet. Check that `_wait_for_order_ready` calls `verify_order` before each summary poll.
- **Booking takes minutes with no ticket** — look for `atlas.request` / `atlas.response` events for `/verify` and `GET /api/v2/orders/{id}`. Check `bookingFailed` and statuses returned by `verify`. Without `verify`, the order stays `unknown`.
- **SMS code is not received or the site says to wait 10 minutes** — Atlasbus rate-limits SMS requests on the website; the user must wait and request a new code on `atlasbus.by/login`.
- **«Аккаунт Atlasbus не привязан» / «Сессия Atlasbus истекла»** — re-link the **Atlas account** in «🤖 Автобронирование», or press «🔗 Привязать аккаунт» / «🔄 Войти заново» on [My tickets](learn/my-tickets.md); after relinking from tickets the bot returns to that screen. A failed refresh or HTTP 401/403 marks the account `expired`.
- **No «🎫 Мои билеты» button or «Функции автобронирования недоступны»** — an administrator turned off **Auto-book permission**. Turn it on in the user settings; the account, profile, and auto-book track flags were kept, so the tracks return automatically within the current limit.
- **An order has no cancel button** — the live order is paid, not cash, not upcoming, has no active ticket, or its refund quote is unavailable. This is intentional; cancel such an order on Atlasbus. If the order changes before confirmation, the bot shows an alert.
- **«Отмена этого заказа доступна на сайте»** — the success-message button found that the live order no longer passes `is_order_cancellable` (for example, it became paid). Cancel it on Atlasbus.
- **«Место уже заняли»** — Atlasbus returned 409; the order is cancelled by cleanup and the user sees the error. The track stays `active` and retries after the pause; no new track is needed.
- **Admin test shows «не нашел рейсов»** — the 30-day search window found no ride with free seats after skipping dates with existing tracks; check Atlasbus search for Витебск → Минск and the admin's existing **Tracked rides**.
- **Admin test books a ticket unexpectedly** — the test runs the real user flow and books cash tickets; cancel from the success message button or in Atlasbus.
- **No departure reminder for a booked trip** — reminders exist only for local **Auto-book orders** with status `booked`; check `reminder_sent_at`, the user's `reminder_hours`, and that the departure is still in the future. Manual Atlas orders are not reminded.

## Code map

| File | Responsibility |
|---|---|
| `src/bus_bot/ports/atlas.py` | Atlasbus client protocol and data objects (`AtlasOrderRequest`, `AtlasOrderSummary`, `AtlasOrderVerification`, `AtlasOrder`, `AtlasTicket`, `AtlasRideDetails`, `AtlasRefundQuote`, stops, tokens, passengers) |
| `src/bus_bot/adapters/atlas/client.py` | HTTP client: auth, Firebase, ride info, stop selection, orders, order listing and ride details, tickets, refund quotes, verify, confirm, cancellations; web headers and error mapping |
| `src/bus_bot/use_cases/atlas_auth.py` | Link account, request/verify code use cases, refresh id token, expire account |
| `src/bus_bot/use_cases/auto_book.py` | `AutoBookTicketUseCase`, `SetTrackAutoBookUseCase`, `CancelAutoBookOrderUseCase` (live eligibility check), saved passengers, passenger profile, error descriptions |
| `src/bus_bot/use_cases/orders.py` | [My tickets](learn/my-tickets.md) use cases: list/get orders, count upcoming tickets for the main menu, order ride details, refund quote, cancel order or ticket, `is_order_cancellable`, local **Auto-book order** synchronisation |
| `src/bus_bot/use_cases/tracking.py` | `TrackRidesJobUseCase`, `ReactivateTrackedRideUseCase`, `ScheduleTrackRetryUseCase`, before-departure auto-book cutoff, and `TestTrackUseCase` (admin test ride search) |
| `src/bus_bot/use_cases/departure_reminders.py` | `DepartureReminderJobUseCase` (selects booked orders due for a reminder by user setting) and `MarkDepartureReminderSentUseCase` |
| `src/bus_bot/use_cases/users.py` | `SetAutoBookSettingsUseCase` (permission and limit; preserves auto-book tracks when permission is off, disables excess tracks when the limit is lowered while on) and `SetReminderHoursUseCase` |
| `src/bus_bot/use_cases/auto_book.py` | `GetAutoBookOrderByIdUseCase` for confirmation screens and order lookups |
| `src/bus_bot/workflows/` | Job workflows: `TrackJobWorkflow` (seat notifications, auto-book permission check and handoff, retry scheduling, cutoff notices), `NotifyJobWorkflow`, `DepartureReminderJobWorkflow`, `AutoBookWorkflow` (progress presentation and booking messages), `AutoBookTestWorkflow`, and `JobFailureHandler` |
| `src/bus_bot/bootstrap.py` | Container wiring (use cases, adapters, workflows, dispatcher) and thin `run_*` job delegates |
| `src/bus_bot/drivers/telegram/routers/tickets.py`, `src/bus_bot/drivers/telegram/routers/menu.py` | «Мои билеты» router and screens (list, order card, ride details, refund confirmation); main menu statistics and optional Atlasbus ticket count with timeout |
| `src/bus_bot/drivers/telegram/routers/settings.py`, `src/bus_bot/drivers/telegram/helpers.py` | «⚙️ Ещё» → «⚙️ Настройки» screens and main menu view |
| `src/bus_bot/drivers/telegram/routers/autobook.py` | User UI: account linking (returning to tickets when started there), passenger choice, track toggle, success-message order cancellation with confirmation |
| `src/bus_bot/drivers/telegram/routers/track.py` | Track list/toggle, hiding the auto-book button without permission, admin test execution |
| `src/bus_bot/drivers/telegram/routers/admin.py` | Admin test settings and admin actions |
| `src/bus_bot/adapters/telegram/notifier.py`, `src/bus_bot/drivers/telegram/formatters.py`, `src/bus_bot/drivers/telegram/keyboards.py` | Notifications, departure reminder messages, progress/success/failure texts, ticket list/card/ride/refund/error screens, cancel confirmation and open-order buttons |
| `src/bus_bot/ports/database.py`, `src/bus_bot/adapters/db/migrations/`, `src/bus_bot/adapters/db/sqlite.py`, `src/bus_bot/adapters/db/mongodb.py` | Persistence of accounts, passenger profiles, **Auto-book orders**, reminder settings, and reminder delivery state, including `get_by_atlas_order_id` |
| `src/bus_bot/config/settings.py` | Configuration values listed above |

## Tests

Relevant automated tests:

- `tests/unit/test_atlas_client.py` — payloads, headers, auth errors, stop selection, verify/confirm/cancel calls, order listing, order ride details, refund quotes, and ticket cancellation.
- `tests/integration/test_orders.py` — `is_order_cancellable` rules, order paging and history filtering, permission checks, order/ride/refund calls, order and ticket cancellation, local **Auto-book order** synchronisation, and expired sessions.
- `tests/integration/test_autobook.py` — auto-book success, order-ready polling, failures and cleanup, passenger matching, toggle checks, cancellation, account expiry.
- `tests/integration/test_telegram_flows.py` — user flow messages including account linking, saved passenger selection, opt-in track auto-book with the setup intro and return to tracks on cancel, progress edits, cancellation confirmation, admin test settings and admin test run, «Мои билеты» list/card/ride/refund/cancellation flows, multi-ticket cancellation, expired-session relinking returning to tickets, settings, main-menu ticket count timeout, and departure reminders.
- `tests/integration/test_tracking.py` — track job, reactivation, retry pause, before-departure cutoff, and `TestTrackUseCase` search window.
- `tests/integration/test_departure_reminders.py` — reminder hours settings validation, due-window selection, one-time delivery state, cancelled/departed/inactive exclusions, and per-user lead time.
- `tests/unit/test_formatters.py` — user-facing booking messages hide ticket numbers and order ids, show the driver phone, and format departure reminders.
- `tests/unit/test_keyboards.py` — main menu entries for «🎫 Мои билеты» and «🤖 Автобронирование» appear only with **Auto-book permission**, plus settings, reminder options, cancel confirmation, reactivation, and cutoff buttons.

Run the checks with:

```bash
uv run pytest -q
uv run ruff check src tests
uv run mypy src
```
