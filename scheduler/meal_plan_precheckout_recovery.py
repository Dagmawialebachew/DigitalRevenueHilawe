"""Pre-Checkout Meal Plan Recovery Engine.

Targeting leads who completed their intake questionnaire (state = 'PROFILE_READY')
with calculated biometrics and macros (kcal, protein), but stalled before choosing a plan.

Features:
- In-Chat 1-Tap Profile Card & Checkout (`mp_card:{intake_id}` -> `mp_pick:{intake_id}:{days}`)
- Live standard pricing read directly from `meal_pricing` (ETB 3,000 / 4,000 / 6,500; USD $19 / $29 / $49)
- Mini App option included for Follow-Up or custom schedule/meal edits
- Atomic order & payment creation with full settlement details & FSM receipt state
- CBE & BOA account display with one-tap copy (Telebirr excluded)
- Pure Male vs Pure Female grammar (zero slashes)
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot, F, Router, types
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import settings
from app_context import db
from meal_plan.constants import ServiceType
from meal_plan.payment import MealPaymentState
from meal_plan.payment_rules import build_settlement
from meal_plan.repository_factory import get_meal_plan_repository
from meal_plan.runtime import frontend_url, frontend_url_is_valid

logger = logging.getLogger("PRECHECKOUT_RECOVERY")
router = Router(name="meal_plan_precheckout_recovery")


class PreCheckoutRecoveryStates(StatesGroup):
    confirm_dispatch = State()


# Standard fallback tier prices (authoritative values come from PostgreSQL meal_pricing)
TIER_PRICING_ETB = {
    7: {"amount": 3000},
    14: {"amount": 4000},
    30: {"amount": 6500},
}

TIER_PRICING_USD = {
    7: {"amount": 19},
    14: {"amount": 29},
    30: {"amount": 49},
}


async def _fetch_live_plan_prices(conn, region: str) -> Dict[int, Dict[str, Any]]:
    """Fetch active standard PLAN prices from meal_pricing for a region."""
    normalized = (region or "ETHIOPIA").upper().strip()
    if normalized == "OTHER":
        return {}
    rows = await conn.fetch(
        """
        SELECT id, duration_days, currency, amount
        FROM meal_pricing
        WHERE region = $1
          AND service_type = 'PLAN'
          AND is_active = TRUE
          AND effective_from <= NOW()
          AND (effective_to IS NULL OR effective_to > NOW())
        ORDER BY duration_days ASC, id DESC
        """,
        normalized,
    )
    prices: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        d = int(row["duration_days"])
        if d not in prices:
            prices[d] = {
                "id": int(row["id"]),
                "amount": float(row["amount"]),
                "currency": str(row["currency"]),
            }
    return prices


def render_precheckout_message(
    row: Dict[str, Any],
    *,
    live_prices: Optional[Dict[int, Dict[str, Any]]] = None,
    mini_app_url: Optional[str] = None,
) -> Tuple[str, InlineKeyboardMarkup]:
    """Renders a clean personalized Meal Plan Profile Card with normal pricing buttons + Mini App option."""
    full_name = row.get("full_name") or ""
    first_name = html.escape(full_name.strip().split()[0].capitalize()) if full_name else "ወዳጄ"

    answers = row.get("answers") or {}
    if isinstance(answers, str):
        try:
            answers = json.loads(answers)
        except Exception:
            answers = {}

    profile = row.get("nutrition_profile") or {}
    if isinstance(profile, str):
        try:
            profile = json.loads(profile)
        except Exception:
            profile = {}

    plan_cfg = row.get("plan_configuration") or {}
    if isinstance(plan_cfg, str):
        try:
            plan_cfg = json.loads(plan_cfg)
        except Exception:
            plan_cfg = {}

    calculation_sex = (answers.get("calculation_sex") or row.get("gender") or "MALE").upper().strip()
    is_female = calculation_sex == "FEMALE"
    user_lang = str(row.get("language") or "AM").upper().strip()

    region = (row.get("country_region") or "ETHIOPIA").upper().strip()
    is_other = region == "OTHER"
    is_foreign = region not in {"ETHIOPIA", "", "OTHER"}
    intake_id = row.get("id")

    cur_wt = answers.get("current_weight_kg", "")
    target_wt = answers.get("target_weight_kg", "")
    kcal = profile.get("target_kcal", "")
    protein = profile.get("protein_g", "")
    water = profile.get("water_target_l", "2.5")
    meals_day = plan_cfg.get("meals_per_day") or answers.get("meals_per_day") or 3

    cur_wt_str = f"<b>{cur_wt} ኪ.ግ</b>" if cur_wt else "ያለውን ክብደት"
    target_wt_str = f"➡️ <b>{target_wt} ኪ.ግ</b>" if target_wt else ""
    kcal_str = f"<b>{int(kcal):,} kcal</b>" if kcal else "የተመጠነ ካሎሪ"
    protein_str = f"<b>{int(protein)}g</b>" if protein else "ተፈላጊውን ፕሮቲን"

    goal_key = answers.get("primary_goal", "FITNESS")
    goal_map = {
        "FAT_LOSS": "ስብን በማቅለጥ ቅርጽ ለማውጣት",
        "MUSCLE_GAIN": "ያለ ቦርጭ ጥርት ያለ ጡንቻ ለመገንባት",
        "RECOMPOSITION": "ስብን እያቀለጡ ጡንቻ ለመገንባት",
    }
    goal_str = goal_map.get(goal_key, "ተፈጥሯዊ የሰውነት ለውጥ ለማምጣት")

    cuisine = (answers.get("cuisine_style") or "ETHIOPIAN").upper().strip()
    if cuisine == "ETHIOPIAN":
        cuisine_text = "በሀገራችን ምግቦች (እንጀራ፣ ሽሮ፣ ስጋ፣ እንቁላል)"
    elif cuisine == "MIXED":
        cuisine_text = "በሀገራችንና በቀላል ዘመናዊ ምግቦች"
    else:
        cuisine_text = "በቀላሉ በሚገኙ ተመጣጣኝ ምግቦች"

    resolved_url = mini_app_url or frontend_url()
    has_mini_app = frontend_url_is_valid(resolved_url) and not resolved_url.startswith("http://localhost")

    # Foreign / English USD Flow
    if is_foreign or (user_lang == "EN" and not is_other):
        prices_map = live_prices or {
            d: {"amount": TIER_PRICING_USD[d]["amount"], "currency": "USD"}
            for d in (7, 14, 30)
        } if is_foreign else {
            d: {"amount": TIER_PRICING_ETB[d]["amount"], "currency": "ETB"}
            for d in (7, 14, 30)
        }
        cur_label = "USD" if is_foreign else "ETB"
        p7 = int(round(prices_map.get(7, {}).get("amount", 19 if is_foreign else 3000)))
        p14 = int(round(prices_map.get(14, {}).get("amount", 29 if is_foreign else 4000)))
        p30 = int(round(prices_map.get(30, {}).get("amount", 49 if is_foreign else 6500)))
        sym = "$" if cur_label == "USD" else ""
        suf = " USD" if cur_label == "USD" else " Br"

        card_text = (
            f"🥗 <b>{first_name}'s Personalized Meal Profile</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"• Weight Goal: <b>{cur_wt or '-'} kg</b> → <b>{target_wt or '-'} kg</b>\n"
            f"• Daily Calories: <b>{int(kcal):,} kcal</b>\n" if kcal else
            f"🥗 <b>{first_name}'s Personalized Meal Profile</b>\n━━━━━━━━━━━━━━━━━━\n\n"
        )
        if not kcal:
            card_text = (
                f"🥗 <b>{first_name}'s Personalized Meal Profile</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n\n"
                f"• Weight Goal: <b>{cur_wt or '-'} kg</b> → <b>{target_wt or '-'} kg</b>\n"
            )
        else:
            card_text = (
                f"🥗 <b>{first_name}'s Personalized Meal Profile</b>\n"
                f"━━━━━━━━━━━━━━━━━━\n\n"
                f"• Weight Goal: <b>{cur_wt or '-'} kg</b> → <b>{target_wt or '-'} kg</b>\n"
                f"• Daily Calories: <b>{int(kcal):,} kcal</b>\n"
            )
        card_text += (
            f"• Daily Protein: <b>{int(protein) if protein else '-'}g</b>\n"
            f"• Water Target: <b>{water} L/day</b> · <b>{meals_day} meals/day</b>\n\n"
            f"👇 <b>Choose your duration below to get bank details and send your receipt (ደረሰኝ):</b>"
        )
        builder = InlineKeyboardBuilder()
        builder.button(text=f"🥗 7-Day Plan — {sym}{p7:,}{suf}", callback_data=f"mp_pick:{intake_id}:7")
        builder.button(text=f"🥗 14-Day Plan — {sym}{p14:,}{suf}", callback_data=f"mp_pick:{intake_id}:14")
        builder.button(text=f"🥗 30-Day Plan — {sym}{p30:,}{suf}", callback_data=f"mp_pick:{intake_id}:30")
        if has_mini_app:
            builder.button(text="📱 Customize / Follow-Up in Mini App", web_app=WebAppInfo(url=resolved_url))
        builder.adjust(1)
        return card_text, builder.as_markup()

    # Domestic Amharic Flow (ETB) — Clean Profile Card + Standard Prices + Mini App Option
    if is_female:
        text = (
            f"🥗 <b>{first_name}፣ የግል የምግብ ፕላን መገለጫሽ ዝግጁ ነው!</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"• ክብደት & ግብ፦ {cur_wt_str} {target_wt_str} ({goal_str})\n"
            f"• የዕለት ካሎሪ፦ {kcal_str}\n"
            f"• የዕለት ፕሮቲን፦ {protein_str}\n"
            f"• የውሃ መጠን፦ <b>{water} ሊትር/ቀን</b> · በቀን <b>{meals_day}</b> ገበታ\n"
            f"• የምግብ ዘይቤ፦ {cuisine_text}\n\n"
            f"ይህንን መሰረት አድርገን የየቀኑን ምግብ በትክክለኛ ግራም መጠን፣ ከምትክ (Swaps) እና ከገበያ ዝርዝር ጋር እንልክልሻለን።\n\n"
            f"👇 <b>የምትፈልጊውን እቅድ ከታች ምረጪና ደረሰኝ በመላክ ጀምሪ (ወይም Mini App ክፈቺ)፦</b>"
        )
    else:
        text = (
            f"🥗 <b>{first_name}፣ የግል የምግብ ፕላን መገለጫህ ዝግጁ ነው!</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"• ክብደት & ግብ፦ {cur_wt_str} {target_wt_str} ({goal_str})\n"
            f"• የዕለት ካሎሪ፦ {kcal_str}\n"
            f"• የዕለት ፕሮቲን፦ {protein_str}\n"
            f"• የውሃ መጠን፦ <b>{water} ሊትር/ቀን</b> · በቀን <b>{meals_day}</b> ገበታ\n"
            f"• የምግብ ዘይቤ፦ {cuisine_text}\n\n"
            f"ይህንን መሰረት አድርገን የየቀኑን ምግብ በትክክለኛ ግራም መጠን፣ ከምትክ (Swaps) እና ከገበያ ዝርዝር ጋር እንልክልሃለን።\n\n"
            f"👇 <b>የምትፈልገውን እቅድ ከታች ምረጥና ደረሰኝ በመላክ ጀምር (ወይም Mini App ክፈት)፦</b>"
        )

    builder = InlineKeyboardBuilder()
    if not is_other:
        prices_map = live_prices or {
            d: {"amount": TIER_PRICING_ETB[d]["amount"], "currency": "ETB"}
            for d in (7, 14, 30)
        }
        p7 = int(round(prices_map.get(7, {}).get("amount", 3000)))
        p14 = int(round(prices_map.get(14, {}).get("amount", 4000)))
        p30 = int(round(prices_map.get(30, {}).get("amount", 6500)))
        builder.button(text=f"🥗 የ 7-ቀን እቅድ — {p7:,} ብር", callback_data=f"mp_pick:{intake_id}:7")
        builder.button(text=f"🥗 የ 14-ቀን እቅድ — {p14:,} ብር", callback_data=f"mp_pick:{intake_id}:14")
        builder.button(text=f"🥗 የ 30-ቀን እቅድ — {p30:,} ብር", callback_data=f"mp_pick:{intake_id}:30")

    if has_mini_app:
        btn_app = "📱 Mini App ውስጥ ክፈት / ቀይር" if not is_other else "📱 Mini App ውስጥ ክፈት"
        builder.button(text=btn_app, web_app=WebAppInfo(url=resolved_url))
    if is_other:
        builder.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    builder.adjust(1)

    return text, builder.as_markup()


# --- 1-Tap Profile Card Loader ---

@router.callback_query(F.data.startswith("mp_card:"))
async def on_open_meal_profile_card(callback: types.CallbackQuery, bot: Bot):
    """Instantly displays the user's finished Meal Plan profile card with checkout options."""
    try:
        await callback.answer()
    except Exception:
        pass

    try:
        intake_id = int((callback.data or "").split(":", 1)[1])
    except (ValueError, IndexError):
        return await callback.message.answer("⚠️ Invalid Meal Plan request.")

    telegram_id = callback.from_user.id
    async with db._pool.acquire() as conn:
        row = await conn.fetchrow(
            """
            SELECT i.*, u.full_name, u.username, u.gender, u.language
            FROM meal_intakes i
            JOIN users u ON i.user_id = u.telegram_id
            WHERE i.id = $1 AND i.user_id = $2
            """,
            intake_id,
            telegram_id,
        )
        if not row:
            return await callback.message.answer("⚠️ የምግብ ፕላን መገለጫዎ አልተገኘም።")

        # If they already have an active open order, resume payment cleanly
        existing_order = await conn.fetchrow(
            """
            SELECT o.*, p.id AS payment_id, p.status AS pay_status, p.settlement_amount, p.settlement_currency
            FROM meal_orders o
            LEFT JOIN meal_payments p ON p.order_id = o.id
            WHERE o.intake_id = $1 AND o.user_id = $2 AND o.state NOT IN ('EXPIRED', 'CANCELLED')
            ORDER BY o.id DESC, p.id DESC
            LIMIT 1
            """,
            intake_id,
            telegram_id,
        )
        region = (row.get("country_region") or "ETHIOPIA").upper().strip()
        live_prices = await _fetch_live_plan_prices(conn, region)

    if existing_order and existing_order.get("payment_id") and existing_order.get("pay_status") == "PENDING":
        pay_amt = existing_order.get("settlement_amount") or existing_order.get("amount") or 0
        pay_cur = existing_order.get("settlement_currency") or existing_order.get("currency") or "ETB"
        cbe_acc = settings.BANK_CBE or "1000599533641"
        cbe_name = settings.BANK_CBE_NAME or "Hilawe Semma"
        boa_acc = settings.BANK_BOA or "53299555"
        boa_name = settings.BANK_BOA_NAME or "Hilawe Semma"
        kb = InlineKeyboardBuilder()
        kb.button(text="📸 ደረሰኝ ላክ (Send Receipt)", callback_data=f"mealpay_open:{existing_order['payment_id']}")
        kb.adjust(1)
        return await callback.message.answer(
            f"🥗 <b>ክፍያ በመጠባበቅ ላይ ያለ የምግብ ፕላን ትዕዛዝ</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n\n"
            f"📦 <b>የተመረጠው እቅድ፦</b> {existing_order['duration_days']} ቀን\n"
            f"💰 <b>የሚከፈለው መጠን፦</b> <code>{Decimal(str(pay_amt)):,.2f} {pay_cur}</code>\n\n"
            f"🏦 <b>CBE፦</b> <code>{cbe_acc}</code> ({cbe_name})\n"
            f"🏦 <b>BOA፦</b> <code>{boa_acc}</code> ({boa_name})\n\n"
            f"📸 ከታች ያለውን ቁልፍ ተጭነው የደረሰኝ Screenshot ወይም የባንክ SMS ይላኩ።",
            reply_markup=kb.as_markup(),
            parse_mode="HTML",
        )

    card_text, card_markup = render_precheckout_message(
        dict(row),
        live_prices=live_prices,
        mini_app_url=frontend_url(),
    )
    await callback.message.answer(card_text, reply_markup=card_markup, parse_mode="HTML")


