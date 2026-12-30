from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_REMINDER_HOURS,
    DEFAULT_TIMEZONE,
    DEFAULT_TRACK_LIMIT,
)

LATEST_VERSION = 9
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ','now')"


def tracked_rides_table_sql(
    *,
    retry_columns: bool = True,
    if_not_exists: bool = True,
) -> str:
    create_table = "CREATE TABLE IF NOT EXISTS tracked_rides" if if_not_exists else "CREATE TABLE tracked_rides"
    retry_columns_sql = "        retry_at TEXT,\n        auto_book_disabled_at TEXT,\n" if retry_columns else ""
    return f"""
    {create_table} (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        departure_time TEXT NOT NULL CHECK (
            departure_time GLOB '[0-9][0-9]:[0-9][0-9]'
        ),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'found', 'booked', 'expired', 'cancelled')),
        checks_count INTEGER NOT NULL DEFAULT 0 CHECK (checks_count >= 0),
        last_checked_at TEXT,
        last_free_seats INTEGER CHECK (last_free_seats IS NULL OR last_free_seats >= 0),
        last_price INTEGER CHECK (last_price IS NULL OR last_price >= 0),
        auto_book INTEGER NOT NULL DEFAULT 0 CHECK (auto_book IN (0, 1)),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        found_at TEXT,
{retry_columns_sql}        CHECK (city_from <> city_to)
    ) STRICT
    """


TRACKED_RIDE_INDEX_STATEMENTS: tuple[str, ...] = (
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_track_active "
    "ON tracked_rides(user_id, travel_date, city_from, city_to, departure_time) "
    "WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_track_user_status ON tracked_rides(user_id, status, travel_date)",
    "CREATE INDEX IF NOT EXISTS idx_track_active_due ON tracked_rides(travel_date) WHERE status = 'active'",
)

SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        chat_id INTEGER NOT NULL,
        username TEXT,
        first_name TEXT,
        last_name TEXT,
        language_code TEXT,
        is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
        role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
        auto_book_enabled INTEGER NOT NULL DEFAULT 0 CHECK (auto_book_enabled IN (0, 1)),
        auto_book_track_limit INTEGER NOT NULL DEFAULT {DEFAULT_AUTO_BOOK_TRACK_LIMIT}
            CHECK (auto_book_track_limit >= 0),
        notify_limit INTEGER NOT NULL DEFAULT {DEFAULT_NOTIFY_LIMIT} CHECK (notify_limit >= 0),
        track_limit INTEGER NOT NULL DEFAULT {DEFAULT_TRACK_LIMIT} CHECK (track_limit >= 0),
        reminder_hours INTEGER NOT NULL DEFAULT {DEFAULT_REMINDER_HOURS}
            CHECK (reminder_hours BETWEEN 1 AND 24),
        timezone TEXT NOT NULL DEFAULT '{DEFAULT_TIMEZONE}',
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        last_seen_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_users_chat_id ON users(chat_id)",
    "CREATE INDEX IF NOT EXISTS idx_users_active ON users(is_active)",
    f"""
    CREATE TABLE IF NOT EXISTS notify_subscriptions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        status TEXT NOT NULL DEFAULT 'active'
            CHECK (status IN ('active', 'notified', 'cancelled', 'expired')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        notified_at TEXT
    ) STRICT
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_notify_active "
    "ON notify_subscriptions(user_id, travel_date) WHERE status = 'active'",
    "CREATE INDEX IF NOT EXISTS idx_notify_user_status ON notify_subscriptions(user_id, status, travel_date)",
    "CREATE INDEX IF NOT EXISTS idx_notify_due ON notify_subscriptions(travel_date) WHERE status = 'active'",
    tracked_rides_table_sql(),
    *TRACKED_RIDE_INDEX_STATEMENTS,
    f"""
    CREATE TABLE IF NOT EXISTS search_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        travel_date TEXT NOT NULL CHECK (
            travel_date GLOB '[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]'
        ),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        use_count INTEGER NOT NULL DEFAULT 1 CHECK (use_count > 0),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        last_used_at TEXT NOT NULL DEFAULT ({_NOW}),
        UNIQUE(user_id, travel_date, city_from, city_to),
        CHECK (city_from <> city_to)
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_search_history_user ON search_history(user_id, last_used_at DESC)",
    f"""
    CREATE TABLE IF NOT EXISTS favorite_routes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        label TEXT,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        UNIQUE(user_id, city_from, city_to),
        CHECK (city_from <> city_to)
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS invite_codes (
        code TEXT PRIMARY KEY,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        created_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL,
        used_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
        used_at TEXT,
        revoked_at TEXT,
        CHECK (length(code) BETWEEN 8 AND 64)
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_invite_codes_available "
    "ON invite_codes(code) WHERE used_at IS NULL AND revoked_at IS NULL",
    f"""
    CREATE TABLE IF NOT EXISTS system_state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL,
        updated_at TEXT NOT NULL DEFAULT ({_NOW})
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS feedback_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        text TEXT NOT NULL CHECK (length(text) > 0),
        status TEXT NOT NULL DEFAULT 'new' CHECK (status IN ('new', 'sent', 'failed')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        forwarded_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_feedback_status ON feedback_messages(status, created_at)",
    f"""
    CREATE TABLE IF NOT EXISTS announcements (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL CHECK (length(text) > 0),
        created_by INTEGER REFERENCES users(user_id) ON DELETE SET NULL,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        sent_count INTEGER NOT NULL DEFAULT 0 CHECK (sent_count >= 0),
        failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0)
    ) STRICT
    """,
)

