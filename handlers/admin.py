import asyncio
from datetime import datetime
import logging
from aiogram import Router, F, types, Bot
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import ReplyKeyboardRemove

from config import settings
from database.db import Database
from aiogram.utils.keyboard import InlineKeyboardBuilder
from keyboards import inline as akb
from testimonial.testimonial_questions import run_testimonial_cycle  # Updated to use your new hybrid keyboard file

router = Router(name="admin")

class AdminStates(StatesGroup):
    # Product Creation Steps
    asking_title = State()
    asking_lang = State()
    asking_gender = State()
    asking_level = State()
    asking_freq = State()
    asking_price = State()
    asking_pdf = State()
    
    # Broadcast Step
    awaiting_broadcast = State()
    awaiting_rejection_reason = State() # New state for rejection
    confirm_broadcast = State()   # Admin sees preview and clicks "Send"
    confirm_rejection = State() # Add this


from aiogram.exceptions import TelegramBadRequest


@router.message(Command("admin"), F.from_user.id.in_(settings.ADMIN_IDS))
@router.message(F.text == "📊 Business Stats", F.from_user.id.in_(settings.ADMIN_IDS))
@router.message(F.text == "💎 Back to Dashboard", F.from_user.id.in_(settings.ADMIN_IDS))
@router.callback_query(F.data == "refresh_admin_stats")
async def admin_dashboard(event: types.Message | types.CallbackQuery, db: Database, state: FSMContext):
    await state.clear()
    
    # 1. Safely handle the main menu reply keyboard layout depending on the event type
    if isinstance(event, types.Message):
        await event.answer("📋 Admin Menu", reply_markup=akb.admin_main_menu())
    else:
        # CallbackQuery context requires message reference to send reply markups properly
        await event.message.answer("📋 Admin Menu", reply_markup=akb.admin_main_menu())
        
    stats = await db.get_admin_stats_bot()
    
    # 2. Extract Data & Calculate Revenue Split across the 3 streams
    pending_val = stats['pending_count']
    status_emoji = "✅" if pending_val == 0 else "🚨"
    status_text = "Operational" if pending_val == 0 else "ACTION REQUIRED"

    product_rev = float(stats['revenue'] or 0)
    club_rev = float(stats['club_revenue'] or 0)
    meal_rev = float(stats.get('meal_revenue') or 0)
    gross_rev = product_rev + club_rev + meal_rev

    # Partner split calculations
    # Stream A: Products (70% Coach / 30% Dagmawi)
    prod_coach = product_rev * 0.70
    prod_dag = product_rev * 0.30

    # Stream B: Club (50k milestone -> 60/40 vs 65/35)
    club_is_mature = club_rev >= 50000.0
    club_dag_rate = 0.35 if club_is_mature else 0.40
    club_coach_rate = 0.65 if club_is_mature else 0.60
    club_dag = club_rev * club_dag_rate
    club_coach = club_rev * club_coach_rate
    club_stage_label = "65/35" if club_is_mature else "60/40"

    # Stream C: Meal Plan (100k milestone -> 40/60 vs 35/65)
    meal_is_mature = meal_rev >= 100000.0
    meal_dag_rate = 0.35 if meal_is_mature else 0.40
    meal_coach_rate = 0.65 if meal_is_mature else 0.60
    meal_dag = meal_rev * meal_dag_rate
    meal_coach = meal_rev * meal_coach_rate
    meal_stage_label = "35/65" if meal_is_mature else "40/60"
    meal_progress = min(100.0, (meal_rev / 100000.0) * 100.0) if meal_rev > 0 else 0.0

    coach_total = prod_coach + club_coach + meal_coach
    dagmawi_total = prod_dag + club_dag + meal_dag

    prod_pend = stats.get('products_pending', 0)
    club_pend = stats.get('club_pending', 0)
    meal_pend = stats.get('meal_pending', 0)

    # 3. Assemble Dashboard Context (Distinct Financial Breakdown)
    dashboard_text = (
        "👑 *FOUNDERS COMMAND CENTER*\n"
        "————————————————————\n"
        f"👥 *Total Users:* `{stats['users']:,}`\n"
        f"💳 *Successful Sales:* `{stats['sales']:,}`\n"
        "————————————————————\n"
        f"🛍 *Product Sales (70/30):* `{product_rev:,.2f} ETB`\n"
        f"💫 *Club Revenue ({club_stage_label}):* `{club_rev:,.2f} ETB`\n"
        f"🥗 *Meal Plan ({meal_stage_label}):* `{meal_rev:,.2f} ETB`\n"
        f"💰 *Gross Revenue:* `{gross_rev:,.2f} ETB`\n"
        "————————————————————\n"
        "💼 *Partner Accrual (Pre-Payout):*\n"
        f"├ 🧔 *Coach Hilawe:* `{coach_total:,.2f} ETB`\n"
        f"└ 👨‍💻 *Dagmawi (You):* `{dagmawi_total:,.2f} ETB`\n"
        "————————————————————\n"
        f"🎯 *Meal Plan 100k Milestone:* `{meal_rev:,.0f}/100,000 ETB ({meal_progress:.1f}%)`\n"
        f"🕒 *Pending Approvals:* `{pending_val}` (🛍 {prod_pend} | 💫 {club_pend} | 🥗 {meal_pend})\n"
        "————————————————————\n"
        f"Status: {status_emoji} *{status_text}*\n"
        f"⏱ _Last Update: {datetime.now().strftime('%H:%M:%S')}_"
    )

    # 4. Build Inline Components
    builder = InlineKeyboardBuilder()
    builder.button(text="🔄 Refresh Stats", callback_data="refresh_admin_stats")
    builder.adjust(1)
    inline_kb = builder.as_markup()

    # 5. UI Delivery & Anti-Crash Routing
    if isinstance(event, types.Message):
        # Fresh command/button invocation
        await event.answer(dashboard_text, reply_markup=inline_kb, parse_mode="Markdown")
    else:
        # Inline callback refresh processing
        try:
            await event.message.edit_text(dashboard_text, reply_markup=inline_kb, parse_mode="Markdown")
            await event.answer("Stats Updated! ⚡️")
        except TelegramBadRequest as e:
            if "message is not modified" in str(e):
                await event.answer("Dashboard is already up to date!")
            else:
                raise e
            
            
