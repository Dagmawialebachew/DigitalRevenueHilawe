import os
import sys
import types
import unittest
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

if "dotenv" not in sys.modules:
    try:
        import dotenv  # noqa: F401
    except ModuleNotFoundError:
        dotenv_mod = types.ModuleType("dotenv")
        dotenv_mod.load_dotenv = lambda *a, **kw: False
        sys.modules["dotenv"] = dotenv_mod

if "aiohttp" not in sys.modules:
    try:
        import aiohttp  # noqa: F401
    except ModuleNotFoundError:
        aiohttp_mod = types.ModuleType("aiohttp")
        aiohttp_mod.ClientTimeout = lambda **kw: None
        aiohttp_mod.ClientError = Exception
        aiohttp_mod.ClientSession = object
        sys.modules["aiohttp"] = aiohttp_mod

if "aiogram" not in sys.modules:
    try:
        import aiogram  # noqa: F401
    except ModuleNotFoundError:
        aiogram_mod = types.ModuleType("aiogram")

        class _FakeF:
            def __getattr__(self, item):
                return self

            def startswith(self, *a, **kw):
                return self

        class _FakeRouter:
            def __init__(self, name=None):
                self.name = name

            def callback_query(self, *a, **kw):
                return lambda fn: fn

        aiogram_mod.F = _FakeF()
        aiogram_mod.Router = _FakeRouter
        aiogram_mod.types = types.SimpleNamespace(CallbackQuery=object)
        sys.modules["aiogram"] = aiogram_mod

        aiogram_types_mod = types.ModuleType("aiogram.types")

        class _InlineKeyboardButton:
            def __init__(self, text="", callback_data=None, **kw):
                self.text = text
                self.callback_data = callback_data

        class _InlineKeyboardMarkup:
            def __init__(self, inline_keyboard=None):
                self.inline_keyboard = inline_keyboard or []

        aiogram_types_mod.InlineKeyboardButton = _InlineKeyboardButton
        aiogram_types_mod.InlineKeyboardMarkup = _InlineKeyboardMarkup
        sys.modules["aiogram.types"] = aiogram_types_mod

from meal_plan.waiver import (  # noqa: E402
    WAIVER_TEXT_AM,
    WAIVER_TEXT_EN,
    WAIVER_VERSION,
    build_waiver_keyboard,
    build_waiver_message,
    handle_waiver_accept,
    notify_waiver_accepted_to_group,
)


class MealPlanWaiverUnitTests(unittest.TestCase):
    def test_amharic_and_english_messages_and_keyboard(self):
        msg_am = build_waiver_message("Samrawit", "AM", duration_days=7, accepted=False)
        self.assertIn("Samrawit", msg_am)
        self.assertIn(WAIVER_TEXT_AM[:40], msg_am)
        self.assertIn("ተስማምቻለሁ", msg_am)

        msg_en = build_waiver_message("Alex", "EN", duration_days=14, accepted=True)
        self.assertIn(WAIVER_TEXT_EN[:40], msg_en)
        self.assertIn("Waiver accepted", msg_en)

        kb = build_waiver_keyboard(123, "AM")
        btn = kb.inline_keyboard[0][0]
        self.assertEqual(btn.callback_data, "meal_waiver:accept:123")
        self.assertIn("ተስማምቻለሁ", btn.text)


class MealPlanWaiverAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_accept_records_db_edits_message_and_forwards_to_group(self):
        now = datetime(2026, 12, 27, 12, 30, tzinfo=timezone.utc)
        order_row = {
            "id": 123,
            "user_id": 356967550,
            "intake_id": 1128,
            "duration_days": 7,
            "currency": "ETB",
            "amount": "3000.00",
            "waiver_accepted_at": now,
            "waiver_version": WAIVER_VERSION,
        }
        fake_repo = MagicMock()
        fake_repo.record_order_waiver_acceptance = AsyncMock(return_value=(order_row, True))
        fake_repo.append_audit_event = AsyncMock(return_value=None)

        fake_db = MagicMock()
        fake_db.get_user = AsyncMock(
            return_value={"telegram_id": 356967550, "full_name": "Samrawit Addisu", "language": "AM"}
        )

        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock(return_value=MagicMock(message_id=999))

        callback = MagicMock()
        callback.data = "meal_waiver:accept:123"
        callback.from_user = MagicMock(id=356967550, first_name="Samrawit", full_name="Samrawit Addisu", username=None)
        callback.bot = fake_bot
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()
        callback.answer = AsyncMock()

        with (
            patch("meal_plan.waiver.get_meal_plan_repository", return_value=fake_repo),
            patch.dict(os.environ, {"MEAL_PLAN_REVIEW_GROUP_ID": "-5592866261"}),
        ):
            await handle_waiver_accept(callback, fake_db)

        fake_repo.record_order_waiver_acceptance.assert_awaited_once_with(
            123, 356967550, waiver_version=WAIVER_VERSION, waiver_language="AM"
        )
        fake_repo.append_audit_event.assert_awaited_once()
        fake_bot.send_message.assert_awaited_once()
        sent_chat_id, sent_text = fake_bot.send_message.call_args.args
        self.assertEqual(sent_chat_id, -5592866261)
        self.assertIn("Samrawit Addisu", sent_text)
        self.assertIn("#123", sent_text)
        self.assertIn("WAIVER ACCEPTED", sent_text)
        callback.message.edit_text.assert_awaited_once()
        callback.answer.assert_awaited_once()

    async def test_duplicate_click_does_not_spam_review_group(self):
        order_row = {
            "id": 123,
            "user_id": 356967550,
            "duration_days": 7,
            "currency": "ETB",
            "amount": "3000.00",
            "waiver_accepted_at": datetime(2026, 12, 27, 12, 30, tzinfo=timezone.utc),
        }
        fake_repo = MagicMock()
        fake_repo.record_order_waiver_acceptance = AsyncMock(return_value=(order_row, False))
        fake_repo.append_audit_event = AsyncMock()

        fake_db = MagicMock()
        fake_db.get_user = AsyncMock(return_value={"telegram_id": 356967550, "full_name": "Samrawit Addisu", "language": "AM"})
        fake_bot = MagicMock()
        fake_bot.send_message = AsyncMock()

        callback = MagicMock()
        callback.data = "meal_waiver:accept:123"
        callback.from_user = MagicMock(id=356967550, first_name="Samrawit", full_name="Samrawit Addisu", username=None)
        callback.bot = fake_bot
        callback.message = MagicMock()
        callback.message.edit_text = AsyncMock()
        callback.answer = AsyncMock()

        with (
            patch("meal_plan.waiver.get_meal_plan_repository", return_value=fake_repo),
            patch.dict(os.environ, {"MEAL_PLAN_REVIEW_GROUP_ID": "-5592866261"}),
        ):
            await handle_waiver_accept(callback, fake_db)

        fake_bot.send_message.assert_not_called()
        fake_repo.append_audit_event.assert_not_called()
        callback.answer.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
