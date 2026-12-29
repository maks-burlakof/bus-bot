# Admin and feedback

The administrator runs the bot for a small group of people, so access control,
support messages, announcements, and system checks live in one Telegram panel
instead of a separate web interface.

## Admin panel

The **Admin panel** is the `🛠 Админ` entry in the main menu of an
[Admin](users-and-access.md#admin). It opens a screen whose inline keyboard
contains:

- **Users** — active, inactive, and banned users with per-user settings;
- **Access requests** — pending requests with approve, reject, and ban buttons,
  a «✉️ Написать» button that opens a chat with the applicant, and the
  «🕘 Просмотр истории» screen for decided requests where a rejected request can
  be approved later; approval asks for a second confirmation;
- **Invite codes** — list, create ten codes, or recreate all codes;
- **Database view** — a read-only summary of users, active notify dates, and
  tracks;
- **System** — job timestamps, restart, and shutdown;
- **Logs** — the tail of the log file filtered by level;
- **Announcement** — send a message to every active user;
- **Test** — create a test tracked ride, optionally with auto-book.

Only an admin can call these screens; callback handlers check the admin chat id
from [ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id) or the stored
role.

## User management

The Users screen paginates users and shows active, pending, and banned state.
Opening one user provides:

- active/inactive controls: approve, deny, ban, and unban;
- the [notify, track, and auto-book limits](users-and-access.md#user-limits);
- the **Auto-book permission** toggle.

Denying an active user revokes access; banning adds the user to
[banned_users](../reference/data-model.md#banned_users) and closes a pending
[Access request](users-and-access.md#access-request). Turning off **Auto-book
permission** hides every auto-book surface, including
[My tickets](my-tickets.md), and stops booking while keeping the linked account,
passenger profile, and auto-book track flags; turning it back on restores those
tracks automatically within the current limit. Lowering an **Auto-book limit**
disables excess auto-book tracks and notifies the user. See
[Auto-book](../auto-book.md#auto-book-permission).

## Feedback

A **Feedback message** is text a user submits through
[`/feedback`](../reference/telegram.md#feedback) or the `⚙️ Ещё` menu. The bot
validates that it is not empty and at most 2000 characters, stores it in
[feedback_messages](../reference/data-model.md#feedback_messages), and forwards
it to the administrator. The stored status is `new` on creation and becomes
`sent` or `failed` depending on Telegram delivery; the user sees the same
success or failure reply. The administrator can read recent feedback from the
admin panel.

## Announcement

An **Announcement** is a message from the administrator to every active user.
The admin enters the text, confirms it, and the bot sends it sequentially to all
active users. Each send result increments `sent_count` or `failed_count`; the
record lives in [announcements](../reference/data-model.md#announcements).

## Database view

The Database view is read-only and exists for quick support checks. For each user
it lists active notify dates and active tracked rides. The full view also lists
inactive tracked rides. It does not edit data; use the user settings screen or
the corresponding feature screen for changes.

## System status

System status reads the [system_state](../reference/data-model.md#system_state)
row: application start time, last exception time, last track job time and
duration, and last notify job time. The screen can refresh those values, request
a restart, or request shutdown. On restart, the process exits the polling loop
and replaces itself with a new `python -m bus_bot` process. On shutdown, the
loop stops, the scheduler stops, and adapters close.

## Admin test

The Test screen runs `TestTrackUseCase` for the admin. It searches Витебск to
Минск from today through 30 days, skipping dates where the admin already has a
track and rides with zero free seats, and creates a real tracked ride for the
first matching ride. The default mode also enables auto-book and runs the real
booking flow. It creates a real cash order with no automatic cancellation, so
the admin should cancel it from the success message or on Atlasbus. The test does
not remove the created track. See [Auto-book](../auto-book.md#admin-test) for the
full behavior.
