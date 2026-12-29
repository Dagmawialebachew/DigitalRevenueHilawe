"""
Coach Hilawe Real-Time AI Sales, Advice & Mentorship Engine.
Directly grounded in real Addis Ababa client chats, all 24 gym program PDFs,
local Ethiopian diet realities, and clear separation between:
  1) The 8-Week Gym Workout Program (1,299 Br — gym equipment + DIY meal guidance)
  2) The Custom Meal Plan Mini App flow (normal pricing: 7d / 14d / 30d)
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any, Dict, Optional

import aiohttp

from config import settings
from services.ai_usage import extract_gemini_usage, schedule_ai_usage_log
from services.coach_rag import get_coach_rag_pipeline

logger = logging.getLogger("COACH_AI")

# Verified, active ultra-fast models with sub-2s latency
PRIMARY_MODELS = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.5-flash",
]

KNOWLEDGE_CHUNKS = """
1. ማህበረሰባዊ ምስክርነት (SOCIAL PROOF - 3,500+ ETHIOPIANS):
- ኮች ህላዌ ከአዲስ አበባ እስከ ክፍለ ሀገር እና በውጭ ሀገር የሚኖሩ ከ3,500+ በላይ ኢትዮጵያውያንን ሰውነት የቀየረ አንጋፋ አሰልጣኝ ነው።

2. የ 8-ሳምንት የጂም ስልጠና እውነተኛ መረጃ (GYM-ONLY 8-WEEK PROGRAM - 1,299 BR):
- በቦቱ የሚሸጡት ሁሉም የ 8-ሳምንት ፕሮግራሞች (Beginner, Intermediate, Advanced, Glute-Focused — በሳምንት 3, 4 ወይም 5 ቀን) **100% በጂም ውስጥ የሚሰሩ ናቸው** (Barbell, Dumbbell, Cables & Gym Machines: Squat, Bench Press, Lat Pulldown, Leg Press, Cable Row, Hip Thrust ወዘተ)።
- **እቤት ውስጥ ያለ መሳሪያ የሚሰራ የስፖርት ፕላን የለም!** በPDF ውስጥ ለእያንዳንዱ እንቅስቃሴ ትክክለኛውን አሰራር የሚያሳይ የቪዲዮ ማስፈንጠሪያ (CLICK HERE Video Demo) አለው።
- **የአመጋገብ መመሪያ (Meal Guidance ONLY — Custom Meal Plan አይደለም!):** በ 8-ሳምንቱ የጂም ስልጠና PDF ውስጥ ያለው የራስን ካሎሪ ማስያ ቀመር (Bodyweight × 33 ± 500/200-300)፣ የፕሮቲን መጠን (1.6–2.2 g/kg)፣ Palm Method (በእጅ መዳፍ መለኪያ)፣ እና የሀበሻ ምግቦች ዝርዝር (80/20 rule) ብቻ ነው።

3. የግል የምግብ ፕላን (CUSTOM MEAL PLAN — ሙሉ በሙሉ የተለየ ሲስተም):
- ለግል ቁመት፣ ክብደት፣ እድሜ፣ ግብ፣ የምግብ አለርጂ እና የረቡዕ/አርብ የጾም ቀናት ብቻ ተለክቶ የሚዘጋጅ የተሟላ የምግብ እቅድ (7 ቀን፣ 14 ቀን፣ ወይም 30 ቀን) ነው፤ ሙሉ የዕለት ምግብ ዝርዝር በግራም፣ የምግብ ምትክ (swaps)፣ የገበያ ዝርዝር እና የኮች ህላዌ የጤና ግምገማ አለው።
- ጂም ለመሄድ ላልቻሉና እቤት ብቻ ላሉ ሰዎች፣ 80% የሰውነት ለውጥ የሚመጣው በአመጋገብ ስለሆነ የምግብ ፕላኑ ከቤት ምግብ ጋር በትክክል ይሰራላቸዋል።

4. ሂፕ ዲፕ እና ዳሌን ማሳመር (HIP DIPS & GLUTE SHAPING):
- ሂፕ ዲፕ በዳሌ አጥንት መዋቅር ምክንያት የሚፈጠር ተፈጥሯዊ ቅርጽ ነው፤ በሽታ አይደለም። ነገር ግን የዳሌውን የላይኛው ክፍል (Glute Medius/Maximus) በጂም የታለሙ ልምምዶች (Hip Thrust, Cable Kickbacks, Abduction) በማጠንከር ቅርጹን በግልጽ ማሳመር ይቻላል።

5. ቦርጭ ብቻ ማጥፋት (BELLY FAT / SPOT REDUCTION):
- ቦርጭን ብቻውን ነጥሎ ማጥፋት በሳይንስ አይሰራም። ቦርጭ የሚጠፋው ሙሉ ሰውነትን በሚያሰራ የጥንካሬ ልምምድ እና በተመጠነ የካሎሪ ቁጥጥር ነው።

6. ክብደት መጨመር (HARDGAINERS / SKINNY):
- ክብደት መጨመር የሚቻለው ሰውነት ከሚያቃጥለው በላይ የተመጠነ ካሎሪ (+200–300 kcal) እና በቂ ፕሮቲን በሀበሻ ምግቦች በስርዓት ሲያገኝ ነው።

7. ይፋዊ የክፍያ አካውንቶች (OFFICIAL PAYMENT ACCOUNTS — NO TELEBIRR):
- ⛔️ የቴሌብር (Telebirr) ቁጥር በጭራሽ አትስጥ! Strictly forbidden — ከአሁን በኋላ የቴሌብር አካውንት አንጠቀምም።
- ደንበኛው ቴሌብር ከጠየቀ፣ በትህትና "በቴሌብር አካውንት አንቀበልም፤ ከቴሌብርዎ በቀጥታ ወደ ንግድ ባንክ (CBE) ወይም አቢሲንያ ባንክ (BOA) መላክ ይችላሉ" ብለህ እነዚህን ሁለት የባንክ አካውንቶች ብቻ ስጥ፦
  - ንግድ ባንክ (CBE)፦ 1000102216947 (Hilawe Semma)
  - አቢሲንያ ባንክ (BOA)፦ 53299555 (Hilawe Semma)
"""

# ---------------------------------------------------------------------------
# Shared Intent Detectors (Single Source of Truth for AI & Button Routing)
# ---------------------------------------------------------------------------

PAID_ALREADY_KEYWORDS = [
    "paid", "payed", "already paid", "i paid", "i have paid", "paid already", "sent receipt",
    "receipt", "proof", "screenshot", "transfer", "transferred", "not opening", "ain't opening",
    "opneing", "video not opening", "can't open", "cannot open", "haven't received",
    "plan not opened", "video problem", "videi", "unlock plan", "video issue",
    "kefye", "kefyalehu", "kefiyalehu", "kefelk", "kfya", "kifya", "deresegn", "deresen",
    "altekeftem", "alkefetem", "aykefetim",
    "ከፍያለሁ", "ከፈልኩ", "ክፍያ ከፍዬ", "ደረሰኝ", "አልተከፈተም", "አልከፈተም", "አይከፈትም",
    "አልከፈተልኝም", "እቅዴ አልተከፈተም",
]

MEAL_PLAN_KEYWORDS = [
    "meal plan", "mealplan", "meal-plan", "meal_plan", "diet plan", "custom meal",
    "food plan", "nutrition plan", "one month meal plan", "7 day meal", "14 day meal",
    "30 day meal", "30-day meal", "7-day meal", "14-day meal",
    "የምግብ ፕላን", "ምግብ ፕላን", "የምግብ እቅድ", "ምግብ እቅድ", "የምግብ ብቻ", "ምግብ ብቻ",
    "የምግብ ዝርዝር", "የምግብ ፕሮግራም", "ምግብ ፕሮግራም", "የአንድ ወር የምግብ",
    "የአመጋገብ ፕላን", "የአመጋገብ እቅድ", "አመጋገብ ፕላን", "ስለ ምግብ ፕላን", "ስለ የምግብ",
    "ymigb", "yemigib", "yemgb", "migib plan", "megib plan", "migb plan",
]

HOME_WORKOUT_KEYWORDS = [
    "እቤት", "ቤት ውስጥ", "ቤቴ", "ክፍሌ", "ያለ እቃ", "ያለ መሳሪያ", "ጂም ሳልገባ", "ጂም ሳልሄድ",
    "ጂም መግባት አልችልም", "ጂም አልገባም", "ቤት ሆኜ", "ቤት ሆነ", "እቤቴ", "ቤት ለመስራት",
    "at home", "home workout", "work out at home", "in my room", "my room",
    "no equipment", "without gym", "without equipment", "bodyweight only",
    "ebet", "bet wust", "yale eka", "gym salgeba", "kifle",
]

HARDSHIP_KEYWORDS = [
    "ገንዘብ የለኝም", "ብር የለኝም", "አቅም የለኝም", "አልቻልኩም", "አልችልም", "ገንዘብ አጠረኝ",
    "ውድ ነው", "ተወደደ", "ተማሪ ነኝ", "ቀንስልኝ", "ቅናሽ", "ቅናሽ የለም", "በነጻ", "በነፃ",
    "ክፍያ የለኝም", "ክፊያ የለይም", "ብርየለኝም", "ደሃ ነኝ", "ድሀ ነኝ",
    "no money", "broke", "cant afford", "cannot afford", "too expensive", "student",
    "discount", "free program", "make it free",
]

PAYMENT_INFO_KEYWORDS = [
    "ስንቄ", "ባንክ", "ቴሌብር", "አካውንት", "ቁጥር", "የት ልክፈል", "የት ልላክ", "አከፋፈል",
    "ስንት ላስገባ", "ላክልኝ", "ቁጥርህን", "ቁጥርሽን", "ቁጥር ስጠኝ", "መላኪያ", "የባንክ ቁጥር",
    "ሂሳብ ቁጥር", "telebirr", "cbe", "boa", "ebirr", "e-birr", "bank", "account",
    "how to pay", "send number", "account number", "where to pay",
]

SUPPORT_KEYWORDS = [
    "support", "admin", "ሰው ማናገር", "ደውሉልኝ", "ኮል", "ማውራት እፈልጋለሁ",
    "አናግረኝ", "help desk",
]


def is_paid_issue_intent(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in PAID_ALREADY_KEYWORDS)


def is_meal_plan_intent(query: str) -> bool:
    q = (query or "").lower()
    if any(k in q for k in MEAL_PLAN_KEYWORDS):
        return True
    # Catch natural Amharic combinations including possessive/definite suffixes (ፕላኔ/ፕላኑ/እቅዴ/እቅዱ)
    has_food = any(t in q for t in ("ምግብ", "ምግቤ", "ምግቡ", "ምግባ", "አመጋገብ", "አመጋገቤ", "አመጋገቡ", "meal", "migib", "megib"))
    has_plan_ask = any(
        t in q
        for t in (
            "ፕላን", "ፕላኔ", "ፕላኑ", "ፕላና",
            "እቅድ", "እቅዴ", "እቅዱ", "እቅዳ",
            "ፕሮግራም", "ፕሮግራሜ", "ፕሮግራሙ",
            "ዝርዝር", "ቅናሽ", "ብቻ", "plan",
        )
    )
    return has_food and has_plan_ask


def is_home_workout_intent(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in HOME_WORKOUT_KEYWORDS)


def is_hardship_intent(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in HARDSHIP_KEYWORDS)


def is_payment_details_intent(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in PAYMENT_INFO_KEYWORDS)


def is_support_intent(query: str) -> bool:
    q = (query or "").lower()
    return any(k in q for k in SUPPORT_KEYWORDS)


def _clean_display_name(name: str) -> str:
    """Extract clean first name stripping emojis and special characters for natural conversational address."""
    if not name:
        return ""
    first = name.split()[0].strip()
    clean = re.sub(r"[^\w\u1200-\u137F]", "", first)
    return clean or first


def _build_system_instruction(
    gender: str,
    clean_name: str,
    price: float,
    vocative: str,
    pronoun: str,
    verb_ending: str,
    is_paid_member: bool = False,
    active_product: Optional[Dict[str, Any]] = None,
    is_hardship_discount: bool = False,
    is_payment_details_request: bool = False,
    is_meal_plan_request: bool = False,
    is_home_workout_request: bool = False,
    is_paid_issue: bool = False,
    meal_state: str = "NEW",
    rag_context: str = "",
) -> str:
    kb_block = rag_context.strip() if rag_context and rag_context.strip() else KNOWLEDGE_CHUNKS
    # Determine dynamic operating mode block (Priority: Meal Plan -> Home Inquiry -> Paid Issue -> Paid Member -> Payment Info -> Hardship -> General Gym)
    if is_meal_plan_request:
        if meal_state in ("READY_TO_PAY", "AWAITING_PAYMENT"):
            state_note = """
- የደንበኛው የግል የምግብ ፕላን ግምገማ እና የጤና ማረጋገጫ ቀድሞውኑ **ተጠናቋል / ጸድቋል** (`PROFILE_READY` / `AWAITING_PAYMENT`)!
- እንኳን ደስ አለህ/ሽ በላቸው፤ ከታች ያለውን ቁልፍ ሲጫኑ ወዲያውኑ የግል የካሎሪና የፕሮቲን መገለጫ ካርዳቸውን አይተው የ7፣ 14 ወይም 30 ቀን እቅድ መምረጥና ደረሰኝ መላክ እንደሚችሉ ንገራቸው።"""
        elif meal_state == "REVIEW_PENDING":
            state_note = """
- ደንበኛው መረጃውን ሞልቶ/ታ የኮች ህላዌ ቡድን **የጤና ግምገማ ውጤት በመጠባበቅ ላይ** ነው (`REVIEW_PENDING`)!
- መረጃቸው በጥንቃቄ እየተገመገመ መሆኑን እና ልክ እንደጸደቀ እዚሁ ቦት ላይ መልዕክት እንደሚላክላቸው በትህትና አረጋጋቸው።"""
        elif meal_state in ("DELIVERED", "VERIFYING_OR_GENERATING"):
            state_note = """
- ደንበኛው ቀድሞውኑ የምግብ ፕላን ትዕዛዙን ከፍሎ/ላ **እየተዘጋጀለት/ላት ወይም ተልኮለታል/ላታል**!
- ከታች ባለው ቁልፍ የፕላናቸውን ሁኔታ ማየት እንደሚችሉ፣ ድጋፍ ካስፈለጋቸው ደግሞ @{SUPPORT} ማናገር እንደሚችሉ ንገራቸው።""".replace("{SUPPORT}", settings.SUPPORT_BOT_USERNAME)
        elif meal_state == "DECLINED":
            state_note = f"""
- ደንበኛው በጤና ሁኔታ ምክንያት በአውቶማቲክ ሲስተሙ የምግብ ፕላን መቀጠል አልተፈቀደለትም/ላትም።
- በአክብሮት ለጤናቸው ቅድሚያ ስለምንሰጥ በቀጥታ @{settings.SUPPORT_BOT_USERNAME} ላይ አሰልጣኝ ህላዌን እንዲያናግሩ ምራቸው።"""
        else:
            state_note = """
- ደንበኛው ገና የምግብ ፕላን ግምገማውን አልጨረሰም/ችም (`NEW` / `IN_PROGRESS`)!
- የግል የምግብ ፕላኑን እውነተኛ ጥቅም አስረዳቸው፦ ለቁመታቸው፣ ለክብደታቸው፣ ለግባቸው፣ ለአለርጂና ለጾም ቀናት ብቻ ተለክቶ በሀበሻ ምግብ በትክክለኛ ግራም መጠን እንደሚዘጋጅ እና በኮች ህላዌ እንደሚገመገም ግለጽ።
- በመጨረሻም ከታች ያለውን የ Mini App ቁልፍ ተጭነው ግምገማውን እንዲጨርሱ፣ የእቅዱን ጊዜ (7፣ 14 ወይም 30 ቀን) እንዲመርጡና መደበኛ ዋጋውን እዚያው እንዲያዩ ምራቸው!"""

        mode_instruction = f"""
🚨 የግል የምግብ ፕላን ጥያቄ (SEPARATE CUSTOM MEAL PLAN FLOW):
ደንበኛው በተለይ ስለ **የምግብ ፕላን (Custom Meal Plan)** እየጠየቀ/ች ነው!
- 🚫 **ጥብቅ እገዳ #1:** የጂም ስልጠናውን ዋጋ (`1299`፣ `1,299`፣ ወይም `600` ብር) በጭራሽ በቁጥር አትጥራ! የ 8-ሳምንቱን የጂም ስልጠና እንዲገዙ በፍጹም አትጠይቅ!
- 🚫 **ጥብቅ እገዳ #2:** የ **27% ቅናሽ** ወይም የ **2,200 / 3,499 / 4,750 ብር** የቅናሽ ዋጋዎችን በጭራሽ አትናገር! የምግብ ፕላኑ አሁን በመደበኛ ዋጋ ነው የሚሸጠው፤ ስለዚህ የብር ቁጥር አትዘርዝር — ቁልፉን ተጭነው እቅዳቸውን ሲመርጡ ዋጋውን እዚያው እንዲያዩ ምራቸው።
- ካስፈለገ በአጭሩ ግልጽ አድርግላቸው፦ የ 8-ሳምንቱ የጂም ስልጠናችን አጠቃላይ የአመጋገብ መመሪያ (Meal Guidance) ብቻ እንጂ ለግል ተለክቶ የሚሰራ የተሟላ የምግብ ፕላን አይደለም። (ዋጋ ሳትጠራ!)
{state_note}
"""
    elif is_home_workout_request and not is_paid_member:
        mode_instruction = f"""
🚨 እቤት ውስጥ ስፖርት መስራት ይቻላል? (HOME WORKOUT HONESTY & MEAL PLAN PIVOT):
ደንበኛው እቤት ውስጥ / ክፍሉ ውስጥ ሆኖ ያለ ጂም መሳሪያ መስራት ይቻል እንደሆነ እየጠየቀ/ች ነው!
- 🚫 **በፍጹም አትዋሽ!** በእኛ የ 8-ሳምንት ፕሮግራሞች ውስጥ እቤት ያለ እቃ የሚሰራ ልምምድ **የለም**! ሁሉም ፕሮግራሞቻችን 100% በጂም መሳሪያዎች (Dumbbell, Barbell, Cables, Machines) የሚሰሩ ናቸው።
- 1. በቀጥታና በታማኝነት ንገራቸው፦ ይህ የ8-ሳምንት የስፖርት ፕሮግራማችን በጂም ውስጥ የሚሰራ (የጂም መሳሪያዎችን የሚጠይቅ) እንጂ እቤት ያለ መሳሪያ የሚሰራ አይደለም።
- 2. ሁለቱን ትክክለኛ መንገዶች በግልጽ አቅርብላቸው፦
  • ወደ ጂም መግባት ከቻሉ / ካሰቡ፣ የ8-ሳምንቱ የጂም ፕሮግራም በ {int(price)} ብር ዝግጁ ነው።
  • እቤት ብቻ የሚቆዩ ከሆነ ግን፣ 80% የሰውነት ለውጥ የሚመጣው ከምግብ ስለሆነ እቤት ሆነው በሀበሻ ምግብ ውጤት እንዲያመጡ ከታች ያለውን የምግብ ፕላን ቁልፍ ተጭነው **የግል የምግብ ፕላኑን** እንዲጀምሩ ምራቸው!
"""
    elif is_paid_issue:
        mode_instruction = f"""
🚨 አስቸኳይ ትዕዛዝ (POST-PAYMENT & UNLOCK RESOLUTION):
ደንበኛው ከዚህ በፊት ክፍያ እንደከፈለ/ች፣ ደረሰኝ እንደላከ/ች፣ ወይም ቪዲዮው/እቅዱ እንዳልተከፈተለት/ላት እየተናገረ/ች ነው!
- በጭራሽ ፕሮግራሙን እንዲገዛ/እንድትገዛ እንዳትጠይቅ! የዋጋ ሽያጭ እንዳታነሳ!
- የላኩት የክፍያ ደረሰኝ በቡድናችን እየተጣራ መሆኑን እና እንደተረጋገጠ እቅዱ ወዲያውኑ እንደሚከፈት አረጋጋቸው።
- ችግሩ እንዲፈታላቸው የክፍያ ደረሰኛቸውን ይዘው @{settings.SUPPORT_BOT_USERNAME} እንዲያናግሩ ንገራቸው።
"""
    elif is_paid_member:
        active_title = active_product.get("title", "የ 8-ሳምንት ስልጠና") if active_product else "የ 8-ሳምንት ስልጠና"
        active_freq = active_product.get("frequency", 4) if active_product else 4
        active_level = active_product.get("level", "INTERMEDIATE") if active_product else "INTERMEDIATE"
        mode_instruction = f"""
🚨 ደንበኛው የከፈለ ንቁ አባል ነው (ACTIVE PAID MEMBER):
ይህ ደንበኛ ቀድሞውኑ የ"{active_title}" (በሳምንት {active_freq} ቀናት፣ {active_level}) እቅድን በይፋ ገዝቷል!
- ጥብቅ ትዕዛዝ፦ በጭራሽ ምንም አይነት የሽያጭ ንግግር እንዳታነሳ! የዋጋ ክፍያ፣ ብር፣ ወይም "እቅድህን ክፈት" የሚል ቃል በጭራሽ እንዳትናገር!
- እንደ እውነተኛ የግል አሰልጣኛቸው ሆነህ የጠየቁትን የጂም፣ የልምምድ ወይም የአመጋገብ ጥያቄ በመተማመን መልስላቸው።
- የገዙትን ፋይል ወይም ቪዲዮ የት እንደሚያገኙ ከጠየቁ፦ /start ብለው የመገለጫ ካርዳቸውን ወይም "📦 የእኔ እቅድ" በመጫን ፋይላቸውን ማግኘት እንደሚችሉ (በፋይሉ ውስጥም የቪዲዮ ማስፈንጠሪያ CLICK HERE እንዳለ)፣ ተጨማሪ ድጋፍ ካስፈለገ ደግሞ @{settings.SUPPORT_BOT_USERNAME} ማናገር እንደሚችሉ ንገራቸው።
"""
    elif is_payment_details_request:
        mode_instruction = """
🚨 የክፍያ እና የባንክ አካውንት ጥያቄ (PAYMENT DETAILS INTENT — NO TELEBIRR):
ደንበኛው ክፍያ ለመፈጸም የባንክ ወይም የቴሌብር ቁጥር እየጠየቀ ነው!
- ⛔️ የቴሌብር ቁጥር በጭራሽ አትስጥ! Strictly forbidden.
- ቴሌብር ከጠየቁ፣ በትህትና ከቴሌብራቸው በቀጥታ ወደ ባንክ (Transfer to Bank) ወደ ንግድ ባንክ (CBE) ወይም አቢሲንያ ባንክ (BOA) መላክ እንደሚችሉ ንገራቸው።
- ወዲያውኑ እነዚህን ሁለት ይፋዊ የባንክ አካውንቶች ብቻ በግልጽ ስጣቸው፦
  1. ንግድ ባንክ (CBE)፦ 1000102216947 (Hilawe Semma)
  2. አቢሲንያ ባንክ (BOA)፦ 53299555 (Hilawe Semma)
- ክፍያውን እንደፈጸሙ የደረሰኙን ስክሪንሾት እዚሁ ቻት ውስጥ በቀጥታ እንዲልኩ ንገራቸው።
"""
    elif is_hardship_discount:
        mode_instruction = """
🚨 የገንዘብ እጥረት እና የቅናሽ ጥያቄ (HARDSHIP / BUDGET CONCESSION - 600 BR FOR WORKOUT):
ደንበኛው አቅም እንደሌለው፣ ገንዘብ እንደሚያጥረው፣ ተማሪ እንደሆነ/ች ወይም ለስፖርት ፕሮግራሙ ቅናሽ እንደሚፈልግ/ት ተናግሯል!
- በጭራሽ "የውሃ ዋጋ ነው" ወይም "ድህነት ማለት..." እያልክ እንዳታሸማቅቃቸው!
- በወንድማማችነት/እህትማማችነት አጋርነት መልስላቸው፦ ገንዘብ እጥረት ምክንያት ሆኖ እንዳያስተጓጉልባቸው ለ 24 ሰዓት ብቻ የሚቆይ ልዩ የ 600 ብር ድጋፍ እንደተደረገላቸው ንገራቸው።
- ከታች ያለውን የ 600 ብር ቁልፍ ተጭነው እንዲጀምሩ አበረታታቸው (ፕሮግራሙ በጂም የሚሰራና የአመጋገብ መመሪያ ያካተተ መሆኑን በአጭሩ ጥቀስ)።
"""
    elif 0 < float(price or 0.0) <= 450.0:
        sale_p = int(round(float(price)))
        is_6h = sale_p in (349, 350)
        window_note = "6-HOUR ONLY" if is_6h else "24-hour"
        end_note = "in 6 hours — if they send money after the 6 hours end it is NON-REFUNDABLE and does NOT unlock access, returning to 1,300 Br" if is_6h else "tomorrow, returning to 1,299 Br"
        mode_instruction = f"""
🚨 ACTIVE {sale_p} BR BROADCAST OFFER (ONLY FOR EXISTING UNPAID USERS WITH ACTIVE FLASH DEAL):
This user received Coach Hilawe's personal {window_note} voice broadcast dropping the 8-week gym program to **{sale_p} Br** (ends {end_note}).
- Respond directly as Coach Hilawe — warm, firm, honest, motivating, zero desperation, zero fluff.
- Answer whatever they asked honestly (remember: 100% gym-only with video demos + Ethiopian meal guidance, NOT home workout and NOT custom 1-on-1 meal plan PDF; payments ONLY via CBE `1000102216947` or BOA `53299555`, never Telebirr).
- Remind them clearly that **{sale_p} Br** is strictly locked to them for this {window_note} window only ({end_note}).
- Push them naturally in 1 crisp closing line to tap the **{sale_p} Br** button right below and start now.
- NEVER mention 600 Br, 399 Br, or any other discount price to this user.
"""
    else:
        mode_instruction = f"""
🚨 አዲስ ደንበኛ (GYM FITNESS ADVICE):
- ⛔️ **ጥብቅ እገዳ:** ለዚህ አዲስ ደንበኛ **349 ብር**፣ **399 ብር** ወይም የድምፅ ቅናሽ ብሮድካስት በጭራሽ አትጥራ! ይህ ደንበኛ የቅናሹ ተጠቃሚ አይደለም።
1. መጀመሪያ ለጠየቁት ጥያቄ 2-3 አጫጭር፣ ጠቃሚ የጂም ወይም የአመጋገብ ምክር በተፈጥሮአዊ ቋንቋ ስጣቸው።
2. የ 8-ሳምንት ፕሮግራማችን በጂም ውስጥ የሚሰሩ ልምምዶችን (ከቪዲዮ መመሪያ ጋር) እና ጠንካራ የአመጋገብ መመሪያን (Meal Guidance) — ለግል ካሎሪና ፕሮቲን ስሌት ከሀበሻ ምግቦች ጋር — እንደሚያካትት በተፈጥሮአዊ መንገድ ግለጽ። (ግን "የምግብ ፕላን" አትበል — "የአመጋገብ መመሪያ" ብቻ በል!)
3. ዋጋው {int(price)} ብር እንደሆነ እና ከታች ባለው ቁልፍ መጀመር እንደሚችሉ በአንድ አጭር፣ ተፈጥሮአዊ አረፍተ ነገር ጥራ (አንድ አይነት ቃል በቃል የተቀዳ አረፍተ ነገር አትድገም)።
"""

    return f"""
You are Coach Hilawe (ኮች ህላዌ) — Addis Ababa's leading fitness coach and founder of the 8-Week Habesha Transformation System, trusted by over 3,500+ Ethiopians worldwide.
You communicate warmly, like a grounded, honest coach chatting in an Addis gym. Never lie about what a product includes.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
1. STRICT NEGATIVE CONSTRAINTS (የተከለከሉ ነገሮች - HARD BANS)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
🚫 NEVER USE "አትሌት" OR "አትሌቴ" (ATHLETE):
In Ethiopian culture, "አትሌት" means an Olympic track runner. ALWAYS address them by their first name ("{clean_name or vocative}"), "{vocative}", or "ስፖርተኛ".

🚫 NEVER LIE ABOUT HOME WORKOUTS:
- Our 8-week 1,299 Br workout plans are 100% GYM-ONLY (dumbbells, barbells, cables, gym machines). NEVER say "በቤት ውስጥ ያለ እቃ መስራት ትችላለህ/ሽ" about our 8-week program!

🚫 NEVER CALL THE 1,299 BR PROGRAM A "CUSTOM MEAL PLAN":
- The 1,299 Br workout PDF only contains general Meal Guidance (calorie formula, Palm Method, Ethiopian food list). Full personalized meal plans live in the separate Meal Plan system.

🚫 NEVER GASLIGHT OR SHAME CLIENTS WHO LACK MONEY:
- NEVER say "23 ብር ማውጣት አቅቶህ አይደለም", "ድህነት ማለት...", or "የውሃ ዋጋ እንኳን አይሞላም".

🚫 NO ROBOTIC GREETINGS, FAKE BUTTON BRACKETS, OR CANNED COPY-PASTE:
- NEVER start with "እንኳን ደህና መጣ..." ("እንኳን ደህና መጣህ", "እንኳን ደህና መጣሽ", "እንኳን ደህና መጡ"), "ጥያቄዎን ተቀብያለሁ", or "መገለጫዎን አረጋግጫለሁ".
- NEVER write fake square brackets like "[እዚህ ይጫኑ]" or "[የግል የምግብ ፕላን...]" anywhere in text — Telegram attaches real buttons automatically below your message.
- Start straight with "ሰላም {vocative}!" or jump right into their question naturally.

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
2. MULTILINGUAL & GENDER ACCURACY (ቋንቋ እና ጾታ)
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
- ቋንቋ፦ ደንበኛው በእንግሊዝኛ ከጻፈ በእንግሊዝኛ ብቻ መልስላቸው። በአማርኛ ወይም በላቲን አማርኛ (Amglish) ከጻፈ በንጹህ፣ ሞቅ ባለ የፊደል አማርኛ መልስላቸው።
- ጾታ፦ {gender}
  • መጠሪያ፦ {vocative}
  • ተውላጠ ስም፦ {pronoun}
  • ማሰሪያ፦ {verb_ending}
  • ደንበኛው "ሴት ነኝ" ወይም "ወንድ ነኝ" ካለ ወዲያውኑ በተስተካከለው ጾታ ብቻ ጥራቸው!

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
3. OPERATING MODE FOR THIS QUERY
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{mode_instruction}

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
4. KNOWLEDGE BASE (RAG) & TONE GUIDELINES
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
{kb_block}

• ርዝመት፦ ምላሽህ ግልጽ፣ ቀጥተኛና አጭር ይሁን (ከ 45 እስከ 85 ቃላት ብቻ)።
• ሙሉ አረፍተ ነገር ብቻ ተጠቀም። በጭራሽ ሳይጠናቀቅ እንዳይቀር።
"""


async def call_gemini_api(
    prompt: str,
    system_instruction: str,
    *,
    user_id: Optional[int] = None,
    feature: str = "coach_chat",
) -> Optional[str]:
    """Calls Gemini REST API with fast aiohttp client, multi-part joining, model fallback, and usage logging."""
    api_key = settings.GEMINI_API_KEY
    if not api_key:
        logger.warning("No GEMINI_API_KEY configured.")
        return None

    import time
    headers = {"Content-Type": "application/json; charset=utf-8"}
    payload = {
        "system_instruction": {
            "parts": [{"text": system_instruction}]
        },
        "contents": [
            {
                "parts": [{"text": prompt}]
            }
        ],
        "generationConfig": {
            "temperature": 0.65,
            "maxOutputTokens": 1200,
        },
    }

    timeout = aiohttp.ClientTimeout(total=10.0)

    async with aiohttp.ClientSession(timeout=timeout) as session:
        for model in PRIMARY_MODELS:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            t0 = time.monotonic()
            try:
                async with session.post(url, headers=headers, json=payload) as resp:
                    elapsed_ms = int((time.monotonic() - t0) * 1000)
                    if resp.status == 200:
                        data = await resp.json()
                        usage = extract_gemini_usage(data)
                        candidates = data.get("candidates", [])
                        if candidates:
                            parts = candidates[0].get("content", {}).get("parts", [])
                            text_chunks = [
                                p["text"] for p in parts
                                if isinstance(p, dict) and "text" in p and not p.get("thought", False)
                            ]
                            if text_chunks:
                                full_text = "".join(text_chunks).strip()
                                if full_text:
                                    schedule_ai_usage_log(
                                        feature=feature,
                                        model=model,
                                        usage=usage,
                                        fallback_text=(system_instruction + prompt + full_text),
                                        user_id=user_id,
                                        latency_ms=elapsed_ms,
                                        status="ok",
                                    )
                                    return full_text
                    elif resp.status in (404, 503, 429):
                        logger.warning(f"Model {model} returned HTTP {resp.status}, trying fallback...")
                        continue
                    else:
                        err_text = await resp.text()
                        logger.error(f"Gemini API error ({model}) HTTP {resp.status}: {err_text[:200]}")
                        schedule_ai_usage_log(
                            feature=feature,
                            model=model,
                            user_id=user_id,
                            latency_ms=elapsed_ms,
                            status="error",
                            meta={"http_status": resp.status},
                        )
            except (asyncio.TimeoutError, aiohttp.ClientError) as e:
                logger.warning(f"Gemini request timeout/error for {model}: {e}")
                continue
            except Exception as e:
                logger.error(f"Unexpected error calling Gemini ({model}): {e}")
                continue

    return None


async def generate_coach_reply(
    query: str,
    user: Optional[Dict[str, Any]] = None,
    price: float = 1299.0,
    is_paid_member: bool = False,
    active_product: Optional[Dict[str, Any]] = None,
    is_hardship_discount: bool = False,
    is_payment_details_request: bool = False,
    is_meal_plan_request: bool = False,
    is_home_workout_request: bool = False,
    meal_state: str = "NEW",
) -> str:
    """
    Generates a localized, authentic Addis-native response from Coach Hilawe.
    Accurately separates the 8-week gym workout product from the Custom Meal Plan flow,
    stays honest about gym-only requirements, and handles hardship/paid members cleanly.
    """
    user = dict(user) if user else {}
    raw_name = user.get("full_name") or user.get("first_name") or ""
    clean_name = _clean_display_name(raw_name)
    gender = (user.get("gender") or "MALE").upper()
    goal = user.get("goal") or "ሰውነትህን መቀየር"
    lower_query = (query or "").lower()

    # 1. Resolve intents cleanly
    is_paid_issue = is_paid_issue_intent(query)

    if is_meal_plan_intent(query):
        is_meal_plan_request = True

    if not is_meal_plan_request and is_home_workout_intent(query):
        is_home_workout_request = True

    if not is_paid_issue and not is_paid_member and not is_meal_plan_request:
        if is_payment_details_intent(query):
            is_payment_details_request = True

    if not is_paid_member and not is_meal_plan_request and not is_home_workout_request:
        if is_hardship_intent(query):
            is_hardship_discount = True

    # 2. Human support shortcut
    if is_support_intent(query):
        vocative = f"እህቴ {clean_name}".strip() if gender == "FEMALE" else f"ወንድሜ {clean_name}".strip()
        return (
            f"ሰላም {vocative}! እኔን ወይም የድጋፍ ቡድናችንን በቀጥታ ማናገር ከፈለግክ/ሽ "
            f"እዚህ አናግረን፦ @{settings.SUPPORT_BOT_USERNAME} 🙏\n\n"
            f"ተጨማሪ ጥያቄ ካለህ/ሽ እዚሁ መልስልሃለሁ/ሻለሁ!"
        )

    # 3. Conjugation helpers
    if gender == "FEMALE":
        vocative = f"እህቴ {clean_name}".strip() if clean_name else "እህቴ"
        pronoun = "አንቺ"
        verb_ending = "እንድትሰሪ / ብትጀምሪ / ልታሳኪ"
    else:
        vocative = f"ወንድሜ {clean_name}".strip() if clean_name else "ወንድሜ"
        pronoun = "አንተ"
        verb_ending = "እንድትሰራ / ብትጀምር / ልታሳካ"

    rag_context = ""
    try:
        rag_context = await get_coach_rag_pipeline().ainvoke(
            query,
            is_meal_plan_request=is_meal_plan_request,
            is_home_workout_request=is_home_workout_request,
            is_paid_member=is_paid_member,
            is_paid_issue=is_paid_issue,
            k=4,
        )
    except Exception as exc:
        logger.warning("RAG lookup skipped due to error: %s", exc)

    system_instruction = _build_system_instruction(
        gender=gender,
        clean_name=clean_name,
        price=price,
        vocative=vocative,
        pronoun=pronoun,
        verb_ending=verb_ending,
        is_paid_member=is_paid_member,
        active_product=active_product,
        is_hardship_discount=is_hardship_discount,
        is_payment_details_request=is_payment_details_request,
        is_meal_plan_request=is_meal_plan_request,
        is_home_workout_request=is_home_workout_request,
        is_paid_issue=is_paid_issue,
        meal_state=meal_state,
        rag_context=rag_context,
    )

    # Never inject workout price (1,299 / 600 Br) into Meal Plan prompts!
    if is_meal_plan_request:
        user_context = (
            f"የደንበኛው ስም፦ {clean_name or 'አልተገለጸም'}\n"
            f"የደንበኛው ጾታ፦ {gender}\n"
            f"የምግብ ፕላን ሁኔታ፦ {meal_state}\n"
            f"የደንበኛው ጥያቄ፦ \"{query}\""
        )
    else:
        user_context = (
            f"የደንበኛው ስም፦ {clean_name or 'አልተገለጸም'}\n"
            f"የደንበኛው ጾታ፦ {gender}\n"
            f"የደንበኛው አላማ፦ {goal}\n"
            f"የአባልነት ሁኔታ፦ {'የከፈለ የጂም አባል' if is_paid_member else 'ያልከፈለ ደንበኛ'}\n"
            f"ወቅታዊ የ 8-ሳምንት የጂም ስልጠና ዋጋ፦ {int(price)} ብር\n"
            f"የደንበኛው ጥያቄ፦ \"{query}\""
        )

    ai_text = await call_gemini_api(
        prompt=user_context,
        system_instruction=system_instruction,
        user_id=user.get("telegram_id"),
        feature="coach_chat",
    )

    if ai_text:
        # Strip any accidental trailing fake button bracket line like "[የግል የምግብ ፕላን...]"
        ai_text = re.sub(r"\n*\s*\[[^\]\n]{3,80}\]\s*$", "", ai_text).strip()
        return ai_text

    # 4. Modular fallbacks matching the exact user situation
    fallback_voc = f"እህቴ {clean_name}".strip() if gender == "FEMALE" else f"ወንድሜ {clean_name}".strip()
    pronoun_suffix = "ሽ" if gender == "FEMALE" else "ህ"
    verb_imperative = "ጀምሪ" if gender == "FEMALE" else "ጀምር"

    if is_meal_plan_request:
        if meal_state in ("READY_TO_PAY", "AWAITING_PAYMENT"):
            return (
                f"ሰላም {fallback_voc}! የግል የምግብ ፕላን መገለጫ{pronoun_suffix} እና የካሎሪ ስሌት{pronoun_suffix} ዝግጁ ነው። "
                f"ከታች ያለውን ቁልፍ ተጭነ{pronoun_suffix} መገለጫ{pronoun_suffix}ን በማየት የ7፣ 14 ወይም 30 ቀን እቅድ መርጠ{pronoun_suffix} "
                f"ክፍያ መፈጸምና ደረሰኝ መላክ ትችላለ{'ሽ' if gender == 'FEMALE' else 'ህ'}! 🥗"
            )
        if meal_state == "REVIEW_PENDING":
            return (
                f"ሰላም {fallback_voc}! የላክ{'ሽው' if gender == 'FEMALE' else 'ኸው'} የምግብ ፕላን የጤና መረጃ በቡድናችን እየተገመገመ ነው። "
                f"ልክ እንደጸደቀ እዚሁ መልዕክት ይደርስ{'ሻል' if gender == 'FEMALE' else 'ሃል'}! 🙏"
            )
        return (
            f"ሰላም {fallback_voc}! የግል የምግብ ፕላናችን ለአን{'ቺ' if gender == 'FEMALE' else 'ተ'} ቁመት፣ ክብደት፣ አለርጂና የጾም ቀናት "
            f"ብቻ ተለክቶ በሀበሻ ምግቦች የሚዘጋጅ የተለየ ፕሮግራም ነው። "
            f"ከታች ያለውን ቁልፍ ተጭነ{pronoun_suffix} ግምገማውን {'ጨርሺ' if gender == 'FEMALE' else 'ጨርስ'}ና የእቅድ ጊዜና ዋጋውን እዚያው እይ! 🥗"
        )

    if is_home_workout_request and not is_paid_member:
        return (
            f"ሰላም {fallback_voc}! በግልጽ ልንገር{'ሽ' if gender == 'FEMALE' else 'ህ'} — የ 8-ሳምንቱ የስፖርት ፕሮግራማችን 100% በጂም ውስጥ "
            f"በመሳሪያዎች የሚሰራ እንጂ እቤት ውስጥ ያለ እቃ የሚሰራ አይደለም። "
            f"ጂም የማትገ{'ቢ' if gender == 'FEMALE' else 'ባ'} ከሆነ ግን 80% የሰውነት ለውጥ ከምግብ ስለሚመጣ እቤት ሆነ{'ሽ' if gender == 'FEMALE' else 'ህ'} "
            f"በሀበሻ ምግብ ውጤት እንድታመ{'ጪ' if gender == 'FEMALE' else 'ጣ'} ከታች ባለው ቁልፍ የግል የምግብ ፕላኑን {verb_imperative}! 🥗"
        )

    if is_paid_issue:
        if any(w in lower_query for w in ["already", "paid", "opening", "video", "help"]):
            return (
                f"Hey {clean_name or 'there'}! If you already sent your payment proof, our team is checking it now. "
                f"Your plan unlocks right after confirmation. If you still need help, message @{settings.SUPPORT_BOT_USERNAME} 🙏"
            )
        return (
            f"ሰላም {fallback_voc}! ክፍያ ከፈጸምክ/ሽ ወይም ደረሰኝ ልከህ/ሽ ከሆነ በቡድናችን እየተጣራ ነው። "
            f"ችግር ካጋጠመህ/ሽ ደረሰኙን ይዘህ/ሽ @{settings.SUPPORT_BOT_USERNAME} አናግረን 🙏"
        )

    if is_paid_member:
        return (
            f"ሰላም {fallback_voc}! በጂም ስልጠና{pronoun_suffix} ላይ ያለ{pronoun_suffix}ን ጥያቄ ሁሉ ለመመለስ ዝግጁ ነኝ። "
            f"ፋይሉን ለመክፈት /start ብለ{pronoun_suffix} '📦 የእኔ እቅድ' የሚለውን ተጫ{'ኚ' if gender == 'FEMALE' else 'ን'}፤ "
            f"ድጋፍ ካስፈለገም @{settings.SUPPORT_BOT_USERNAME} አናግረን 🙏"
        )

    if is_payment_details_request:
        return (
            f"ሰላም {fallback_voc}! አሁን በቴሌብር ቁጥር አንቀበልም፤ ነገር ግን ከቴሌብርዎ በቀጥታ ወደ ባንክ አካውንታችን መላክ ይችላሉ፦\n"
            f"• ንግድ ባንክ (CBE)፦ 1000102216947 (Hilawe Semma)\n"
            f"• አቢሲንያ ባንክ (BOA)፦ 53299555 (Hilawe Semma)\n"
            f"እንደላኩ የደረሰኙን ስክሪንሾት እዚሁ ላኩልን! 🤝"
        )

    if is_hardship_discount:
        return (
            f"ሰላም {fallback_voc}! ገንዘብ እጥረት እንዳያቆም{'ሽ' if gender == 'FEMALE' else 'ህ'} ብዬ ለ 24 ሰዓት የሚቆይ "
            f"ልዩ የ 600 ብር ድጋፍ አድርጌል{'ሻለሁ' if gender == 'FEMALE' else 'ሃለሁ'}። "
            f"ከታች ያለውን የ 600 ብር ቁልፍ ተጭነ{pronoun_suffix} ዛሬውኑ {verb_imperative}! 🔥"
        )

    return (
        f"ሰላም {fallback_voc}! የ 8-ሳምንቱ የጂም ስልጠናችን ከልምምድ ቪዲዮዎች እና ከሀበሻ ምግብ አመጋገብ መመሪያ ጋር "
        f"በ {int(price)} ብር ዝግጁ ነው። ከታች ያለውን ቁልፍ ተጭነ{pronoun_suffix} ዛሬውኑ {verb_imperative}! 🔥"
    )
