# Telegram commands

Commands handled by `Command(...)` and `CommandStart()` filters in
`src/bus_bot/drivers/telegram/routers/`. Menu buttons and inline callbacks are
described on the Learn pages.

## /start

Starts or resumes a conversation. It clears the current FSM state, creates or
updates the user profile, shows the access screen to an inactive user, and sends
the main menu to an active user or the admin. Learn:
[Registration](../learn/users-and-access.md#registration).

## /menu

For active users. Clears the current state and sends the main menu again. Learn:
[User](../learn/users-and-access.md#user).

## /register

Opens the invite-code entry screen. An active user is told they are already
registered; the admin is activated without a code. Learn:
[Registration](../learn/users-and-access.md#registration).

## /cancel

Clears the current FSM state and confirms cancellation. Inactive users are sent
back to the access screen. Learn:
[Registration](../learn/users-and-access.md#registration).

## /find

For active users. Opens the search date picker with recent searches. Learn:
[Search rules](../learn/ride-search.md#search-rules).

## /track

For active users. Opens the tracked-rides screen, or starts the add-track flow
when there are no active tracks. Learn:
[Tracked ride](../learn/tracking-and-reminders.md#tracked-ride).

## /notify

For active users. Opens the notify-subscriptions screen, or starts the add-date
flow when there are no active subscriptions. Learn:
[Notify subscription](../learn/tracking-and-reminders.md#notify-subscription).

## /feedback

Starts the feedback flow for any Telegram user. The user writes text, confirms
it, and the bot stores and forwards it to the administrator. Learn:
[Feedback](../learn/admin.md#feedback).

## /help

For active users. Shows the short help text stored in the message catalog. Learn:
[User](../learn/users-and-access.md#user).

## /description

Shows the bot description and version. An active user also receives current
statistics: user count, active notify dates, and active tracked rides. Learn:
[Application lifecycle](../learn/architecture.md#application-lifecycle).

## /extra

Shows the extra information text from the message catalog. Learn:
[How Bus Bot works](../learn/index.md).

## /secret

Sends a spoiler-formatted reply and notifies the administrator that the user
sent the command. Learn: [Admin](../learn/users-and-access.md#admin).
