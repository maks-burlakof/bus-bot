# Tracking and reminders

Ride search answers a question once. Three background jobs answer it later: a
**Notify subscription** tells a user when a date enters the booking horizon, a
**Tracked ride** watches one specific departure for free seats, and a
**Departure reminder** reminds a user about a booked trip before departure.

All three jobs run from the [Scheduler](architecture.md#scheduler). This page
owns their rules; the clock, interval, and daily run time belong to the
Scheduler.

## Notify subscription

A **Notify subscription** is a date for which the user wants a reminder when
rides appear. It is stored in
[notify_subscriptions](../reference/data-model.md#notify_subscriptions) with
status `active`, `notified`, `cancelled`, or `expired`.

A user creates a subscription from the calendar opened by
[`/notify`](../reference/telegram.md#notify). Rules:

- the date must be more than 29 days away; for a date within 29 days the bot
  replies that buses are already available;
- the user may not have more than their [notify limit](users-and-access.md#user-limits)
  active subscriptions, and the same date cannot be active twice;
- removing a subscription sets its status to `cancelled`.

The list screen also has a check button for one subscription. It calls the
provider for the configured route from
[NOTIFY_CHECK_FROM](../reference/configuration.md#notify_check_from) to
[NOTIFY_CHECK_TO](../reference/configuration.md#notify_check_to) on that date and
shows whether any rides exist.

## Notify job

The **Notify job** is the daily job created by the Scheduler. It selects active
subscriptions whose travel date is within 29 days and whose date is today or
later, sends each user a reminder, and marks the subscription `notified` when
Telegram accepts the message. A subscription whose travel date is already in the
past is marked `expired`.

The job runs at [NOTIFY_HOUR](../reference/configuration.md#notify_hour) and
[NOTIFY_MINUTE](../reference/configuration.md#notify_minute) in
[TIMEZONE](../reference/configuration.md#timezone). It can be run once from the
command line with [bot-reminder](../reference/cli.md#bot-reminder).

## Tracked ride

A **Tracked ride** is one departure a user asks the bot to watch. It is stored
in [tracked_rides](../reference/data-model.md#tracked_rides) with date, route,
departure time, status, check metadata, last seats and price, and the
`auto_book` flag.

A user creates a tracked ride from the search-like flow opened by
[`/track`](../reference/telegram.md#track):

- only a departure with zero free seats at selection time can be tracked; if
  seats are already available the bot says so instead;
- an active track with the same user, date, route, and departure time cannot be
  added twice;
- adding a track for the same route and date removes an older inactive track for
  that route;
- the number of active tracks is limited by
  [track_limit](users-and-access.md#user-limits);
- a new track starts without the `auto_book` flag, even when the user has
  **Auto-book permission**; the user opts in to an
  [Auto-book track](../auto-book.md#auto-book-track) with the 🤖 button in
  «Мои маршрутки», and tracking itself works without linking an **Atlas account**;
- removing a track sets its status to `cancelled`.

The list shows active tracks, including how many tracks share the same route.
Expired, cancelled, found, and booked history is trimmed to the most recent five
inactive tracks per user.

A track in `found`, `booked`, or `cancelled` status can be returned to tracking
with the «🔄 Вернуть в отслеживание» button. The button appears on the
seats-available notification, the auto-book success message, the message shown
after cancelling an auto-book order, and the cancelled order card in [My
tickets](my-tickets.md). Reactivation works only before departure, checks the
user [track limit](users-and-access.md#user-limits), refuses when another
active track already watches the same departure, resets the check counter,
keeps the `auto_book` flag, and schedules the track for the next track job run.

## Track status

A **Tracked ride** moves through these statuses:

| Status | Meaning |
| --- | --- |
| `active` | The track job is still watching the departure |
| `found` | A seats-available notification was delivered; waiting for the user or auto-book |
| `booked` | Auto-book created an order for this track; the track can be returned to tracking from the success message or after cancelling the order |
| `expired` | The departure time has passed |
| `cancelled` | The user removed the track; it can be returned to tracking before departure |

## Track job

The **Track job** repeats every
[TRACK_INTERVAL_SECONDS](../reference/configuration.md#track_interval_seconds)
seconds. On each run it reads all active tracks, marks tracks whose departure
has passed as `expired`, and searches for the others.

To avoid hitting the provider on every tick, the job spreads checks out. On the
departure day it searches on every run; for the next day it searches every two
runs; for two to five days ahead every four runs; beyond that every eight runs.
Runs between searches still advance the check counter. Searches are cached per
`(date, origin, destination)` within one run, so tracks on the same route share
one provider request. A track matches a ride whose departure time is the same
`HH:MM`; the job stores the latest seat count and price.

When a matching ride has free seats, the job creates a notification candidate.
The bot sends the seats-available message with a ticket link. If Telegram
delivers it, the track becomes `found`. If the track has the `auto_book` flag and
the user has **Auto-book permission**, the bot instead hands the track to the
booking flow; see [Auto-book](../auto-book.md). A successful booking marks the
track `booked`.

When auto-book fails, including when Atlasbus answers `409` and the seat is
already taken, the track stays or returns to `active` and the bot sets
`retry_at` five minutes ahead (`AUTO_BOOK_RETRY_PAUSE_SECONDS`). The track job
skips a track while `retry_at` is in the future. When seats appear again, the
bot sends the seats notification with the wording «Место снова появилось —
пробую забронировать билет» and retries auto-book; the track keeps watching
until departure or a successful booking.

## Auto-book before departure

`tracked_rides.auto_book_disabled_at` records the one-time cutoff notice. If an
active track with `auto_book` on and **Auto-book permission** on has less than
one hour left before departure
(`AUTO_BOOK_DISABLE_BEFORE_DEPARTURE_SECONDS`), the latest successful provider
search still finds no free seats, and `auto_book_disabled_at` is empty, the job
turns `auto_book` off and stamps `auto_book_disabled_at`. The bot sends a notice
that tracking is still active but auto-book was disabled by the bot, with the
button «🤖 Включить автобронирование». Pressing it enables auto-book again for
that track; the stored `auto_book_disabled_at` prevents the bot from disabling
it again. Tracks with free seats, tracks without auto-book, tracks whose user
lost **Auto-book permission**, tracks more than an hour before departure, and
runs where the provider search failed do not trigger the cutoff.

## Departure reminder

A **Departure reminder** is a one-time message about a booked **Auto-book order**
sent before departure. The user chooses how many hours before departure the bot
should send it; the default is 3 hours. The available choices are 1, 3, 6, 12,
and 24 hours. The value is stored in `users.reminder_hours` and is changed in
«⚙️ Ещё» → «⚙️ Настройки» → «⏰ Напоминание перед выездом»; see
[User settings](users-and-access.md#user-settings).

The **Departure reminder job** runs every 60 seconds from the Scheduler. It
selects **Auto-book orders** with status `booked`, no `reminder_sent_at`, and a
departure in the future whose reminder time (`departure - reminder_hours`) has
arrived. It sends a message with the route, departure date and time, pickup and
discharge stops, passenger, and cash payment line, then stores `reminder_sent_at`
when Telegram accepts the message. Recording the reminder is one-time: an order
whose `reminder_sent_at` is already set is left unchanged, and a repeated attempt
records nothing. A failed delivery is retried on the next run while the
departure is still ahead. Cancelled orders, departed orders, inactive users, and
orders whose reminder was already sent are skipped.

The message does not show ticket numbers, order ids, or other system
identifiers. Departure times use the application
[TIMEZONE](../reference/configuration.md#timezone), which defaults to
`Europe/Minsk`. The job can be run once from the command line with
[bot-reminder](../reference/cli.md#bot-reminder).

## Notification delivery

Every user-facing message goes through the `Notifier` port. `AiogramNotifier`
sends or edits Telegram messages and returns a delivery result with `ok` and the
Telegram message id. Jobs use that result to decide whether a track becomes
`found`, a subscription becomes `notified`, or an auto-book progress message can
be edited later. If delivery fails, the corresponding status is not advanced.
