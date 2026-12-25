# Bus Bot

Telegram bot that watches bus rides and, when enabled, books tickets on Atlasbus.

## Language

**Atlas account**:
A linked Atlasbus account that lets the bot act on behalf of a **User**.
_Avoid_: Atlas profile, login, credentials

**Passenger profile**:
The default passenger's first and last name stored for a **User** for auto-booking.
_Avoid_: Saved passenger, document

**Auto-book permission**:
An admin-controlled grant allowing a **User** to use auto-booking.
_Avoid_: Auth-booking, access

**Auto-book limit**:
The maximum number of active **Auto-book tracks** a **User** may have.
_Avoid_: Track limit, quota

**Tracked ride**:
A departure a **User** asks the bot to watch.
_Avoid_: Route, reminder

**Auto-book track**:
A **Tracked ride** that a **User** has chosen to book automatically when seats become available.
_Avoid_: Auth-booking track, monitoring route

**Auto-book order**:
A cash booking created automatically on Atlasbus for an **Auto-book track**.
_Avoid_: Ticket, reservation
