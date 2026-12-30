import asyncio
import logging
import html
from datetime import datetime, timezone
from aiogram import Router, F, types, Bot
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.enums import ChatAction
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.db import Database
from keyboards import inline as kb
from keyboards import reply as rb
from utils.localization import get_text
from config import settings

# 🚨 IMPORT THE CORE ENGINES FROM VERIFY.PY Safely
import io
import time
from aiogram.types import WebAppInfo
from handlers.verify import extract_local_data, verify_external, is_hilawe_receiver
from handlers.forensic_stamp import process_and_stamp_incoming_proof
from services.coach_ai import (
    generate_coach_reply,
    is_hardship_intent,
    is_home_workout_intent,
    is_meal_plan_intent,
    is_paid_issue_intent,
    is_payment_details_intent,
)
from scheduler.retarget_hot_unpaid_leads import get_fallback_product_id
from meal_plan.payment import looks_like_bank_sms, submit_meal_payment_photo, submit_meal_payment_sms
from meal_plan.runtime import frontend_url, frontend_url_is_valid
REPORT_CACHE = {}
_RECHECK_PING_COOLDOWNS: dict[tuple[int, int], float] = {}
_RECHECK_COOLDOWN_SECONDS = 600


async def _handle_duplicate_proof(
    message: types.Message,
    bot: Bot,
    user_id: int,
    lang: str,
    duplicate: dict,
) -> None:
    """
    Smart repeat-receipt handler:
      - Different user_id  -> hard-block Fraud Replay (no group forward).
      - Same user, approved -> tell user plan is already unlocked.
      - Same user, pending  -> calm Re-Check reply + threaded 10-min-cooldown ping to payment group.
    """
    dup_owner = int(duplicate.get("user_id") or 0)
    dup_status = str(duplicate.get("status") or "").lower()
    dup_id = int(duplicate.get("id") or 0)
    dup_stream = str(duplicate.get("stream") or "sales")
    dup_txn = str(duplicate.get("txn_id") or "").strip()

    # 1. Cross-user replay -> strict fraud block
    if dup_owner != int(user_id):
        dup_msg = (
            "⚠️ <b>DUPLICATE RECEIPT DETECTED</b>\n\n"
            "This transfer screenshot has already been submitted in our system and cannot be reused.\n\n"
            "If you made a new payment, please upload the distinct official transfer receipt for this order."
            if lang == "EN"
            else (
                "⚠️ <b>ይህ ደረሰኝ ከዚህ ቀደም ተመዝግቧል!</b>\n\n"
                "ይህ የክፍያ ማረጋገጫ ፎቶ ቀደም ሲል በሲስተሙ ውስጥ ጥቅም ላይ ውሏል፤ ደግመው መጠቀም አይችሉም።\n\n"
                "እባክዎ ለአዲሱ ትዕዛዝ የተከፈለበትን ትክክለኛ እና አዲስ ደረሰኝ ይላኩ።"
            )
        )
        await message.answer(dup_msg, reply_markup=rb.main_menu(lang), parse_mode="HTML")
        return

    # 2. Same user, already approved -> point to existing plan
    if dup_status == "approved":
        ok_msg = (
            f"✅ <b>You're already approved!</b>\n\n"
            f"This receipt (<code>#{dup_id}</code>) has already unlocked your access. "
            f"Tap <b>My Plan</b> below to open it anytime."
            if lang == "EN"
            else (
                f"✅ <b>ክፍያዎ ቀድሞውኑ ጸድቋል!</b>\n\n"
                f"ይህ ደረሰኝ (<code>#{dup_id}</code>) ቀድሞ ተረጋግጧል። "
                f"ከታች <b>📦 የእኔ እቅድ</b> የሚለውን ተጭነው ይክፈቱት።"
            )
        )
        await message.answer(ok_msg, reply_markup=rb.main_menu(lang), parse_mode="HTML")
        return

    # 3. Same user, still pending -> calm Re-Check message + threaded ping to payment group
    recheck_msg = (
        f"🔄 <b>RECEIPT ALREADY RECEIVED — RE-CHECK</b>\n\n"
        f"Don't worry! Your screenshot (<code>#{dup_id}</code>) is already in line. "
        f"We've flagged it as a <b>Re-Check</b> for Coach Hilawe right now. ⏳"
        if lang == "EN"
        else (
            f"🔄 <b>ደረሰኝዎ ቀድሞ ደርሶናል — Re-Check!</b>\n\n"
            f"አይጨነቁ! የላኩት ደረሰኝ (<code>#{dup_id}</code>) ቀድሞ ወደ ክፍያ ቡድን ገብቷል። "
            f"አሁን <b>Re-Check</b> ብለን ለኮች ህላዌ አሳውቀናል፤ እንደተረጋገጠ እዚሁ ይላክልዎታል። ⏳"
        )
    )
    await message.answer(recheck_msg, reply_markup=rb.main_menu(lang), parse_mode="HTML")

    key = (int(user_id), dup_id)
    now_ts = time.monotonic()
    last_ping = _RECHECK_PING_COOLDOWNS.get(key, 0.0)
    if now_ts - last_ping < _RECHECK_COOLDOWN_SECONDS:
        return
    _RECHECK_PING_COOLDOWNS[key] = now_ts

    group_chat_id = duplicate.get("group_chat_id") or settings.ADMIN_PAYMENT_LOG_ID
    group_msg_id = duplicate.get("group_msg_id")
    uname = f"@{message.from_user.username}" if message.from_user.username else "No username"
    ref_line = f"<code>{html.escape(dup_txn)}</code>" if dup_txn else "<i>Not detected yet</i>"
    ping_text = (
        f"🟣 <b>RE-CHECK — STILL PENDING</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {html.escape(message.from_user.full_name)} ({uname})\n"
        f"🆔 <b>User ID:</b> <code>{user_id}</code>  ·  <b>PID:</b> <code>#{dup_id}</code>\n"
        f"💰 <b>Expected:</b> <code>{float(duplicate.get('amount') or 0):,.2f} ETB</code>\n"
        f"🔢 <b>Txn Ref:</b> {ref_line}\n"
        f"🔁 <i>User re-uploaded the same pending receipt asking for a re-check.</i>"
    )
    kb_ping = InlineKeyboardBuilder()
    if dup_stream == "club":
        kb_ping.button(text="✅ APPROVE CLUB ENTRY", callback_data=f"club_approve_{dup_id}")
        kb_ping.button(text="❌ REJECT RECEIPT", callback_data=f"club_reject_{dup_id}")
    else:
        kb_ping.button(text="✅ APPROVE & DELIVER PDF", callback_data=f"approve_{dup_id}")
        kb_ping.button(text="❌ REJECT / FAKE", callback_data=f"reject_{dup_id}")
    kb_ping.button(text="💬 OPEN USER CHAT", url=f"tg://user?id={user_id}")
    kb_ping.adjust(1)

    try:
        kwargs = {
            "chat_id": group_chat_id,
            "text": ping_text,
            "reply_markup": kb_ping.as_markup(),
            "parse_mode": "HTML",
        }
        if group_msg_id:
            kwargs["reply_to_message_id"] = int(group_msg_id)
        try:
            await bot.send_message(**kwargs)
        except Exception:
            kwargs.pop("reply_to_message_id", None)
            await bot.send_message(**kwargs)
    except Exception as ping_err:
        logger.warning("Failed to send RE-CHECK ping for PID #%s: %s", dup_id, ping_err)