@router.message(F.text == "📦 Add New Product", F.from_user.id.in_(settings.ADMIN_IDS))
async def prod_step_1(message: types.Message, state: FSMContext):
    """Starts the sequential creation flow."""
    await state.set_state(AdminStates.asking_title)
    await message.answer(
        "🏷 *Step 1/7: Product Title*\n"
        "Enter the name of the training Product:", 
        reply_markup=akb.cancel_admin()
    )

@router.message(AdminStates.asking_title, F.text)
async def prod_step_2(message: types.Message, state: FSMContext):
    if message.text.startswith("❌"): return # Handle cancel click
    await state.update_data(title=message.text)
    await state.set_state(AdminStates.asking_lang)
    await message.answer("🌍 *Step 2/7: Target Language*", reply_markup=akb.lang_choice())

@router.callback_query(AdminStates.asking_lang, F.data.startswith("set_lang_"))
async def prod_step_3(callback: types.CallbackQuery, state: FSMContext):
    lang = callback.data.split("_")[-1]
    await state.update_data(lang=lang)
    await state.set_state(AdminStates.asking_gender)
    await callback.message.edit_text("🚻 *Step 3/7: Biological Targeting*", reply_markup=akb.gender_choice())

@router.callback_query(AdminStates.asking_gender, F.data.startswith("set_gen_"))
async def prod_step_4(callback: types.CallbackQuery, state: FSMContext):
    gender = callback.data.split("_")[-1]
    await state.update_data(gender=gender)
    await state.set_state(AdminStates.asking_level)
    await callback.message.edit_text("⚖️ *Step 4/7: Required Experience Level*", reply_markup=akb.level_choice())

@router.callback_query(AdminStates.asking_level, F.data.startswith("set_lvl_"))
async def prod_step_5(callback: types.CallbackQuery, state: FSMContext):
    level = callback.data.split("_")[-1]
    await state.update_data(level=level)
    await state.set_state(AdminStates.asking_freq)
    await callback.message.edit_text("📅 *Step 5/7: Training Frequency*", reply_markup=akb.freq_choice())

@router.callback_query(AdminStates.asking_freq, F.data.startswith("set_frq_"))
async def prod_step_6(callback: types.CallbackQuery, state: FSMContext):
    freq = int(callback.data.split("_")[-1])
    await state.update_data(freq=freq)
    await state.set_state(AdminStates.asking_price)
    await callback.message.edit_text("💰 *Step 6/7: Financial Valuation (ETB)*\nEnter the price as a pure number:")

@router.message(AdminStates.asking_price, F.text)
async def prod_step_7(message: types.Message, state: FSMContext):
    if not message.text.replace('.', '', 1).isdigit():
        return await message.answer("❌ *Error:* Please enter a numeric price (e.g. 1500).")
    
    await state.update_data(price=float(message.text))
    await state.set_state(AdminStates.asking_pdf)
    await message.answer("📄 *Step 7/7: Upload Product*\nPlease send the PDF file for this program:")

@router.message(AdminStates.asking_pdf, F.document)
async def prod_finalize(message: types.Message, state: FSMContext, db: Database):
    if message.document.mime_type != 'application/pdf':
        return await message.answer("❌ *Invalid Format.* Only PDF files are accepted.")
    
    data = await state.get_data()
    try:
        await db.add_product(
            title=data['title'], lang=data['lang'], gender=data['gender'],
            level=data['level'], freq=data['freq'], price=data['price'],
            file_id=message.document.file_id
        )
        await message.answer(
            f"✅ *Product Active: {data['title']}*\n"
            "The system has been updated and the product is live.",
            reply_markup=akb.admin_main_menu()
        )
        await state.clear()
    except Exception as e:
        await message.answer(f"⚠️ *Database Error:* `{str(e)}`")

# --- [ SECTION 3: BROADCAST ENGINE (SAFE LAUNCH) ] ---

# @router.message(F.text == "📢 Global Broadcast", F.from_user.id.in_(settings.ADMIN_IDS))
# async def start_broadcast(message: types.Message, state: FSMContext):
#     await state.set_state(AdminStates.awaiting_broadcast)
#     await message.answer(
#         "📢 *DRAFTING MODE*\n"
#         "Send your message exactly as you want it to appear.\n\n"
#         "💡 *Tip: You can use *bold*, __italic__, and even attach images/videos. "
#         "The bot will preserve all formatting.*",
#         reply_markup=akb.cancel_admin()
#     )