# --- In-Chat 1-Tap Checkout Callback ---

@router.callback_query(F.data.startswith("mp_pick:"))
async def on_plan_picked(callback: types.CallbackQuery, state: FSMContext, bot: Bot):
    """Handles direct plan selection inside Telegram chat, creates order & payment with live prices, asks for receipt."""
    try:
        await callback.answer()
    except Exception:
        pass

    parts = (callback.data or "").split(":")
    try:
        intake_id = int(parts[1])
        duration_days = int(parts[2])
    except (ValueError, IndexError):
        return await callback.message.answer("⚠️ Invalid plan selection.")

    telegram_id = callback.from_user.id
    repo = get_meal_plan_repository(db)

    async with db._pool.acquire() as conn:
        intake = await conn.fetchrow("SELECT * FROM meal_intakes WHERE id = $1 AND user_id = $2", intake_id, telegram_id)
        if not intake:
            return await callback.message.answer("⚠️ System Error: Assessment record not found.")

        answers = intake.get("answers") or {}
        if isinstance(answers, str):
            try:
                answers = json.loads(answers)
            except Exception:
                answers = {}

        plan_cfg = intake.get("plan_configuration") or {}
        if isinstance(plan_cfg, str):
            try:
                plan_cfg = json.loads(plan_cfg)
            except Exception:
                plan_cfg = {}

        meals_per_day = int(plan_cfg.get("meals_per_day") or 3)
        if meals_per_day not in (3, 4, 5):
            meals_per_day = 3

        is_female = (answers.get("calculation_sex") or "MALE").upper() == "FEMALE"
        region = (intake.get("country_region") or "ETHIOPIA").upper().strip() or "ETHIOPIA"
        if region == "OTHER":
            quote = await repo.get_confirmed_quote(intake_id, duration_days, ServiceType.PLAN)
            if not quote:
                return await callback.message.answer(
                    "🌍 ለእርስዎ ሀገር ዋጋው በግል ስለሚረጋገጥ እባክዎ Mini App ውስጥ ይጨርሱ ወይም @CoachHilaweSupportBot ያናግሩ።"
                )
            final_amount = Decimal(str(quote["amount"]))
            currency = str(quote["currency"])
            pricing_id = None
            quote_id = int(quote["id"])
        else:
            price_row = await repo.get_active_price(region, duration_days, ServiceType.PLAN)
            if price_row:
                final_amount = Decimal(str(price_row["amount"]))
                currency = str(price_row["currency"])
                pricing_id = int(price_row["id"])
            else:
                is_foreign = region not in {"ETHIOPIA", ""}
                currency = "USD" if is_foreign else "ETB"
                table = TIER_PRICING_USD if is_foreign else TIER_PRICING_ETB
                final_amount = Decimal(str(table.get(duration_days, {"amount": 3000})["amount"]))
                pricing_id = None
            quote_id = None

        settlement = build_settlement(final_amount, currency)
        start_d = date.today() + timedelta(days=1)
        ends_d = start_d + timedelta(days=duration_days - 1)

        # 1. Check or Insert Meal Order
        existing_order = await conn.fetchrow("SELECT id FROM meal_orders WHERE intake_id = $1", intake_id)
        if existing_order:
            order_id = int(existing_order["id"])
            await conn.execute(
                """
                UPDATE meal_orders
                SET duration_days = $1, amount = $2, currency = $3, pricing_id = $4, quote_id = $5,
                    state = 'AWAITING_PAYMENT', start_date = $6, ends_on = $7, updated_at = NOW()
                WHERE id = $8
                """,
                duration_days,
                final_amount,
                currency,
                pricing_id,
                quote_id,
                start_d,
                ends_d,
                order_id,
            )
        else:
            order_row = await conn.fetchrow(
                """
                INSERT INTO meal_orders(
                    public_id, user_id, intake_id, state, duration_days, service_type,
                    meals_per_day, start_date, ends_on, region, country_name,
                    currency, amount, pricing_id, quote_id
                )
                VALUES($1, $2, $3, 'AWAITING_PAYMENT', $4, 'PLAN', $5, $6, $7, $8, $9, $10, $11, $12, $13)
                RETURNING id
                """,
                uuid.uuid4(),
                telegram_id,
                intake_id,
                duration_days,
                meals_per_day,
                start_d,
                ends_d,
                region,
                intake.get("country_name"),
                currency,
                final_amount,
                pricing_id,
                quote_id,
            )
            order_id = int(order_row["id"])

        await conn.execute(
            "UPDATE meal_intakes SET state = 'CLOSED', closed_at = COALESCE(closed_at, NOW()), updated_at = NOW() WHERE id = $1",
            intake_id,
        )

        # 2. Check or Insert Meal Payment with full settlement fields
        existing_pay = await conn.fetchrow(
            "SELECT id FROM meal_payments WHERE order_id = $1 AND status IN ('PENDING', 'VERIFYING') ORDER BY id DESC LIMIT 1",
            order_id,
        )
        if existing_pay:
            payment_id = int(existing_pay["id"])
            await conn.execute(
                """
                UPDATE meal_payments
                SET expected_amount = $1, expected_currency = $2,
                    settlement_amount = $3, settlement_currency = $4, exchange_rate = $5,
                    status = 'PENDING', updated_at = NOW()
                WHERE id = $6
                """,
                settlement.expected_amount,
                settlement.expected_currency,
                settlement.settlement_amount,
                settlement.settlement_currency,
                settlement.exchange_rate,
                payment_id,
            )
        else:
            attempt_number = await conn.fetchval(
                "SELECT COUNT(*) + 1 FROM meal_payments WHERE order_id = $1",
                order_id,
            )
            pay_row = await conn.fetchrow(
                """
                INSERT INTO meal_payments(
                    order_id, user_id, expected_amount, expected_currency,
                    settlement_amount, settlement_currency, exchange_rate, status, idempotency_key
                )
                VALUES($1, $2, $3, $4, $5, $6, $7, 'PENDING', $8)
                RETURNING id
                """,
                order_id,
                telegram_id,
                settlement.expected_amount,
                settlement.expected_currency,
                settlement.settlement_amount,
                settlement.settlement_currency,
                settlement.exchange_rate,
                f"inchat-precheckout:{order_id}:{duration_days}:attempt:{attempt_number}",
            )
            payment_id = int(pay_row["id"])

    # Put user straight into awaiting_proof state so dropping a photo/SMS works on the spot!
    await state.set_state(MealPaymentState.awaiting_proof)
    await state.update_data(meal_payment_id=payment_id)

    cbe_acc = settings.BANK_CBE or "1000599533641"
    cbe_name = settings.BANK_CBE_NAME or "Hilawe Semma"
    boa_acc = settings.BANK_BOA or "53299555"
    boa_name = settings.BANK_BOA_NAME or "Hilawe Semma"

    settlement_display = (
        f"{settlement.settlement_amount:,.0f} ብር"
        if settlement.settlement_currency == "ETB"
        else f"${settlement.settlement_amount:,.2f} USD"
    )
    price_line = f"💰 <b>የእቅዱ ዋጋ፦ {settlement_display}</b>"
    if settlement.expected_currency != settlement.settlement_currency:
        price_line = (
            f"💰 <b>የእቅዱ ዋጋ፦ ${settlement.expected_amount:,.2f} USD</b>\n"
            f"🏦 <b>የሚላከው መጠን፦ {settlement_display}</b>"
        )

    if is_female:
        pronoun_chosen = f"የ <b>{duration_days}-ቀን</b> የግል የምግብ ፕላንሽ ተመርጧል!"
        pronoun_action = "ክፍያውን በባንክ ፈጽመሽ የደረሰኙን ፎቶ ወይም የባንክ SMS እዚሁ ላኪልኝ፤ ልክ እንደተረጋገጠ እቅድሽን መስራት እንጀምራለን"
        pronoun_sms = "የገባልሽን የባንክ SMS ኮፒ አድርገሽ እዚህ ላኪልኝ"
        pronoun_q = "ካለሽ"
    else:
        pronoun_chosen = f"የ <b>{duration_days}-ቀን</b> የግል የምግብ ፕላንህ ተመርጧል!"
        pronoun_action = "ክፍያውን በባንክ ፈጽመህ የደረሰኙን ፎቶ ወይም የባንክ SMS እዚሁ ላክልኝ፤ ልክ እንደተረጋገጠ እቅድህን መስራት እንጀምራለን"
        pronoun_sms = "የገባልህን የባንክ SMS ኮፒ አድርገህ እዚህ ላክልኝ"
        pronoun_q = "ካለህ"

    checkout_text = (
        f"✅ <b>{pronoun_chosen}</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n\n"
        f"{price_line}\n\n"
        f"{pronoun_action}፦\n\n"
        f"🏦 <b>የክፍያ አማራጮች (ለመቅዳት ቁጥሩን ይንኩት)፦</b>\n"
        f"• <b>የኢትዮጵያ ንግድ ባንክ (CBE)፦</b>\n"
        f"<code>{cbe_acc}</code>\n"
        f"👤 <i>{cbe_name}</i>\n\n"
        f"• <b>አቢሲኒያ ባንክ (BOA)፦</b>\n"
        f"<code>{boa_acc}</code>\n"
        f"👤 <i>{boa_name}</i>\n\n"
        f"📸 <b>ደረሰኙን በፎቶ (Screenshot) ወይም {pronoun_sms}።</b>\n\n"
        f"ማንኛውም ጥያቄ {pronoun_q} በ @{settings.SUPPORT_BOT_USERNAME} አናግረኝ።"
    )

    receipt_kb = InlineKeyboardBuilder()
    receipt_kb.button(text="📸 ደረሰኝ ላክ (Send Receipt)", callback_data=f"mealpay_open:{payment_id}")
    receipt_kb.adjust(1)

    try:
        await callback.message.edit_text(checkout_text, reply_markup=receipt_kb.as_markup(), parse_mode="HTML")
    except Exception:
        await callback.message.answer(checkout_text, reply_markup=receipt_kb.as_markup(), parse_mode="HTML")


