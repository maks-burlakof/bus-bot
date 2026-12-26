# Tracking and reminders

Ride search answers a question once. Two background jobs answer it later: a
**Notify subscription** tells a user when a date enters the booking horizon, and
a **Tracked ride** watches one specific departure for free seats.

Both jobs run from the [Scheduler](architecture.md#scheduler). This page owns
their rules; the clock, interval, and daily run time belong to the Scheduler.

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

## Track status

A **Tracked ride** moves through these statuses:

| Status | Meaning |
| --- | --- |
| `active` | The track job is still watching the departure |
| `found` | A seats-available notification was delivered; waiting for the user or auto-book |
| `booked` | Auto-book created an order for this track |
| `expired` | The departure time has passed |
| `cancelled` | The user removed the track |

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
track `booked`. A failed auto-book attempt marks it `found` when the seats
message was delivered, so the track is not retried automatically.

## Notification delivery

Every user-facing message goes through the `Notifier` port. `AiogramNotifier`
sends or edits Telegram messages and returns a delivery result with `ok` and the
Telegram message id. Jobs use that result to decide whether a track becomes
`found`, a subscription becomes `notified`, or an auto-book progress message can
be edited later. If delivery fails, the corresponding status is not advanced.
