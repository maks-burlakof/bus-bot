from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class RegisterStates(StatesGroup):
    waiting_for_code = State()


class FeedbackStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_confirmation = State()


class AnnouncementStates(StatesGroup):
    waiting_for_text = State()
    waiting_for_confirmation = State()


class BanStates(StatesGroup):
    waiting_for_user_id = State()


class AutoBookStates(StatesGroup):
    waiting_for_user_id = State()


class AtlasAuthStates(StatesGroup):
    waiting_phone = State()
    waiting_code = State()


class PassengerProfileStates(StatesGroup):
    waiting_first_name = State()
    waiting_last_name = State()


class ExitStates(StatesGroup):
    waiting_for_confirmation = State()


class SearchStates(StatesGroup):
    waiting_for_date_for_route = State()
