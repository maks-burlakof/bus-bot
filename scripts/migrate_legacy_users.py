#!/usr/bin/env python3
"""One-off migration of legacy SQLite users into the production MongoDB database.

The legacy file is supplied base64-encoded in LEGACY_USERS_DB_B64 and decoded in
memory. Only the existing users collection is read or written; no schema,
indexes, or other collections are changed.
"""

from __future__ import annotations

import base64
import os
import sqlite3
from datetime import UTC, datetime
from typing import Any

from pymongo import MongoClient
from pymongo.client_session import ClientSession

DEFAULT_LIMITS = {
    "auto_book_track_limit": 10,
    "notify_limit": 50,
    "track_limit": 10,
}
DEFAULT_TIMEZONE = "Europe/Minsk"
DEFAULT_ROLE = "user"
VERIFY_FIELDS = {
    "_id": 1,
    "is_active": 1,
    "auto_book_enabled": 1,
    "auto_book_track_limit": 1,
    "notify_limit": 1,
    "track_limit": 1,
    "timezone": 1,
}


def load_legacy_users(payload: str) -> list[dict[str, Any]]:
    try:
        raw = base64.b64decode(payload, validate=True)
    except ValueError as error:
        raise SystemExit("LEGACY_USERS_DB_B64 is not valid base64") from error
    connection = sqlite3.connect(":memory:")
    try:
        connection.deserialize(raw)
        connection.row_factory = sqlite3.Row
        rows = connection.execute("SELECT user_id, username, chat_id, level FROM users ORDER BY user_id").fetchall()
    finally:
        connection.close()
    return [
        {
            "user_id": int(row["user_id"]),
            "chat_id": int(row["chat_id"]) if row["chat_id"] is not None else int(row["user_id"]),
            "username": row["username"] or None,
            "role": "admin" if int(row["level"] or 1) == 2 else DEFAULT_ROLE,
        }
        for row in rows
    ]


def build_document(legacy: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "_id": legacy["user_id"],
        "chat_id": legacy["chat_id"],
        "username": legacy["username"],
        "first_name": None,
        "last_name": None,
        "language_code": None,
        "is_active": True,
        "role": legacy["role"],
        "timezone": DEFAULT_TIMEZONE,
        "created_at": now,
        "updated_at": now,
        "last_seen_at": None,
        "auto_book_enabled": True,
        **DEFAULT_LIMITS,
    }


def update_fields(existing: dict[str, Any], legacy: dict[str, Any], now: datetime) -> dict[str, Any]:
    fields: dict[str, Any] = {
        "is_active": True,
        "auto_book_enabled": True,
        "updated_at": now,
    }
    for key, value in DEFAULT_LIMITS.items():
        if existing.get(key) is None:
            fields[key] = value
    if not existing.get("timezone"):
        fields["timezone"] = DEFAULT_TIMEZONE
    if existing.get("role") not in ("user", "admin"):
        fields["role"] = legacy["role"]
    if existing.get("chat_id") is None:
        fields["chat_id"] = legacy["chat_id"]
    if "username" not in existing:
        fields["username"] = legacy["username"]
    if not existing.get("created_at"):
        fields["created_at"] = now
    if "last_seen_at" not in existing:
        fields["last_seen_at"] = None
    return fields


def main() -> None:
    mongodb_url = os.environ.get("MONGODB_URL", "")
    if not mongodb_url:
        raise SystemExit("MONGODB_URL is not set")
    database_name = os.environ.get("MONGODB_DATABASE", "bus_bot")
    payload = os.environ.get("LEGACY_USERS_DB_B64", "")
    if not payload:
        raise SystemExit("LEGACY_USERS_DB_B64 is not set")
    mode = os.environ.get("MODE", "dry_run")
    legacy_users = load_legacy_users(payload)
    legacy_ids = [int(user["user_id"]) for user in legacy_users]
    if len(legacy_ids) != len(set(legacy_ids)):
        raise SystemExit("legacy users contain duplicate user_id values")

    with MongoClient(mongodb_url, serverSelectionTimeoutMS=15000) as client:
        collection = client[database_name].users
        existing_docs = {int(doc["_id"]): doc for doc in collection.find({"_id": {"$in": legacy_ids}})}
        total_before = collection.count_documents({})
        print(f"mode={mode}")
        print(f"database={database_name}")
        print(f"legacy_users={len(legacy_users)}")
        print(f"production_users_before={total_before}")
        print(f"legacy_ids_already_present={len(existing_docs)}")
        print(f"planned_inserts={len(legacy_users) - len(existing_docs)}")
        print(f"planned_updates={len(existing_docs)}")
        if mode != "apply":
            print("dry_run=true; no changes written")
            return

        now = datetime.now(UTC)
        documents: list[dict[str, Any]] = []
        updates: list[tuple[int, dict[str, Any]]] = []
        for legacy in legacy_users:
            existing = existing_docs.get(int(legacy["user_id"]))
            if existing is None:
                documents.append(build_document(legacy, now))
            else:
                fields = update_fields(existing, legacy, now)
                if fields:
                    updates.append((int(legacy["user_id"]), fields))

        def apply_changes(session: ClientSession) -> None:
            if documents:
                collection.insert_many(documents, session=session, ordered=True)
            for user_id, fields in updates:
                collection.update_one({"_id": user_id}, {"$set": fields}, session=session)

        with client.start_session() as session:
            session.with_transaction(apply_changes)

        migrated = list(collection.find({"_id": {"$in": legacy_ids}}, VERIFY_FIELDS))
        print(f"verified_users={len(migrated)}")
        print(f"verified_active={sum(1 for doc in migrated if doc.get('is_active') is True)}")
        print(f"verified_auto_book_enabled={sum(1 for doc in migrated if doc.get('auto_book_enabled') is True)}")
        print(
            "verified_default_limits="
            f"{sum(1 for doc in migrated if all(doc.get(k) == v for k, v in DEFAULT_LIMITS.items()))}"
        )
        print(f"production_users_after={collection.count_documents({})}")
        if len(migrated) != len(legacy_users):
            raise SystemExit("verification failed: not all legacy users exist in production")
        if not all(doc.get("is_active") is True and doc.get("auto_book_enabled") is True for doc in migrated):
            raise SystemExit("verification failed: access flags are not set for all users")
        if not all(doc.get(k) == v for doc in migrated for k, v in DEFAULT_LIMITS.items()):
            raise SystemExit("verification failed: default limits are not set for all users")
        print("verification=ok")


if __name__ == "__main__":
    main()
