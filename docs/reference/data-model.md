# Data model

SQLite schema version 9 is defined in
`src/bus_bot/adapters/db/migrations/schema.py` and applied by the focused
migration modules under `src/bus_bot/adapters/db/migrations/`; MongoDB
implements the same `Database` port in `src/bus_bot/adapters/db/mongodb.py`.
Both adapters make storage ready through `Database.prepare()`: SQLite runs
migrations when [AUTO_MIGRATE](../reference/configuration.md#auto_migrate) is
enabled, and MongoDB ensures its collections and indexes. Timestamps are UTC;
travel dates are `YYYY-MM-DD` and departure times are `HH:MM`. SQLite uses
foreign keys with `ON DELETE CASCADE` and partial unique indexes; MongoDB uses
unique and partial unique indexes, creates collections and indexes through
`prepare()` and `connect()`, and runs critical multi-record changes in
transactions. The legacy import is migration 2 and creates a backup first.
User-facing defaults for limits, reminder hours, and the default timezone live
in `src/bus_bot/domain/constants.py` and are reused by the SQLite DDL and both
adapters.

## users

One row per known Telegram user, keyed by `user_id`, with `chat_id`, profile
fields, `is_active`, `role`, `auto_book_enabled`, the three limit columns
(`auto_book_track_limit`, `notify_limit`, `track_limit`), `reminder_hours`
(default 3, allowed 1–24), `timezone`, and timestamps. Learn:
[User](../learn/users-and-access.md#user) and
[User settings](../learn/users-and-access.md#user-settings).

## notify_subscriptions

Active and historical date reminders: `user_id`, `travel_date`, `status`
(`active`, `notified`, `cancelled`, `expired`), `created_at`, `notified_at`.
A partial unique index keeps one active subscription per user and date. Learn:
[Notify subscription](../learn/tracking-and-reminders.md#notify-subscription).

## tracked_rides

Watched departures: `user_id`, `travel_date`, `city_from`, `city_to`,
`departure_time`, `status` (`active`, `found`, `booked`, `expired`,
`cancelled`), `checks_count`, `last_checked_at`, `last_free_seats`,
`last_price`, `auto_book`, `created_at`, `updated_at`, `found_at`, `retry_at`,
`auto_book_disabled_at`, with `city_from <> city_to`. `retry_at` is the earliest
next check after a failed auto-book attempt; `auto_book_disabled_at` records
the one-time bot cutoff before departure. A partial unique index prevents
duplicate active tracks for the same user, date, route, and departure time.
Learn: [Tracked ride](../learn/tracking-and-reminders.md#tracked-ride) and
[Auto-book before departure](../learn/tracking-and-reminders.md#auto-book-before-departure).

## search_history

Search entries keyed by user, travel date, and route with `use_count` and
`last_used_at`; unique on `(user_id, travel_date, city_from, city_to)`. Learn:
[Search history](../learn/ride-search.md#search-history).

## favorite_routes

Saved route pairs per user with optional `label` and `created_at`; unique on
`(user_id, city_from, city_to)`. Learn:
[Favorite route](../learn/ride-search.md#favorite-route).

## invite_codes

Invite codes keyed by `code` (length 8–64), with `created_at`, `created_by`,
`used_by`, `used_at`, and `revoked_at`. Learn:
[Invite code](../learn/users-and-access.md#invite-code).

## system_state

Key/value row holding timestamps and job durations: `start_time`,
`exception_time`, `reminder_track_time`, `reminder_track_execution_time`, and
`reminder_notify_time`. Learn:
[System status](../learn/admin.md#system-status).

## feedback_messages

User feedback: `user_id`, non-empty `text`, `status` (`new`, `sent`, `failed`),
`created_at`, and `forwarded_at`. Learn:
[Feedback](../learn/admin.md#feedback).

## announcements

Sent admin announcements: non-empty `text`, `created_by`, `created_at`,
`sent_count`, and `failed_count`. Learn:
[Announcement](../learn/admin.md#announcement).

## access_requests

Access requests: `user_id`, `status` (`pending`, `approved`, `rejected`,
`banned`), `created_at`, `decided_at`, and `decided_by`. A partial unique index
allows one pending request per user. Decided requests are kept as history;
approving a rejected request changes its status to `approved` and refreshes
`decided_at` and `decided_by`. Learn:
[Access request](../learn/users-and-access.md#access-request).

## banned_users

Banned Telegram users keyed by `user_id`, with `banned_at` and `banned_by`. Learn:
[Banned user](../learn/users-and-access.md#banned-user).

## atlas_accounts

One linked Atlasbus account per user: `phone`, `atlas_user_id`, encrypted
`refresh_token`, `status` (`active`, `expired`), timestamps, and `verified_at`.
Learn: [Atlas account](../auto-book.md#atlas-account).

## passenger_profiles

One default passenger profile per user: non-empty `first_name` and `last_name`,
with timestamps. Learn:
[Passenger profile](../auto-book.md#passenger-profile).

## auto_book_orders

Booked orders: `user_id`, nullable `track_id`, unique `atlas_order_id`,
`ride_id`, `status` (`booked`, `cancelled`, `failed`), route and travel fields,
`passenger_name`, pickup and discharge stop names, `price`, `ticket_number`,
`error`, timestamps, and `reminder_sent_at` (nullable; set once when the
departure reminder is delivered; later attempts do not overwrite it). A partial
index on `(status, reminder_sent_at, travel_date)` finds pending reminders.
Learn:
[Auto-book order](../auto-book.md#auto-book-order) and
[Departure reminder](../learn/tracking-and-reminders.md#departure-reminder).