# @router.message(AdminStates.awaiting_broadcast)
# async def preview_broadcast(message: types.Message, state: FSMContext):
#     if message.text == "❌ Abort Operation":
#         await state.clear()
#         return await message.answer("Broadcast cancelled.", reply_markup=akb.admin_main_menu())

#     # We store the message ID and Chat ID to copy it later
#     await state.update_data(msg_to_copy=message.message_id, chat_from=message.chat.id)
    
#     # Show the Admin a Preview
#     await message.answer("👀 *BROADCAST PREVIEW:*")
    
#     # Copy the message back to the admin so they see the final result
#     await message.copy_to(message.chat.id)
    
    
#     confirm_kb = InlineKeyboardBuilder()
#     confirm_kb.button(text="🚀 YES, LAUNCH NOW", callback_data="confirm_launch")
#     confirm_kb.button(text="✍️ Edit Draft", callback_data="broadcast_push") # Goes back
#     confirm_kb.adjust(1)

#     await message.answer(
#         "⚠️ *FINAL CONFIRMATION*\n"
#         "Are you sure you want to send this to ALL registered users?",
#         reply_markup=confirm_kb.as_markup()
#     )
#     await state.set_state(AdminStates.confirm_broadcast)

# @router.callback_query(AdminStates.confirm_broadcast, F.data == "confirm_launch")
# async def execute_broadcast(callback: types.CallbackQuery, db: Database, bot: Bot, state: FSMContext):
#     data = await state.get_data()
#     msg_id = data['msg_to_copy']
#     from_chat = data['chat_from']

#     users = await db._pool.fetch("SELECT telegram_id FROM users")
#     await callback.message.edit_text(f"🚀 *Launch Initiated...*\nTarget: `{len(users)}` athletes.")
    
#     success, fail = 0, 0
#     for user in users:
#         try:
#             # copy_to automatically handles bold/italic/media
#             await bot.copy_message(
#                 chat_id=user['telegram_id'],
#                 from_chat_id=from_chat,
#                 message_id=msg_id
#             )
#             success += 1
#             await asyncio.sleep(0.05) # Crucial: Rate limiting
#         except (TelegramForbiddenError, Exception):
#             fail += 1
#         except TelegramRetryAfter as e:
#             await asyncio.sleep(e.retry_after)
#             await bot.copy_message(chat_id=user['telegram_id'], from_chat_id=from_chat, message_id=msg_id)
#             success += 1

#     await bot.send_message(
#         from_chat,
#         f"🏁 *MISSION COMPLETE*\n\n✅ Reached: `{success}`\n❌ Blocked: `{fail}`",
#         reply_markup=akb.admin_main_menu()
#     )
#     await state.clear()

# --- [ SECTION 4: FINANCIAL AUDIT QUEUE ] ---

PAY_PER_PAGE = 6

from .verify import get_verifier_menu # Import the menu builder we made

@router.message(F.text == "🤖 AI Verifier", F.from_user.id.in_(settings.ADMIN_IDS))
async def open_verifier_tools(message: types.Message):
    """
    Opens the testing suite with 'Upload Screenshot' and 'Test Batch'
    """
    await message.answer(
        "🛠 **TRANSACTION ARCHITECT: TEST SUITE**\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "Use these tools to stress-test OCR and Bank API logic "
        "without affecting real user records.",
        reply_markup=get_verifier_menu()
    )
    
    
@router.message(F.text == "⏳ Pending Payments", F.from_user.id.in_(settings.ADMIN_IDS))
@router.callback_query(F.data.startswith("paypage_"), F.from_user.id.in_(settings.ADMIN_IDS))
async def view_payment_ledger(event: types.Message | types.CallbackQuery, db: Database):
    """
    Handles both the Reply Button (Message) and the Inline Pagination (Callback).
    """
    page = 0
    if isinstance(event, types.CallbackQuery):
        page = int(event.data.split("_")[1])
    
    offset = page * PAY_PER_PAGE
    pending_count = await db.count_pending_payments()
    payments = await db.get_pending_payments(limit=PAY_PER_PAGE, offset=offset)
    total_pages = (pending_count + PAY_PER_PAGE - 1) // PAY_PER_PAGE

    header = (
        "💳 *FINANCIAL AUDIT QUEUE*\n"
        "————————————————————\n"
        f"Total Pending: `{pending_count}`\n"
        "Select a record to audit receipt:"
    )

    markup = akb.payment_ledger_markup(payments, page, total_pages)

    if isinstance(event, types.Message):
        if pending_count == 0:
            return await event.answer("✅ *Treasury Clear.* No pending receipts.")
        await event.answer(header, reply_markup=markup)
    else:
        await event.message.edit_text(header, reply_markup=markup)
