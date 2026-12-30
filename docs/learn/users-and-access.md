# Users and access

The bot is private: a random Telegram user must not consume provider requests or
administrator attention. Every update from an unknown user stops at the access
screen, and a banned user is ignored completely.

## User

A **User** is a Telegram account known to the bot, stored in the
[users](../reference/data-model.md#users) table. The record holds the Telegram
profile, `is_active`, `role`, `timezone`, three limits, `reminder_hours`, and
timestamps. A user is active after registering with an invite code or after
being approved by an administrator. The administrator is always active and
keeps the role `admin`; the admin chat id comes from
[ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id) and the default
timezone from [TIMEZONE](../reference/configuration.md#timezone).

The first update from a Telegram account creates a `users` row with
`is_active = 0` and role `user` unless the account is the administrator. Active
users are allowed through `AllowedUserFilter`; inactive users see the access
screen.

## Main menu

The main menu shows two counters: «🚌 Маршруток:» for active
[Tracked rides](tracking-and-reminders.md#tracked-ride) and «🔔 Напоминаний:»
for active [Notify subscriptions](tracking-and-reminders.md#notify-subscription).
It does not show a favourites counter.

When the user has [Auto-book permission](../auto-book.md#auto-book-permission)
and an active [Atlas account](../auto-book.md#atlas-account), the bot tries to
count the user's upcoming [Atlas tickets](my-tickets.md#atlas-ticket) through the
Atlasbus API and adds «🎫 Билетов Atlasbus: N». The lookup has a short timeout
(1.5 seconds); when the API fails or times out, or the account is missing or
expired, the ticket line is omitted and the menu stays usable.

## User settings

The «⚙️ Ещё» → «⚙️ Настройки» screen holds personal user settings.

- **⏰ Напоминание перед выездом** chooses how many hours before departure the
  bot sends a [Departure reminder](tracking-and-reminders.md#departure-reminder).
  The choices are 1, 3, 6, 12, and 24 hours; the default is 3 hours. The value is
  stored in `users.reminder_hours` and applies to all booked **Auto-book orders**
  of the user. The selected option is marked with a check mark.

## Admin

An **Admin** is a user with role `admin`, or the chat id in
[ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id). The admin bypasses
access checks, can never be banned, and sees the admin panel entry in the main
menu. The [Admin and feedback](admin.md) page describes the panel.

## Invite code

An **Invite code** is a single-use code made of three distinct Russian words
joined by hyphens, such as `пиво-маршрутка-пятница`. Codes are stored in
[invite_codes](../reference/data-model.md#invite_codes). The bot normalizes
spaces and underscores to hyphens and matches case-insensitively.

Generate codes with the [bot-invite-codes](../reference/cli.md#bot-invite-codes)
CLI or from the admin panel. The CLI prints one code per line; `--n` sets the
count from 1 to 100, and `--prune` deletes every existing code, including used
ones, before generating a fresh set.

## Registration

Registration has two paths:

- the administrator is activated automatically on their first update and can use
  the bot without a code;
- a Telegram user opens [`/start`](../reference/telegram.md#start), chooses the
  invite-code button or sends [`/register`](../reference/telegram.md#register),
  and enters a valid available code.

A successful registration marks the code used, activates the user, closes any
pending access request, and sends the main menu. An already active user who
sends a code receives the existing-registration message.

## Access request

An **Access request** is a pending request from an unregistered user, stored in
[access_requests](../reference/data-model.md#access_requests). The user presses
the request-access button on the access screen. The bot creates a request with
status `pending` and sends the administrator buttons to approve, reject, or ban.

Statuses are `pending`, `approved`, `rejected`, and `banned`. There is at most
one pending request per user. A rejected user cannot create another request for
10 minutes; the reply states the remaining minutes. A pending request is
approved when an administrator presses approve, which activates the user, or
when the user registers with an invite code. Approval asks the administrator for
a second confirmation: the first «✅ Разрешить» press opens a confirmation screen
with «✅ Да, разрешить» and «❌ Отмена», and only the second press activates the
user. The user card in the admin panel has the same confirmation.

### Access chat

The administrator can message the applicant from the request notification or
the **Access requests** screen with «✉️ Написать». The applicant receives
«💬 Админ спрашивает насчёт вашей заявки:» followed by the message text and a
«💬 Ответить на сообщение» button. A reply from the applicant arrives in the
admin chat with the applicant's name, user id, and username, plus buttons to
answer again or to approve, reject, or ban the request. Every admin message has
the same reply button for the applicant, so the administrator and the applicant
can exchange messages while the request is pending. The chat works only for
pending requests: once a request is approved, rejected, or banned, its stale
reply buttons report that the request is already decided.

### Access history

The **Access requests** screen has a «🕘 Просмотр истории» button that opens the
**Access history**: decided requests, newest decision first, with the user,
status, creation time, decision time, and deciding administrator. It keeps one
entry per decided request and paginates the list. Every rejected request for an
inactive, non-banned user has an «✅ Одобрить» button: approving it later opens
the same confirmation screen, then changes the request status to `approved`,
closes any newer pending request, activates the user, and sends the same welcome
message and main menu as an immediate approval.

## Banned user

A **Banned user** is stored in [banned_users](../reference/data-model.md#banned_users).
Banning sets `is_active = 0`, records the ban, closes any pending request, and
stops the bot from answering further messages. `BannedUserMiddleware` checks the
table before handlers and ignores every message and callback from a banned user.
The administrator cannot be banned. An administrator can unban a user from the
admin panel.

## User limits

Each user has three limits:

- `notify_limit` — active [Notify subscriptions](tracking-and-reminders.md#notify-subscription);
- `track_limit` — active [Tracked rides](tracking-and-reminders.md#tracked-ride);
- `auto_book_track_limit` — active [Auto-book tracks](../auto-book.md#auto-book-track).

Defaults are 50 for notify subscriptions and 10 for tracked rides and auto-book
tracks. Administrators edit the limits per user in the admin panel; the maximum
is 50 for each. Lowering the **Auto-book limit** disables excess active
**Auto-book tracks** and notifies the user; turning **Auto-book permission** off
keeps them for later. See [Auto-book](../auto-book.md#auto-book-permission).