# --- Production Dispatch Pipeline ---

async def execute_precheckout_recovery_broadcast(
    bot: Bot,
    admin_id: int,
    dry_run: bool = False
) -> Dict[str, Any]:
    """Paced execution pipeline targeting leads in PROFILE_READY state."""
    query = """
        SELECT 
            i.id, i.public_id, i.user_id, u.full_name, u.username, u.gender, u.language,
            i.country_region, i.answers, i.nutrition_profile, i.plan_configuration, i.created_at
        FROM meal_intakes i
        JOIN users u ON i.user_id = u.telegram_id
        WHERE i.state = 'PROFILE_READY'
          AND NOT EXISTS (SELECT 1 FROM meal_orders mo WHERE mo.intake_id = i.id)
        ORDER BY i.created_at DESC
    """
    records = await db._pool.fetch(query)
    targets = [dict(r) for r in records]

    if not targets:
        logger.warning("No pre-checkout PROFILE_READY leads found.")
        return {"total": 0, "delivered": 0, "failed": 0, "blocked": 0}

    logger.info(f"Targeting {len(targets)} pre-checkout leads (dry_run={dry_run})...")

    # Dry-Run / Preview Mode
    if dry_run:
        sample_male = next((t for t in targets if (t.get('answers') or {}).get('calculation_sex') == 'MALE'), targets[0])
        sample_female = next((t for t in targets if (t.get('answers') or {}).get('calculation_sex') == 'FEMALE'), None)

        preview_male, kb_m = render_precheckout_message(sample_male)
        preview_female, kb_f = render_precheckout_message(sample_female) if sample_female else ("No female sample", None)

        await bot.send_message(
            admin_id,
            f"🧪 <b>PRE-CHECKOUT RECOVERY PREVIEW (DRY-RUN)</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"👥 <b>Total Leads in PROFILE_READY:</b> <code>{len(targets)}</code> users\n"
            f"⚡️ <b>Mode:</b> In-Chat 1-Tap Checkout via Interactive Buttons\n\n"
            f"<i>Sample 1 (Male) and Sample 2 (Female) live previews are sent below:</i>",
            parse_mode="HTML"
        )
        await bot.send_message(admin_id, f"👤 <b>[MALE SAMPLE PREVIEW]</b>\n\n{preview_male}", reply_markup=kb_m, parse_mode="HTML")
        if sample_female and kb_f:
            await bot.send_message(admin_id, f"👤 <b>[FEMALE SAMPLE PREVIEW]</b>\n\n{preview_female}", reply_markup=kb_f, parse_mode="HTML")
        return {"total": len(targets), "dry_run": True}

    # Paced Live Dispatch
    semaphore = asyncio.Semaphore(25)
    stats = {"total": len(targets), "delivered": 0, "failed": 0, "blocked": 0}

    async def send_to_lead(target: Dict[str, Any]):
        uid = target["user_id"]
        async with semaphore:
            try:
                msg_text, markup = render_precheckout_message(target)
                await bot.send_message(
                    chat_id=uid,
                    text=msg_text,
                    reply_markup=markup,
                    parse_mode="HTML"
                )
                stats["delivered"] += 1
                logger.info(f"✅ Pre-checkout message delivered to: {uid} ({target.get('full_name')})")

            except TelegramForbiddenError:
                stats["blocked"] += 1
                logger.warning(f"🚫 User {uid} has blocked the bot.")

            except TelegramRetryAfter as retry:
                logger.warning(f"⏳ Flood control hit. Sleeping {retry.retry_after}s for {uid}...")
                await asyncio.sleep(retry.retry_after)
                try:
                    msg_text, markup = render_precheckout_message(target)
                    await bot.send_message(chat_id=uid, text=msg_text, reply_markup=markup, parse_mode="HTML")
                    stats["delivered"] += 1
                except Exception as retry_err:
                    stats["failed"] += 1
                    logger.error(f"❌ Retry failed for {uid}: {retry_err}")

            except Exception as exc:
                stats["failed"] += 1
                logger.error(f"❌ Failed to dispatch pre-checkout message to {uid}: {exc}")

            await asyncio.sleep(settings.BROADCAST_BATCH_SLEEP or 0.06)

    await asyncio.gather(*(send_to_lead(t) for t in targets))

    # Dispatch Admin Summary
    summary = (
        f"🏁 <b>PRE-CHECKOUT RECOVERY BROADCAST COMPLETE</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 <b>Total Targets (PROFILE_READY):</b> <code>{stats['total']}</code>\n"
        f"✅ <b>Delivered:</b> <code>{stats['delivered']}</code>\n"
        f"🚫 <b>Blocked Bot:</b> <code>{stats['blocked']}</code>\n"
        f"❌ <b>Failed:</b> <code>{stats['failed']}</code>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"ℹ️ <i>Users can tap any plan button to instantly receive CBE & BOA account details.</i>"
    )
    for aid in (settings.ADMIN_IDS or [admin_id]):
        try:
            await bot.send_message(aid, summary, parse_mode="HTML")
            logger.info(f"Pre-checkout summary delivered to admin {aid}.")
        except Exception as e:
            logger.error(f"Failed to send summary to admin {aid}: {e}")
    return stats