@router.callback_query(F.data.startswith("view_pay_"), F.from_user.id.in_(settings.ADMIN_IDS))
async def inspect_single_payment(callback: types.CallbackQuery, db: Database, bot: Bot):
    payment_id = int(callback.data.split("_")[-1])
    
    # 1. Look at your SELECT statement. 
    # If your column in the DB is actually 'proof_file_id', use that.
    pay = await db._pool.fetchrow("""
        SELECT p.*, u.username, u.full_name, u.language, pr.title 
        FROM payments p
        JOIN users u ON p.user_id = u.telegram_id
        JOIN products pr ON p.product_id = pr.id
        WHERE p.id = $1
    """, payment_id)

    if not pay:
        return await callback.answer("Transaction not found.")

    # 2. DEBUG PRINT (Optional: Run this once to see what keys actually exist)
    # print(f"DEBUG: Database keys available: {pay.keys()}")

    lang_display = "🇺🇸 English" if pay['language'] == "EN" else "🇪🇹 አማርኛ (Amharic)"

    ledger_detail = (
    f"📑 <b>TRANSACTION DETAILS: #{pay['id']}</b>\n"
    f"———————————————\n"
    f"👤 <b>Client:</b> {pay['full_name']} (@{pay['username']})\n"
    f"🌍 <b>Language:</b> {lang_display}\n"
    f"📦 <b>Plan:</b> {pay['title']}\n"
    f"💰 <b>Amount:</b> {pay['amount']} ETB\n"
    f"📅 <b>Date:</b> {pay['created_at'].strftime('%Y-%m-%d %H:%M')}\n"
    f"———————————————"
)

    await callback.message.delete()

    # 3. FIX THE KEY HERE: 
    # Change pay['proof_id'] to pay['proof_file_id'] (or whatever your DB column is)
    await bot.send_photo(
    chat_id=callback.from_user.id,
    photo=pay['proof_file_id'],
    caption=ledger_detail,
    reply_markup=akb.admin_approval_markup(payment_id),
    parse_mode="HTML"
)
    
    
# ─────────────────────────────────────────────
# POST-PURCHASE FOLLOW-UP
# ─────────────────────────────────────────────

SCREENSHOT_FILE_IDS = [
    "AgACAgQAAxkBAAEC_pZqXKRllD5pLO5Oi__Q8D5hxAQ6PQACYA9rG72E4VKPnihxhhkIrgEAAwIAA3cAAz0E",
    "AgACAgQAAxkBAAEC_phqXKSAfBty_ezg1o83efjK8JkmmAACYQ9rG72E4VK-gQRp0N_65gEAAwIAA3cAAz0E",
    "AgACAgQAAxkBAAEC_ppqXKSSUB5NDRYgeFkvx52Tvnc7JQACYg9rG72E4VIYvwTFOIDjCQEAAwIAA3cAAz0E",
    "AgACAgQAAxkBAAEC_pxqXKSpkX_5GXkWIXC7pc_mlx7t2wACYw9rG72E4VJ8CWcp2o5sigEAAwIAA3cAAz0E",
]

CLUB_PRICE = settings.BROADCAST_DEAL_PRICE
# 2 minutes 30 seconds
CLUB_FOLLOWUP_DELAY = 150


# Keep background tasks alive until they finish
_background_tasks = set()


def spawn_background_task(coro):
    task = asyncio.create_task(coro)
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)
    return task


def build_wps_help_message(first_name: str, language: str) -> str:
    first_name = html.escape(first_name)

    if language == "AM":
        return (
    f"🎥 <b>{first_name}</b>, አንድ ትንሽ ማሳሰቢያ።\n\n"
    "በፕሮግራሙ PDF ውስጥ ያሉት ቪዲዮዎች "
    "በስልክዎ ላይ ካልተከፈቱ፣ አይጨነቁ።\n\n"
    "📱 Play Store ላይ <b>WPS Office</b> ብለው ያውርዱ፣ "
    "ከዚያ PDF ፋይሉን በWPS Office ይክፈቱ።\n\n"
    "✅ ቪዲዮዎቹን ለመክፈት ይህን መንገድ ይጠቀሙ።"
)

    return (
        f"🎥 <b>{first_name}</b>, one quick note.\n\n"
        "If the videos inside your PDF don't open on your phone, "
        "install <b>WPS Office</b> from the Play Store and open the PDF with it.\n\n"
        "That usually fixes the video-opening issue ✅"
    )


def build_club_pitch(first_name: str, language: str) -> str:
    first_name = html.escape(first_name)

    if language == "AM":
        return (
            f"🔥 <b>{first_name}</b>, ፕሮግራሙን መግዛትዎ መጀመሪያው እርምጃ ነው።\n\n"
            "ብዙ ሰዎች ፕሮግራም ይወስዳሉ፤ "
            "ግን መንገድ ላይ የሚያቆያቸው support ስለሌለ ይቆማሉ።\n\n"
            f"💎 <b>Hilawe Transformation Club — {CLUB_PRICE} ብር/ወር</b>\n\n"
            "ቀጣይ guidance፣ community እና support ከእርስዎ ጋር ይሆናሉ።\n\n"
            "👇 <b>ከውስጥ ምን እንደሚያገኙ ይመልከቱ።</b>"
        )

    return (
        f"🔥 <b>{first_name}</b>, buying the program was the first move.\n\n"
        "The part most people struggle with is staying consistent once they start.\n\n"
        f"💎 <b>Hilawe Transformation Club — {CLUB_PRICE} ETB/month</b>\n\n"
        "Keep ongoing guidance, community and support around your transformation.\n\n"
        "👇 <b>Take a look inside.</b>"
    )


