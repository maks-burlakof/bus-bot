from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from datetime import UTC, date, datetime, time
from typing import Any

from pymongo import ReturnDocument, UpdateOne
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.mongo_client import AsyncMongoClient
from pymongo.errors import CollectionInvalid, DuplicateKeyError

from bus_bot.domain.constants import (
    DEFAULT_AUTO_BOOK_TRACK_LIMIT,
    DEFAULT_NOTIFY_LIMIT,
    DEFAULT_REMINDER_HOURS,
    DEFAULT_TRACK_LIMIT,
)
from bus_bot.domain.models import (
    AccessRequest,
    AccessRequestStatus,
    Announcement,
    AtlasAccount,
    AtlasAccountStatus,
    AutoBookOrder,
    AutoBookOrderStatus,
    BannedUser,
    FavoriteRoute,
    FeedbackMessage,
    FeedbackStatus,
    InviteCode,
    NotifyStatus,
    NotifySubscription,
    PassengerProfile,
    SearchHistoryEntry,
    SystemState,
    SystemStateKey,
    TelegramProfile,
    TrackedRide,
    TrackStatus,
    User,
    UserRole,
)

Document = dict[str, Any]
Collection = AsyncCollection[Document]

_COLLECTION_NAMES = (
    "users",
    "invite_codes",
    "access_requests",
    "banned_users",
    "notify_subscriptions",
    "tracked_rides",
    "search_history",
    "favorite_routes",
    "system_state",
    "feedback_messages",
    "announcements",
    "atlas_accounts",
    "passenger_profiles",
    "auto_book_orders",
    "counters",
)


def _dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)
    if isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    raise TypeError(f"Unsupported datetime value: {type(value)!r}")


def _opt_dt(value: Any) -> datetime | None:
    return _dt(value) if value is not None else None


def _user(doc: Document) -> User:
    return User(
        user_id=int(doc["_id"]),
        chat_id=int(doc["chat_id"]),
        username=doc.get("username"),
        first_name=doc.get("first_name"),
        last_name=doc.get("last_name"),
        language_code=doc.get("language_code"),
        is_active=bool(doc.get("is_active", True)),
        role=UserRole(doc.get("role", "user")),
        timezone=str(doc.get("timezone", "Europe/Minsk")),
        created_at=_dt(doc["created_at"]),
        updated_at=_dt(doc["updated_at"]),
        last_seen_at=_opt_dt(doc.get("last_seen_at")),
        auto_book_enabled=bool(doc.get("auto_book_enabled", False)),
        auto_book_track_limit=int(doc.get("auto_book_track_limit", DEFAULT_AUTO_BOOK_TRACK_LIMIT)),
        notify_limit=int(doc.get("notify_limit", DEFAULT_NOTIFY_LIMIT)),
        track_limit=int(doc.get("track_limit", DEFAULT_TRACK_LIMIT)),
        reminder_hours=int(doc.get("reminder_hours", DEFAULT_REMINDER_HOURS)),
    )


def _invite(doc: Document) -> InviteCode:
    return InviteCode(
        code=str(doc["_id"]),
        created_at=_dt(doc["created_at"]),
        created_by=int(doc["created_by"]) if doc.get("created_by") is not None else None,
        used_by=int(doc["used_by"]) if doc.get("used_by") is not None else None,
        used_at=_opt_dt(doc.get("used_at")),
        revoked_at=_opt_dt(doc.get("revoked_at")),
    )


def _access(doc: Document) -> AccessRequest:
    return AccessRequest(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        status=AccessRequestStatus(doc["status"]),
        created_at=_dt(doc["created_at"]),
        decided_at=_opt_dt(doc.get("decided_at")),
        decided_by=int(doc["decided_by"]) if doc.get("decided_by") is not None else None,
    )


def _banned(doc: Document) -> BannedUser:
    return BannedUser(
        user_id=int(doc["_id"]),
        banned_at=_dt(doc["banned_at"]),
        banned_by=int(doc["banned_by"]) if doc.get("banned_by") is not None else None,
    )


def _notify(doc: Document) -> NotifySubscription:
    return NotifySubscription(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        travel_date=date.fromisoformat(str(doc["travel_date"])),
        status=NotifyStatus(doc["status"]),
        created_at=_dt(doc["created_at"]),
        notified_at=_opt_dt(doc.get("notified_at")),
    )


def _track(doc: Document) -> TrackedRide:
    return TrackedRide(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        travel_date=date.fromisoformat(str(doc["travel_date"])),
        city_from=str(doc["city_from"]),
        city_to=str(doc["city_to"]),
        departure_time=time.fromisoformat(str(doc["departure_time"])),
        status=TrackStatus(doc["status"]),
        checks_count=int(doc.get("checks_count", 0)),
        last_checked_at=_opt_dt(doc.get("last_checked_at")),
        last_free_seats=int(doc["last_free_seats"]) if doc.get("last_free_seats") is not None else None,
        last_price=int(doc["last_price"]) if doc.get("last_price") is not None else None,
        created_at=_dt(doc["created_at"]),
        updated_at=_dt(doc["updated_at"]),
        found_at=_opt_dt(doc.get("found_at")),
        auto_book=bool(doc.get("auto_book", False)),
        retry_at=_opt_dt(doc.get("retry_at")),
        auto_book_disabled_at=_opt_dt(doc.get("auto_book_disabled_at")),
    )


def _search(doc: Document) -> SearchHistoryEntry:
    return SearchHistoryEntry(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        travel_date=date.fromisoformat(str(doc["travel_date"])),
        city_from=str(doc["city_from"]),
        city_to=str(doc["city_to"]),
        use_count=int(doc.get("use_count", 1)),
        created_at=_dt(doc["created_at"]),
        last_used_at=_dt(doc["last_used_at"]),
    )


def _favorite(doc: Document) -> FavoriteRoute:
    return FavoriteRoute(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        city_from=str(doc["city_from"]),
        city_to=str(doc["city_to"]),
        label=doc.get("label"),
        created_at=_dt(doc["created_at"]),
    )


def _feedback(doc: Document) -> FeedbackMessage:
    return FeedbackMessage(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        text=str(doc["text"]),
        status=FeedbackStatus(doc["status"]),
        created_at=_dt(doc["created_at"]),
        forwarded_at=_opt_dt(doc.get("forwarded_at")),
    )


