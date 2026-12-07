"""Telegram entry flow for the personalized Meal Plan Mini App."""

from __future__ import annotations

import logging

from aiogram import F, Router, types
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from config import settings

from database.db import Database
from meal_plan.countries import country_label, normalize_region, validate_other_country_name
from meal_plan.keyboards import country_gate_markup, launch_markup
from meal_plan.repository import ConcurrentUpdate
from meal_plan.repository_factory import get_meal_plan_repository
from meal_plan.runtime import (
    admin_ids,
    frontend_url,
    frontend_url_is_valid,
    meal_plan_enabled,
    pilot_cap,
    pilot_cap_enabled,
)

router = Router(name="meal_plan_entry")
logger = logging.getLogger(__name__)

MEAL_MENU_TEXTS = {"🥗 Meal Plan", "🥗 የምግብ ፕላን"}


class MealPlanEntryState(StatesGroup):
    waiting_other_country = State()


def _language(user) -> str:
    if user and user.get("language") in {"AM", "EN"}:
        return user["language"]
    return "AM"


def _country_prompt(lang: str) -> str:
    if lang == "EN":
        return (
            "🌍 <b>Let’s prepare your Meal Plan</b>\n\n"
            "First, choose the country or region where you currently live. "
            "This helps us prepare a plan around foods that are practical and easier to find where you are.\n\n"
            "Choose one option below."
        )
    return (
        "🌍 <b>የምግብ ፕላንዎን እንጀምር</b>\n\n"
        "መጀመሪያ በአሁኑ ጊዜ የሚኖሩበትን አገር ወይም ክልል ይምረጡ። "
        "ይህ በአካባቢዎ በቀላሉ የሚገኙ እና በተግባር ሊከተሏቸው የሚችሉ ምግቦችን "
        "መሠረት በማድረግ ፕላንዎን እንድናዘጋጅ ይረዳናል።\n\n"
        "ከታች አንዱን ይምረጡ።"
    )


def _other_prompt(lang: str) -> str:
    if lang == "EN":
        return (
            "🌍 <b>Tell us your country</b>\n\n"
            "Type the name of the country where you currently live. "
            "We’ll use it only to prepare a more practical Meal Plan for your location."
        )
    return (
        "🌍 <b>የሚኖሩበትን አገር ይጻፉ</b>\n\n"
        "በአሁኑ ጊዜ የሚኖሩበትን አገር ስም ይጻፉ። "
        "ይህን መረጃ የምንጠቀመው ለአካባቢዎ ተግባራዊ የሆነ የምግብ ፕላን ለማዘጋጀት ብቻ ነው።"
    )


async def _send_launch(message: types.Message, lang: str, intake) -> None:
    url = frontend_url()
    if not frontend_url_is_valid(url):
        logger.warning("MEAL_PLAN_FRONTEND_URL is missing or is not HTTPS")
        text = (
            "⚙️ Meal Plan Mini App is not configured on this demo yet."
            if lang == "EN"
            else "⚙️ የምግብ ፕላን Mini App አድራሻ በዚህ demo ላይ ገና አልተዘጋጀም።"
        )
        await message.answer(text)
        return

    region = intake["country_region"]
    label = country_label(region, lang, intake.get("country_name"))
    if lang == "EN":
        text = (
            f"✅ <b>Location saved: {label}</b>\n\n"
            "Your Meal Plan space is ready to open. Inside the Mini App, Coach Hilawe will guide you through the personalized assessment step by step.\n\n"
            "You can leave Telegram and return later without losing this starting point."
        )
    else:
        text = (
            f"✅ <b>አካባቢዎ ተመዝግቧል፦ {label}</b>\n\n"
            "የምግብ ፕላንዎን ለማዘጋጀት የሚጠቀሙበት Mini App አሁን ለመክፈት ዝግጁ ነው። "
            "በውስጡ ኮች ህላዌ የግል መረጃዎችዎን አንድ በአንድ በቀላሉ እንዲሞሉ ይመራዎታል።\n\n"
            "አሁን ቢዘጉትም በኋላ ተመልሰው ከዚሁ መቀጠል ይችላሉ።"
        )
    await message.answer(text, reply_markup=launch_markup(lang, url), parse_mode="HTML")