# --- Admin Interactive Handlers ---

@router.message(Command("precheckout_recovery_dryrun"), F.from_user.id.in_(settings.ADMIN_IDS))
async def cmd_precheckout_recovery_dryrun(message: types.Message, bot: Bot):
    """Admin command to safely preview the pre-checkout blast without touching live leads."""
    await message.answer("🔍 Generating pre-checkout blast preview from live database...")
    await execute_precheckout_recovery_broadcast(bot, message.from_user.id, dry_run=True)


@router.message(Command("precheckout_recovery_launch"), F.from_user.id.in_(settings.ADMIN_IDS))
async def cmd_precheckout_recovery_launch(message: types.Message, state: FSMContext):
    """Admin command initiating live pre-checkout blast with explicit double confirmation."""
    kb = InlineKeyboardBuilder()
    kb.button(text="🚀 Confirm & Launch Pre-Checkout Blast", callback_data="confirm_precheckout_blast")
    kb.button(text="❌ Abort", callback_data="cancel_precheckout_blast")
    kb.adjust(1)

    await message.answer(
        "⚠️ <b>PRE-CHECKOUT CONFIRMATION REQUIRED</b>\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "You are about to dispatch the in-chat recovery blast to all <b>PROFILE_READY leads</b>.\n\n"
        "Each user will receive:\n"
        "1. Their personalized calorie & protein card\n"
        "2. 1-Tap standard plan buttons (ETB 3,000 / 4,000 / 6,500) + Mini App option\n"
        "3. Instant CBE & BOA banking details + receipt capture upon tap\n\n"
        "Are you sure you want to proceed?",
        reply_markup=kb.as_markup(),
        parse_mode="HTML"
    )
    await state.set_state(PreCheckoutRecoveryStates.confirm_dispatch)