def build_club_cta(language: str):
    builder = InlineKeyboardBuilder()

    if language == "AM":
        button_text = f"🔥 ክለቡን አሁን ልቀላቀል — {CLUB_PRICE} ብር"
        text = (
            "እቅዱ አሁን በእጅዎ ነው።\n"
            "ቀጣዩ እርምጃ ብቻዎን ሳይሆን support ጋር መቀጠል ነው።\n\n"
            f"💎 <b>{CLUB_PRICE} ብር/ወር</b>"
        )
    else:
        button_text = f"🔥 Join the Club — {CLUB_PRICE} ETB/month"
        text = (
            "You already have the plan.\n"
            "Now make it easier to actually stay with it.\n\n"
            f"💎 <b>{CLUB_PRICE} ETB/month</b>"
        )

    builder.button(
    text=button_text,
    callback_data="initiate_club_subscription",
)
    return text, builder.as_markup()


async def send_post_purchase_followup(
    bot: Bot,
    db: Database,
    user_id: int,
    first_name: str,
    language: str,
):
    """
    Step 1:
        Send WPS/video help immediately.

    Step 2:
        Wait ~2.5 minutes.

    Step 3:
        Show Club screenshots + 299 ETB CTA.
    """

    language = (language or "AM").upper()

    try:
        # ─────────────────────────────────────
        # 1. VIDEO / WPS HELP
        # ─────────────────────────────────────

        await bot.send_message(
            chat_id=user_id,
            text=build_wps_help_message(
                first_name,
                language,
            ),
            parse_mode="HTML",
        )

        # ─────────────────────────────────────
        # 2. WAIT BEFORE UPSELL
        # ─────────────────────────────────────

        await asyncio.sleep(CLUB_FOLLOWUP_DELAY)

        # Do not upsell people who are already active Club members
        active_club = await db._pool.fetchval(
            """
            SELECT EXISTS (
                SELECT 1
                FROM club_subscriptions
                WHERE user_id = $1
                AND is_active = TRUE
                AND (
                    expires_at IS NULL
                    OR expires_at > NOW()
                )
            )
            """,
            user_id,
        )

        if active_club:
            logging.info(
                f"Skipping Club upsell for active member {user_id}"
            )
            return

        # ─────────────────────────────────────
        # 3. CLUB SCREENSHOTS
        # ─────────────────────────────────────

        pitch = build_club_pitch(
            first_name,
            language,
        )

        media = []

        for index, file_id in enumerate(SCREENSHOT_FILE_IDS):
            media.append(
                types.InputMediaPhoto(
                    media=file_id,
                    caption=pitch if index == 0 else None,
                    parse_mode="HTML" if index == 0 else None,
                )
            )

        await bot.send_media_group(
            chat_id=user_id,
            media=media,
        )

        # Tiny delay so the CTA appears cleanly below the album
        await asyncio.sleep(1)

        # ─────────────────────────────────────
        # 4. PAYMENT CTA
        # ─────────────────────────────────────

        cta_text, cta_markup = build_club_cta(
            language
        )

        await bot.send_message(
            chat_id=user_id,
            text=cta_text,
            reply_markup=cta_markup,
            parse_mode="HTML",
        )

    except Exception as e:
        logging.exception(
            f"Post-purchase follow-up failed for user {user_id}: {e}"
        )
        
        
    