async def trigger_meal_plan_entry(
    target_message: types.Message,
    state: FSMContext,
    db: Database,
    *,
    user_id: int,
    full_name: str | None = None,
    username: str | None = None,
    prefer_en: bool = False,
) -> None:
    if not meal_plan_enabled():
        await target_message.answer(
            "Meal Plan is not enabled on this bot yet."
            if prefer_en
            else "የምግብ ፕላኑ በዚህ bot ላይ ገና አልተከፈተም።"
        )
        return

    await state.clear()
    user = await db.get_user(user_id)
    if not user:
        await db.create_or_update_user(
            user_id,
            full_name=(full_name or "Member"),
            username=username,
            language="EN" if prefer_en else "AM",
        )
        user = await db.get_user(user_id)

    lang = _language(user)
    repo = get_meal_plan_repository(db)
    active_order = await repo.get_current_order_for_user(user_id)
    if active_order:
        intake = await repo.get_intake(active_order["intake_id"])
        await _send_launch(target_message, lang, intake)
        return

    if pilot_cap_enabled() and user_id not in set(admin_ids()):
        user_approved = await repo.is_user_pilot_approved(user_id)
        if not user_approved:
            approved_count = await repo.get_approved_paid_user_count()
            cap = pilot_cap()
            if approved_count >= cap:
                if lang == "EN":
                    full_text = (
                        "🔒 <b>Round 1 Meal Plan Pilot is Full!</b>\n\n"
                        f"To ensure top-tier 1-on-1 personalized attention and meal quality, Round 1 was strictly capped at <b>{cap} clients</b>. "
                        f"All {cap} spots have now been claimed!\n\n"
                        "You will be notified as soon as Round 2 opens. Thank you for your interest and support! 🙏"
                    )
                else:
                    full_text = (
                        "🔒 <b>የመጀመሪያው ዙር (Round 1) የምግብ ፕላን ምዝገባ ተጠናቋል!</b>\n\n"
                        f"ለእያንዳንዱ ደንበኛ ከፍተኛ ጥራት ያለው የቅርብ ክትትል (1-on-1 focus) ለመስጠት ስንል የመጀመሪያው ዙር በ <b>{cap} ደንበኞች</b> ብቻ ተወስኗል። "
                        f"አሁን {cap}ቱም ቦታዎች ሙሉ በሙሉ ተይዘዋል!\n\n"
                        "ቀጣዩ ዙር (Round 2) ሲከፈት ወዲያውኑ መልእክት ይደርስዎታል። ስለመረጡን እናመሰግናለን! 🙏"
                    )
                await target_message.answer(full_text, parse_mode="HTML")
                return

    intake = await repo.create_or_resume_intake(
        user_id,
        lang,
        source="BOT_MENU",
    )

    if intake.get("country_region"):
        await _send_launch(target_message, lang, intake)
        return

    await target_message.answer(_country_prompt(lang), reply_markup=country_gate_markup(lang), parse_mode="HTML")


@router.message(F.text.in_(MEAL_MENU_TEXTS))
async def open_meal_plan_entry(message: types.Message, state: FSMContext, db: Database):
    await trigger_meal_plan_entry(
        message,
        state,
        db,
        user_id=message.from_user.id,
        full_name=message.from_user.full_name,
        username=message.from_user.username,
        prefer_en=(message.text == "🥗 Meal Plan"),
    )


@router.callback_query(F.data == "meal_pilot_app_open")
async def callback_meal_pilot_app_open(callback: types.CallbackQuery, state: FSMContext, db: Database):
    try:
        await callback.answer()
    except Exception:
        pass
    await trigger_meal_plan_entry(
        callback.message,
        state,
        db,
        user_id=callback.from_user.id,
        full_name=callback.from_user.full_name,
        username=callback.from_user.username,
    )