router = Router(name="payment")
logger = logging.getLogger(__name__)

admin_id = 1131741322

def _build_finish_form_markup(lang: str) -> types.InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    label = "🎯 ፎርሙን ጨርስ (30 ሰከንድ)" if lang == "AM" else "🎯 Finish Form (30 sec)"
    builder.button(text=label, callback_data="retarget_resume")
    builder.adjust(1)
    return builder.as_markup()


async def _send_finish_form_prompt(message: types.Message, lang: str, extra_note: str = "") -> None:
    if lang == "EN":
        body = (
            "📋 <b>Let's finish your quick 30-second form first!</b>\n\n"
            "To make sure you get your <b>exact</b> 8-week plan (gender, level, and days/week), "
            "please tap below and finish the form before we lock in your plan."
        )
    else:
        body = (
            "📋 <b>መጀመሪያ አጭር ፎርሙን እንጨርስ!</b>\n\n"
            "ትክክለኛውን የ8-ሳምንት እቅድዎን (ጾታ፣ ደረጃ፣ እና በሳምንት ስንት ቀን) እንድንሰጥዎ "
            "ከታች ያለውን ቁልፍ ተጭነው 30 ሰከንድ ውስጥ ፎርሙን ይጨርሱ።"
        )
    if extra_note:
        body = f"{body}\n\n{extra_note}"
    await message.answer(body, reply_markup=_build_finish_form_markup(lang), parse_mode="HTML")


def resolve_user_product_id(user: dict | None) -> int | None:
    """
    Strictly resolves the exact product ID from the user's real profile.
    Zero fake fallbacks: returns None if any required field is missing or invalid
    so the bot asks the user to finish their form instead of sending a wrong plan.
    """
    if not user:
        return None
    lang = str(user.get("language") or "").strip().upper()
    gender = str(user.get("gender") or "").strip().upper()
    level = str(user.get("level") or "").strip().upper()
    freq_raw = user.get("frequency")
    try:
        freq = int(freq_raw) if freq_raw is not None else None
    except (TypeError, ValueError):
        freq = None

    return get_fallback_product_id(lang=lang, gender=gender, level=level, freq=freq)

def resolve_user_price(user: dict | None, default_price: float = 1299.0) -> float:
    if not user:
        return default_price
    now = datetime.now(timezone.utc)
    deal_price = user.get("deal_price")
    deal_expiry = user.get("deal_expires_at")
    if deal_expiry and deal_expiry.tzinfo is None:
        deal_expiry = deal_expiry.replace(tzinfo=timezone.utc)
    if deal_price and deal_expiry and now < deal_expiry:
        return float(deal_price)
    return default_price

class PaymentStates(StatesGroup):
    awaiting_proof = State()


@router.callback_query(F.data.startswith("pay_"))
async def initiate_payment(callback: types.CallbackQuery, state: FSMContext, db: Database, bot: Bot):
    try:
        await callback.answer()  # Stop the spinner immediately
    except Exception:
        pass
    
    user_id = callback.from_user.id
    user_data = await db.get_user(user_id)
    lang = ((user_data.get("language") if user_data else None) or "AM").upper()

    # Always resolve exact product from the user's real profile (never trust stale/broadcast pay_22 IDs)
    product_id = resolve_user_product_id(dict(user_data) if user_data else None)
    if product_id is None:
        await _send_finish_form_prompt(callback.message, lang)
        return

    product = await db._pool.fetchrow("SELECT * FROM products WHERE id = $1", product_id)
    if not product:
        await _send_finish_form_prompt(callback.message, lang)
        return

    # --- Price Logic with Expiry Check ---
    display_price = product['price']
    now = datetime.now(timezone.utc)
    
    deal_price = user_data.get("deal_price") if user_data else None
    deal_expiry = user_data.get("deal_expires_at") if user_data else None

    if deal_expiry and deal_expiry.tzinfo is None:
        deal_expiry = deal_expiry.replace(tzinfo=timezone.utc)

    if deal_price and deal_expiry and now < deal_expiry:
        display_price = deal_price
        print(f"✅ Deal Active! Using price: {display_price}")
    else:
        print(f"❌ Deal Expired or Not Found. Using original: {display_price}")

    await state.update_data(selected_product_id=product_id, amount=display_price)

    def safe_html(val):
        return html.escape(str(val)) if val else "Not Set"

    if lang == "EN":
        instruction = (
            f"🏛 <b>OFFICIAL INVOICE</b>\n"
            "————————————————————\n"
            f"📦 <b>Program:</b> {safe_html(product['title'])}\n"
            f"💰 <b>Price:</b> <code>{display_price} ETB</code>\n\n"
            f"📥 <b>Transfer Details:</b>\n"
            f"🏦 <b>Commercial Bank (CBE)</b>\n<code>{settings.BANK_CBE}</code>\n👤 {safe_html(settings.BANK_CBE_NAME)}\n\n"
            f"🏦 <b>Bank of Abyssinia (BOA)</b>\n<code>{settings.BANK_BOA}</code>\n👤 {safe_html(settings.BANK_BOA_NAME)}\n\n"
            "————————————————————\n"
            "📸 <b>Final Step:</b> Send the screenshot of your transfer below.\n\n"
            "💡 <b>Use the button below if you need to go back.</b>"
        )
    else:
        instruction = (
            f"🏛 <b>ይፋዊ የክፍያ መመሪያ</b>\n"
            "————————————————————\n"
            f"📦 <b>ፕሮግራም፦</b> {safe_html(product['title'])}\n"
            f"💰 <b>የአሰልጣኝ ክፍያ፦</b> <code>{display_price} ብር</code>\n\n"
            f"📥 <b>የባንክ አካውንት ዝርዝር፦</b>\n"
            f"🏦 <b>የኢትዮጵያ ንግድ ባንክ (CBE)</b>\n<code>{settings.BANK_CBE}</code>\n👤 {safe_html(settings.BANK_CBE_NAME)}\n\n"
            f"🏦 <b>አቢሲኒያ ባንክ (BOA)</b>\n<code>{settings.BANK_BOA}</code>\n👤 {safe_html(settings.BANK_BOA_NAME)}\n\n"
            "————————————————————\n"
            "📸 <b>የመጨረሻ ደረጃ፦</b> የከፈሉበትን ደረሰኝ (Screenshot) ይላኩ。\n\n"
            "💡 <b>ለመመለስ ከታች ያለውን ቁልፍ ይጠቀሙ።</b>"
        )

    await bot.send_chat_action(callback.message.chat.id, "typing")
    await callback.message.answer(instruction, reply_markup=rb.cancel_payment_kb(lang), parse_mode="HTML")
    await state.set_state(PaymentStates.awaiting_proof)


