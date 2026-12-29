from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class RegisterStates(StatesGroup):
    waiting_for_code = State()


class AccessChatStates(StatesGroup):
    waiting_for_admin_message = State()
    waiting_for_user_reply = State()


class FeedbackStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_confirmation = State()


class AnnouncementStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_confirmation = State()


class AtlasAuthStates(StatesGroup):
    waiting_phone = State()
    waiting_code = State()


class PassengerProfileStates(StatesGroup):
    waiting_name = State()


class ExitStates(StatesGroup):
    waiting_for_confirmation = State()


class SearchStates(StatesGroup):
    waiting_for_date_for_route = State()