@router.callback_query(F.data == "meal_plan_status")
async def callback_meal_plan_status(callback: types.CallbackQuery, db: Database):
    try:
        await callback.answer()
    except Exception:
        pass
    user_id = callback.from_user.id
    repo = get_meal_plan_repository(db)
    order = await repo.get_current_order_for_user(user_id)
    if order:
        st = str(order["state"])
        if st in {"PAYMENT_REVIEW", "PAID", "GENERATING", "REVIEW_PENDING"}:
            msg = (
                "⏳ <b>የምግብ ፕላንዎ በዝግጅት ላይ ነው!</b>\n\n"
                "ክፍያዎና ትዕዛዝዎ በኮች ህላዌ ቡድን እየተጣራ / እየተዘጋጀ ነው። "
                "እንደተጠናቀቀ ወዲያውኑ እዚሁ ቻት ላይ ይላክልዎታል። 🙏\n\n"
                f"ድጋፍ ካስፈለገ፦ @{settings.SUPPORT_BOT_USERNAME}"
            )
        elif st in {"APPROVED", "ACTIVE"}:
            msg = (
                "✅ <b>የምግብ ፕላንዎ ጸድቋል!</b>\n\n"
                f"ችግር ካለ ወይም ፋይሉን እንደገና ከፈለጉ @{settings.SUPPORT_BOT_USERNAME} ያናግሩን።"
            )
        else:
            msg = (
                f"📋 <b>የምግብ ፕላን ትዕዛዝ ሁኔታ፦</b> <code>{st}</code>\n\n"
                f"ድጋፍ ካስፈለገ፦ @{settings.SUPPORT_BOT_USERNAME}"
            )
        return await callback.message.answer(msg, parse_mode="HTML")

    intake = await db._pool.fetchrow(
        "SELECT state FROM meal_intakes WHERE user_id = $1 ORDER BY updated_at DESC LIMIT 1",
        user_id,
    )
    ist = str(intake["state"]) if intake else "NEW"
    if ist == "HEALTH_REVIEW_REQUIRED":
        msg = (
            "⏳ <b>የጤና ግምገማዎ በሂደት ላይ ነው</b>\n\n"
            "የሞሉት የጤና መረጃ በኮች ህላዌ እየተገመገመ ነው። ልክ እንደጸደቀ እዚሁ መልዕክት ይደርስዎታል! 🙏\n\n"
            f"አስቸኳይ ጥያቄ ካለ፦ @{settings.SUPPORT_BOT_USERNAME}"
        )
    elif ist == "HEALTH_DECLINED":
        msg = (
            "⚠️ <b>የጤና ሁኔታዎን በተመለከተ</b>\n\n"
            "ለደህንነትዎ ቅድሚያ ስለምንሰጥ እባክዎ በቀጥታ ኮች ህላዌን እዚህ ያናግሩ፦ "
            f"@{settings.SUPPORT_BOT_USERNAME}"
        )
    else:
        msg = (
            "🥗 የምግብ ፕላንዎን ለመቀጠል ከታች ባለው '🥗 የምግብ ፕላን' ምናሌ ይግቡ።\n\n"
            f"ድጋፍ ካስፈለገ፦ @{settings.SUPPORT_BOT_USERNAME}"
        )
    await callback.message.answer(msg, parse_mode="HTML")


@router.callback_query(F.data == "meal_plan_deliver_latest")
async def callback_meal_plan_deliver_latest(callback: types.CallbackQuery, db: Database):
    try:
        await callback.answer()
    except Exception:
        pass
    user_id = callback.from_user.id
    row = await db._pool.fetchrow(
        """
        SELECT v.pdf_telegram_file_id, v.version_number, o.duration_days
        FROM meal_plan_versions v
        JOIN meal_orders o ON o.id = v.order_id
        WHERE o.user_id = $1 AND v.status IN ('APPROVED', 'DELIVERED')
        ORDER BY v.version_number DESC, v.id DESC
        LIMIT 1
        """,
        user_id,
    )
    if row and row.get("pdf_telegram_file_id"):
        return await callback.message.answer_document(
            document=row["pdf_telegram_file_id"],
            caption=f"🥗 የእርስዎ የግል የምግብ ፕላን ({row['duration_days']} ቀን · V{row['version_number']}) ዝግጁ ነው!",
        )
    if frontend_url_is_valid(frontend_url()):
        return await callback.message.answer(
            "🥗 የምግብ ፕላንዎን ለማየት Mini App ይክፈቱ ወይም ድጋፍ ቡድናችንን ያናግሩ፦ "
            f"@{settings.SUPPORT_BOT_USERNAME}",
            reply_markup=launch_markup("AM", frontend_url()),
        )
    await callback.message.answer(
        f"🥗 የምግብ ፕላን ፋይልዎን ለማግኘት @{settings.SUPPORT_BOT_USERNAME} ያናግሩን።"
    )


@router.callback_query(F.data == "meal_country_change")
async def change_country(callback: types.CallbackQuery, state: FSMContext, db: Database):
    if not meal_plan_enabled():
        return await callback.answer("Meal Plan is disabled", show_alert=True)
    await state.clear()
    user = await db.get_user(callback.from_user.id)
    lang = _language(user)
    repo = get_meal_plan_repository(db)
    if await repo.get_current_order_for_user(callback.from_user.id):
        return await callback.answer("Country is locked while a Meal Plan order is active.", show_alert=True)
    try:
        await callback.message.edit_text(_country_prompt(lang), reply_markup=country_gate_markup(lang), parse_mode="HTML")
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e).lower():
            raise
    await callback.answer()


@router.callback_query(F.data.startswith("meal_country:"))
async def select_country(callback: types.CallbackQuery, state: FSMContext, db: Database):
    if not meal_plan_enabled():
        return await callback.answer("Meal Plan is disabled", show_alert=True)

    user = await db.get_user(callback.from_user.id)
    if not user:
        return await callback.answer("Please send /start first", show_alert=True)
    lang = _language(user)

    try:
        region = normalize_region(callback.data.split(":", 1)[1])
    except (ValueError, IndexError):
        return await callback.answer("Invalid country selection", show_alert=True)

    repo = get_meal_plan_repository(db)
    intake = await repo.create_or_resume_intake(callback.from_user.id, lang, source="BOT_MENU")

    if region == "OTHER":
        await state.set_state(MealPlanEntryState.waiting_other_country)
        await state.update_data(meal_intake_id=intake["id"], meal_language=lang)
        try:
            await callback.message.edit_text(_other_prompt(lang), parse_mode="HTML")
        except TelegramBadRequest as e:
            if "message is not modified" not in str(e).lower():
                raise
        return await callback.answer()

    try:
        intake = await repo.set_intake_country(
            intake["id"],
            callback.from_user.id,
            region,
            country_name=None,
        )
    except ConcurrentUpdate:
        alert_text = (
            "Your meal plan is already active or moved forward."
            if lang == "EN"
            else "የምግብ ፕላንዎ ቀድሞውኑ ወደ ቀጣዩ ምዕራፍ አልፏል።"
        )
        return await callback.answer(alert_text, show_alert=True)

    try:
        await callback.message.delete()
    except Exception as e:
        logger.debug(f"Could not delete country selection message: {e}")

    await _send_launch(callback.message, lang, intake)
    await callback.answer()


@router.message(MealPlanEntryState.waiting_other_country, F.text)
async def receive_other_country(message: types.Message, state: FSMContext, db: Database):
    data = await state.get_data()
    lang = data.get("meal_language") or "AM"
    intake_id = data.get("meal_intake_id")
    if not intake_id:
        await state.clear()
        return await message.answer("Please open Meal Plan again." if lang == "EN" else "እባክዎ የምግብ ፕላኑን እንደገና ይክፈቱ።")

    try:
        country_name = validate_other_country_name(message.text)
    except ValueError:
        return await message.answer(
            "Please type a valid country name (2–80 characters)."
            if lang == "EN"
            else "እባክዎ የአገሩን ስም በግልጽ ይጻፉ (ከ2 እስከ 80 ፊደላት)።"
        )

    repo = get_meal_plan_repository(db)
    try:
        intake = await repo.set_intake_country(
            int(intake_id),
            message.from_user.id,
            "OTHER",
            country_name=country_name,
        )
    except ConcurrentUpdate:
        await state.clear()
        locked_msg = (
            "Your meal plan intake is already in progress or completed. Country cannot be changed."
            if lang == "EN"
            else "የምግብ ፕላንዎ ቀድሞውኑ ወደ ቀጣዩ ምዕራፍ አልፏል። አገር መቀየር አይቻልም።"
        )
        return await message.answer(locked_msg)

    await state.clear()
    await _send_launch(message, lang, intake)