import html # Ensure this is imported
@router.callback_query(
    F.data.startswith("approve_"),
    F.from_user.id.in_(settings.ADMIN_IDS)
)
async def approve_payment(
    callback: types.CallbackQuery,
    db: Database,
    bot: Bot,
):
    parts = callback.data.split("_")
    partial_amount: float | None = None
    if callback.data.startswith("approve_partial_") and len(parts) >= 4:
        payment_id = int(parts[2])
        try:
            cand = float(parts[3])
            if cand > 0:
                partial_amount = cand
        except ValueError:
            partial_amount = None
    else:
        payment_id = int(parts[1])

    if partial_amount is not None:
        await db._pool.execute(
            "UPDATE payments SET amount = $1 WHERE id = $2 AND status = 'pending'",
            partial_amount,
            payment_id,
        )

    info = await db.approve_payment(
        payment_id
    )

    if not info:
        return await callback.answer(
            "Error: Payment not found."
        )

    admin_name = html.escape(
        callback.from_user.full_name
    )

    language = (
        info["language"]
        if info["language"]
        else "AM"
    ).upper()

    # ─────────────────────────────────────────
    # GET CUSTOMER FIRST NAME
    # ─────────────────────────────────────────

    full_name = (
    info["full_name"]
    or "Champion"
)

    first_name = full_name.split()[0]
    safe_first_name = html.escape(first_name)

    # ─────────────────────────────────────────
    # 1. PRODUCT DELIVERY MESSAGE
    # ─────────────────────────────────────────

    if language == "EN":
        msg = (
            f"🔥 <b>{safe_first_name}, ACCESS GRANTED</b>\n\n"
            "Your payment has been verified ✅\n\n"
            "Your personalized program is attached below.\n"
            "Follow it consistently — this is where the real work begins. 💪"
        )

    else:
        msg = (
            f"🔥 <b>{safe_first_name}, ፈቃድ ተሰጥቷል</b>\n\n"
            "ክፍያዎ ተረጋግጧል ✅\n\n"
            "የእርስዎ ፕሮግራም ከታች ተያይዟል።\n"
            "በተከታታይ ይከተሉት — ውጤቱ የሚጀምረው ከዚህ ነው። 💪"
        )

    # ─────────────────────────────────────────
    # 2. SEND PRODUCT
    # ─────────────────────────────────────────

    try:
        await bot.send_document(
            chat_id=info["user_id"],
            document=info["telegram_file_id"],
            caption=msg,
            parse_mode="HTML",
        )

    except Exception as e:
        logging.error(
            f"Delivery failed: {e}"
        )

        return await callback.answer(
            "❌ Could not send. User might have blocked the bot."
        )

    # ─────────────────────────────────────────
    # 3. START SUPPORT + CLUB FOLLOW-UP
    #    WITHOUT BLOCKING ADMIN CALLBACK
    # ─────────────────────────────────────────

    spawn_background_task(
    send_post_purchase_followup(
        bot=bot,
        db=db,
        user_id=info["user_id"],
        first_name=first_name,
        language=language,
    )
)

    # ─────────────────────────────────────────
    # 4. UPDATE ADMIN MESSAGE
    # ─────────────────────────────────────────

    try:
        old_caption = (
            callback.message.caption
            or ""
        )

        partial_line = (
            f"\n💰 <b>Recorded Amount:</b> <code>{partial_amount:,.2f} ETB</code> (Partial)"
            if partial_amount is not None
            else ""
        )
        new_caption = (
            f"{old_caption}\n\n"
            f"✅ <b>APPROVED & DELIVERED</b>\n"
            f"👤 <b>By Admin:</b> {admin_name}"
            f"{partial_line}"
        )

        await callback.message.edit_caption(
            caption=new_caption,
            reply_markup=None,
            parse_mode="HTML",
        )

        await callback.answer(
            "✅ Approved, delivered & follow-up scheduled."
        )

    except Exception as e:
        logging.error(
            f"Admin UI update error: {e}"
        )

        await callback.answer(
            f"✅ Approved by {callback.from_user.first_name}"
        )       

@router.callback_query(F.data == "admin_home", F.from_user.id.in_(settings.ADMIN_IDS))
async def callback_admin_home(callback: types.CallbackQuery, state: FSMContext, db: Database):
    """Fallback for inline buttons trying to return home."""
    await state.clear()
    await callback.message.delete()
    # Trigger the main message again
    await admin_dashboard(callback.message, db, state)


# 2. Instant 1-Click Reject from Product Payment Group
@router.callback_query(F.data.startswith("reject_"), F.from_user.id.in_(settings.ADMIN_IDS))
async def start_rejection(callback: types.CallbackQuery, db: Database, bot: Bot, state: FSMContext):
    await state.clear()
    payment_id = int(callback.data.split("_")[1])
    admin_name = html.escape(callback.from_user.full_name)

    async with db._pool.acquire() as conn:
        async with conn.transaction():
            info = await conn.fetchrow("""
                SELECT p.id, p.user_id, p.amount, p.status, u.language, u.full_name
                FROM payments p
                JOIN users u ON p.user_id = u.telegram_id
                WHERE p.id = $1
                FOR UPDATE
            """, payment_id)

            if not info:
                return await callback.answer("❌ Payment not found.", show_alert=True)

            if info["status"] != "pending":
                return await callback.answer(f"Already {info['status']}.", show_alert=True)

            await conn.execute("UPDATE payments SET status = 'rejected' WHERE id = $1", payment_id)
            other_approved = await conn.fetchval(
                "SELECT COUNT(*) FROM payments WHERE user_id = $1 AND status = 'approved'",
                info["user_id"],
            )
            if other_approved == 0:
                await conn.execute("UPDATE users SET has_paid = FALSE WHERE telegram_id = $1", info["user_id"])

    lang = (info["language"] or "AM").upper()
    amt_str = f"{float(info['amount'] or 0):,.0f}"
    if lang == "EN":
        deny_msg = (
            "❌ <b>PAYMENT NOT APPROVED</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"We could not verify your transfer of <code>{amt_str} ETB</code>.\n\n"
            "Please double-check your receipt and upload a clear, valid bank or Telebirr screenshot."
        )
    else:
        deny_msg = (
            "❌ <b>ክፍያው አልጸደቀም</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"የላኩትን የ<code>{amt_str} ብር</code> ክፍያ ማረጋገጥ አልቻልንም።\n\n"
            "እባክዎ ትክክለኛውን የባንክ ወይም የቴሌብር ደረሰኝ በግልጽ በፎቶ ይላኩ።"
        )

    user_notified = True
    try:
        await bot.send_message(chat_id=info["user_id"], text=deny_msg, parse_mode="HTML")
    except Exception:
        user_notified = False

    try:
        old_caption = callback.message.caption or callback.message.text or ""
        new_caption = (
            f"{old_caption}\n\n"
            f"❌ <b>REJECTED</b>\n"
            f"👤 <b>By Admin:</b> {admin_name}"
        )
        if callback.message.caption is not None:
            await callback.message.edit_caption(caption=new_caption, reply_markup=None, parse_mode="HTML")
        else:
            await callback.message.edit_text(text=new_caption, reply_markup=None, parse_mode="HTML")
    except Exception as e:
        logging.warning("Admin reject UI update error for #%s: %s", payment_id, e)

    note = "❌ Rejected & user notified." if user_notified else "❌ Rejected (user blocked bot)."
    await callback.answer(note)

