# My tickets

The «🎫 Мои билеты» screen shows a user's Atlasbus orders and tickets and lets
the user cancel an eligible cash booking. It belongs to auto-book: the main menu
entry appears only with [Auto-book permission](../auto-book.md#auto-book-permission),
and the ticket use cases require the same permission and an active
[Atlas account](../auto-book.md#atlas-account). Viewing and cancelling tickets
does not require a **Passenger profile**.

## Atlas order

An **Atlas order** is a booking for a ride in a user's Atlasbus account. It has
an order id, status, route, departure time, pickup and discharge stops, price
and currency, payment method, carrier and bus details, and zero or more
**Atlas tickets**. Upcoming orders have status `waiting_confirmation`,
`confirmed`, `unknown`, `booked`, or `active`; other statuses belong to history.
The bot reads orders live from Atlasbus. Only an **Auto-book order** has a local
row; ordinary orders and tickets are not cached in the bot's database.

## Atlas ticket

An **Atlas ticket** is one passenger's ticket inside an **Atlas order**. It has
an id, ticket number, passenger name, seat, ticket type, status, price, paid
amount, refunded amount, and a link to open it on Atlasbus. An order may contain
several tickets. Tickets with status `cancelled` or `expired` are inactive.

## Entry and account state

The main menu shows «🎫 Мои билеты» next to «🤖 Автобронирование» when
**Auto-book permission** is on. When the permission is off, the bot answers that
auto-book features are unavailable and does not call Atlasbus; see
[Auto-book permission](../auto-book.md#auto-book-permission) for what is kept
while the permission is off.

- **No linked account.** The screen explains that an Atlasbus account is needed
  and offers «🔗 Привязать аккаунт». The button starts the same phone and SMS
  code flow as auto-book; after linking, the bot returns to «Мои билеты».
- **Expired session.** The screen says «Сессия Atlasbus истекла» and offers
  «🔄 Войти заново». When the saved phone number is known, the code prompt uses
  it directly; after verification, the bot returns to «Мои билеты». Any order
  call that receives an expired session also marks the **Atlas account**
  `expired` and opens this screen.

## Order list

The screen opens on the upcoming orders tab. Orders are loaded live from
Atlasbus on every open, tab switch, «Показать ещё», and «Обновить»; there is no
local order cache.

- «Предстоящие» requests upcoming orders oldest first. «История» requests all
  orders newest first and drops upcoming orders.
- Each page shows up to five orders. An order item shows the route, departure
  date and time, status, and price with currency.
- «Показать ещё» opens the next page when the API returned more orders.
  Switching tabs starts from the first page; «Обновить» reloads the current tab
  and page.
- Opening an order remembers the current tab and page, so «← Назад» on the order
  card returns to the same part of the list. «← Назад» on the list returns to
  the main menu.
- An API or network failure shows «Не удалось загрузить билеты. Попробуй ещё
  раз.» with «🔄 Повторить» and «← Назад».

## Order card and ride details

An order card shows the order status, route, route name, departure date and
time, pickup and discharge stops, price with currency and payment method,
carrier, bus details, driver phone when Atlasbus returns it, and the ticket
list. Each ticket line shows the passenger name, seat, ticket type, its own
status when it differs from the order status, and its price. Ticket numbers and
order ids stay in the API model for actions and are not shown in user-facing
messages.

The card buttons are:

- «🚌 Открыть заказ» — the order page on Atlasbus;
- «🎫 Открыть билет» for a single ticket, or «🎫 Билет N» for several tickets —
  the ticket link returned by Atlasbus;
- «🚏 О рейсе» — loads the ride for this order and shows the carrier, legal
  entity and address, carrier phones, bus, stop times, refund conditions,
  luggage rules, and animal rules;
- «🔄 Обновить» — reloads the order card from Atlasbus;
- cancellation buttons when the order is eligible (see below);
- «← Назад» — returns to the order list.

## Cancellation and refunds

The bot offers cancellation only when all of these hold:

- the order payment method is `cash`;
- the order is upcoming;
- the order has at least one active ticket;
- every active ticket has `paid <= 0`;
- the refund quote for the ticket says `available` and has at least one refund
  amount.

If the order is paid, uses another payment method, is not upcoming, or has no
available refund, the cancellation button is hidden. Such an order must be
cancelled on Atlasbus.

- **One active ticket.** The card shows «❌ Отменить бронь». Pressing it requests
  a refund quote and opens a confirmation with the route, departure, and refund
  total and payment methods. «✅ Да, отменить» cancels the whole order and
  re-fetches it; the card then shows «✅ Бронь отменена.».
- **Several active tickets.** There is no whole-order button. Each active ticket
  with an available refund quote gets «❌ Отменить билет N». Confirmation shows
  the route, departure, ticket passenger, and refund; confirming cancels that
  ticket and re-fetches the order. The card then shows «✅ Билет отменён.».
- «← Назад» on a confirmation screen returns to the order card without changing
  anything. If the order or ticket stops being cancellable before confirmation,
  the bot shows an alert instead of cancelling.

After a cancellation, the bot updates a matching local **Auto-book order** to
`cancelled`: cancelling the whole order does so directly, and cancelling one
ticket does so when the ticket matches the local ticket id or number or no
active tickets remain. Cancelling does not reactivate the **Tracked ride**; it
stays `booked`. The cancelled order card offers «🔄 Вернуть в отслеживание» to
return the track to `active` before departure; the same button appears after
cancelling an auto-book order from the success message. Reactivation rules live
in [Tracked ride](tracking-and-reminders.md#tracked-ride).

Atlasbus errors during cancellation are shown as an alert. An expired session
marks the **Atlas account** `expired` and opens the relink screen described
above.

## Related pages

- [Auto-book](../auto-book.md) — permission, limits, account linking, code map,
  and the Atlasbus API endpoint table;
- [Troubleshooting](../auto-book.md#troubleshooting) — common Atlasbus errors.