@router.message(F.text.in_({"❌ Cancel Payment", "❌ ክፍያውን ሰርዝ"}))
async def cancel_payment(message: types.Message, state: FSMContext, db: Database):
    user_id = message.from_user.id
    user_data = await db.get_user(user_id)
    lang = user_data.get("language", "EN") if user_data else "EN"

    await state.clear()
    text = "❌ Payment cancelled. Returning to Dashboard..." if lang == "EN" else "❌ ክፍያ ተሰርዟል። ወደ ዋናው ገጽ በመመለስ ላይ..."
    try:
        await message.answer(text, reply_markup=types.ReplyKeyboardRemove())
    except Exception as e:
        logger.warning(f"Failed to send cancel notice: {e}")
    try:
        await message.answer("🏠 <b>DASHBOARD</b>", reply_markup=rb.main_menu(lang), parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Failed to send dashboard menu: {e}")


@router.message(PaymentStates.awaiting_proof, F.photo)
async def handle_payment_proof(message: types.Message, state: FSMContext, db: Database, bot: Bot):
    data = await state.get_data()
    user_id = message.from_user.id
    user_record = await db.get_user(user_id)
    lang = user_record.get("language", "EN") if user_record else "EN"

    product_id = data.get('selected_product_id')
    amount = data.get('amount')
    proof_file_id = message.photo[-1].file_id

    # Smart repeat-receipt handling (fraud block vs already-approved vs pending Re-Check)
    duplicate = await db.check_duplicate_proof(proof_file_id)
    if duplicate:
        await state.clear()
        await _handle_duplicate_proof(message, bot, user_id, lang, duplicate)
        return

    # 1. IMMEDIATE FEEDBACK & REMOVE CANCEL KEYBOARD
    progress_text = "📡 <b>Connecting to secure server...</b>" if lang == "EN" else "📡 <b>ከሴኩዩር ሰርቨር ጋር በመገናኘት ላይ...</b>"
    progress_msg = await message.answer(progress_text, reply_markup=types.ReplyKeyboardRemove(), parse_mode="HTML")

    # 2. SAVE TO DATABASE
    payment_id = await db.create_payment(
        user_id=user_id,
        product_id=product_id,
        proof_id=proof_file_id,
        amount=amount
    )

    # 3. BACKGROUND PROGRESS ANIMATION (EDIT)
    stages = [
        ("📤 Syncing receipt...", "📤 ደረሰኝዎን በማመሳሰል ላይ..."),
        ("🔍 Analyzing details...", "🔍 የክፍያ ዝርዝሮችን በመፈተሽ ላይ..."),
        ("⏳ Awaiting Coach Confirmation...", "⏳ የአሰልጣኝ ማረጋገጫ በመጠበቅ ላይ...")
    ]

    for en, am in stages:
        await asyncio.sleep(0.8)
        stage_text = en if lang == "EN" else am
        try:
            await progress_msg.edit_text(f"✨ <b>{html.escape(stage_text)}</b>", parse_mode="HTML")
        except Exception:
            pass

    # 4. THE "SAFE" REVEAL (delete progress message and send fresh one)
    try:
        await progress_msg.delete()
    except Exception:
        pass

    if lang == "EN":
        final_text = (
            "✅ <b>RECEIPT LOGGED</b>\n\n"
            "I've received your transfer. Stay ready.\n"
            "Your product will be delivered here the moment I verify it. 🔥"
        )
    else:
        final_text = (
            "✅ <b>ደረሰኙ ተመዝግቧል</b>\n\n"
            "የላኩትን ደረሰኝ ተቀብያለሁ። ለለውጥ ዝግጁ ይሁኑ፤\n"
            "ልክ እንደተረጋገጠ እቅድዎን እዚህ እልክልዎታለሁ። 🔥"
        )

    # 5. Send fresh message WITH the main menu keyboard
    await message.answer(final_text, reply_markup=rb.main_menu(lang), parse_mode="HTML")

    # 6. Fire-and-forget admin notification (background task)
    asyncio.create_task(
        notify_admin_payment(bot, message, data, payment_id, proof_file_id, db)
    )

    # 7. Final State Clear
    await state.clear()


async def notify_admin_payment(bot: Bot, message: types.Message, data: dict, payment_id: int, proof_id: str, db: Database):
    """The Founder Alert: Performs real-time forensic verification, stamps visual audit banner, and forwards to group."""
    try:
        product = await db._pool.fetchrow("SELECT title FROM products WHERE id = $1", data.get('selected_product_id'))
        product_title = product['title'] if product else "Custom Fitness Plan"

        user_rec = await db.get_user(message.from_user.id)
        lang = (user_rec.get("language") if user_rec else data.get("language")) or "EN"
        amount = float(data.get("amount", 399.0))

        # 1. Run Forensic Pipeline & Stamp Image with Visual Audit Banner
        photo_payload, caption, keyboard = await process_and_stamp_incoming_proof(
            bot=bot,
            db=db,
            proof_file_id=proof_id,
            payment_id=payment_id,
            stream="sales",
            user_id=message.from_user.id,
            user_name=message.from_user.full_name,
            username=message.from_user.username,
            lang=lang,
            expected_amount=amount,
            item_title=product_title,
        )

        # If same user had a prior rejected/pending card in the payment group, reply directly to thread both cards
        reply_to_msg_id = None
        try:
            prev_msg = await db._pool.fetchrow(
                """
                SELECT group_msg_id FROM payments
                WHERE user_id = $1 AND id <> $2 AND status IN ('rejected', 'pending')
                  AND group_msg_id IS NOT NULL
                ORDER BY id DESC
                LIMIT 1
                """,
                message.from_user.id,
                payment_id,
            )
            if prev_msg and prev_msg["group_msg_id"]:
                reply_to_msg_id = int(prev_msg["group_msg_id"])
        except Exception:
            reply_to_msg_id = None

        # 2. Forward Stamped Image with Executive Caption & Action Buttons to Admin Channel
        send_kwargs = {
            "chat_id": settings.ADMIN_PAYMENT_LOG_ID,
            "photo": photo_payload,
            "caption": caption,
            "reply_markup": keyboard,
            "parse_mode": "HTML",
        }
        if reply_to_msg_id:
            send_kwargs["reply_to_message_id"] = reply_to_msg_id
        try:
            sent_msg = await bot.send_photo(**send_kwargs)
        except Exception:
            send_kwargs.pop("reply_to_message_id", None)
            sent_msg = await bot.send_photo(**send_kwargs)
        try:
            await db._pool.execute(
                "UPDATE payments SET group_chat_id = $1, group_msg_id = $2 WHERE id = $3",
                sent_msg.chat.id,
                sent_msg.message_id,
                payment_id,
            )
        except Exception as track_err:
            logger.error("Could not save group_msg_id for payment #%s: %s", payment_id, track_err)
    except Exception as e:
        logger.error("Error in notify_admin_payment for PID #%s: %s", payment_id, e, exc_info=True)
        # Resilient fallback: ensure admin always receives notification
        try:
            kb = InlineKeyboardBuilder()
            kb.button(text="✅ APPROVE & SEND PDF", callback_data=f"approve_{payment_id}")
            kb.button(text="❌ REJECT / FAKE", callback_data=f"reject_{payment_id}")
            kb.adjust(1)
            sent_msg = await bot.send_photo(
                chat_id=settings.ADMIN_PAYMENT_LOG_ID,
                photo=proof_id,
                caption=f"💸 <b>NEW PAYMENT #{payment_id}</b> (Fallback mode)\nUser: {html.escape(message.from_user.full_name)}\nAmount: <code>{data.get('amount')} ETB</code>",
                reply_markup=kb.as_markup(),
                parse_mode="HTML"
            )
            try:
                await db._pool.execute(
                    "UPDATE payments SET group_chat_id = $1, group_msg_id = $2 WHERE id = $3",
                    sent_msg.chat.id,
                    sent_msg.message_id,
                    payment_id,
                )
            except Exception:
                pass
        except Exception as inner_e:
            logger.error("Critical delivery failure in notify_admin_payment fallback: %s", inner_e)

from datetime import datetime, timezone

def format_audit_report(local, bank_data, elapsed, is_real, is_hilawe):
    # Parsing
    data = bank_data
    payer = data.get("payer", "Unknown")
    receiver = data.get("receiver", "N/A")
    amount = data.get("amount", 0)
    
    # Time Calculation
    time_display = "(Time unknown)"
    try:
        payment_time_str = data.get("date")
        if payment_time_str:
            pay_dt = datetime.fromisoformat(payment_time_str.replace("Z", "+00:00"))
            minutes_diff = int((datetime.now(timezone.utc) - pay_dt).total_seconds() / 60)
            time_display = f"({minutes_diff}m ago)"
    except: pass

    # Construct
    if is_real and is_hilawe:
        return (
            f"✅ <b>TRANSACTION VERIFIED</b>\n"
            f"────────────────────\n"
            f"👤 <b>Payer:</b> <code>{payer}</code>\n"
            f"💰 <b>Amount:</b> {amount:,.2f} ETB\n"
            f"🏦 <b>Bank:</b> {local['provider']} {time_display}\n"
            f"🆔 <b>Ref ID:</b> <code>{local['ref']}</code>\n"
            f"🎯 <b>Receiver:</b> {receiver}\n\n"
            f"🟢 <b>Outcome:</b> Approved.\n"
            f"⏱️ <b>Audit duration:</b> {elapsed:.2f}s"
        )
    else:
        fail_reason = "Receiver name mismatch" if is_real else "Invalid / Not found"
        return (
            f"🚨 <b>TRANSACTION REJECTED</b>\n"
            f"────────────────────\n"
            f"❌ <b>Result:</b> {fail_reason}\n"
            f"👤 <b>Payer:</b> {payer} {time_display}\n"
            f"💰 <b>Amount:</b> {amount:,.2f} ETB\n"
            f"🆔 <b>Ref ID:</b> <code>{local['ref']}</code>\n\n"
            f"⚠️ <b>Protocol:</b> Do not release products.\n"
            f"⏱️ <b>Audit duration:</b> {elapsed:.2f}s"
        )


@router.callback_query(F.data.startswith("info_"))
async def show_full_audit_report(callback: types.CallbackQuery):
    payment_id = int(callback.data.split("_")[1])
    
    # Retrieve the pre-formatted report from cache
    report = REPORT_CACHE.get(payment_id)
    
    if not report:
        await callback.answer("⚠️ Report not found (expired).", show_alert=True)
        return

    # Reply to the message with the exact report format you provided
    await callback.message.reply(report, parse_mode="HTML")
    await callback.answer("✅ Full report displayed.")

async def _get_open_pending_meal_payment(db: Database, user_id: int):
    """Return latest PENDING meal_payment for an active/open meal order (or None)."""
    return await db.fetchrow(
        """
        SELECT mp.id, mp.order_id
        FROM meal_payments mp
        JOIN meal_orders mo ON mo.id = mp.order_id
        WHERE mp.user_id = $1
          AND mp.status = 'PENDING'
          AND mo.state IN ('CHECKOUT_READY', 'AWAITING_PAYMENT')
          AND mp.updated_at >= NOW() - INTERVAL '72 hours'
        ORDER BY mp.updated_at DESC, mp.id DESC
        LIMIT 1
        """,
        user_id,
    )


async def _resolve_meal_plan_context(db: Database, user_id: int) -> dict:
    """Resolve the user's live Meal Plan lifecycle state, intake ID, and pending payment ID."""
    ctx = {
        "state": "NEW",
        "intake_id": None,
        "pending_payment_id": None,
    }
    delivered = await db.fetchval(
        """
        SELECT 1
        FROM meal_plan_versions v
        JOIN meal_orders mo ON mo.id = v.order_id
        WHERE mo.user_id = $1 AND v.status IN ('APPROVED', 'DELIVERED')
        LIMIT 1
        """,
        user_id,
    )
    if delivered:
        ctx["state"] = "DELIVERED"
        return ctx

    active_order = await db.fetchrow(
        """
        SELECT o.id, o.intake_id, o.state AS order_state, mp.id AS payment_id, mp.status AS pay_status
        FROM meal_orders o
        LEFT JOIN meal_payments mp ON mp.order_id = o.id
        WHERE o.user_id = $1 AND o.state NOT IN ('EXPIRED', 'CANCELLED')
        ORDER BY o.id DESC, mp.id DESC
        LIMIT 1
        """,
        user_id,
    )
    if active_order:
        ctx["intake_id"] = active_order.get("intake_id")
        ost = str(active_order.get("order_state") or "")
        pst = str(active_order.get("pay_status") or "")
        if pst == "VERIFYING" or ost in {"PAYMENT_REVIEW", "PAID", "GENERATING", "REVIEW_PENDING"}:
            ctx["state"] = "VERIFYING_OR_GENERATING"
            return ctx
        if ost in {"CHECKOUT_READY", "AWAITING_PAYMENT"} and pst == "PENDING" and active_order.get("payment_id"):
            ctx["state"] = "AWAITING_PAYMENT"
            ctx["pending_payment_id"] = int(active_order["payment_id"])
            return ctx

    intake_row = await db.fetchrow(
        "SELECT id, state FROM meal_intakes WHERE user_id = $1 ORDER BY updated_at DESC, id DESC LIMIT 1",
        user_id,
    )
    if intake_row:
        ctx["intake_id"] = int(intake_row["id"])
        st = str(intake_row["state"] or "")
        if st == "HEALTH_REVIEW_REQUIRED":
            ctx["state"] = "REVIEW_PENDING"
        elif st == "HEALTH_DECLINED":
            ctx["state"] = "DECLINED"
        elif st in ("PROFILE_READY", "CHECKOUT_READY"):
            ctx["state"] = "READY_TO_PAY"
        elif st in ("INTAKE_IN_PROGRESS", "COUNTRY_REQUIRED"):
            ctx["state"] = "IN_PROGRESS"

    return ctx


@router.message(F.chat.type == "private", F.photo)
async def handle_unprompted_photo(message: types.Message, state: FSMContext, bot: Bot, db: Database):
    """
    Catches photos sent outside awaiting_proof.
    1) If the user has an open PENDING Meal Plan payment (e.g. from mp_pick or Mini App checkout),
       routes the receipt directly into Meal Plan verification.
    2) Otherwise if the user is in the workout buying state, routes into workout verification.
    """
    user_id = message.from_user.id

    pending_meal = await _get_open_pending_meal_payment(db, user_id)
    if pending_meal:
        return await submit_meal_payment_photo(message, state, db, bot, int(pending_meal["id"]))

    user = await db.get_user(user_id)
    lang = ((user.get('language') if user else 'AM') or 'AM').upper()

    # Real-time check: user has an active approved workout plan
    has_active_plan = await db.fetchval(
        "SELECT 1 FROM payments WHERE user_id = $1 AND status = 'approved' LIMIT 1",
        user_id
    )

    # User is in "state of buying" if they finished onboarding and have no approved plan
    is_buying_state = bool(user and user.get("onboarding_completed") and not has_active_plan)

    if is_buying_state:
        proof_file_id = message.photo[-1].file_id

        # Smart repeat-receipt handling (fraud block vs already-approved vs pending Re-Check)
        duplicate = await db.check_duplicate_proof(proof_file_id)
        if duplicate:
            await _handle_duplicate_proof(message, bot, user_id, lang, duplicate)
            return

        product_id = resolve_user_product_id(user)
        if product_id is None:
            note = (
                "<i>Your receipt photo was received — once you finish the form, please re-send it here.</i>"
                if lang == "EN"
                else "<i>የላኩት ፎቶ ደርሶናል — ፎርሙን እንደጨረሱ እባክዎ ደረሰኙን ድጋሚ ይላኩ።</i>"
            )
            await _send_finish_form_prompt(message, lang, extra_note=note)
            try:
                await bot.send_photo(
                    chat_id=admin_id,
                    photo=proof_file_id,
                    caption=(
                        f"⚠️ <b>RECEIPT FROM INCOMPLETE PROFILE</b>\n"
                        f"👤 {html.escape(message.from_user.full_name)} (<code>{user_id}</code>)\n"
                        f"@{message.from_user.username or 'No username'}\n"
                        f"Asked user to finish their 30-sec form before assigning a plan."
                    ),
                    parse_mode="HTML",
                )
            except Exception:
                pass
            return

        amount = resolve_user_price(user)

        payment_id = await db.create_payment(
            user_id=user_id,
            product_id=product_id,
            proof_id=proof_file_id,
            amount=amount
        )

        reassurance = (
            "✅ <b>የክፍያ ደረሰኝዎ ደርሶናል!</b>\n\n"
            "ወንድሜ/እህቴ የላኩት ደረሰኝ በቀጥታ ወደ ማረጋገጫ ሲስተም ገብቷል። "
            "ኮች ህላዌ እንዳረጋገጠው ወዲያውኑ የ8-ሳምንት እቅድዎ እዚህ ይላክልዎታል! 🔥"
        ) if lang == "AM" else (
            "✅ <b>RECEIPT RECEIVED</b>\n\n"
            "Your transfer receipt has been forwarded directly to Coach Hilawe for verification. "
            "Your plan will be unlocked right here the moment it is confirmed! 🔥"
        )
        await message.answer(reassurance, reply_markup=rb.main_menu(lang), parse_mode="HTML")

        # Forward stamped receipt to Payment Review Group
        asyncio.create_task(
            notify_admin_payment(
                bot=bot,
                message=message,
                data={"selected_product_id": product_id, "amount": amount, "language": lang},
                payment_id=payment_id,
                proof_id=proof_file_id,
                db=db
            )
        )

        # Alert Founder ID (1131741322) directly
        founder_alert = (
            f"📸 <b>ቀጥታ የተላከ ደረሰኝ (Direct Payment Proof)</b>\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>User:</b> {html.escape(message.from_user.full_name)} (`{user_id}`)\n"
            f"🔗 <b>Username:</b> @{message.from_user.username or 'No Username'}\n"
            f"💰 <b>Expected:</b> <code>{amount} ETB</code> | PID: <code>#{payment_id}</code>\n"
            f"📡 ወደ ክፍያ ቻናል ተልኳል (Sent to Payment Channel)"
        )
        try:
            await bot.send_message(admin_id, founder_alert, parse_mode="HTML")
        except Exception as e:
            logger.warning(f"Failed to alert founder of direct payment photo: {e}")
        return

    # Not in buying state (unregistered or already paid member)
    caption = (
        f"📸 <b>ፎቶ ከደንበኛ (User Photo)</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {html.escape(message.from_user.full_name)} (`{user_id}`)\n"
        f"🔗 <b>Username:</b> @{message.from_user.username or 'No Username'}\n"
        f"📊 <b>Onboarding:</b> {'Completed' if user and user.get('onboarding_completed') else 'Not Started'}\n"
        f"💳 <b>Paid:</b> {'Yes' if has_active_plan else 'No'}"
    )
    try:
        await bot.send_photo(
            chat_id=admin_id,
            photo=message.photo[-1].file_id,
            caption=caption,
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Failed to forward user photo to founder: {e}")

    if not user or not user.get("onboarding_completed"):
        await message.answer(
            "ሠላም! ፎቶህ/ሽ ደርሶኛል። ለአንተ/አንቺ የሚስማማውን የሰውነት መቀየሪያ እቅድ ለማግኘት "
            "እባክዎ /start ብለው የ2-ደቂቃ ፈጣን ምዘናውን ይጀምሩ። 💪",
            parse_mode="HTML"
        )


def _meal_plan_keyboard(
    meal_ctx: dict,
    bot_username: str,
) -> types.InlineKeyboardMarkup:
    """Build clean Meal Plan buttons for any state (1-tap card for finished users, Mini App for unfinished)."""
    kb = InlineKeyboardBuilder()
    meal_state = meal_ctx.get("state", "NEW")
    intake_id = meal_ctx.get("intake_id")
    pending_payment_id = meal_ctx.get("pending_payment_id")
    raw_url = frontend_url()
    m_url = raw_url if frontend_url_is_valid(raw_url) else ""

    if meal_state == "DELIVERED":
        kb.button(text="📥 የምግብ ፕላኔን ላክልኝ (PDF)", callback_data="meal_plan_deliver_latest")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    elif meal_state == "VERIFYING_OR_GENERATING":
        kb.button(text="⏳ የምግብ ፕላን ሁኔታዬን እይ", callback_data="meal_plan_status")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    elif meal_state == "AWAITING_PAYMENT" and pending_payment_id:
        kb.button(text="📸 ደረሰኝ ላክ (Send Receipt)", callback_data=f"mealpay_open:{pending_payment_id}")
        if intake_id:
            kb.button(text="🥗 መገለጫዬን / ሌላ እቅድ እይ", callback_data=f"mp_card:{intake_id}")
        elif m_url:
            kb.button(text="📱 Mini App ውስጥ ክፈት", web_app=WebAppInfo(url=m_url))
    elif meal_state == "READY_TO_PAY" and intake_id:
        kb.button(text="🥗 መገለጫዬን አሳየኝና እቅድ ምረጥ", callback_data=f"mp_card:{intake_id}")
        if m_url:
            kb.button(text="📱 Mini App ውስጥ ክፈት", web_app=WebAppInfo(url=m_url))
        else:
            kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    elif meal_state == "REVIEW_PENDING":
        kb.button(text="⏳ የጤና ግምገማ ሁኔታዬን እይ", callback_data="meal_plan_status")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    elif meal_state == "DECLINED":
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    elif meal_state == "IN_PROGRESS":
        if m_url:
            kb.button(text="🥗 የምግብ ፕላን ግምገማህን/ሽን ቀጥል", web_app=WebAppInfo(url=m_url))
        else:
            kb.button(text="🥗 የምግብ ፕላን ግምገማህን/ሽን ቀጥል", url=f"https://t.me/{bot_username}?start=meal_plan")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    else:
        if m_url:
            kb.button(text="🥗 የምግብ ፕላን ግምገማ ጀምር", web_app=WebAppInfo(url=m_url))
        else:
            kb.button(text="🥗 የምግብ ፕላን ግምገማ ጀምር", url=f"https://t.me/{bot_username}?start=meal_plan")
        kb.button(text="💬 ስለ ምግብ ፕላኑ ጠይቅ", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")

    kb.adjust(1)
    return kb.as_markup()


def build_contextual_query_keyboard(
    query: str,
    user: dict | None,
    has_active_plan: bool,
    product_id: int | None,
    price: float,
    bot_username: str,
    meal_ctx: dict | None = None,
) -> types.InlineKeyboardMarkup | None:
    """
    Builds smart, context-aware inline action buttons based on user query intent.
    Strictly separates Custom Meal Plan routing from the 1,299 Br gym workout flow.
    """
    kb = InlineKeyboardBuilder()
    q = (query or "").lower()

    # 1. Explicit Meal Plan inquiries ALWAYS route to the separate Meal Plan flow
    #    (even for paid workout buyers, budget/discount askers, or brand-new users)
    if is_meal_plan_intent(query):
        return _meal_plan_keyboard(meal_ctx or {"state": "NEW"}, bot_username)

    # 2. Home-only workout questions (cannot use gym program at home) -> offer Meal Plan pivot
    if is_home_workout_intent(query) and not has_active_plan:
        return _meal_plan_keyboard(meal_ctx or {"state": "NEW"}, bot_username)

    # 3. Already Paid / Payment Verification / Video or Plan Unlock Issue
    if is_paid_issue_intent(query):
        kb.button(text="💬 የክፍያ ድጋፍ አግኝ (Support)", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.button(text="📦 እቅዴን ክፈት (Check Plan)", callback_data="view_current_plan")
        kb.adjust(1)
        return kb.as_markup()

    # 4. Unregistered / Incomplete Workout Onboarding
    if not user or not user.get("onboarding_completed"):
        kb.button(text="🚀 የ2-ደቂቃ ምዘናውን ጀምር", url=f"https://t.me/{bot_username}?start=assess")
        kb.adjust(1)
        return kb.as_markup()

    # 5. Active Paid Workout Members (non-meal-plan queries): strictly no workout checkout button
    if has_active_plan:
        kb.button(text="📦 የእኔን እቅድ ተመልከት", callback_data="view_current_plan")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.adjust(1)
        return kb.as_markup()

    # 4b. Profile incomplete for exact plan match -> send finish-form button instead of fake pay_22
    if product_id is None:
        kb.button(text="🎯 መጀመሪያ ፎርሙን ጨርስ (30 ሰከንድ)", callback_data="retarget_resume")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.adjust(1)
        return kb.as_markup()

    # 6. Financial Hardship Objection (dynamic deal price: preserves active flash broadcast deal <= 450 Br, otherwise 600 Br downsell)
    if is_hardship_intent(query):
        show_price = int(round(float(price))) if (0 < float(price or 0.0) <= 450.0) else 600
        kb.button(text=f"🔥 ልዩ የ {show_price} ብር እድል ጀምር ({show_price} ብር)", callback_data=f"pay_{product_id}")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.adjust(1)
        return kb.as_markup()

    # 7. Payment / Banking / Transfer / Account Inquiries
    if is_payment_details_intent(query):
        kb.button(text=f"💳 ክፍያ ጀምር ({int(price)} ብር)", callback_data=f"pay_{product_id}")
        kb.button(text="💬 የክፍያ ደረሰኝ ላክ / ድጋፍ አግኝ", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.adjust(1)
        return kb.as_markup()

    # 8. Direct Human Contact / Support Request
    contact_keywords = ["ስልክ", "ማናገር", "ደውል", "ደውሉልኝ", "ኮል", "ሰው ማናገር", "አድራሻ", "call", "support", "phone"]
    if any(k in q for k in contact_keywords):
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.button(text=f"💳 ክፍያ ጀምር ({int(price)} ብር)", callback_data=f"pay_{product_id}")
        kb.adjust(1)
        return kb.as_markup()

    # 9. Settings / Profile Change Intent
    settings_keywords = ["ስህተት", "መቀየር", "ልቀይር", "መገለጫ", "ማስተካከያ", "ተሳስቻለሁ", "አስተካክል", "change", "profile", "settings"]
    if any(k in q for k in settings_keywords):
        kb.button(text="⚙️ መገለጫዬን አስተካክል", callback_data="open_settings")
        kb.adjust(1)
        return kb.as_markup()

    # 10. Gym Fitness Advice & Default Fallback
    fitness_keywords = [
        "ሂፕ ዲፕ", "ቦርጭ", "ክብደት", "ጡንቻ", "ዳሌ", "ቅጥነት", "ውፍረት", "ስብ",
        "ምግብ", "ፆም", "ፕሮቲን", "ውጤት", "ሳምንት", "ጂም", "ልምምድ",
        "ምከር", "አማክረኝ", "ምን ላድርግ", "ምን ባደርግ", "ሆድ", "ወገብ",
        "hip dip", "hip dips", "belly", "belly fat", "fat loss", "fatloss", "weight", "weight loss",
        "muscle", "gain weight", "skinny", "workout", "exercise", "diet", "tsom", "fasting", "protein",
    ]
    if any(k in q for k in fitness_keywords):
        kb.button(text=f"🔥 የ8-ሳምንት ጂም እቅዴን ጀምር ({int(price)} ብር)", callback_data=f"pay_{product_id}")
        kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
        kb.adjust(1)
        return kb.as_markup()

    kb.button(text=f"💳 ክፍያ ጀምር ({int(price)} ብር)", callback_data=f"pay_{product_id}")
    kb.button(text="💬 አሰልጣኝ ህላዌን አናግር", url=f"https://t.me/{settings.SUPPORT_BOT_USERNAME}")
    kb.adjust(1)
    return kb.as_markup()


@router.message(
    F.chat.type == "private",
    ~Command("start"),
    ~Command("admin"),
    ~Command("help"),
    ~Command("reset"),
    F.text
)
async def handle_user_query_message(message: types.Message, state: FSMContext, bot: Bot, db: Database):
    """
    Ultra-localized Coach Hilawe AI response for all unhandled client text.
    Routes bank confirmation SMS for pending Meal Plan payments cleanly,
    separates Meal Plan & Home-Workout flows from the 1,299 Br gym flow,
    and forwards executive summary to Founder ID (1131741322).
    """
    user_id = message.from_user.id

    # 0. Intercept pasted bank confirmation SMS when user has an open PENDING Meal Plan payment
    if looks_like_bank_sms(message.text or ""):
        pending_meal = await _get_open_pending_meal_payment(db, user_id)
        if pending_meal:
            return await submit_meal_payment_sms(message, state, db, bot, int(pending_meal["id"]))

    user_row = await db.get_user(user_id)
    user = dict(user_row) if user_row else None
    text_lower = (message.text or "").lower().strip()

    # 1. Typing action for realistic feedback
    try:
        await bot.send_chat_action(chat_id=message.chat.id, action=ChatAction.TYPING)
    except Exception:
        pass

    # 2. Dynamic Gender Correction: If client states their gender, update DB immediately
    female_declarations = ["ሴት ነኝ", "ሴትነኝ", "ሴት እኮ ነኝ", "i am female", "i am a girl", "female"]
    male_declarations = ["ወንድ ነኝ", "ወንድነኝ", "ወንድ እኮ ነኝ", "i am male", "i am a boy", "male"]
    if any(w in text_lower for w in female_declarations):
        await db.execute("UPDATE users SET gender = 'FEMALE' WHERE telegram_id = $1", user_id)
        if user:
            user["gender"] = "FEMALE"
    elif any(w in text_lower for w in male_declarations):
        await db.execute("UPDATE users SET gender = 'MALE' WHERE telegram_id = $1", user_id)
        if user:
            user["gender"] = "MALE"

    # 3. Check active approved workout plan status BEFORE calling AI
    active_payment = await db.fetchrow("""
        SELECT p.product_id, pr.title, pr.level, pr.frequency, pr.gender
        FROM payments p
        JOIN products pr ON p.product_id = pr.id
        WHERE p.user_id = $1 AND p.status = 'approved'
        ORDER BY p.approved_at DESC NULLS LAST, p.created_at DESC
        LIMIT 1
    """, user_id)
    has_active_plan = bool(active_payment)
    active_product = dict(active_payment) if active_payment else None

    # 4. Resolve workout checkout details (product ID and dynamic price)
    product_id = resolve_user_product_id(user)
    price = resolve_user_price(user)

    # 5. Detect Meal Plan & Home-Workout intents FIRST (so hardship/discount never hijacks them)
    is_meal_plan_query = is_meal_plan_intent(message.text or "")
    is_home_query = (not is_meal_plan_query) and is_home_workout_intent(message.text or "")

    meal_ctx = {"state": "NEW", "intake_id": None, "pending_payment_id": None}
    if is_meal_plan_query or (is_home_query and not has_active_plan):
        meal_ctx = await _resolve_meal_plan_context(db, user_id)
    meal_state = meal_ctx["state"]

    # 6. Check Hardship / Budget Objection (600 Br Workout Downsell — NEVER trigger on Meal Plan, Home, or active flash broadcast deal <= 450 Br)
    has_active_flash = (not has_active_plan) and (not is_meal_plan_query) and (0 < float(price or 0.0) <= 450.0)
    is_hardship = False
    if (
        not has_active_plan
        and not is_meal_plan_query
        and not is_home_query
        and not has_active_flash
        and is_hardship_intent(message.text or "")
    ):
        is_hardship = True
        price = 600.0
        await db.execute("""
            UPDATE users 
            SET deal_price = 600.00, deal_expires_at = NOW() + INTERVAL '24 hours'
            WHERE telegram_id = $1
        """, user_id)
        if user:
            user["deal_price"] = 600.0

    # 7. Check Payment Details Request Intent (workout banking — Meal Plan uses mp_card / mp_pick)
    is_payment_info = (
        (not has_active_plan)
        and (not is_meal_plan_query)
        and is_payment_details_intent(message.text or "")
    )

    # 8. Generate Coach Hilawe reply via AI service
    ai_reply = await generate_coach_reply(
        query=message.text,
        user=user,
        price=price,
        is_paid_member=has_active_plan,
        active_product=active_product,
        is_hardship_discount=is_hardship,
        is_payment_details_request=is_payment_info,
        is_meal_plan_request=is_meal_plan_query,
        is_home_workout_request=is_home_query,
        meal_state=meal_state,
    )

    # 9. Build context-aware dynamic action buttons (cache bot username to avoid repeated API calls)
    bot_username = getattr(bot, "_cached_username", None)
    if not bot_username:
        bot_user = await bot.get_me()
        bot_username = bot_user.username or "CoachHilaweBot"
        setattr(bot, "_cached_username", bot_username)

    reply_markup = build_contextual_query_keyboard(
        query=message.text,
        user=user,
        has_active_plan=has_active_plan,
        product_id=product_id,
        price=price,
        bot_username=bot_username,
        meal_ctx=meal_ctx,
    )

    # 10. Send reply to user
    try:
        await message.answer(ai_reply, reply_markup=reply_markup, parse_mode="HTML")
    except Exception:
        await message.answer(ai_reply, reply_markup=reply_markup, parse_mode=None)

    # 11. Forward summary card strictly to Founder ID (1131741322)
    if is_meal_plan_query:
        user_status = f"🥗 Meal Plan ({meal_state})"
        price_display = "Meal Plan Flow"
    elif is_home_query and not has_active_plan:
        user_status = f"🏠 Home-Workout Lead -> Meal Plan ({meal_state})"
        price_display = "Gym-Only Honest Pivot"
    elif is_hardship:
        user_status = "🔥 600 Br Hardship Lead"
        price_display = f"{int(price)} ETB"
    elif has_active_plan:
        user_status = "✅ Paid Member"
        price_display = "Active Paid"
    elif user and user.get("onboarding_completed"):
        user_status = "🔥 Hot Unpaid Lead"
        price_display = f"{int(price)} ETB"
    else:
        user_status = "🆕 New Prospect"
        price_display = f"{int(price)} ETB"

    user_goal = user.get("goal", "Not Specified") if user else "Not Specified"

    founder_card = (
        f"💬 <b>የደንበኛ ጥያቄ እና የኮች ምላሽ (Customer Query)</b>\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>User:</b> {html.escape(message.from_user.full_name)} (<code>{user_id}</code>)\n"
        f"🔗 <b>Username:</b> @{message.from_user.username or 'No Username'}\n"
        f"📊 <b>Status:</b> {user_status} | 💰 <b>Flow:</b> {price_display}\n"
        f"🎯 <b>Goal:</b> {html.escape(str(user_goal))}\n\n"
        f"❓ <b>ጥያቄ (Query):</b>\n<i>\"{html.escape(message.text)}\"</i>\n\n"
        f"🤖 <b>የኮች ምላሽ (Coach Reply):</b>\n<i>\"{html.escape(ai_reply)}\"</i>"
    )

    admin_kb = InlineKeyboardBuilder()
    if message.from_user.username:
        admin_kb.button(text="💬 Open User Chat", url=f"https://t.me/{message.from_user.username}")
    else:
        admin_kb.button(text="💬 Open User Chat", url=f"tg://user?id={user_id}")
    admin_kb.adjust(1)

    try:
        await bot.send_message(
            chat_id=admin_id,
            text=founder_card,
            reply_markup=admin_kb.as_markup(),
            parse_mode="HTML"
        )
    except Exception as e:
        logger.warning(f"Failed to forward query summary to founder {admin_id}: {e}")