def _announcement(doc: Document) -> Announcement:
    return Announcement(
        id=int(doc["_id"]),
        text=str(doc["text"]),
        created_by=int(doc["created_by"]) if doc.get("created_by") is not None else None,
        created_at=_dt(doc["created_at"]),
        sent_count=int(doc.get("sent_count", 0)),
        failed_count=int(doc.get("failed_count", 0)),
    )


def _atlas_account(doc: Document) -> AtlasAccount:
    return AtlasAccount(
        user_id=int(doc["_id"]),
        phone=str(doc["phone"]),
        atlas_user_id=int(doc["atlas_user_id"]) if doc.get("atlas_user_id") is not None else None,
        status=AtlasAccountStatus(doc.get("status", "active")),
        created_at=_dt(doc["created_at"]),
        updated_at=_dt(doc["updated_at"]),
        verified_at=_opt_dt(doc.get("verified_at")),
    )


def _passenger_profile(doc: Document) -> PassengerProfile:
    return PassengerProfile(
        user_id=int(doc["_id"]),
        first_name=str(doc["first_name"]),
        last_name=str(doc["last_name"]),
        created_at=_dt(doc["created_at"]),
        updated_at=_dt(doc["updated_at"]),
    )


def _auto_book_order(doc: Document) -> AutoBookOrder:
    travel_date = doc.get("travel_date")
    departure_time = doc.get("departure_time")
    return AutoBookOrder(
        id=int(doc["_id"]),
        user_id=int(doc["user_id"]),
        track_id=int(doc["track_id"]) if doc.get("track_id") is not None else None,
        atlas_order_id=str(doc["atlas_order_id"]),
        ride_id=str(doc["ride_id"]),
        status=AutoBookOrderStatus(doc["status"]),
        city_from=str(doc["city_from"]),
        city_to=str(doc["city_to"]),
        travel_date=date.fromisoformat(str(travel_date)) if travel_date else None,
        departure_time=time.fromisoformat(str(departure_time)) if departure_time else None,
        passenger_name=str(doc["passenger_name"]),
        pickup_stop=str(doc["pickup_stop"]),
        discharge_stop=str(doc["discharge_stop"]),
        price=int(doc.get("price", 0)),
        ticket_number=doc.get("ticket_number"),
        error=doc.get("error"),
        created_at=_dt(doc["created_at"]),
        updated_at=_dt(doc["updated_at"]),
        reminder_sent_at=_opt_dt(doc.get("reminder_sent_at")),
    )


