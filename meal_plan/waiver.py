"""Meal Plan Waiver & Acknowledgment messaging, callback handler, and group forwarding."""

from __future__ import annotations

import html
import logging
from datetime import timedelta, timezone

from aiogram import F, Router, types
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from database.db import Database
from meal_plan.repository import ConcurrentUpdate, RecordNotFound
from meal_plan.repository_factory import get_meal_plan_repository
from meal_plan.runtime import review_group_id

router = Router(name="meal_plan_waiver")
logger = logging.getLogger(__name__)

WAIVER_VERSION = "V1_2026_12"
EAT_TZ = timezone(timedelta(hours=3))

WAIVER_TEXT_EN = (
    "I understand that the meal plan provided by Coach Hilawe is for general fitness "
    "and educational purposes only, does not constitute medical or Registered Dietitian "
    "advice, and does not guarantee specific results. I confirm that I have consulted or "
    "will consult a qualified healthcare provider before making dietary changes, and that "
    "I am solely responsible for disclosing all allergies or intolerances, checking "
    "ingredient labels, and following safe food preparation practices. I voluntarily "
    "follow this plan at my own risk and release and hold harmless Coach Hilawe from any "
    "liability, claims, or adverse reactions arising from its use."
)

WAIVER_TEXT_AM = (
    "ይህ በኮች ህላዌ የሚዘጋጀው የምግብ ፕላን ለአጠቃላይ የአካል ብቃት እና የትምህርት ግንዛቤ ብቻ "
    "የተዘጋጀ እንጂ የህክምና ወይም የRegistered Dietitian የክሊኒካል ምክር አለመሆኑን፣ እንዲሁም የተለየ "
    "ውጤት ዋስትና እንደማይሰጥ ተረድቻለሁ። በአመጋገብ ላይ ለውጥ ከማድረጌ በፊት ብቁ የጤና ባለሙያ "
    "እንዳማከርኩ ወይም እንደማማክር፣ ማንኛውንም የምግብ አለርጂ ወይም አለመስማማት (intolerance) የማሳወቅ፣ "
    "የምግብ ይዘት መግለጫዎችን (labels) የማረጋገጥ እና ደህንነቱ የተጠበቀ የምግብ አዘገጃጀት የመከተል ሙሉ "
    "ኃላፊነት የእኔ ብቻ መሆኑን አረጋግጣለሁ። ይህንን ፕላን በራሴ ፈቃድና ኃላፊነት የምከተል ሲሆን፣ "
    "ከአጠቃቀሙ ጋር በተያያዘ ለሚከሰት ማንኛውም ጉዳት፣ የይገባኛል ጥያቄ ወይም አሉታዊ ምላሽ ኮች ህላዌን "
    "ከተጠያቂነት ነጻ አደርጋለሁ።"
)


def waiver_text_for(language: str) -> str:
    return WAIVER_TEXT_AM if (language or "AM").upper() == "AM" else WAIVER_TEXT_EN


def build_waiver_message(
    first_name: str,
    language: str,
    *,
    duration_days: int = 7,
    accepted: bool = False,
) -> str:
    lang = "AM" if (language or "AM").upper() == "AM" else "EN"
    safe_name = html.escape((first_name or "").strip() or ("እህቴ/ወንድሜ" if lang == "AM" else "Friend"))
    body = html.escape(waiver_text_for(lang))

    if lang == "AM":
        intro = (
            f"ሰላም <b>{safe_name}</b>! ክፍያዎ ተረጋግጦ የ<b>{duration_days} ቀን የምግብ ፕላንዎ</b> "
            "ዝግጅትና ግምገማ ላይ ነው። 🥗\n\n"
            "ፕላኑን ከመላካችን በፊት እባክዎ ይህን <b>የምግብ ፕላን ማረጋገጫ እና የኃላፊነት ስምምነት "
            "(Waiver &amp; Acknowledgment)</b> ያንብቡ፦\n\n"
            f"<blockquote>{body}</blockquote>\n\n"
        )
        footer = (
            "✅ <b>ስምምነትዎ ተመዝግቧል።</b> ፕላንዎ የመጨረሻ ፍተሻ እንደተጠናቀቀ ወዲያውኑ ይላክልዎታል!"
            if accepted
            else 'ከተስማሙ ከታች ያለውን <b>"✅ ተስማምቻለሁ"</b> የሚለውን ቁልፍ ይጫኑ።'
        )
        return intro + footer

    intro = (
        f"Hi <b>{safe_name}</b>! Your payment is confirmed and your <b>{duration_days}-day meal plan</b> "
        "is going through final preparation &amp; review. 🥗\n\n"
        "Before we deliver your plan, please read the <b>Meal Plan Waiver &amp; Acknowledgment</b> below:\n\n"
        f"<blockquote>{body}</blockquote>\n\n"
    )
    footer = (
        "✅ <b>Waiver accepted &amp; recorded.</b> Your meal plan will be delivered as soon as final checks finish!"
        if accepted
        else 'Tap <b>"✅ I Agree &amp; Accept"</b> below to confirm and proceed with delivery.'
    )
    return intro + footer


