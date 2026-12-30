# How Bus Bot works

Bus Bot watches Atlasbus minibus rides and tells a Telegram user when a ride
becomes available. The routes are short and seats disappear quickly, so checking
the site by hand is slow and easy to forget. A user wants to:

- search rides for a date without opening the website;
- be told when a travel date appears in the schedule;
- watch one specific departure and be told when free seats appear;
- optionally book a cash seat automatically when seats appear;
- receive a departure reminder about a booked trip at a chosen lead time;
- view Atlasbus orders and tickets and cancel an eligible cash booking.

The bot is a private Telegram application. It serves registered users, keeps an
administrator in control of access, and stores its state in SQLite or MongoDB.
The pages below teach the concepts in the order they build on each other.

## Learning order

1. [Architecture](architecture.md) — layers, ports and adapters, startup, and
   the scheduler.
2. [Users and access](users-and-access.md) — who may use the bot, invite codes,
   access requests, and bans.
3. [Ride search](ride-search.md) — rides, the ride provider, cities, natural
   language queries, history, and favourites.
4. [Tracking and reminders](tracking-and-reminders.md) — notify subscriptions,
   tracked rides, departure reminders, the job rules, and notification delivery.
5. [Auto-book](../auto-book.md) — linking an Atlasbus account and booking a seat
   automatically when seats appear.
6. [My tickets](my-tickets.md) — live Atlasbus orders and tickets, order
   details, cancellation, and refunds.
7. [Logging](logging.md) — structured logs, masking, log files, and the log
   viewer.
8. [Admin and feedback](admin.md) — the admin panel, feedback, announcements,
   database view, system status, and admin test.

A concept's home is the page and heading it is taught under. Reference entries
link back to these homes, and facts that belong to one home are not repeated on
other pages.