class MongoDatabase:
    def __init__(self, url: str, database_name: str = "bus_bot") -> None:
        self._client: AsyncMongoClient[Document] = AsyncMongoClient(
            url,
            tz_aware=True,
            appname="bus-bot",
        )
        self._database = self._client[database_name]
        self._in_transaction: ContextVar[bool] = ContextVar("mongo_in_transaction", default=False)
        self._counters = self._database["counters"]
        self._users = MongoUserRepository(self._database["users"], self)
        self._invites = MongoInviteCodeRepository(self._database["invite_codes"])
        self._access_requests = MongoAccessRequestRepository(self._database["access_requests"], self)
        self._banned_users = MongoBannedUserRepository(self._database["banned_users"])
        self._notifications = MongoNotifyRepository(
            self._database["notify_subscriptions"],
            self._users,
            self,
        )
        self._tracks = MongoTrackRepository(self._database["tracked_rides"], self._users, self)
        self._search_history = MongoSearchHistoryRepository(self._database["search_history"], self)
        self._favorites = MongoFavoriteRepository(self._database["favorite_routes"], self)
        self._system = MongoSystemStateRepository(self._database["system_state"])
        self._feedback = MongoFeedbackRepository(self._database["feedback_messages"], self)
        self._announcements = MongoAnnouncementRepository(self._database["announcements"], self)
        self._atlas_accounts = MongoAtlasAccountRepository(self._database["atlas_accounts"])
        self._passenger_profiles = MongoPassengerProfileRepository(self._database["passenger_profiles"])
        self._auto_book_orders = MongoAutoBookOrderRepository(
            self._database["auto_book_orders"],
            self._users,
            self,
        )

    @property
    def users(self) -> MongoUserRepository:
        return self._users

    @property
    def invites(self) -> MongoInviteCodeRepository:
        return self._invites

    @property
    def access_requests(self) -> MongoAccessRequestRepository:
        return self._access_requests

    @property
    def banned_users(self) -> MongoBannedUserRepository:
        return self._banned_users

    @property
    def notifications(self) -> MongoNotifyRepository:
        return self._notifications

    @property
    def tracks(self) -> MongoTrackRepository:
        return self._tracks

    @property
    def search_history(self) -> MongoSearchHistoryRepository:
        return self._search_history

    @property
    def favorites(self) -> MongoFavoriteRepository:
        return self._favorites

    @property
    def system(self) -> MongoSystemStateRepository:
        return self._system

    @property
    def feedback(self) -> MongoFeedbackRepository:
        return self._feedback

    @property
    def announcements(self) -> MongoAnnouncementRepository:
        return self._announcements

    @property
    def atlas_accounts(self) -> MongoAtlasAccountRepository:
        return self._atlas_accounts

    @property
    def passenger_profiles(self) -> MongoPassengerProfileRepository:
        return self._passenger_profiles

    @property
    def auto_book_orders(self) -> MongoAutoBookOrderRepository:
        return self._auto_book_orders

    async def connect(self) -> None:
        await self._client.admin.command("ping")
        existing = set(await self._database.list_collection_names())
        for name in _COLLECTION_NAMES:
            if name in existing:
                continue
            # Another process may have created the collection concurrently.
            with suppress(CollectionInvalid):
                await self._database.create_collection(name)

        await self._users.collection.create_index(
            [("chat_id", 1), ("updated_at", -1)],
            name="idx_users_chat_updated",
        )
        await self._access_requests.collection.create_index(
            "user_id",
            unique=True,
            partialFilterExpression={"status": "pending"},
            name="uq_access_pending",
        )
        await self._access_requests.collection.create_index([("status", 1), ("created_at", 1)])
        await self._access_requests.collection.create_index(
            [("user_id", 1), ("created_at", -1), ("_id", -1)],
            name="idx_access_user_created",
        )
        await self._notifications.collection.create_index(
            [("user_id", 1), ("travel_date", 1)],
            unique=True,
            partialFilterExpression={"status": "active"},
            name="uq_notify_active",
        )
        await self._notifications.collection.create_index([("status", 1), ("travel_date", 1)])
        await self._tracks.collection.create_index(
            [("user_id", 1), ("travel_date", 1), ("city_from", 1), ("city_to", 1), ("departure_time", 1)],
            unique=True,
            partialFilterExpression={"status": "active"},
            name="uq_track_active",
        )
        await self._tracks.collection.create_index(
            [("status", 1), ("travel_date", 1), ("departure_time", 1), ("_id", 1)],
            name="idx_track_due",
        )
        await self._tracks.collection.create_index(
            [("user_id", 1), ("status", 1), ("travel_date", 1), ("departure_time", 1)],
            name="idx_track_user_status_date",
        )
        await self._tracks.collection.create_index(
            [("status", 1), ("travel_date", 1), ("city_from", 1), ("city_to", 1), ("departure_time", 1)],
            name="idx_track_route",
        )
        await self._tracks.collection.create_index(
            [("user_id", 1), ("created_at", -1), ("_id", -1)],
            name="idx_track_user_created",
        )
        await self._tracks.collection.create_index(
            [("user_id", 1), ("updated_at", -1), ("_id", -1)],
            name="idx_track_user_updated",
        )
        await self._search_history.collection.create_index(
            [("user_id", 1), ("travel_date", 1), ("city_from", 1), ("city_to", 1)],
            unique=True,
        )
        await self._search_history.collection.create_index(
            [("user_id", 1), ("last_used_at", -1), ("_id", -1)],
            name="idx_search_user_last_used",
        )
        await self._favorites.collection.create_index(
            [("user_id", 1), ("city_from", 1), ("city_to", 1)],
            unique=True,
        )
        await self._favorites.collection.create_index(
            [("user_id", 1), ("created_at", -1), ("_id", -1)],
            name="idx_favorites_user_created",
        )
        await self._feedback.collection.create_index([("status", 1), ("created_at", 1)])
        await self._feedback.collection.create_index(
            [("created_at", -1), ("_id", -1)],
            name="idx_feedback_created",
        )
        await self._auto_book_orders.collection.create_index([("user_id", 1), ("created_at", 1)])
        await self._auto_book_orders.collection.create_index(
            [("track_id", 1), ("status", 1), ("_id", -1)],
            name="idx_auto_book_track_status",
        )
        await self._auto_book_orders.collection.create_index("atlas_order_id", unique=True)
        await self._invites.collection.create_index(
            [("used_at", 1), ("revoked_at", 1), ("created_at", 1)],
            name="idx_invites_available",
        )

    async def drop(self) -> None:
        await self._client.drop_database(self._database.name)

    async def close(self) -> None:
        await self._client.close()

    async def next_id(self, name: str) -> int:
        document = await self._counters.find_one_and_update(
            {"_id": name},
            {"$inc": {"value": 1}},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError(f"Failed to allocate id for {name}")
        return int(document["value"])

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        if self._in_transaction.get():
            raise RuntimeError("Nested transactions are not supported")
        token = self._in_transaction.set(True)
        try:
            # bind() makes every PyMongo operation in this task use the session.
            async with self._client.start_session() as session, session.bind(end_session=False):
                transaction = await session.start_transaction()
                async with transaction:
                    yield
        finally:
            self._in_transaction.reset(token)


class MongoUserRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def get(self, user_id: int) -> User | None:
        document = await self.collection.find_one({"_id": user_id})
        return _user(document) if document else None

    async def get_by_chat_id(self, chat_id: int) -> User | None:
        document = await self.collection.find_one({"chat_id": chat_id}, sort=[("updated_at", -1)])
        return _user(document) if document else None

    async def get_many(self, user_ids: set[int]) -> dict[int, User]:
        if not user_ids:
            return {}
        cursor = self.collection.find({"_id": {"$in": list(user_ids)}})
        users: dict[int, User] = {}
        async for document in cursor:
            user = _user(document)
            users[user.user_id] = user
        return users

    async def list_all(self) -> list[User]:
        cursor = self.collection.find({}).sort("_id", 1)
        return [_user(document) async for document in cursor]

    async def list_active(self) -> list[User]:
        cursor = self.collection.find({"is_active": True}).sort("_id", 1)
        return [_user(document) async for document in cursor]

    async def create(
        self,
        profile: TelegramProfile,
        *,
        role: UserRole,
        timezone: str,
        now: datetime,
        is_active: bool = True,
    ) -> User:
        document = {
            "chat_id": profile.chat_id,
            "username": profile.username,
            "first_name": profile.first_name,
            "last_name": profile.last_name,
            "language_code": profile.language_code,
            "is_active": is_active,
            "role": role.value,
            "timezone": timezone,
            "created_at": now,
            "updated_at": now,
            "last_seen_at": now,
            "auto_book_enabled": False,
            "auto_book_track_limit": DEFAULT_AUTO_BOOK_TRACK_LIMIT,
            "notify_limit": DEFAULT_NOTIFY_LIMIT,
            "track_limit": DEFAULT_TRACK_LIMIT,
            "reminder_hours": DEFAULT_REMINDER_HOURS,
        }
        stored = await self.collection.find_one_and_update(
            {"_id": profile.user_id},
            {"$setOnInsert": document},
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if stored is None:
            raise RuntimeError("Failed to create user")
        return _user(stored)

    async def update_profile(self, profile: TelegramProfile, now: datetime) -> User | None:
        document = await self.collection.find_one_and_update(
            {"_id": profile.user_id},
            {
                "$set": {
                    "chat_id": profile.chat_id,
                    "username": profile.username,
                    "first_name": profile.first_name,
                    "last_name": profile.last_name,
                    "language_code": profile.language_code,
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _user(document) if document else None

    async def touch(self, user_id: int, now: datetime) -> None:
        await self.collection.update_one(
            {"_id": user_id},
            {"$set": {"last_seen_at": now, "updated_at": now}},
        )

    async def set_active(self, user_id: int, active: bool, now: datetime) -> User | None:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {"$set": {"is_active": active, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _user(document) if document else None

    async def set_auto_book(
        self,
        user_id: int,
        *,
        enabled: bool,
        limit: int,
        now: datetime,
    ) -> User | None:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {
                    "auto_book_enabled": enabled,
                    "auto_book_track_limit": limit,
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _user(document) if document else None

    async def set_limits(
        self,
        user_id: int,
        *,
        notify_limit: int,
        track_limit: int,
        now: datetime,
    ) -> User | None:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {
                    "notify_limit": notify_limit,
                    "track_limit": track_limit,
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _user(document) if document else None

    async def set_reminder_hours(
        self,
        user_id: int,
        *,
        hours: int,
        now: datetime,
    ) -> User | None:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {"$set": {"reminder_hours": hours, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _user(document) if document else None

    async def count(self) -> int:
        return int(await self.collection.count_documents({}))


class MongoInviteCodeRepository:
    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    async def get(self, code: str) -> InviteCode | None:
        document = await self.collection.find_one({"_id": code})
        return _invite(document) if document else None

    async def list_available(self) -> list[InviteCode]:
        cursor = self.collection.find({"used_at": None, "revoked_at": None}).sort("created_at", 1)
        return [_invite(document) async for document in cursor]

    async def create_many(
        self,
        codes: list[str],
        *,
        created_by: int | None,
        now: datetime,
    ) -> None:
        if not codes:
            return
        await self.collection.bulk_write(
            [
                UpdateOne(
                    {"_id": code},
                    {"$setOnInsert": {"created_at": now, "created_by": created_by}},
                    upsert=True,
                )
                for code in codes
            ]
        )

    async def mark_used(self, code: str, user_id: int, now: datetime) -> bool:
        result = await self.collection.update_one(
            {"_id": code, "used_at": None, "revoked_at": None},
            {"$set": {"used_by": user_id, "used_at": now}},
        )
        return int(result.modified_count) > 0

    async def revoke(self, code: str, now: datetime) -> bool:
        result = await self.collection.update_one(
            {"_id": code, "revoked_at": None},
            {"$set": {"revoked_at": now}},
        )
        return int(result.modified_count) > 0

    async def clear(self) -> int:
        result = await self.collection.delete_many({})
        return int(result.deleted_count)

    async def count_available(self) -> int:
        return int(await self.collection.count_documents({"used_at": None, "revoked_at": None}))


class MongoAccessRequestRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def get(self, request_id: int) -> AccessRequest | None:
        document = await self.collection.find_one({"_id": request_id})
        return _access(document) if document else None

    async def latest(self, user_id: int) -> AccessRequest | None:
        document = await self.collection.find_one(
            {"user_id": user_id},
            sort=[("created_at", -1), ("_id", -1)],
        )
        return _access(document) if document else None

    async def get_pending(self, user_id: int) -> AccessRequest | None:
        document = await self.collection.find_one({"user_id": user_id, "status": "pending"})
        return _access(document) if document else None

    async def list_pending(self) -> list[AccessRequest]:
        cursor = self.collection.find({"status": "pending"}).sort([("created_at", 1), ("_id", 1)])
        return [_access(document) async for document in cursor]

    async def list_history(self) -> list[AccessRequest]:
        cursor = self.collection.find({"status": {"$ne": AccessRequestStatus.PENDING.value}}).sort(
            [("decided_at", -1), ("_id", -1)]
        )
        return [_access(document) async for document in cursor]

    async def create(self, user_id: int, now: datetime) -> AccessRequest:
        pending = await self.get_pending(user_id)
        if pending is not None:
            return pending
        request_id = await self._db.next_id("access_requests")
        try:
            await self.collection.insert_one(
                {
                    "_id": request_id,
                    "user_id": user_id,
                    "status": AccessRequestStatus.PENDING.value,
                    "created_at": now,
                    "decided_at": None,
                    "decided_by": None,
                }
            )
        except DuplicateKeyError:
            pending = await self.get_pending(user_id)
            if pending is None:
                raise
            return pending
        return AccessRequest(
            id=request_id,
            user_id=user_id,
            status=AccessRequestStatus.PENDING,
            created_at=now,
            decided_at=None,
            decided_by=None,
        )

    async def decide(
        self,
        request_id: int,
        status: AccessRequestStatus,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None:
        document = await self.collection.find_one_and_update(
            {"_id": request_id, "status": "pending"},
            {"$set": {"status": status.value, "decided_at": now, "decided_by": decided_by}},
            return_document=ReturnDocument.AFTER,
        )
        return _access(document) if document else None

    async def approve_rejected(
        self,
        request_id: int,
        decided_by: int | None,
        now: datetime,
    ) -> AccessRequest | None:
        document = await self.collection.find_one_and_update(
            {"_id": request_id, "status": AccessRequestStatus.REJECTED.value},
            {
                "$set": {
                    "status": AccessRequestStatus.APPROVED.value,
                    "decided_at": now,
                    "decided_by": decided_by,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _access(document) if document else None

    async def count_pending(self) -> int:
        return int(await self.collection.count_documents({"status": "pending"}))


class MongoBannedUserRepository:
    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    async def get(self, user_id: int) -> BannedUser | None:
        document = await self.collection.find_one({"_id": user_id})
        return _banned(document) if document else None

    async def list_all(self) -> list[BannedUser]:
        cursor = self.collection.find({}).sort([("banned_at", 1), ("_id", 1)])
        return [_banned(document) async for document in cursor]

    async def add(self, user_id: int, *, banned_by: int | None, now: datetime) -> BannedUser:
        await self.collection.update_one(
            {"_id": user_id},
            {"$setOnInsert": {"banned_at": now, "banned_by": banned_by}},
            upsert=True,
        )
        banned = await self.get(user_id)
        if banned is None:
            raise RuntimeError("Failed to ban user")
        return banned

    async def remove(self, user_id: int) -> bool:
        result = await self.collection.delete_one({"_id": user_id})
        return int(result.deleted_count) > 0


class MongoNotifyRepository:
    def __init__(self, collection: Collection, users: MongoUserRepository, db: MongoDatabase) -> None:
        self.collection = collection
        self._users = users
        self._db = db

    async def get(self, subscription_id: int) -> NotifySubscription | None:
        document = await self.collection.find_one({"_id": subscription_id})
        return _notify(document) if document else None

    async def list_active(self, user_id: int) -> list[NotifySubscription]:
        cursor = self.collection.find({"user_id": user_id, "status": "active"}).sort("travel_date", 1)
        return [_notify(document) async for document in cursor]

    async def get_active_for_date(self, user_id: int, travel_date: date) -> NotifySubscription | None:
        document = await self.collection.find_one(
            {"user_id": user_id, "travel_date": travel_date.isoformat(), "status": "active"}
        )
        return _notify(document) if document else None

    async def create(self, user_id: int, travel_date: date, now: datetime) -> NotifySubscription:
        subscription_id = await self._db.next_id("notify_subscriptions")
        await self.collection.insert_one(
            {
                "_id": subscription_id,
                "user_id": user_id,
                "travel_date": travel_date.isoformat(),
                "status": NotifyStatus.ACTIVE.value,
                "created_at": now,
                "notified_at": None,
            }
        )
        return NotifySubscription(
            id=subscription_id,
            user_id=user_id,
            travel_date=travel_date,
            status=NotifyStatus.ACTIVE,
            created_at=now,
            notified_at=None,
        )

    async def cancel(self, subscription_id: int, user_id: int, now: datetime) -> NotifySubscription | None:
        document = await self.collection.find_one_and_update(
            {"_id": subscription_id, "user_id": user_id, "status": "active"},
            {"$set": {"status": NotifyStatus.CANCELLED.value}},
            return_document=ReturnDocument.AFTER,
        )
        return _notify(document) if document else None

    async def mark_notified(self, subscription_id: int, now: datetime) -> None:
        await self.collection.update_one(
            {"_id": subscription_id, "status": "active"},
            {"$set": {"status": NotifyStatus.NOTIFIED.value, "notified_at": now}},
        )

    async def expire(self, subscription_id: int) -> None:
        await self.collection.update_one(
            {"_id": subscription_id, "status": "active"},
            {"$set": {"status": NotifyStatus.EXPIRED.value}},
        )

    async def list_due(self, horizon: date) -> list[tuple[NotifySubscription, User]]:
        cursor = self.collection.find({"status": "active", "travel_date": {"$lte": horizon.isoformat()}}).sort(
            [("travel_date", 1), ("_id", 1)]
        )
        subscriptions = [_notify(document) async for document in cursor]
        users = await self._users.get_many({item.user_id for item in subscriptions})
        result: list[tuple[NotifySubscription, User]] = []
        for subscription in subscriptions:
            user = users.get(subscription.user_id)
            if user is not None and user.is_active:
                result.append((subscription, user))
        return result

    async def count_active(self) -> int:
        return int(await self.collection.count_documents({"status": "active"}))


class MongoTrackRepository:
    def __init__(self, collection: Collection, users: MongoUserRepository, db: MongoDatabase) -> None:
        self.collection = collection
        self._users = users
        self._db = db

    async def get(self, track_id: int) -> TrackedRide | None:
        document = await self.collection.find_one({"_id": track_id})
        return _track(document) if document else None

    async def get_active(self, track_id: int, user_id: int) -> TrackedRide | None:
        document = await self.collection.find_one({"_id": track_id, "user_id": user_id, "status": "active"})
        return _track(document) if document else None

    async def list_active(self, user_id: int) -> list[TrackedRide]:
        cursor = self.collection.find({"user_id": user_id, "status": "active"}).sort(
            [("travel_date", 1), ("departure_time", 1)]
        )
        return [_track(document) async for document in cursor]

    async def list_active_all(self) -> list[tuple[TrackedRide, User]]:
        cursor = self.collection.find({"status": "active"}).sort(
            [("travel_date", 1), ("departure_time", 1), ("_id", 1)]
        )
        tracks = [_track(document) async for document in cursor]
        users = await self._users.get_many({item.user_id for item in tracks})
        result: list[tuple[TrackedRide, User]] = []
        for track in tracks:
            user = users.get(track.user_id)
            if user is not None and user.is_active:
                result.append((track, user))
        return result

    async def find_active(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> TrackedRide | None:
        document = await self.collection.find_one(
            {
                "user_id": user_id,
                "travel_date": travel_date.isoformat(),
                "city_from": city_from,
                "city_to": city_to,
                "departure_time": departure_time.strftime("%H:%M"),
                "status": "active",
            }
        )
        return _track(document) if document else None

    async def find_inactive(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None:
        document = await self.collection.find_one(
            {
                "user_id": user_id,
                "travel_date": travel_date.isoformat(),
                "city_from": city_from,
                "city_to": city_to,
                "status": {"$ne": "active"},
            },
            sort=[("created_at", -1), ("_id", -1)],
        )
        return _track(document) if document else None

    async def find_any(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
    ) -> TrackedRide | None:
        document = await self.collection.find_one(
            {
                "user_id": user_id,
                "travel_date": travel_date.isoformat(),
                "city_from": city_from,
                "city_to": city_to,
            },
            sort=[("created_at", -1), ("_id", -1)],
        )
        return _track(document) if document else None

    async def list_inactive(self, user_id: int) -> list[TrackedRide]:
        cursor = self.collection.find({"user_id": user_id, "status": {"$ne": "active"}}).sort(
            [("created_at", -1), ("_id", -1)]
        )
        return [_track(document) async for document in cursor]

    async def create(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
        now: datetime,
    ) -> TrackedRide:
        track_id = await self._db.next_id("tracked_rides")
        await self.collection.insert_one(
            {
                "_id": track_id,
                "user_id": user_id,
                "travel_date": travel_date.isoformat(),
                "city_from": city_from,
                "city_to": city_to,
                "departure_time": departure_time.strftime("%H:%M"),
                "status": TrackStatus.ACTIVE.value,
                "checks_count": 0,
                "last_checked_at": None,
                "last_free_seats": None,
                "last_price": None,
                "created_at": now,
                "updated_at": now,
                "found_at": None,
                "auto_book": False,
                "retry_at": None,
                "auto_book_disabled_at": None,
            }
        )
        return TrackedRide(
            id=track_id,
            user_id=user_id,
            travel_date=travel_date,
            city_from=city_from,
            city_to=city_to,
            departure_time=departure_time,
            status=TrackStatus.ACTIVE,
            checks_count=0,
            last_checked_at=None,
            last_free_seats=None,
            last_price=None,
            created_at=now,
            updated_at=now,
            found_at=None,
            auto_book=False,
            retry_at=None,
            auto_book_disabled_at=None,
        )

    async def update_status(
        self,
        track_id: int,
        status: TrackStatus,
        now: datetime,
    ) -> TrackedRide | None:
        values: dict[str, Any] = {"status": status.value, "updated_at": now}
        if status in {TrackStatus.FOUND, TrackStatus.BOOKED}:
            values["found_at"] = now
        document = await self.collection.find_one_and_update(
            {"_id": track_id, "status": "active"},
            {"$set": values},
            return_document=ReturnDocument.AFTER,
        )
        return _track(document) if document else None

    async def reactivate(
        self,
        track_id: int,
        user_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        document = await self.collection.find_one_and_update(
            {
                "_id": track_id,
                "user_id": user_id,
                "status": {"$in": ["found", "booked", "cancelled"]},
            },
            {
                "$set": {
                    "status": TrackStatus.ACTIVE.value,
                    "checks_count": 0,
                    "found_at": None,
                    "retry_at": now,
                    "updated_at": now,
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        return _track(document) if document else None

    async def schedule_retry(
        self,
        track_id: int,
        retry_at: datetime,
        now: datetime,
    ) -> TrackedRide | None:
        document = await self.collection.find_one_and_update(
            {"_id": track_id, "status": {"$in": ["active", "found"]}},
            {"$set": {"status": TrackStatus.ACTIVE.value, "retry_at": retry_at, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _track(document) if document else None

    async def disable_auto_book_for_departure(
        self,
        track_id: int,
        now: datetime,
    ) -> TrackedRide | None:
        document = await self.collection.find_one_and_update(
            {
                "_id": track_id,
                "status": "active",
                "auto_book": True,
                "auto_book_disabled_at": None,
            },
            {"$set": {"auto_book": False, "auto_book_disabled_at": now, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _track(document) if document else None

    async def delete(self, track_id: int) -> bool:
        result = await self.collection.delete_one({"_id": track_id})
        return int(result.deleted_count) > 0

    async def cleanup_inactive(
        self,
        user_id: int,
        today: date,
        max_history: int,
    ) -> list[TrackedRide]:
        rows = await self.list_inactive(user_id)
        seen: set[tuple[date, str, str]] = set()
        keep: list[TrackedRide] = []
        removed_ids: list[int] = []
        for row in rows:
            if row.travel_date < today:
                removed_ids.append(row.id)
                continue
            key = (row.travel_date, row.city_from, row.city_to)
            if key in seen:
                removed_ids.append(row.id)
                continue
            seen.add(key)
            keep.append(row)
        removed_ids.extend(row.id for row in keep[max_history:])
        if removed_ids:
            await self.collection.delete_many({"_id": {"$in": removed_ids}})
        return keep[:max_history]

    async def list_recent_inactive(
        self,
        user_id: int,
        today: date,
        limit: int,
    ) -> list[TrackedRide]:
        cursor = (
            self.collection.find(
                {
                    "user_id": user_id,
                    "status": {"$ne": "active"},
                    "travel_date": {"$gte": today.isoformat()},
                }
            )
            .sort([("travel_date", 1), ("departure_time", 1)])
            .limit(limit)
        )
        return [_track(document) async for document in cursor]

    async def update_check(
        self,
        track_id: int,
        *,
        checks_count: int,
        checked_at: datetime,
        free_seats: int | None,
        price: int | None,
        now: datetime,
    ) -> None:
        await self.collection.update_one(
            {"_id": track_id},
            {
                "$set": {
                    "checks_count": checks_count,
                    "last_checked_at": checked_at,
                    "last_free_seats": free_seats,
                    "last_price": price,
                    "updated_at": now,
                }
            },
        )

    async def mark_found(
        self,
        track_id: int,
        *,
        free_seats: int,
        price: int | None,
        now: datetime,
    ) -> None:
        await self.collection.update_one(
            {"_id": track_id},
            {
                "$set": {
                    "status": TrackStatus.FOUND.value,
                    "found_at": now,
                    "last_free_seats": free_seats,
                    "last_price": price,
                    "updated_at": now,
                }
            },
        )

    async def set_auto_book(
        self,
        track_id: int,
        user_id: int,
        enabled: bool,
        now: datetime,
    ) -> TrackedRide | None:
        document = await self.collection.find_one_and_update(
            {"_id": track_id, "user_id": user_id, "status": "active"},
            {"$set": {"auto_book": enabled, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _track(document) if document else None

    async def count_active_auto_book(self, user_id: int) -> int:
        return int(await self.collection.count_documents({"user_id": user_id, "status": "active", "auto_book": True}))

    async def count_active(self) -> int:
        return int(await self.collection.count_documents({"status": "active"}))

    async def count_same_route(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        departure_time: time,
    ) -> int:
        return int(
            await self.collection.count_documents(
                {
                    "status": "active",
                    "user_id": {"$ne": user_id},
                    "travel_date": travel_date.isoformat(),
                    "city_from": city_from,
                    "city_to": city_to,
                    "departure_time": departure_time.strftime("%H:%M"),
                }
            )
        )

    async def list_history(self, user_id: int, limit: int) -> list[TrackedRide]:
        cursor = (
            self.collection.find({"user_id": user_id, "status": {"$ne": "active"}})
            .sort([("updated_at", -1), ("_id", -1)])
            .limit(limit)
        )
        return [_track(document) async for document in cursor]


class MongoSearchHistoryRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def list_recent(self, user_id: int, limit: int) -> list[SearchHistoryEntry]:
        cursor = self.collection.find({"user_id": user_id}).sort([("last_used_at", -1), ("_id", -1)]).limit(limit)
        return [_search(document) async for document in cursor]

    async def upsert(
        self,
        user_id: int,
        travel_date: date,
        city_from: str,
        city_to: str,
        now: datetime,
    ) -> SearchHistoryEntry:
        key = {
            "user_id": user_id,
            "travel_date": travel_date.isoformat(),
            "city_from": city_from,
            "city_to": city_to,
        }
        entry_id = await self._db.next_id("search_history")
        document = await self.collection.find_one_and_update(
            key,
            {
                "$setOnInsert": {"_id": entry_id, "created_at": now},
                "$inc": {"use_count": 1},
                "$set": {"last_used_at": now},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError("Failed to upsert search history")
        return _search(document)

    async def cleanup(self, user_id: int, today: date, keep_stored: int) -> None:
        await self.collection.delete_many({"user_id": user_id, "travel_date": {"$lt": today.isoformat()}})
        cursor = (
            self.collection.find({"user_id": user_id}, {"_id": 1})
            .sort([("last_used_at", -1), ("_id", -1)])
            .skip(keep_stored)
        )
        extra_ids = [int(document["_id"]) async for document in cursor]
        if extra_ids:
            await self.collection.delete_many({"_id": {"$in": extra_ids}})


class MongoFavoriteRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def list(self, user_id: int) -> list[FavoriteRoute]:
        cursor = self.collection.find({"user_id": user_id}).sort([("created_at", -1), ("_id", -1)])
        return [_favorite(document) async for document in cursor]

    async def get(self, favorite_id: int) -> FavoriteRoute | None:
        document = await self.collection.find_one({"_id": favorite_id})
        return _favorite(document) if document else None

    async def add(
        self,
        user_id: int,
        city_from: str,
        city_to: str,
        label: str | None,
        now: datetime,
    ) -> FavoriteRoute:
        key = {"user_id": user_id, "city_from": city_from, "city_to": city_to}
        favorite_id = await self._db.next_id("favorite_routes")
        document = await self.collection.find_one_and_update(
            key,
            {
                "$set": {"label": label},
                "$setOnInsert": {"_id": favorite_id, "created_at": now},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError("Failed to add favorite route")
        return _favorite(document)

    async def remove(self, favorite_id: int, user_id: int) -> bool:
        result = await self.collection.delete_one({"_id": favorite_id, "user_id": user_id})
        return int(result.deleted_count) > 0

    async def exists(self, user_id: int, city_from: str, city_to: str) -> bool:
        document = await self.collection.find_one(
            {"user_id": user_id, "city_from": city_from, "city_to": city_to},
            {"_id": 1},
        )
        return document is not None


class MongoSystemStateRepository:
    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    async def get(self, now: datetime) -> SystemState:
        documents = self.collection.find({})
        values: dict[str, str] = {}
        async for document in documents:
            values[str(document["_id"])] = str(document["value"])
        fallback = now.isoformat()

        def timestamp(key: SystemStateKey) -> datetime:
            return _dt(values.get(key.value, fallback))

        try:
            execution_time = float(values.get(SystemStateKey.REMINDER_TRACK_EXECUTION_TIME.value, "0"))
        except ValueError:
            execution_time = 0.0

        return SystemState(
            start_time=timestamp(SystemStateKey.START_TIME),
            exception_time=timestamp(SystemStateKey.EXCEPTION_TIME),
            reminder_track_time=timestamp(SystemStateKey.REMINDER_TRACK_TIME),
            reminder_track_execution_time=execution_time,
            reminder_notify_time=timestamp(SystemStateKey.REMINDER_NOTIFY_TIME),
        )

    async def set(self, key: SystemStateKey, value: str | float | datetime, now: datetime) -> None:
        if isinstance(value, datetime):
            text = value.isoformat()
        elif isinstance(value, float):
            text = str(value)
        else:
            text = value
        await self.collection.update_one(
            {"_id": key.value},
            {"$set": {"value": text, "updated_at": now}},
            upsert=True,
        )

    async def ensure_defaults(self, now: datetime) -> None:
        await self.collection.bulk_write(
            [
                UpdateOne(
                    {"_id": key.value},
                    {
                        "$setOnInsert": {
                            "value": "0" if key is SystemStateKey.REMINDER_TRACK_EXECUTION_TIME else now.isoformat(),
                            "updated_at": now,
                        }
                    },
                    upsert=True,
                )
                for key in SystemStateKey
            ]
        )


class MongoFeedbackRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def create(self, user_id: int, text: str, now: datetime) -> FeedbackMessage:
        feedback_id = await self._db.next_id("feedback_messages")
        await self.collection.insert_one(
            {
                "_id": feedback_id,
                "user_id": user_id,
                "text": text,
                "status": FeedbackStatus.NEW.value,
                "created_at": now,
                "forwarded_at": None,
            }
        )
        return FeedbackMessage(
            id=feedback_id,
            user_id=user_id,
            text=text,
            status=FeedbackStatus.NEW,
            created_at=now,
            forwarded_at=None,
        )

    async def update_status(
        self,
        feedback_id: int,
        status: FeedbackStatus,
        now: datetime,
    ) -> None:
        await self.collection.update_one(
            {"_id": feedback_id},
            {
                "$set": {
                    "status": status.value,
                    "forwarded_at": now if status is FeedbackStatus.SENT else None,
                }
            },
        )

    async def list_recent(self, limit: int) -> list[FeedbackMessage]:
        cursor = self.collection.find({}).sort([("created_at", -1), ("_id", -1)]).limit(limit)
        return [_feedback(document) async for document in cursor]


class MongoAnnouncementRepository:
    def __init__(self, collection: Collection, db: MongoDatabase) -> None:
        self.collection = collection
        self._db = db

    async def create(self, text: str, created_by: int | None, now: datetime) -> Announcement:
        announcement_id = await self._db.next_id("announcements")
        await self.collection.insert_one(
            {
                "_id": announcement_id,
                "text": text,
                "created_by": created_by,
                "created_at": now,
                "sent_count": 0,
                "failed_count": 0,
            }
        )
        return Announcement(
            id=announcement_id,
            text=text,
            created_by=created_by,
            created_at=now,
            sent_count=0,
            failed_count=0,
        )

    async def update_counts(self, announcement_id: int, sent: int, failed: int) -> None:
        await self.collection.update_one(
            {"_id": announcement_id},
            {"$set": {"sent_count": sent, "failed_count": failed}},
        )


class MongoAtlasAccountRepository:
    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    async def get(self, user_id: int) -> AtlasAccount | None:
        document = await self.collection.find_one({"_id": user_id})
        return _atlas_account(document) if document else None

    async def get_refresh_token(self, user_id: int) -> str | None:
        document = await self.collection.find_one({"_id": user_id}, {"refresh_token": 1})
        if not document:
            return None
        token = document.get("refresh_token")
        return str(token) if token else None

    async def upsert(
        self,
        user_id: int,
        *,
        phone: str,
        atlas_user_id: int | None,
        refresh_token: str,
        now: datetime,
    ) -> AtlasAccount:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {
                    "phone": phone,
                    "atlas_user_id": atlas_user_id,
                    "refresh_token": refresh_token,
                    "status": AtlasAccountStatus.ACTIVE.value,
                    "updated_at": now,
                    "verified_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError("Failed to save atlas account")
        return _atlas_account(document)

    async def update_tokens(
        self,
        user_id: int,
        *,
        refresh_token: str,
        atlas_user_id: int | None,
        now: datetime,
    ) -> AtlasAccount | None:
        values: dict[str, Any] = {"refresh_token": refresh_token, "updated_at": now}
        if atlas_user_id is not None:
            values["atlas_user_id"] = atlas_user_id
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {"$set": values},
            return_document=ReturnDocument.AFTER,
        )
        return _atlas_account(document) if document else None

    async def set_status(
        self,
        user_id: int,
        status: AtlasAccountStatus,
        now: datetime,
    ) -> AtlasAccount | None:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {"$set": {"status": status.value, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _atlas_account(document) if document else None

    async def delete(self, user_id: int) -> bool:
        result = await self.collection.delete_one({"_id": user_id})
        return int(result.deleted_count) > 0


class MongoPassengerProfileRepository:
    def __init__(self, collection: Collection) -> None:
        self.collection = collection

    async def get(self, user_id: int) -> PassengerProfile | None:
        document = await self.collection.find_one({"_id": user_id})
        return _passenger_profile(document) if document else None

    async def save(
        self,
        user_id: int,
        first_name: str,
        last_name: str,
        now: datetime,
    ) -> PassengerProfile:
        document = await self.collection.find_one_and_update(
            {"_id": user_id},
            {
                "$set": {"first_name": first_name, "last_name": last_name, "updated_at": now},
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError("Failed to save passenger profile")
        return _passenger_profile(document)

    async def delete(self, user_id: int) -> bool:
        result = await self.collection.delete_one({"_id": user_id})
        return int(result.deleted_count) > 0


class MongoAutoBookOrderRepository:
    def __init__(
        self,
        collection: Collection,
        users: MongoUserRepository,
        db: MongoDatabase,
    ) -> None:
        self.collection = collection
        self._users = users
        self._db = db

    async def create(
        self,
        user_id: int,
        *,
        track_id: int | None,
        atlas_order_id: str,
        ride_id: str,
        status: AutoBookOrderStatus,
        city_from: str,
        city_to: str,
        travel_date: date | None,
        departure_time: time | None,
        passenger_name: str,
        pickup_stop: str,
        discharge_stop: str,
        price: int,
        ticket_number: str | None,
        error: str | None,
        now: datetime,
    ) -> AutoBookOrder:
        order_id = await self._db.next_id("auto_book_orders")
        await self.collection.insert_one(
            {
                "_id": order_id,
                "user_id": user_id,
                "track_id": track_id,
                "atlas_order_id": atlas_order_id,
                "ride_id": ride_id,
                "status": status.value,
                "city_from": city_from,
                "city_to": city_to,
                "travel_date": travel_date.isoformat() if travel_date else None,
                "departure_time": departure_time.strftime("%H:%M") if departure_time else None,
                "passenger_name": passenger_name,
                "pickup_stop": pickup_stop,
                "discharge_stop": discharge_stop,
                "price": price,
                "ticket_number": ticket_number,
                "error": error,
                "created_at": now,
                "updated_at": now,
                "reminder_sent_at": None,
            }
        )
        return AutoBookOrder(
            id=order_id,
            user_id=user_id,
            track_id=track_id,
            atlas_order_id=atlas_order_id,
            ride_id=ride_id,
            status=status,
            city_from=city_from,
            city_to=city_to,
            travel_date=travel_date,
            departure_time=departure_time,
            passenger_name=passenger_name,
            pickup_stop=pickup_stop,
            discharge_stop=discharge_stop,
            price=price,
            ticket_number=ticket_number,
            error=error,
            created_at=now,
            updated_at=now,
            reminder_sent_at=None,
        )

    async def get(self, order_id: int) -> AutoBookOrder | None:
        document = await self.collection.find_one({"_id": order_id})
        return _auto_book_order(document) if document else None

    async def update_status(
        self,
        order_id: int,
        status: AutoBookOrderStatus,
        *,
        ticket_number: str | None = None,
        error: str | None = None,
        now: datetime,
    ) -> AutoBookOrder | None:
        values: dict[str, Any] = {"status": status.value, "error": error, "updated_at": now}
        if ticket_number is not None:
            values["ticket_number"] = ticket_number
        document = await self.collection.find_one_and_update(
            {"_id": order_id},
            {"$set": values},
            return_document=ReturnDocument.AFTER,
        )
        return _auto_book_order(document) if document else None

    async def get_booked_for_track(self, track_id: int) -> AutoBookOrder | None:
        document = await self.collection.find_one(
            {"track_id": track_id, "status": AutoBookOrderStatus.BOOKED.value},
            sort=[("_id", -1)],
        )
        return _auto_book_order(document) if document else None

    async def get_by_atlas_order_id(self, user_id: int, atlas_order_id: str) -> AutoBookOrder | None:
        document = await self.collection.find_one(
            {"user_id": user_id, "atlas_order_id": atlas_order_id},
            sort=[("_id", -1)],
        )
        return _auto_book_order(document) if document else None

    async def list_booked_pending_reminders(self, today: date) -> list[tuple[AutoBookOrder, User]]:
        cursor = self.collection.find(
            {
                "status": AutoBookOrderStatus.BOOKED.value,
                "reminder_sent_at": None,
                "travel_date": {"$gte": today.isoformat()},
                "departure_time": {"$ne": None},
            }
        ).sort([("travel_date", 1), ("departure_time", 1), ("_id", 1)])
        orders = [_auto_book_order(document) async for document in cursor]
        users = await self._users.get_many({order.user_id for order in orders})
        result: list[tuple[AutoBookOrder, User]] = []
        for order in orders:
            user = users.get(order.user_id)
            if user is not None and user.is_active:
                result.append((order, user))
        return result

    async def mark_reminder_sent(self, order_id: int, now: datetime) -> AutoBookOrder | None:
        document = await self.collection.find_one_and_update(
            {"_id": order_id, "reminder_sent_at": None},
            {"$set": {"reminder_sent_at": now, "updated_at": now}},
            return_document=ReturnDocument.AFTER,
        )
        return _auto_book_order(document) if document else None