# 3. Process the Rejection Reason
# 3. Process the Rejection Reason
@router.message(AdminStates.awaiting_rejection_reason, F.text)
async def execute_rejection(message: types.Message, state: FSMContext, db: Database, bot: Bot):
    if message.text == "❌ Abort Operation":
        await state.clear()
        return await message.answer("Rejection cancelled.", reply_markup=akb.admin_main_menu())

    data = await state.get_data()
    payment_id = data['reject_pay_id']
    admin_reason = message.text

    # 1. Fetch User and Payment info
    info = await db._pool.fetchrow("""
        SELECT p.user_id, u.language, p.amount FROM payments p 
        JOIN users u ON p.user_id = u.telegram_id 
        WHERE p.id = $1
    """, payment_id)

    if not info:
        return await message.answer("❌ Error: Payment record not found.")

    # 2. Update DB: Set status to 'rejected'
    await db._pool.execute("UPDATE payments SET status = 'rejected' WHERE id = $1", payment_id)

    # 3. Localized Reason Logic
    # If the admin writes a custom reason, we keep it, but we wrap it in a localized template
    lang = info['language']
    
    if lang == "EN":
        deny_msg = (
            f"❌ *PAYMENT DECLINED*\n"
            f"————————————————————\n"
            f"I could not verify your transfer of `{info['amount']} ETB`.\n\n"
            f"🚩 *REASON:* {admin_reason}\n"
            f"————————————————————\n"
            f"💡 *Next Step:* Please go to 'Unlock Plan' and upload a clear, valid screenshot of your bank or Telebirr receipt."
        )
    else:
        deny_msg = (
            f"❌ *ክፍያው አልተቀበለም*\n"
            f"————————————————————\n"
            f"የላኩትን የ`{info['amount']} ብር` ክፍያ ማረጋገጥ አልቻልኩም።\n\n"
            f"🚩 *ምክንያት፦* {admin_reason}\n"
            f"————————————————————\n"
            f"💡 *መፍትሄ፦* እባክዎ 'እቅዴን ክፈት' ውስጥ በመግባት ትክክለኛውን የባንክ ወይም የቴሌብር ደረሰኝ በፎቶ መልኩ በግልጽ ይላኩ።"
        )

    # 4. Notify User
    try:
        await bot.send_message(chat_id=info['user_id'], text=deny_msg, parse_mode="Markdown")
        await message.answer(
            f"✅ *USER NOTIFIED ({lang})*\nReason: `{admin_reason}`", 
            reply_markup=akb.admin_main_menu()
        )
    except Exception:
        await message.answer("⚠️ Status updated in DB, but user has blocked the bot.")
    
    await state.clear()
    


# STEP 1: Show the Preview
@router.message(AdminStates.awaiting_rejection_reason, F.text)
async def preview_rejection(message: types.Message, state: FSMContext, db: Database):
    if message.text == "❌ Abort Operation":
        await state.clear()
        return await message.answer("Rejection cancelled.", reply_markup=akb.admin_main_menu())

    admin_reason = message.text
    data = await state.get_data()
    payment_id = data['reject_pay_id']

    # Fetch user info to prepare the specific language preview
    info = await db._pool.fetchrow("""
        SELECT u.language, p.amount FROM payments p 
        JOIN users u ON p.user_id = u.telegram_id 
        WHERE p.id = $1
    """, payment_id)

    # Generate the draft message
    lang = info['language']
    draft = (
        f"❌ *PAYMENT DECLINED*\n"
        f"🚩 *REASON:* {admin_reason}\n"
    ) if lang == "EN" else (
        f"❌ *ክፍያው አልተቀበለም*\n"
        f"🚩 *ምክንያት፦* {admin_reason}\n"
    )

    await state.update_data(final_reason=admin_reason, draft_text=draft)
    await state.set_state(AdminStates.confirm_rejection)

    await message.answer(
        f"🔍 *PREVIEW FOR USER ({lang}):*\n\n{draft}\n\n"
        f"**Are you sure you want to send this rejection?**",
        reply_markup=akb.rejection_confirm_kb(),
        parse_mode="Markdown"
    )