def build_waiver_keyboard(order_id: int, language: str) -> InlineKeyboardMarkup:
    lang = "AM" if (language or "AM").upper() == "AM" else "EN"
    label = "✅ ተስማምቻለሁ (I Agree)" if lang == "AM" else "✅ I Agree & Accept"
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=label, callback_data=f"meal_waiver:accept:{order_id}")]
        ]
    )


async def notify_waiver_accepted_to_group(
    bot,
    *,
    order: dict,
    user_id: int,
    full_name: str,
    username: str | None,
    language: str,
    waiver_version: str,
    source_label: str = "Telegram Waiver Button",
) -> bool:
    chat_id = review_group_id()
    if not chat_id:
        logger.warning("Waiver accepted for order %s, but MEAL_PLAN_REVIEW_GROUP_ID is not set", order.get("id"))
        return False

    accepted_dt = order.get("waiver_accepted_at")
    if accepted_dt is not None and getattr(accepted_dt, "astimezone", None):
        ts_str = accepted_dt.astimezone(EAT_TZ).strftime("%Y-%m-%d %H:%M EAT")
    else:
        ts_str = "Recorded"

    user_handle = f"@{html.escape(username)}" if username else "No username"
    text = (
        "📝 <b>MEAL PLAN · WAIVER ACCEPTED</b>\n\n"
        f"Client: <b>{html.escape(full_name or 'Client')}</b> (<code>{user_id}</code>)\n"
        f"Username: {user_handle}\n"
        f"Language: <b>{html.escape(language)}</b>\n"
        f"Order: <code>#{order.get('id')}</code> ({order.get('duration_days')} days · {order.get('currency')} {order.get('amount')})\n"
        f"Source: {html.escape(source_label)}\n"
        f"Version: <code>{html.escape(waiver_version)}</code>\n"
        f"Accepted At: <code>{html.escape(ts_str)}</code>\n\n"
        "✅ Ready to deliver Meal Plan once final checks pass."
    )
    await bot.send_message(chat_id, text, parse_mode="HTML")
    return True


@router.callback_query(F.data.startswith("meal_waiver:accept:"))
async def handle_waiver_accept(callback: types.CallbackQuery, db: Database):
    try:
        order_id = int(callback.data.split(":", 2)[2])
    except (ValueError, IndexError, AttributeError):
        return await callback.answer("Invalid waiver reference", show_alert=True)

    user_id = callback.from_user.id
    repo = get_meal_plan_repository(db)
    user = await db.get_user(user_id)
    lang = "AM" if not user or (user.get("language") or "AM").upper() == "AM" else "EN"

    try:
        order, newly_accepted = await repo.record_order_waiver_acceptance(
            order_id,
            user_id,
            waiver_version=WAIVER_VERSION,
            waiver_language=lang,
        )
    except RecordNotFound:
        return await callback.answer("Order not found.", show_alert=True)
    except PermissionError:
        return await callback.answer("This waiver belongs to another account.", show_alert=True)
    except ConcurrentUpdate as exc:
        return await callback.answer(str(exc), show_alert=True)

    if newly_accepted:
        await repo.append_audit_event(
            entity_type="meal_order",
            entity_id=str(order_id),
            event_type="WAIVER_ACCEPTED",
            actor_type="USER",
            actor_telegram_id=user_id,
            payload={
                "source": "TELEGRAM_BUTTON",
                "waiver_version": WAIVER_VERSION,
                "language": lang,
            },
        )
        try:
            await notify_waiver_accepted_to_group(
                callback.bot,
                order=dict(order),
                user_id=user_id,
                full_name=(user or {}).get("full_name") or callback.from_user.full_name or "Client",
                username=callback.from_user.username,
                language=lang,
                waiver_version=WAIVER_VERSION,
                source_label="Telegram Accept Button",
            )
        except Exception:
            logger.exception("Failed forwarding waiver acceptance for order %s to review group", order_id)

    first_name = ((user or {}).get("full_name") or callback.from_user.first_name or "").split()[0]
    updated_text = build_waiver_message(
        first_name,
        lang,
        duration_days=int(order.get("duration_days") or 7),
        accepted=True,
    )
    try:
        await callback.message.edit_text(updated_text, parse_mode="HTML", reply_markup=None)
    except Exception:
        logger.debug("Could not edit waiver message after click for order %s", order_id)

    toast = "✅ ስምምነትዎ ተመዝግቧል! እናመሰግናለን።" if lang == "AM" else "✅ Waiver accepted! Thank you."
    return await callback.answer(toast, show_alert=False)