ACCESS_SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS access_requests (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'approved', 'rejected', 'banned')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        decided_at TEXT,
        decided_by INTEGER
    ) STRICT
    """,
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_access_pending ON access_requests(user_id) WHERE status = 'pending'",
    "CREATE INDEX IF NOT EXISTS idx_access_status ON access_requests(status, created_at)",
    f"""
    CREATE TABLE IF NOT EXISTS banned_users (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        banned_at TEXT NOT NULL DEFAULT ({_NOW}),
        banned_by INTEGER
    ) STRICT
    """,
)

ATLAS_SCHEMA_STATEMENTS: tuple[str, ...] = (
    f"""
    CREATE TABLE IF NOT EXISTS atlas_accounts (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        phone TEXT NOT NULL,
        atlas_user_id INTEGER,
        refresh_token TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'expired')),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        verified_at TEXT
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS passenger_profiles (
        user_id INTEGER PRIMARY KEY REFERENCES users(user_id) ON DELETE CASCADE,
        first_name TEXT NOT NULL CHECK (length(first_name) > 0),
        last_name TEXT NOT NULL CHECK (length(last_name) > 0),
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW})
    ) STRICT
    """,
    f"""
    CREATE TABLE IF NOT EXISTS auto_book_orders (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        track_id INTEGER,
        atlas_order_id TEXT NOT NULL,
        ride_id TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('booked', 'cancelled', 'failed')),
        city_from TEXT NOT NULL,
        city_to TEXT NOT NULL,
        travel_date TEXT,
        departure_time TEXT,
        passenger_name TEXT NOT NULL,
        pickup_stop TEXT NOT NULL,
        discharge_stop TEXT NOT NULL,
        price INTEGER NOT NULL DEFAULT 0,
        ticket_number TEXT,
        error TEXT,
        created_at TEXT NOT NULL DEFAULT ({_NOW}),
        updated_at TEXT NOT NULL DEFAULT ({_NOW}),
        reminder_sent_at TEXT
    ) STRICT
    """,
    "CREATE INDEX IF NOT EXISTS idx_auto_book_orders_user ON auto_book_orders(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_auto_book_orders_track ON auto_book_orders(track_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_auto_book_order ON auto_book_orders(atlas_order_id)",
    "CREATE INDEX IF NOT EXISTS idx_auto_book_reminder "
    "ON auto_book_orders(status, reminder_sent_at, travel_date) WHERE reminder_sent_at IS NULL",
)