# STEP 2: Final Execution
@router.message(AdminStates.confirm_rejection)
async def final_execute_rejection(message: types.Message, state: FSMContext, db: Database, bot: Bot):
    if message.text == "🔄 Edit Reason":
        await state.set_state(AdminStates.awaiting_rejection_reason)
        return await message.answer("Please type the new reason:", reply_markup=types.ReplyKeyboardRemove())
    
    if message.text == "❌ Abort Operation":
        await state.clear()
        return await message.answer("Rejection cancelled.", reply_markup=akb.admin_main_menu())

    if message.text == "✅ Confirm & Send":
        data = await state.get_data()
        payment_id = data['reject_pay_id']
        admin_reason = data['final_reason']

        # 1. Fetch data again for notification
        info = await db._pool.fetchrow("""
            SELECT p.user_id, u.language, p.amount FROM payments p 
            JOIN users u ON p.user_id = u.telegram_id 
            WHERE p.id = $1
        """, payment_id)

        # 2. Update Database
        await db._pool.execute("UPDATE payments SET status = 'rejected' WHERE id = $1", payment_id)

        # 3. Construct Final Message
        lang = info['language']
        if lang == "EN":
            deny_msg = (
                f"❌ *PAYMENT DECLINED*\n"
                f"————————————————————\n"
                f"I could not verify your transfer of `{info['amount']} ETB`.\n\n"
                f"🚩 *REASON:* {admin_reason}\n"
                f"————————————————————\n"
                f"💡 *Next Step:* Please go to 'Unlock Plan' and upload a clear receipt."
            )
        else:
            deny_msg = (
                f"❌ *ክፍያው አልተቀበለም*\n"
                f"————————————————————\n"
                f"የላኩትን የ`{info['amount']} ብር` ክፍያ ማረጋገጥ አልቻልኩም።\n\n"
                f"🚩 *ምክንያት፦* {admin_reason}\n"
                f"————————————————————\n"
                f"💡 *መፍትሄ፦* እባክዎ በትክክለኛ ደረሰኝ ድጋሚ ይሞክሩ።"
            )

        # 4. Notify User & Clear State
        try:
            await bot.send_message(chat_id=info['user_id'], text=deny_msg, parse_mode="Markdown")
            await message.answer(f"✅ User notified. Status: Rejected.", reply_markup=akb.admin_main_menu())
        except Exception:
            await message.answer("⚠️ User blocked the bot, but DB updated.")
        
        await state.clear()
PROD_PER_PAGE = 8

@router.message(F.text == "🛠 Manage Products", F.from_user.id.in_(settings.ADMIN_IDS))
@router.callback_query(F.data == "manage_refresh")
@router.callback_query(F.data.startswith("prodpage_"))
async def list_products_manage(event: types.Message | types.CallbackQuery, db: Database):
    page = 0
    if isinstance(event, types.CallbackQuery) and event.data.startswith("prodpage_"):
        page = int(event.data.split("_")[1])
    
    offset = page * PROD_PER_PAGE
    # You'll need a count_products method in DB similar to count_payments
    count = await db._pool.fetchval("SELECT count(*) FROM products")
    products = await db.get_all_products(limit=PROD_PER_PAGE, offset=offset)
    total_pages = (count + PROD_PER_PAGE - 1) // PROD_PER_PAGE

    text = "🛠 *Product MANAGEMENT*\nClick a product to modify its status or visibility."
    markup = akb.product_manage_list(products, page, total_pages)

    if isinstance(event, types.Message):
        await event.answer(text, reply_markup=markup)
    else:
        await event.message.edit_text(text, reply_markup=markup)

@router.callback_query(F.data.startswith("manage_view_"))
async def view_product_settings(callback: types.CallbackQuery, db: Database):
    prod_id = int(callback.data.split("_")[2])
    p = await db._pool.fetchrow("SELECT * FROM products WHERE id = $1", prod_id)
    
    status_text = "🟢 *ACTIVE* (Visible to Users)" if p['is_active'] else "🔴 *INACTIVE* (Hidden)"
    
    detail = (
        f"📦 *PRODUCT MASTER: {p['title']}*\n"
        f"————————————————————\n"
        f"🌍 *Lang:* {p['language']}\n"
        f"💰 *Price:* `{p['price']} ETB`\n"
        f"🚻 *Target:* {p['gender']} | {p['level']}\n"
        f"📊 *Status:* {status_text}\n"
        f"————————————————————\n"
        "Modify the deployment status below:"
    )
    
    await callback.message.edit_text(detail, reply_markup=akb.product_detail_settings(prod_id, p['is_active']))

@router.callback_query(F.data.startswith("toggle_prod_"))
async def handle_toggle(callback: types.CallbackQuery, db: Database):
    prod_id = int(callback.data.split("_")[2])
    await db.toggle_product_status(prod_id)
    await callback.answer("Status Updated ✅")
    # Refresh the view
    await view_product_settings(callback, db)

@router.callback_query(F.data.startswith("confirm_del_"))
async def delete_warning(callback: types.CallbackQuery):
    prod_id = int(callback.data.split("_")[2])
    # A tiny safety check so you don't delete by accident
    builder = InlineKeyboardBuilder()
    builder.button(text="⚠️ YES, DELETE IT", callback_data=f"force_del_{prod_id}")
    builder.button(text="❌ CANCEL", callback_data=f"manage_view_{prod_id}")
    await callback.message.edit_text("❗ *CRITICAL WARNING*\nDeleting this will remove the Product forever. Proceed?", reply_markup=builder.as_markup())

@router.callback_query(F.data.startswith("force_del_"))
async def execute_delete(callback: types.CallbackQuery, db: Database):
    prod_id = int(callback.data.split("_")[2])
    await db.delete_product(prod_id)
    await callback.answer("Deleted 🗑️")
    await list_products_manage(callback, db)
    
    from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton

