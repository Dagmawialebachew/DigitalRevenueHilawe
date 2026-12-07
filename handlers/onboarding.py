import asyncio
import html
import logging
from aiogram import Router, F, types, Bot
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.enums import ChatAction
from aiogram.exceptions import TelegramBadRequest
from database.db import Database
from keyboards import inline as kb
from keyboards import reply as rkb
from utils.localization import get_level_prompt, get_text
from config import settings

logger = logging.getLogger(__name__)
router = Router(name="onboarding")

async def _safe_edit_text(message: types.Message, text: str, reply_markup=None, parse_mode=None):
    """Safely edit message text, suppressing 'message is not modified' errors."""
    try:
        return await message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except TelegramBadRequest as e:
        if "message is not modified" in str(e).lower():
            return message
        raise

class OnboardingStepping(StatesGroup):
    language = State()
    gender = State()
    goal = State()       # Trainer Question 1
    level = State()      # Trainer Question 2
    obstacle = State()   # Trainer Question 3
    frequency = State()
    commitment = State()  # <--- INSERTED STATE

@router.message(CommandStart())
async def cmd_start(message: types.Message, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    start_parts = (message.text or "").strip().split(maxsplit=1)
    start_payload = start_parts[1].strip().lower() if len(start_parts) > 1 else ""
    if start_payload == "meal_plan":
        from meal_plan.entry import trigger_meal_plan_entry
        return await trigger_meal_plan_entry(
            message,
            state,
            db,
            user_id=message.from_user.id,
            full_name=message.from_user.full_name,
            username=message.from_user.username,
        )
    user_id = message.from_user.id
    user_data = await db.get_user(user_id)
    if user_data and user_data.get("onboarding_completed"):    # --- EXISTING USER FLOW ---
        await state.clear()
        lang = user_data.get('language', 'EN')
        user_id = message.from_user.id
        
        # Logic for Profile Card
        gender_icon = "👨" if user_data['gender'] == "MALE" else "👩"
        freq = user_data['frequency']
        full_name = message.from_user.full_name
        
        # --- BILINGUAL PROFILE CARD ---
        if lang == "AM":
            profile_card = (
                f"🛡️ *የአባልነት መታወቂያ*\n"
                f"————————————————————\n"
                f"👤 *ስም:* `{full_name.upper()}`\n"
                f"📊 *ደረጃ:* `{user_data['level'].upper()}`\n"
                f"🆔 *መለያ:* `HE-{user_id % 10000:04d}`\n"
                f"————————————————————\n"
                f"🧬 *ጾታ:* {gender_icon} | በሳምንት {freq} ቀን\n"
                f"🎯 *አላማ:* {user_data['goal'].replace('_', ' ')}\n"
                f"🌍 *ቋንቋ:* አማርኛ\n"
                f"————————————————————\n"
                f"እንኳን ደህና መጡ ሻምፒዮን። ለዛሬው ስልጠና ዝግጁ ነዎት?"
            )
        else:
            profile_card = (
                f"🛡️ *PROFILE CARD*\n"
                f"————————————————————\n"
                f"👤 *NAME:* `{full_name.upper()}`\n"
                f"📊 *LEVEL:* `{user_data['level'].upper()}`\n"
                f"🆔 *ID:* `HE-{user_id % 10000:04d}`\n"
                f"————————————————————\n"
                f"🧬 *BIO:* {gender_icon} | {freq}x Weekly\n"
                f"🎯 *TARGET:* {user_data['goal'].replace('_', ' ')}\n"
                f"🌍 *LANG:* English\n"
                f"————————————————————\n"
                f"Welcome back, Champion. Ready for today's session?"
            )
            
        # Send Profile Card with the Main Menu (Reply Keyboard)
        return await message.answer(
            profile_card, 
            reply_markup=rkb.main_menu(lang),
            parse_mode="Markdown"
        )

    #--- NEW USER FLOW (Onboarding) ---
    await state.clear()
    
    # Precise delay to mimic Hilawe sizing up the client
    try:
        await bot.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception as e:
        logger.debug(f"Typing chat action non-fatal error: {e}")
    await asyncio.sleep(1.5)
    
    welcome_text = (
        "I’ve spent years coaching over *300,000 people* on social media, but today, "
        "it’s just you and me. I am *Coach Hilawe*. 🤝\n\n"
        "You’re here because you’re done with average results. You want a science-based "
        "transformation blueprint designed for your specific body type and goals. 🏆\n\n"
        "🏁 *Step 1:* Choose your language to begin. \n"
        "*(Note: Your personalized 8-week program will be prepared in the language you select below.)*\n\n"
        "——————————————————\n\n"
        "በማህበራዊ ገጾች ከ *300,000 በላይ* ሰዎችን በማሰልጠን አመታትን አሳልፌያለሁ፤ ዛሬ ግን ትኩረቴ በእርስዎ ላይ ብቻ ነው። "
        "እኔ *አሰልጣኝ ህላዌ* ነኝ። 🤝\n\n"
        "እዚህ የተገኙት ተራ ለውጥ ፈልገው አይደለም፤ የሺዎችን ህይወት የለወጥኩበትን ሳይንሳዊ ዘዴ ተጠቅመው ማንነትዎን ለመቀየር ነው። 🏆\n\n"
        "🏁 *ምዕራፍ 1፦* ለመጀመር ቋንቋ ይምረጡ።\n"
        "*(ማሳሰቢያ፦ የእርስዎ የ8-ሳምንት ፕሮግራም የሚዘጋጀው እዚህ በሚመርጡት ቋንቋ ይሆናል።)*"
    )
    from keyboards import inline as kb
    await message.answer_photo(
    photo=settings.DESIGN_PHOTO_ID,
    caption=welcome_text,
    reply_markup=kb.language_markup(),
    parse_mode="Markdown"
)
    await state.set_state(OnboardingStepping.language)


@router.callback_query(OnboardingStepping.language, F.data.in_({"lang_EN", "lang_AM"}))
async def process_language(callback: types.CallbackQuery, state: FSMContext, db: Database, bot: Bot):
    lang = "EN" if callback.data == "lang_EN" else "AM"
    await state.update_data(language=lang)
    await db.create_or_update_user(callback.from_user.id, language=lang)
    
    # 1. Delete the welcome photo to clear the screen for the text animation
    try:
        await callback.message.delete()
    except Exception as e:
        logger.debug(f"Could not delete welcome photo: {e}")
    
    # 2. Start the loading sequence in a new text message
    # We create the message first so we can edit it in the loop
    loading_msg = await callback.message.answer("✨")
    
    stages = (
        ["Initializing...", "Setting up...", "Ready!"] 
        if lang == "EN" else 
        ["በማዘጋጀት ላይ...", "በማስተካከል ላይ...", "ተዘጋጅቷል!"]
    )
    
    # 3. ULTRA-PREMIUM ANIMATION (Loop through the new message)
    for stage in stages:
        await asyncio.sleep(0.5)
        # Use the handle of the new message we just sent
        await _safe_edit_text(loading_msg, f"✨ *{stage}*", parse_mode="Markdown")

    # Brief pause for dramatic effect
    await asyncio.sleep(0.3)
    
    # 4. New Year 2019 Hook + Assessment Launch (Gender Selection)
    from aiogram.utils.keyboard import InlineKeyboardBuilder
    builder = InlineKeyboardBuilder()

    if lang == "AM":
        welcome_text = (
            "🇪🇹 <b>እንኳን ለ2019 አዲሱ ዓመት በሰላም አደረሳችሁ!</b> 🤝\n\n"
            "ለ2019 አዲስ ዓመት ያዘጋጀሁላችሁን ልዩ የለውጥ መመሪያ ስጦታ አሁኑኑ ለመውሰድ <b>2019</b> ብለው ይጻፉ ወይም ከታች ያለውን ቁልፍ ይጫኑ👇\n\n"
            "ወይም በቀጥታ ወደ ግል የ8-ሳምንት ስልጠና ምዘናዎ ይለፉ፦\n"
            "<b>ጾታዎን ይምረጡ፦</b>"
        )
        builder.button(text="🎁 የ2019 ነፃ ስጦታዬን አሁኑኑ ላክልኝ", callback_data="claim_new_year_2019")
        builder.button(text="👨 ወንድ", callback_data="gender_MALE")
        builder.button(text="👩 ሴት", callback_data="gender_FEMALE")
    else:
        welcome_text = (
            "🇪🇹 <b>Happy 2019 Ethiopian New Year!</b> 🤝\n\n"
            "To claim your exclusive 2019 Transformation Guide gift, type <b>2019</b> or tap the button below👇\n\n"
            "Or continue directly to your personalized 8-week assessment:\n"
            "<b>Select your gender:</b>"
        )
        builder.button(text="🎁 Claim 2019 New Year Gift", callback_data="claim_new_year_2019")
        builder.button(text="👨 Male", callback_data="gender_MALE")
        builder.button(text="👩 Female", callback_data="gender_FEMALE")

    builder.adjust(1, 2)
    await _safe_edit_text(loading_msg, welcome_text, reply_markup=builder.as_markup(), parse_mode="HTML")
    await state.set_state(OnboardingStepping.gender)


@router.callback_query(F.data == "retarget_resume")
async def process_retarget_resume(callback: types.CallbackQuery, state: FSMContext, db: Database):
    await callback.answer()
    user_id = callback.from_user.id
    user_data = await db.get_user(user_id)
    lang = user_data.get('language', 'AM') if user_data else 'AM'
    await state.update_data(language=lang)

    from aiogram.utils.keyboard import InlineKeyboardBuilder
    builder = InlineKeyboardBuilder()

    if lang == "AM":
        resume_text = (
            "🎯 <b>በጣም አሪፍ ወዳጄ! ጥያቄዎቹን ፈጠን ብለን እንጨርስ።</b>\n\n"
            "<b>ጾታዎን ይምረጡ፦</b>"
        )
        builder.button(text="👨 ወንድ", callback_data="gender_MALE")
        builder.button(text="👩 ሴት", callback_data="gender_FEMALE")
    else:
        resume_text = (
            "🎯 <b>Awesome! Let's finish up in 30 seconds.</b>\n\n"
            "<b>Select your gender:</b>"
        )
        builder.button(text="👨 Male", callback_data="gender_MALE")
        builder.button(text="👩 Female", callback_data="gender_FEMALE")

    builder.adjust(2)
    await callback.message.answer(resume_text, reply_markup=builder.as_markup(), parse_mode="HTML")
    await state.set_state(OnboardingStepping.gender)


@router.callback_query(OnboardingStepping.gender, F.data.startswith("gender_"))
@router.callback_query(F.data.startswith("gender_"))
async def process_gender(callback: types.CallbackQuery, state: FSMContext, db: Database):
    data = await state.get_data()
    lang = data.get('language')
    if not lang:
        user_data = await db.get_user(callback.from_user.id)
        lang = user_data.get('language', 'AM') if user_data else 'AM'
        await state.update_data(language=lang)
    await state.update_data(gender=callback.data.replace("gender_", ""))
    
    await _safe_edit_text(callback.message, get_text(lang, "ask_goal"), reply_markup=kb.goal_markup(lang))
    await state.set_state(OnboardingStepping.goal)

@router.callback_query(OnboardingStepping.goal, F.data.startswith("goal_"))
async def process_goal(callback: types.CallbackQuery, state: FSMContext, db: Database):
    # Extract the goal from callback data (e.g., "goal_FATLOSS" -> "FATLOSS")
    selected_goal = callback.data.replace("goal_", "")
    
    # Save it to state so process_frequency can find it later
    await state.update_data(goal=selected_goal)
    
    data = await state.get_data()
    lang = data.get('language') or 'AM'
    gender = data.get('gender')

    # Build gender-aware prompt text
    prompt_text = get_level_prompt(lang, gender)

    await _safe_edit_text(
        callback.message,
        prompt_text,
        reply_markup=kb.level_markup(lang, gender),
        parse_mode="HTML"
    )
    await state.set_state(OnboardingStepping.level)

@router.callback_query(OnboardingStepping.level, F.data.startswith("level_"))
async def process_level(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang = data.get('language') or 'AM'
    await state.update_data(level=callback.data.replace("level_", ""))
    
    await _safe_edit_text(callback.message, get_text(lang, "ask_obstacle"), reply_markup=kb.obstacle_markup(lang))
    await state.set_state(OnboardingStepping.obstacle)

@router.callback_query(OnboardingStepping.obstacle, F.data.startswith("obs_"))
async def process_obstacle(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang = data.get('language') or 'AM'
    await state.update_data(obstacle=callback.data.replace("obs_", ""))
    
    await _safe_edit_text(callback.message, get_text(lang, "ask_freq"), reply_markup=kb.freq_markup(lang))
    await state.set_state(OnboardingStepping.frequency)
    
@router.callback_query(OnboardingStepping.frequency, F.data.startswith("freq_"))
async def process_frequency(callback: types.CallbackQuery, state: FSMContext, db: Database, bot: Bot):
    raw_freq = callback.data.replace("freq_", "")
    try:
        freq = int(raw_freq)
    except (ValueError, TypeError):
        freq = 3
    await state.update_data(frequency=freq)

    data = await state.get_data()
    lang = data.get('language') or 'AM'
    user_id = callback.from_user.id
    full_name = callback.from_user.full_name or "Champion"
    safe_name = html.escape(full_name.upper())
    
    # 1. DATABASE REGISTRATION
    await db.create_or_update_user(
        telegram_id=user_id,
        full_name=full_name,
        username=callback.from_user.username,
        language=lang,
        gender=data['gender'],
        level=data['level'],
        frequency=freq,
        goal=data.get('goal'),
        obstacle=data.get('obstacle'),
        onboarding_completed=True
    )

    # 2. CALIBRATION ANIMATION
    OBSTACLE_MAP = {
        "EN": {"DIET": "Nutrition & Diet", "CONSISTENCY": "Consistency", "NOPLAN": "Lack of Structure"},
        "AM": {"DIET": "የአመጋገብ ስርዓት", "CONSISTENCY": "ተነሳሽነት", "NOPLAN": "የተዋቀረ እቅድ"}
    }
    raw_obs = data.get('obstacle', 'CONSISTENCY')
    obs_phrased = OBSTACLE_MAP[lang].get(raw_obs, raw_obs)

    analysis_steps = [
        (f"🎯 Aligning with your goal and bypassing <b>{obs_phrased}</b>...", f"🎯 ግብዎን እና የ<b>{obs_phrased}</b> ችግርዎን መሰረት በማድረግ ፕሮግራሙን በማስተካከል ላይ..."),
        (f"📅 Designing your {freq}-day training split...", f"📅 የ{freq} ቀን የልምምድ ክፍፍልዎን በማዘጋጀት ላይ..."),
        (f"⚖️ Scaling intensity to overcome <b>{obs_phrased}</b> at {data['level']} level...", f"⚖️ የ<b>{obs_phrased}</b> ችግርን ለመቅረፍ እና ለ{data['level']} ብቃት የሚመጥን ጥንካሬ በማመጣጠን ላይ..."),
        ("✅ Assessment complete. Generating your profile...", "✅ ግምገማው ተጠናቋል። መገለጫዎን በማውጣት ላይ...")
    ]
    
    for en, am in analysis_steps:
        step_text = en if lang == "EN" else am
        await asyncio.sleep(0.9)
        try:
            await _safe_edit_text(callback.message, step_text, parse_mode="HTML")
        except Exception:
            import re
            clean_text = re.sub('<[^<]+?>', '', step_text)
            try:
                await _safe_edit_text(callback.message, clean_text, parse_mode=None)
            except Exception as e:
                logger.debug(f"Step text edit error: {e}")

    # 3. MATCH THE PRODUCT
    product = await db.match_product(lang, data['level'], freq)
    if not product:
        await _safe_edit_text(callback.message, get_text(lang, "no_product_found"))
        return

    # 4. SEND THE PROFILE CARD (Edit existing message)
    gender_icon = "👨" if data['gender'] == "MALE" else "👩"
    obs_phrased = OBSTACLE_MAP[lang].get(data.get('obstacle', 'CONSISTENCY'), "Consistency")

    if lang == "EN":
        profile_card = (
            f"💳 <b>PROFILE CARD</b>\n"
            "————————————————————\n"
            f"👤 <b>NAME:</b> {safe_name}\n"
            f"📊 <b>LEVEL:</b> {data['level'].upper()}\n"
            f"🆔 <b>ID:</b> HE-{user_id % 10000:04d}\n"
            "————————————————————\n"
            f"⚠️ <b>VULNERABILITY:</b> Struggles with {obs_phrased}\n"
            f"🔒 <b>STATUS:</b> PENDING SYNC\n" # Refined: Locked feel
            f"📈 <b>POTENTIAL:</b> 94.7%\n"
            f"🧬 <b>GENDER:</b> {gender_icon} | {freq}x Weekly\n"
            f"🎯 <b>GOAL:</b> {data['goal'].replace('_', ' ')}\n"
            "————————————————————"
        )
        commitment_text = f"I have calculated a 94.7% success path, but it requires {freq} days of your absolute focus. Do you give me your word you won't quit when it gets hard?"
    else:  # Amharic
        profile_card = (
            f"💳 <b>የአባልነት መገለጫ</b>\n"
            "————————————————————\n"
            f"👤 <b>ስም:</b> {safe_name}\n"
            f"📊 <b>ደረጃ:</b> {data['level'].upper()}\n"
            f"🆔 <b>መለያ:</b> HE-{user_id % 10000:04d}\n"
            "————————————————————\n"
            f"⚠️ <b>ዋነኛ ተጋላጭነት:</b> {obs_phrased}\n"
            f"🔒 <b>ሁኔታ:</b> አልተነቃቃም (Pending)\n" # Refined: Locked feel
            f"📈 <b>የስኬት እድል:</b> 94.7%\n"
            f"🧬 <b>ጾታ:</b> {gender_icon} | {freq} ጊዜ በሳምንት\n"            
            f"🎯 <b>ግብ:</b> {data['goal'].replace('_', ' ')}\n"
            "————————————————————"
        )
        commitment_text = f"የ94.7% ውጤታማነት ለማግኘት በሳምንት {freq} ቀናት ሙሉ ትኩረትዎን ይፈልጋል። በከባድ ቀናት እንኳን እንደማይተዉ ቃል ይገቡልኛል?"

    try:
        await _safe_edit_text(callback.message, profile_card, parse_mode="HTML")
    except Exception as e:
        logger.warning(f"Profile card HTML edit failed: {e}, falling back to plain text")
        import re
        plain_card = re.sub('<[^<]+?>', '', profile_card)
        await _safe_edit_text(callback.message, plain_card, parse_mode=None)

    await asyncio.sleep(2.0)
    
    # 5. TRIGGER COMMITMENT BRIDGE (Micro-Yes)
    await callback.message.answer(commitment_text, reply_markup=kb.commitment_markup(lang))
    await state.set_state(OnboardingStepping.commitment)


@router.callback_query(OnboardingStepping.language)
@router.callback_query(OnboardingStepping.gender)
@router.callback_query(OnboardingStepping.goal)
@router.callback_query(OnboardingStepping.level)
@router.callback_query(OnboardingStepping.obstacle)
@router.callback_query(OnboardingStepping.frequency)
async def handle_stale_onboarding_callbacks(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang = data.get("language") or "AM"
    alert = (
        "እባክዎ በማያ ገጹ ላይ የሚታየውን አማራጭ ይምረጡ።"
        if lang == "AM"
        else "Please select from the options currently on screen."
    )
    try:
        await callback.answer(alert, show_alert=False)
    except Exception:
        pass
    

FREE_PDF_FILE_ID = "BQACAgQAAxkBAAEBDhpqDDbKTKH6YIxnxBPQjpoGxIlS_gACxB8AArrsYFBoIU3RMXPYuTsE"  # drop it when ready

    
@router.callback_query(OnboardingStepping.commitment, F.data == "commit_YES")
async def process_commitment(callback: types.CallbackQuery, state: FSMContext, db: Database, bot: Bot):
    OBSTACLE_MAP = {
    "EN": {"DIET": "Nutrition & Diet", "CONSISTENCY": "Consistency", "NOPLAN": "Lack of Structure"},
    "AM": {"DIET": "የአመጋገብ ስርዓት", "CONSISTENCY": "ተነሳሽነት", "NOPLAN": "የተዋቀረ እቅድ"},
}
    data      = await state.get_data()
    lang      = data["language"]
    user_id   = callback.from_user.id
    full_name = callback.from_user.full_name
    freq      = data["frequency"]

    try:
        await callback.message.delete()
    except Exception as e:
        logger.debug(f"Could not delete message on commitment: {e}")

    # ── GIVEAWAY DROP ──────────────────────────────────────────────
    # Why here: they just made a micro-commitment. Dopamine is up.
    # Trust is earned. We reward BEFORE asking for money.
    # PDF quality justifies the price that follows.
    # Free → Proof → Price is the only sequence that converts.

    if lang == "AM":
        giveaway_caption = (
            "🎁 <b>ይሄን ፋይል አሁኑኑ ክፈቱት (የኔ ስጦታ ለእርስዎ) 🤫</b>\n\n"
            "ቃልዎን ስላከበሩ ትልቅ ክብር አለኝ። ገና ወደ ሙሉው ጉዟችን ሳንገባ፣ "
            "ለአሁኑኑ የሚጠቅምዎት ውድ ስጦታ ልስጥዎት።\n\n"
            "ሌሎች <b>ብር</b> ከፍለው የሚወስዱትን የ8-ሳምንት መመሪያ አጭር ቅምሻ ዛሬ ለእርስዎ <b>ነፃ</b> አድርጌዋለሁ።\n\n"
            "🔥 <b>ገጽ 2 እና 3 ላይ ፈጠን ብለው ይዩት፦</b>\n"
            "• የኢትዮጵያ ምግቦች የጾም እና የፍስግ አማራጮች (እንጀራ፣ ሽንብራ፣ ሥጋ...)\n"
            "• ሆድዎን በፍጥነት ለማጥፋት የሚረዱ ጥብቅ የአመጋገብ ህጎች\n\n"
            "<i>አሁኑኑ አውርደው ይመልከቱት። ፋይሉን አይተው ሲጨርሱ ወዲያው ወደዚህ ቻት ተመለሱ... "
            "ትልቁ ሰርፕራይዝ እዚህ እየጠበቀዎት ነው። 👀👇</i>"
        )
    else:
        giveaway_caption = (
            "🎁 <b>Open this file immediately (My personal gift to you) 🤫</b>\n\n"
            "My people—you kept your word, and I respect that heavily. Before we even unlock the main engine, "
            "here is a massive quick win for you.\n\n"
            "The exact blueprint snippet others pay **500 ETB** to get their hands on—yours right now, completely **FREE**.\n\n"
            "🔥 **Take a quick 1-minute look at page 2 & 3:**\n"
            "• Our exact **Fasting & Non-Fasting protocols** (Injera, Shiro, Beef...) [cite: 59, 67, 80]\n"
            "• The **Nutrition Rules** to instantly drop belly fat [cite: 57]\n\n"
            "*Download it right now. Once your mind is blown, look back at this chat... "
            "The real surprise is waiting for you right here. 👀👇*"
        )

    await bot.send_document(
        chat_id=user_id,
        document=FREE_PDF_FILE_ID,  # ← drop your file_id in config when ready
        caption=giveaway_caption,
        parse_mode="HTML"
    )

    # Let the PDF land and breathe — don't rush into the pitch
    await asyncio.sleep(10.5)

    # # ── BRIDGE — pull them back toward the pitch ──────────────────
    if lang == "AM":
        bridge = (
            "<b>እሺ! ገጽ 2 እና 3 ላይ ያለውን ነገር እንዳያችሁት እርግጠኛ ነኝ። 😎</b>\n\n"
            "ያ ያያችሁት መመሪያ የጉዟችን <b>መነሻ (Preview)</b> ብቻ ነው። "
            "አሁን ደግሞ በእርስዎ የሰውነት አይነት፣ ደረጃ እና ግብ ላይ ተመስርቶ የተሰራውን "
            "<b>ሙሉውን የ8-ሳምንት እቅድ</b> እንክፈተው! 🔓"
        )
    else:
        bridge = (
            "<b>Alright my people! I know you just saw the fire on pages 2 & 3. 😎</b>\n\n"
            "That guide is just the raw <b>foundation</b>. "
            "Now — let's unlock the <b>full 8-week protocol</b> built specifically for your body architecture. 🔓"
        )

    await callback.message.answer(bridge, parse_mode="HTML")
    await asyncio.sleep(8.5)

    # ── PITCH ─────────────────────────────────────────────────────
    product = await db.match_product(lang, data["level"], freq)
    if not product:
        return

    title       = product["title"]
    price       = product["price"]
    actual_price = int(float(price) / 0.65)
    obs_phrased  = OBSTACLE_MAP[lang].get(data.get("obstacle", "CONSISTENCY"), "Consistency")
    complete_label = get_text(lang, "analysis_complete")

    if lang == "EN":
        pitch = (
            f"🎯 <b>{complete_label}</b>\n\n"
            f"I've accepted your commitment. Most people fail because of <b>{obs_phrased}</b>. "
            f"But because your potential is <b>94.7%</b>, you have been fast-tracked "
            f"for the <b>{title}</b> protocol. 🏆\n\n"
            "<b>Your plan includes:</b>\n"
            "✅ <b>8-Week Phase</b> | ✅ <b>Smart Nutrition</b>\n"
            "✅ <b>Progress Sync</b> | ✅ <b>HD Video Guides</b>\n\n"
            "⚡️ <b>ALGORITHM MERIT DISCOUNT</b>\n"
            f"<s>{actual_price} ETB</s> ➡️ <code>{price} ETB</code>\n"
            "💎 A <b>35% performance discount</b> has been applied to your ID.\n\n"
            f"🔥 <b>Live Capacity:</b> 813+ active users. Only <b>12 slots</b> remain "
            f"for the {data['level'].upper()} tier today.\n\n"
            "<b>Are you ready to activate your profile?</b>"
        )
    else:
        pitch = (
            f"🎯 <b>{complete_label}</b>\n\n"
            f"ቃልዎን ተቀብያለሁ። አብዛኛው ሰው በ<b>{obs_phrased}</b> ምክንያት ግባቸውን ይስታሉ፤ "
            f"የእርስዎ የስኬት እድል <b>94.7%</b> በመሆኑ ለ<b>{title}</b> ፕሮግራም ተመርጠዋል። 🏆\n\n"
            "<b>እቅዱ የሚያካትተው፦</b>\n"
            "✅ <b>የ8-ሳምንት ጉዞ</b> | ✅ <b>ሳይንሳዊ አመጋገብ</b>\n"
            "✅ <b>የሂደት መቆጣጠሪያ</b> | ✅ <b>የቪዲዮ መመሪያ</b>\n\n"
            "⚡️ <b>ልዩ የብቃት ቅናሽ</b>\n"
            f"<s>{actual_price} ብር</s> ➡️ <code>{price} ብር</code>\n"
            "💎 በግምገማ ውጤትዎ መሰረት <b>የ35% የብቃት ቅናሽ</b> በመለያዎ ላይ ተግብረናል።\n\n"
            f"🔥 <b>ወቅታዊ፦</b> 813+ ሰዎች ተቀላቅለዋል። "
            f"ለ{data['level']} ደረጃ የቀሩት <b>12 ቦታዎች</b> ብቻ ናቸው።\n\n"
            "<b>አሁን መጀመር ይፈልጋሉ?</b>"
        )

    await callback.message.answer(
        pitch,
        reply_markup=kb.payment_markup(lang, product["id"]),
        parse_mode="HTML"
    )

    asyncio.create_task(
        notify_admin_new_lead(bot, data, full_name, user_id, username=callback.from_user.username)
    )
    import datetime

    await db.execute(
        "UPDATE users SET last_pitch_at = $1 WHERE telegram_id = $2",
        datetime.datetime.now(), user_id
    )
    await state.clear()


@router.callback_query(OnboardingStepping.commitment)
async def handle_stale_commitment_callbacks(callback: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang = data.get("language") or "AM"
    alert = (
        "እባክዎ ከላይ ያለውን አረንጓዴ ቁልፍ በመጫን ያረጋግጡ።"
        if lang == "AM"
        else "Please confirm by tapping the confirmation button above."
    )
    try:
        await callback.answer(alert, show_alert=False)
    except Exception:
        pass
    
    
    
    
def build_pitch(user, product):
    # Force uppercase to avoid "en" vs "EN" mismatch
    lang = user.get('language', 'EN').upper()
    level = user.get('level', 'BEGINNER')
    title = product.get('title', 'Training Plan')
    price = product.get('price', 0)
    
    # Safely get the obstacle or fallback
    obs_raw = user.get('obstacle', 'CONSISTENCY')
    
    # Barnum Effect Mapping
    obs_map = {
        "EN": {"DIET": "Nutrition", "CONSISTENCY": "Consistency", "NOPLAN": "Structure"},
        "AM": {"DIET": "የአመጋገብ ስርዓት", "CONSISTENCY": "ተነሳሽነት", "NOPLAN": "የተዋቀረ እቅድ"}
    }
    
    # Get the phrased obstacle based on language
    obs_phrased = obs_map.get(lang, obs_map["EN"]).get(obs_raw, "Consistency")
    
    # Math: Price calculation
    try:
        actual_price = int(float(price) / 0.55)
    except:
        actual_price = 0

    complete_label = "Analysis Complete" # Or use your get_text(lang, "analysis_complete")

    if lang == "AM":
        return (
            f"🎯 <b>{complete_label}</b>\n\n"
            f"አብዛኛው ሰው ውጤት የማይመጣው በ<b>{obs_phrased}</b> ምክንያት ነው። "
            f"ይህን <b>{title}</b> ያዘጋጀሁት ይህንኑ ችግርዎን በቀጥታ እንዲፈታ ነው። 🏆\n\n"
            "<b>እቅዱ የሚያካትተው፦</b>\n"
            "✅ <b>የ8-ሳምንት የለውጥ ጉዞ</b> - ግራ መጋባትን የሚያስቀር።\n"
            "✅ <b>ሳይንሳዊ የአመጋገብ ስርአት</b> - ለፈጣን ለውጥ የሚረዳ።\n"
            "✅ <b>የሂደት መቆጣጠሪያ</b> - ለውጥዎን በየሳምንቱ የሚከታተሉበት።\n"
            "✅ <b>የቪዲዮ መመሪያ</b> - ለእያንዳንዱ እንቅስቃሴ ትክክለኛ አሰራር።\n"
            "🔥 እስካሁን ይህን እቅድ የገዙ ፡ <b>813+</b>\n\n"
          "🌟 <b>የትንሳኤ በዓል ልዩ ስጦታ</b>\n"
        f"<s>1,500 ብር</s> ➡️ <code>899 ብር</code>\n"
        "💎 ለትንሳኤ በዓል ብቻ የተዘጋጀ ልዩ <b>40% የቅዱስ ሳምንት ቅናሽ</b> ተግብረናል።\n\n"
        "<b>አሁን ለመጀመር ዝግጁ ነዎት ወይስ ባሉበት መቀጠል ይመርጣሉ?</b>"
        )
    
    # Default to English (solves the NoneType error)
    return (
        f"🎯 <b>{complete_label}</b>\n\n"
        f"Most people fail because of <b>{obs_phrased}</b>. They guess, they wait, and they quit. "
        f"I made the <b>{title}</b> to solve this exact problem for you. 🏆\n\n"
        "<b>Your program includes:</b>\n"
        "✅ <b>8-Week Plan</b> - No more guessing what to do.\n"
        "✅ <b>Smart Nutrition</b> - The right food for fast results.\n"
        "✅ <b>Progress Tracker</b> - See your body change every week.\n"
        "✅ <b>Video Guides</b> - Learn the perfect form for every move.\n"
        "🔥 People who bought this program: <b> 813+ </b>\n\n"
        "🌟 <b>HOLY WEEK SPECIAL OFFER</b>\n"
    f"<s>1,500 ETB</s> ➡️ <code>899 ETB</code>\n"
    "💎 You have a limited-time <b>40% Holy Week Discount</b> for Tinsae.\n\n"
    "<b>Are you ready to start, or will you stay exactly where you are?</b>"
    )

@router.callback_query(F.data == "re_pitch_trigger")
async def re_pitch_trigger(callback: types.CallbackQuery, db: Database):
    user = await db.get_user(callback.from_user.id)
    product = await db.match_product(user['language'], user['level'], user['frequency'])
    if not product:
        return await callback.message.answer("No product found for your profile.")

    pitch_text = build_pitch(user, product)
    await callback.message.answer(
        pitch_text,
        reply_markup=kb.payment_markup(user['language'], product['id']),
        parse_mode="HTML"
    )





import html

async def notify_admin_new_lead(bot: Bot, user_data: dict, full_name: str, user_id: int, username: str = None):
    """Notify admins of a new registered lead."""
    try:
        safe_name = html.escape(full_name)
        safe_username = f"@{html.escape(username)}" if username else "No Username"

        admin_msg = (
            f"⚡️ <b>NEW USER REGISTERED</b>\n"
            "————————————————————\n"
            f"👤 <b>Name:</b> {safe_name}\n"
            f"🔗 <b>Username:</b> {safe_username}\n"
            f"🆔 <b>ID:</b> <code>{user_id}</code>\n"
            f"🌍 <b>Lang:</b> {html.escape(user_data.get('language','N/A'))}\n"
            f"🎯 <b>Goal:</b> {html.escape(user_data.get('goal','N/A'))}\n"
            f"📊 <b>Level:</b> {html.escape(user_data.get('level','N/A'))}\n"
            f"📅 <b>Freq:</b> {user_data.get('frequency','N/A')}x/week\n"
            "————————————————————\n"
            "🔥 <b>The empire is growing...</b>"
        )

        try:
                await bot.send_message(
                    chat_id=settings.ADMIN_NEW_USER_LOG_ID,
                    text=admin_msg,
                    parse_mode="HTML"
                )
        except Exception as e:
                logging.exception(f"Failed to notify admin {settings.ADMIN_NEW_USER_LOG_ID}: {e}")

    except Exception as e:
        logging.exception(f"Failed to process new lead notification: {e}")



