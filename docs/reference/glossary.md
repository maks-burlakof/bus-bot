# Glossary

Terms used by Bus Bot documentation and code. Each term has one home in Learn;
this page is the vocabulary index.

## Atlas account

A linked Atlasbus account that lets the bot act on behalf of a **User**.
_Avoid_: Atlas profile, login, credentials. Home:
[Atlas account](../auto-book.md#atlas-account).

## Passenger profile

The default passenger's first and last name stored for a **User** for
auto-booking. _Avoid_: Default passenger. Home:
[Passenger profile](../auto-book.md#passenger-profile).

## Saved Atlas passenger

A passenger record stored in a **User**'s Atlasbus account. _Avoid_: Document.
Home: [Saved Atlas passenger](../auto-book.md#saved-atlas-passenger).

## Auto-book permission

An admin-controlled grant that enables all auto-booking features for a **User**,
including **My tickets**. Turning it off keeps the linked account, passenger
profile, and auto-book track flags. _Avoid_: Auth-booking, access. Home:
[Auto-book permission](../auto-book.md#auto-book-permission).

## Auto-book limit

The maximum number of active **Auto-book tracks** a **User** may have. _Avoid_:
Quota. Home: [Auto-book limit](../auto-book.md#auto-book-limit).

## Tracked ride

A departure a **User** asks the bot to watch. _Avoid_: Route, reminder. Home:
[Tracked ride](../learn/tracking-and-reminders.md#tracked-ride).

## Auto-book track

A **Tracked ride** that a **User** has chosen to book automatically when seats
become available. _Avoid_: Auth-booking track, monitoring route. Home:
[Auto-book track](../auto-book.md#auto-book-track).

## Departure reminder

A one-time message about a booked **Auto-book order** sent before departure at
the **User**'s chosen lead time. _Avoid_: Trip reminder, alarm. Home:
[Departure reminder](../learn/tracking-and-reminders.md#departure-reminder).

## Atlas order

A booking for a ride in a **User**'s Atlasbus account, read live by the bot.
An **Atlas order** may contain one or more **Atlas tickets**. _Avoid_: Local
order, booking cache. Home:
[Atlas order](../learn/my-tickets.md#atlas-order).

## Atlas ticket

One passenger's ticket inside an **Atlas order**, with its own id, number,
status, passenger, seat, and price. _Avoid_: Seat, booking. Home:
[Atlas ticket](../learn/my-tickets.md#atlas-ticket).

## My tickets

The «🎫 Мои билеты» screen listing a **User**'s live **Atlas orders** and
**Atlas tickets** and offering cancellation of eligible cash orders. _Avoid_:
Orders page, bookings. Home: [My tickets](../learn/my-tickets.md#my-tickets).

## Auto-book order

A local record of a cash **Atlas order** created automatically for an
**Auto-book track**. _Avoid_: Reservation. Home:
[Auto-book order](../auto-book.md#auto-book-order).

## User

A Telegram account known to the bot, stored in `users`. A user becomes active
after registration or administrator approval. _Avoid_: Client, account. Home:
[User](../learn/users-and-access.md#user).

## Admin

A user with role `admin` or the chat id in `ADMIN_CHAT_ID`. An admin bypasses
access checks and uses the admin panel. _Avoid_: Moderator, superuser. Home:
[Admin](../learn/users-and-access.md#admin).

## Invite code

A single-use registration code made of three distinct Russian words joined by
hyphens. _Avoid_: Invitation, token. Home:
[Invite code](../learn/users-and-access.md#invite-code).

## Access request

A request from an unregistered user asking an administrator for access. Its
status is `pending`, `approved`, `rejected`, or `banned`; decided requests stay
in the **Access history**. _Avoid_: Application, application form. Home:
[Access request](../learn/users-and-access.md#access-request).

## Access history

The list of decided **Access requests** shown by the «🕘 Просмотр истории»
button: user, status, creation and decision time, and deciding administrator.
_Avoid_: Access log, request archive. Home:
[Access history](../learn/users-and-access.md#access-history).

## Access chat

A message exchange between an administrator and an applicant, started from a
pending **Access request** with «✉️ Написать» and continued with «💬 Ответить на
сообщение». _Avoid_: Support ticket, dialogue. Home:
[Access chat](../learn/users-and-access.md#access-chat).

## Banned user

A user stored in `banned_users` whose updates the bot ignores. _Avoid_: Blocked
account. Home: [Banned user](../learn/users-and-access.md#banned-user).

## Ride

One search result returned by a **Ride provider** for a route and date. _Avoid_:
Bus, trip. Home: [Ride](../learn/ride-search.md#ride).

## Ride provider

An external source of ride results: Atlasbus by default, with route.by as a
fallback. _Avoid_: Search API, parser. Home:
[Ride provider](../learn/ride-search.md#ride-provider).

## Search history

A stored route and date that returned rides. _Avoid_: Recent query. Home:
[Search history](../learn/ride-search.md#search-history).

## Favorite route

A saved route pair that appears as a quick pick in search and tracking. _Avoid_:
Saved route. Home: [Favorite route](../learn/ride-search.md#favorite-route).

## Notify subscription

A travel date for which a **User** wants to be told when it enters the booking
horizon. _Avoid_: Reminder, tracked date. Home:
[Notify subscription](../learn/tracking-and-reminders.md#notify-subscription).

## Scheduler

The in-process APScheduler instance that runs the track job and notify job.
_Avoid_: Cron, worker. Home:
[Scheduler](../learn/architecture.md#scheduler).

## Feedback message

Text a user submits for the administrator, stored in `feedback_messages`.
_Avoid_: Ticket, support request. Home:
[Feedback](../learn/admin.md#feedback).

## Announcement

A message from the administrator sent to every active user. _Avoid_: Broadcast
message. Home: [Announcement](../learn/admin.md#announcement).

## System state

The key/value record of startup time, last exception time, and job execution
times. _Avoid_: Status file. Home:
[System status](../learn/admin.md#system-status).

## Release

A version `vX.Y` published by the Release workflow: an annotated tag, a GitHub
Release, and container images `vX.Y` and `latest` in GHCR. _Avoid_: Build,
version. Home: [Production deployment](../learn/architecture.md#production-deployment).

## Production deployment

A rollout of a **Release** to the production VPS, tracked as a GitHub Deployment
in the `production` environment with a success or failure status. _Avoid_:
Deploy job, rollout. Home: [Production deployment](../learn/architecture.md#production-deployment).

## Rollback

Returning production to the previous **Release** image and configuration after a
failed health check. _Avoid_: Revert, downgrade. Home:
[Production deployment](../learn/architecture.md#production-deployment).

## Structured log

A JSON record written by structlog with timestamp, level, logger, event, and
contextual fields. _Avoid_: Log line. Home:
[Structured log](../learn/logging.md#structured-log).