@router.callback_query(PreCheckoutRecoveryStates.confirm_dispatch, F.data == "confirm_precheckout_blast")
async def on_confirm_precheckout_blast(callback: types.CallbackQuery, state: FSMContext, bot: Bot):
    await callback.message.edit_text(
        "⏳ <b>Pre-Checkout Blast In Progress...</b>\n"
        "Dispatching concurrent workers. Check your DM for the final report.",
        parse_mode="HTML"
    )
    await state.clear()
    asyncio.create_task(execute_precheckout_recovery_broadcast(bot, callback.from_user.id, dry_run=False))


@router.callback_query(PreCheckoutRecoveryStates.confirm_dispatch, F.data == "cancel_precheckout_blast")
async def on_cancel_precheckout_blast(callback: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await callback.message.edit_text("❌ Pre-checkout blast cancelled.", parse_mode="HTML")


if __name__ == "__main__":
    import argparse
    import sys
    sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="Pre-Checkout Meal Plan Recovery Broadcast")
    parser.add_argument("--live", action="store_true", help="Launch live broadcast to all PROFILE_READY leads (default is dry-run)")
    parser.add_argument("--admin-id", type=int, default=None, help="Admin Telegram ID to receive preview/reports")
    cli_args = parser.parse_args()

    async def main():
        from app_context import db
        await db.connect()
        bot = Bot(token=settings.BOT_TOKEN)
        admin_id = cli_args.admin_id or (settings.ADMIN_IDS[0] if settings.ADMIN_IDS else None)
        if not admin_id:
            print("ERROR: No admin ID configured in settings.ADMIN_IDS.")
            return

        is_dry = not cli_args.live
        mode_str = "LIVE BROADCAST" if not is_dry else "DRY-RUN PREVIEW"
        print(f"🚀 Running Pre-Checkout Recovery ({mode_str}) for admin ID: {admin_id}...")
        res = await execute_precheckout_recovery_broadcast(bot, admin_id=admin_id, dry_run=is_dry)
        print("✅ Execution result:", res)
        await bot.session.close()

    asyncio.run(main())

