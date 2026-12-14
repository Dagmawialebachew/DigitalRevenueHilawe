import asyncio
import logging
from datetime import date, datetime, timedelta, timezone
from aiogram import Router, F, types, Bot
from aiogram.filters import Command
from database.db import Database
from config import settings

logger = logging.getLogger(__name__)
router = Router(name="daily_missions")

# Addis Ababa is permanently UTC+3
ADDIS_TZ = timezone(timedelta(hours=3))

# Monday anchor for automatic 4-week rotation (Dec 14, 2026 = Week 1 Monday)
ROTATION_ANCHOR_MONDAY = date(2026, 12, 14)

# ─────────────────────────────────────────
# 4-WEEK ROTATING MISSIONS (28 UNIQUE MISSIONS IN AMHARIC)
# Week 1..4 automatically rotate by Addis Ababa date every Monday.
# ─────────────────────────────────────────
WEEK_1_MISSIONS = {
    0: {  # Monday
        "text": (
            "⚡️ <b>ሚሽን ሰኞ (ሳምንት 1) — የሳምንቱ ሞመንተም (Set The Tone!)</b>\n\n"
            "አዲሱን ሳምንት በከፍተኛ ጉልበት እንጀምራለን! ዛሬ ምንም አይነት ምክንያት አይሰራም።\n\n"
            "💧 <b>ለሁላችሁም (Habit Stack)፦</b> ዛሬ ጠዋት እንደነቁ 2 ትላልቅ ብርጭቆ ውሃ መጠጣት + በቀኑ ውስጥ ቢያንስ 3.5 ሊትር ውሃ መሙላት።\n"
            "🥗 <b>ለFat Loss ቡድን፦</b> ዛሬ ከምሽቱ 1:00 ሰዓት በኋላ ምንም አይነት የካርቦሃይድሬት (ዳቦ፣ እንጀራ፣ ሩዝ) ምግብ አለመንካት።\n"
            "🥩 <b>ለMuscle Gain ቡድን፦</b> ዛሬ በየምግባችሁ ላይ ቢያንስ 2 እንቁላል ወይም አኩሪ አተር/ምስር ማካተት።\n\n"
            "👇 <b>ተልዕኮውን የጀመራችሁ ወይም የጨረሳችሁ፦</b> አሁኑኑ <b>'ዝግጁ'</b> ወይም <b>'Done'</b> ብላችሁ ሪፕላይ በማድረግ የመጀመሪያውን ነጥብ አስመዝግቡ!"
        )
    },
    1: {  # Tuesday
        "text": (
            "🔥 <b>ሚሽን ማክሰኞ (ሳምንት 1) — የ12,000 እርምጃ ፈተና (Step Boss!)</b>\n\n"
            "ትናንት የጀመርነውን የትጋት ጉልበት ዛሬ በእጥፍ እንጨምረዋለን።\n\n"
            "🚶‍♂️ <b>የዛሬው ዋና ፈተና፦</b> ዛሬ ደረጃውን ከፍ አድርገነዋል! ቢያንስ <b>12,000 እርምጃዎች (12k steps)</b> መራመድ ወይም ለ35 ደቂቃ ያህል ሳያቋርጡ ፈጣን የእግር ጉዞ ማድረግ።\n\n"
            "💡 <i>ምክር፦ ስራ ቦታም ሆናችሁ ታክሲ/መኪና ከምትጠብቁ ጥቂት ርቀት በእግርችሁ ተራመዱ!</i>\n\n"
            "👇 <b>ለማረጋገጥ፦</b> የእግር ጉዞችሁን ስታጠናቅቁ ወይም የPedometer ስክሪንሾት በማያያዝ <b>'ዝግጁ'</b> ብላችሁ ይመልሱ!"
        )
    },
    2: {  # Wednesday
        "text": (
            "🎥 <b>ሚሽን ረቡዕ (ሳምንት 1) — የLive Meeting እና የቤት ውስጥ ስፖርት!</b>\n\n"
            "ዛሬ ልዩ ረቡዕ ነው! ማታ ከኮች ሂላዌ ጋር በይፋዊ <b>Live Meeting</b> ላይ እንገናኛለን።\n\n"
            "🏋️‍♂️ <b>የዛሬው የቤት ውስጥ ወርካውት (4 ዙር)፦</b>\n"
            "▪️ 20 Squats\n"
            "▪️ 15 Push-ups (ጉልበት መሬት ላይ አድርጎ መስራት ይቻላል)\n"
            "▪️ 40 ሰከንድ Plank holding\n\n"
            "🚨 <b>ጥያቄና መልስ፦</b> ማታ በLive Session ላይ Coach Hilawe እንዲመልስላችሁ የምትፈልጉትን ጥያቄ <b>Q&A Desk</b> topic ላይ አስቀምጡ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ስፖርቱን ሰርታችሁ ስትጨርሱ <b>'ዝግጁ'</b> ብላችሁ ፃፉ!"
        )
    },
    3: {  # Thursday
        "text": (
            "🥩 <b>ሚሽን ሐሙስ (ሳምንት 1) — የሀበሻ ፕሮቲን ፈተና (Habesha Fuel)</b>\n\n"
            "ውድ የውጭ ምግቦችን ሳንገዛ በቤታችን ባለው የሀበሻ ምግብ ሰውነታችንን እንገነባለን!\n\n"
            "🍽 <b>የዛሬው ተልዕኮ፦</b> ዛሬ በወሰዳችሁት ዋና ምግብ ላይ ከፍተኛ ፕሮቲን ያለው የሀገራችንን ምግብ (ዶሮ፣ ስጋ፣ እንቁላል፣ አተር/ምስር ወጥ) መመገብ እና ከምሽቱ 2:30 በኋላ ምንም አለመብላት።\n\n"
            "🚫 <b>የሚከለከል፦</b> ዛሬ ምንም አይነት የታሸጉ ምግቦች፣ ቺፕሶች ወይም ለስላሳ መጠጦች አይፈቀዱም።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ይህንን የምግብ ስነ-ስርዓት የጠበቃችሁ አሁኑኑ <b>'ዝግጁ'</b> ብላችሁ አስመዝግቡ!"
        )
    },
    4: {  # Friday
        "text": (
            "🛡 <b>ሚሽን አርብ (ሳምንት 1) — የጽናት እና የኮር (Abs/Core) ቀን!</b>\n\n"
            "ሳምንቱ ሊጠናቀቅ ሲል ዘና ማለት የለም፤ ጠንካሮች የሚያወጡት በፈተና ወቅት ነው!\n\n"
            "🔥 <b>የዛሬው የሆድና ቦርጭ ማጥፊያ ስፖርት (3 ዙር)፦</b>\n"
            "▪️ 25 Mountain Climbers\n"
            "▪️ 20 Leg Raises\n"
            "▪️ 40 ሰከንድ Wall Sit (ግድግዳ ላይ መደገፍ)\n\n"
            "👇 <b>ለማረጋገጥ፦</b> እያንዳንዱን እንቅስቃሴ አጠናቃችሁ ስትጨርሱ ለዚህ መልዕክት <b>'ዝግጁ'</b> ብላችሁ ሪፕላይ ያድርጉ!"
        )
    },
    5: {  # Saturday
        "text": (
            "📸 <b>ሚሽን ቅዳሜ (ሳምንት 1) — የጤናማ ማዕድ ፎቶ (Show Your Plate!)</b>\n\n"
            "ቅዳሜና እሁድ የብዙዎች የመሰነፍ ቀን ነው—ለእኛ ግን የልዩነት ቀን ነው!\n\n"
            "🥗 <b>የዛሬው የፎቶ ተልዕኮ፦</b> ዛሬ ለቁርስ፣ ለምሳ ወይም ለራት የተመገባችሁትን ጤናማ እና ንጹህ የሀበሻ ምግብ ፎቶ አንስታችሁ እዚህ ግሩፕ ላይ ላኩ።\n\n"
            "💬 <i>የሌሎችን ማዕድ በማየት አዳዲስ ጤናማ የምግብ ሀሳቦችን እንወስዳለን!</i>\n\n"
            "👇 <b>ለማረጋገጥ፦</b> የምግባችሁን ፎቶ ስትልኩ የዛሬው ሚሽናችሁ በራስ-ሰር ይጸድቃል! 📸🔥"
        )
    },
    6: {  # Sunday
        "text": (
            "📊 <b>ሚሽን እሁድ (ሳምንት 1) — የሳምንቱ ግምገማ እና የጀግኖች ሰንጠረዥ!</b>\n\n"
            "ያለፈውን 6 ቀን ልፋታችሁን የምታዩበት እና ለቀጣዩ ሳምንት ኃይል የምትሰበስቡበት ቀን ነው።\n\n"
            "📝 <b>የዛሬው ተግባር፦</b> በዚህ ሳምንት ያሳካችሁትን ትልቅ ስኬት ወይም የቀነሳችሁትን ቦርጭ/ክብደት በ1 መስመር ኮሜንት ላይ ጻፉልን።\n\n"
            "🚨 <b>ከምሽቱ 3:00 ሰዓት ላይ፦</b> በዚህ ሳምንት 7ቱንም ቀን ሳይዛነፉ ያጠናቀቁ የሳምንቱ <b>TOP 10 ጀግኖች (Leaderboard)</b> ይፋ ይሆናል!\n\n"
            "👇 <b>ለማረጋገጥ፦</b> የሳምንቱን ጉዞአችሁን ገምግማችሁ ካጠናቀቃችሁ <b>'ዝግጁ'</b> በሉ!"
        )
    },
}

WEEK_2_MISSIONS = {
    0: {  # Monday
        "text": (
            "⚡️ <b>ሚሽን ሰኞ (ሳምንት 2) — ንጹህ ጅማሬ (Zero Sugar Kickoff)</b>\n\n"
            "ወደ ሳምንት 2 ገብተናል! አሁን ሰውነትዎ ስርዓት እየለመደ ስለሆነ ዛሬ ፍጥነቱን እንጨምራለን።\n\n"
            "💧 <b>ለሁላችሁም፦</b> ዛሬ ሙሉ ቀን <b>0 ስኳር / 0 ለስላሳ መጠጥ</b> (ቡናና ሻይ ያለ ስኳር ወይም ንጹህ ውሃ ብቻ) + ቢያንስ 3.5 ሊትር ውሃ!\n"
            "🏃‍♂️ <b>ለጠዋት ንቃት፦</b> ከመውጣትዎ በፊት የ10 ደቂቃ የመለጠጥ (Mobility Stretch) እንቅስቃሴ።\n\n"
            "👇 <b>ተልዕኮውን የጀመራችሁ፦</b> አሁኑኑ <b>'ዝግጁ'</b> ወይም <b>'Done'</b> ብላችሁ ሪፕላይ አድርጉ!"
        )
    },
    1: {  # Tuesday
        "text": (
            "🔥 <b>ሚሽን ማክሰኞ (ሳምንት 2) — የ13,000 እርምጃ ፈተና (Level Up!)</b>\n\n"
            "ያለፈው ሳምንት 12,000 ነበር — ዛሬ 1,000 እርምጃ ከፍ አድርገነዋል!\n\n"
            "🚶‍♂️ <b>የዛሬው ዋና ተልዕኮ፦</b> ቢያንስ <b>13,000 እርምጃዎች</b> መራመድ ወይም ለ40 ደቂቃ ፈጣን የእግር ጉዞ (Brisk Walk) ማድረግ።\n\n"
            "💡 <i>ምክር፦ ስልክ ስታወሩ ተቀምጣችሁ ሳይሆን እየተራመዳችሁ አውሩ!</i>\n\n"
            "👇 <b>ለማረጋገጥ፦</b> የእግር ጉዞውን እንደጨረሱ <b>'ዝግጁ'</b> ብለው ይመልሱ!"
        )
    },
    2: {  # Wednesday
        "text": (
            "🎥 <b>ሚሽን ረቡዕ (ሳምንት 2) — የLive Meeting እና የሙሉ ሰውነት ወርካውት!</b>\n\n"
            "ዛሬ ማታ ከኮች ሂላዌ ጋር በLive Session እንገናኛለን — ከዚያ በፊት ግን ሰውነታችንን እናሞቅ!\n\n"
            "🏋️‍♂️ <b>የዛሬው የቤት ውስጥ ወርካውት (4 ዙር)፦</b>\n"
            "▪️ 20 Reverse Lunges (በእያንዳንዱ እግር 10)\n"
            "▪️ 15 Incline or Knee Push-ups\n"
            "▪️ 45 ሰከንድ Plank holding\n\n"
            "🚨 <b>ጥያቄና መልስ፦</b> ጥያቄዎቻችሁን <b>Q&A Desk</b> topic ላይ መጻፍ አትርሱ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> 4ቱንም ዙር ሲጨርሱ <b>'ዝግጁ'</b> ብለው ይፃፉ!"
        )
    },
    3: {  # Thursday
        "text": (
            "🥩 <b>ሚሽን ሐሙስ (ሳምንት 2) — የፕሮቲን ሚዛን እና የምሽት ገደብ!</b>\n\n"
            "ትልቁ ለውጥ የሚመጣው ማታ ከመተኛታችን በፊት የምንበላውን ስንቆጣጠር ነው።\n\n"
            "🍽 <b>የዛሬው ተልዕኮ፦</b> እያንዳንዱ ዋና ምግብዎ ላይ ንጹህ ፕሮቲን (እንቁላል፣ ስጋ፣ ዶሮ፣ አሳ፣ ወይም ሽሮ/ምስር ከአትክልት ጋር) ይጨምሩ እና ከመተኛትዎ <b>3 ሰዓት በፊት</b> ምግብ ያቁሙ።\n\n"
            "🚫 <b>የሚከለከል፦</b> ዘግይቶ የሚበላ ዳቦ፣ ብስኩት ወይም ጣፋጭ ነገር።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ዛሬ ይህንን ስርዓት የጠበቃችሁ <b>'ዝግጁ'</b> በሉ!"
        )
    },
    4: {  # Friday
        "text": (
            "🛡 <b>ሚሽን አርብ (ሳምንት 2) — የኮር እና የላብ ቀን (Sweat Finisher!)</b>\n\n"
            "አርብ የሰነፎች እረፍት ሳይሆን የሻምፒዮኖች ማጠናከሪያ ነው!\n\n"
            "🔥 <b>የዛሬው ስፖርት (3 ዙር)፦</b>\n"
            "▪️ 30 Jumping Jacks\n"
            "▪️ 20 Bicycle Crunches\n"
            "▪️ 45 ሰከንድ Plank\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ላባችሁን አውጥታችሁ ስትጨርሱ <b>'ዝግጁ'</b> ብላችሁ ሪፕላይ አድርጉ!"
        )
    },
    5: {  # Saturday
        "text": (
            "📸 <b>ሚሽን ቅዳሜ (ሳምንት 2) — የቅዳሜ ማዕድ ፎቶ (Plate Check!)</b>\n\n"
            "ቅዳሜ ሲመጣ ብዙ ሰው አመጋገቡን ያበላሻል — እኛ ግን በማስረጃ እንቀጥላለን!\n\n"
            "🥗 <b>የዛሬው ተልዕኮ፦</b> ዛሬ የበሉትን ጤናማ የሀበሻ ምግብ ፎቶ አንስተው እዚህ ይላኩ (አትክልትና ፕሮቲን የበዛበት)።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ፎቶውን ሲልኩ የዛሬው ሚሽን ወዲያውኑ ይመዘገባል! 📸🔥"
        )
    },
    6: {  # Sunday
        "text": (
            "📊 <b>ሚሽን እሁድ (ሳምንት 2) — የሳምንቱ ግምገማ እና የጀግኖች ሰንጠረዥ!</b>\n\n"
            "ሁለተኛውን ሳምንት በስኬት አጠናቅቀናል! አሁን የሳምንቱን ውጤት የምንመዝንበት ሰዓት ነው።\n\n"
            "📝 <b>የዛሬው ተግባር፦</b> በዚህ ሳምንት የተሰማዎትን የጉልበት፣ የእንቅልፍ ወይም የሰውነት ለውጥ በ1 መስመር ይጻፉ።\n\n"
            "🚨 <b>ከምሽቱ 3:00 ሰዓት ላይ፦</b> የሳምንቱ <b>TOP 10 ጀግኖች (Leaderboard)</b> ይፋ ይሆናል!\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ግምገማውን ሲጨርሱ <b>'ዝግጁ'</b> ብለው ይመልሱ!"
        )
    },
}

WEEK_3_MISSIONS = {
    0: {  # Monday
        "text": (
            "⚡️ <b>ሚሽን ሰኞ (ሳምንት 3) — የአእምሮና የሰውነት ትኩረት (Focus Monday!)</b>\n\n"
            "ሳምንት 3 ላይ ደርሰናል — አሁን ልማዱ ወደ ማንነት የሚቀየርበት ሳምንት ነው!\n\n"
            "☀️ <b>የጠዋት ተልዕኮ፦</b> ከእንቅልፍ ሲነቁ 15 ደቂቃ ያህል ስልክ ሳይነኩ 2 ብርጭቆ ውሃ + ቀላል እንቅስቃሴ፣ ከዚያም በፕሮቲን የበለጸገ ቁርስ።\n"
            "💧 <b>የቀኑ ግብ፦</b> ቢያንስ 3.5 – 4 ሊትር ውሃ መጠጣት።\n\n"
            "👇 <b>ተልዕኮውን የጀመራችሁ፦</b> አሁኑኑ <b>'ዝግጁ'</b> ብላችሁ አስመዝግቡ!"
        )
    },
    1: {  # Tuesday
        "text": (
            "🔥 <b>ሚሽን ማክሰኞ (ሳምንት 3) — የ14,000 እርምጃ እና የደረጃ ፈተና!</b>\n\n"
            "ሰውነትዎ እየጠነከረ ስለሆነ ዛሬ ካሎሪ ማቃጠሉን ከፍ እናደርገዋለን።\n\n"
            "🚶‍♂️ <b>የዛሬው ተልዕኮ፦</b> ቢያንስ <b>14,000 እርምጃዎች</b> መራመድ (ወይም 45 ደቂቃ ፈጣን ጉዞ) + ሊፍት ከመጠቀም በደረጃ መውጣት!\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ግቡን ሲመቱ <b>'ዝግጁ'</b> ብለው ይመልሱ!"
        )
    },
    2: {  # Wednesday
        "text": (
            "🎥 <b>ሚሽን ረቡዕ (ሳምንት 3) — የLive Meeting እና የጥንካሬ ሰርኪውት!</b>\n\n"
            "ዛሬ ማታ በLive Session እንገናኛለን — የዛሬው ስፖርት ጡንቻና ጽናትን አንድ ላይ ይገነባል!\n\n"
            "🏋️‍♂️ <b>የዛሬው የቤት ውስጥ ወርካውት (4 ዙር)፦</b>\n"
            "▪️ 25 Squats (ዝቅ ብሎ በጥራት)\n"
            "▪️ 15 Push-ups\n"
            "▪️ 30 ሰከንድ Hollow Hold / Plank\n\n"
            "🚨 <b>ጥያቄና መልስ፦</b> የመጋለጫ ጥያቄዎችን <b>Q&A Desk</b> topic ላይ ያስቀምጡ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ስፖርቱን ሲያጠናቅቁ <b>'ዝግጁ'</b> ብለው ይፃፉ!"
        )
    },
    3: {  # Thursday
        "text": (
            "🥩 <b>ሚሽን ሐሙስ (ሳምንት 3) — የጎመን፣ የፋይበር እና የንጹህ ምግብ ቀን!</b>\n\n"
            "ሆድ እንዳይነፋና ስብ በፍጥነት እንዲቀንስ ፋይበርና ፕሮቲን አንድ ላይ መሄድ አለባቸው።\n\n"
            "🥗 <b>የዛሬው ተልዕኮ፦</b> ከምሳና ከራት ጋር ቢያንስ ግማሽ ሳህን አትክልት (ጎመን፣ ሰላጣ፣ ቲማቲም፣ ካሮት) + ፕሮቲን መውሰድ፣ እንዲሁም ከምሽቱ 1:30 በኋላ ከባድ ካርቦሃይድሬት አለመመገብ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ዛሬ ይህንን ያሳካችሁ <b>'ዝግጁ'</b> በሉ!"
        )
    },
    4: {  # Friday
        "text": (
            "🛡 <b>ሚሽን አርብ (ሳምንት 3) — የቦርጭ ማጥፊያና የቁጥጥር ቀን!</b>\n\n"
            "ዛሬ የመጨረሻውን የሳምንቱን ላብ በጽናት እናወጣለን!\n\n"
            "🔥 <b>የዛሬው ስፖርት (3 ዙር)፦</b>\n"
            "▪️ 20 Glute Bridges\n"
            "▪️ 24 Slow Mountain Climbers\n"
            "▪️ 50 ሰከንድ Wall Sit\n\n"
            "👇 <b>ለማረጋገጥ፦</b> 3ቱንም ዙር ሲጨርሱ <b>'ዝግጁ'</b> ብለው ሪፕላይ ያድርጉ!"
        )
    },
    5: {  # Saturday
        "text": (
            "📸 <b>ሚሽን ቅዳሜ (ሳምንት 3) — የሳምንቱ Meal Prep / የማዕድ ፎቶ!</b>\n\n"
            "ጤናማ ኑሮ ቅዳሜን ሲቆጣጠሩ ነው የሚጀምረው!\n\n"
            "🥗 <b>የዛሬው ተልዕኮ፦</b> ለሳምንቱ ያዘጋጁትን ወይም ዛሬ የበሉትን ጤናማ ምግብ ፎቶ እዚህ ግሩፕ ላይ ያጋሩ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ፎቶው ሲላክ የዛሬው ሚሽን በራስ-ሰር ይጸድቃል! 📸🔥"
        )
    },
    6: {  # Sunday
        "text": (
            "📊 <b>ሚሽን እሁድ (ሳምንት 3) — የሳምንቱ ግምገማ እና የጀግኖች ሰንጠረዥ!</b>\n\n"
            "3 ሳምንት ሙሉ የቆዩ ሰዎች ውጤታቸው በመስታወትና በልብስ መታየት ይጀምራል!\n\n"
            "📝 <b>የዛሬው ተግባር፦</b> በዚህ ሳምንት በልብስዎ፣ በክብደትዎ ወይም በጥንካሬዎ ላይ ያዩትን 1 ለውጥ ያጋሩ።\n\n"
            "🚨 <b>ከምሽቱ 3:00 ሰዓት ላይ፦</b> የሳምንቱ <b>TOP 10 ጀግኖች (Leaderboard)</b> ይለቀቃል!\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ግምገማውን ሲጨርሱ <b>'ዝግጁ'</b> በሉ!"
        )
    },
}

WEEK_4_MISSIONS = {
    0: {  # Monday
        "text": (
            "⚡️ <b>ሚሽን ሰኞ (ሳምንት 4) — የመጨረሻው ሳምንት ኃይል (Peak Week!)</b>\n\n"
            "ወደ 4ኛው ሳምንት ገብተናል! ባለፉት 3 ሳምንታት የገነባነውን ልማድ ዛሬ ከፍተኛ ደረጃ እናደርሰዋለን።\n\n"
            "💧 <b>ለሁላችሁም፦</b> 4 ሊትር ውሃ + 15 ደቂቃ የጠዋት ብርሃን እና ንጹህ መራመድ + 0 Cheat Snacks!\n\n"
            "👇 <b>ተልዕኮውን የጀመራችሁ፦</b> አሁኑኑ <b>'ዝግጁ'</b> ብላችሁ ሳምንቱን ክፈቱ!"
        )
    },
    1: {  # Tuesday
        "text": (
            "🔥 <b>ሚሽን ማክሰኞ (ሳምንት 4) — የ15,000 እርምጃ ሻምፒዮን ፈተና!</b>\n\n"
            "የ4 ሳምንቱ ከፍተኛ የእርምጃ ፈተና ዛሬ ነው — ራስዎን ያስገርሙ!\n\n"
            "🚶‍♂️ <b>የዛሬው ዋና ተልዕኮ፦</b> ቢያንስ <b>15,000 እርምጃዎች</b> መራመድ (ወይም 50 ደቂቃ ፈጣን ጉዞ / ቀላል ሩጫ)።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ፈተናውን ሲያሸንፉ <b>'ዝግጁ'</b> ብለው ይመልሱ!"
        )
    },
    2: {  # Wednesday
        "text": (
            "🎥 <b>ሚሽን ረቡዕ (ሳምንት 4) — የLive Meeting እና የሻምፒዮን ወርካውት!</b>\n\n"
            "ዛሬ ማታ በLive Session ከኮች ሂላዌ ጋር የወሩን ማጠቃለያ እና የቀጣይ ደረጃ ምክር እንወስዳለን!\n\n"
            "🏋️‍♂️ <b>የዛሬው የቤት ውስጥ ወርካውት (4 ዙር)፦</b>\n"
            "▪️ 20 Jump Squats (ወይም ፈጣን Air Squats)\n"
            "▪️ 15 Push-ups\n"
            "▪️ 45 ሰከንድ Plank\n\n"
            "🚨 <b>ጥያቄና መልስ፦</b> ጥያቄዎቻችሁን <b>Q&A Desk</b> topic ላይ አስቀምጡ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ወርካውቱን ሲጨርሱ <b>'ዝግጁ'</b> ብለው ይፃፉ!"
        )
    },
    3: {  # Thursday
        "text": (
            "🥩 <b>ሚሽን ሐሙስ (ሳምንት 4) — የሳህን ቁጥጥር (Clean Habesha Plate!)</b>\n\n"
            "እንጀራንና ዳቦን መተው ሳይሆን መጠኑን መግዛት ነው ሚስጥሩ!\n\n"
            "🍽 <b>የዛሬው ተልዕኮ፦</b> ዛሬ ፕሮቲንንና አትክልትን በቅድሚያ መብላት፣ እንጀራን በ1 መጠን መገደብ፣ እና የታሸጉ መጠጦችን ሙሉ በሙሉ ማቆም።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ዛሬ ይህንን ያሳካችሁ <b>'ዝግጁ'</b> በሉ!"
        )
    },
    4: {  # Friday
        "text": (
            "🛡 <b>ሚሽን አርብ (ሳምንት 4) — የማይበገር ኮር (Unbreakable Core!)</b>\n\n"
            "የ4ኛው ሳምንት አርብ — ዛሬ 100% ትጋት እናሳያለን!\n\n"
            "🔥 <b>የዛሬው ስፖርት (3 ዙር)፦</b>\n"
            "▪️ 30 Flutter Kicks\n"
            "▪️ 20 Plank Shoulder Taps\n"
            "▪️ 60 ሰከንድ Plank Holding\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ስፖርቱን ሲያጠናቅቁ <b>'ዝግጁ'</b> ብለው ሪፕላይ አድርጉ!"
        )
    },
    5: {  # Saturday
        "text": (
            "📸 <b>ሚሽን ቅዳሜ (ሳምንት 4) — የወሩ ማጠቃለያ ጤናማ ማዕድ ፎቶ!</b>\n\n"
            "በዚህ 4 ሳምንት ውስጥ አመጋገብዎ ምን ያህል እንደተለወጠ በፎቶ ያሳዩን!\n\n"
            "🥗 <b>የዛሬው ተልዕኮ፦</b> ዛሬ የበሉትን ጤናማ ምግብ ፎቶ አንስተው እዚህ ግሩፕ ላይ ያጋሩ።\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ፎቶው ሲላክ የዛሬው ሚሽን ወዲያውኑ ይመዘገባል! 📸🏆"
        )
    },
    6: {  # Sunday
        "text": (
            "🏆 <b>ሚሽን እሁድ (ሳምንት 4) — የ4 ሳምንቱ ትልቅ ግምገማ እና የጀግኖች ሰንጠረዥ!</b>\n\n"
            "አንድ ሙሉ ወር (4 ሳምንታት) በጽናት ተጉዘናል! ራስዎን ያመስግኑ።\n\n"
            "📝 <b>የዛሬው ተግባር፦</b> ባለፉት 4 ሳምንታት ያመጡትን ትልቅ ለውጥ (ክብደት፣ ቅርጽ ወይም ልማድ) በ1–2 መስመር ይጻፉ።\n\n"
            "🚨 <b>ከምሽቱ 3:00 ሰዓት ላይ፦</b> የሳምንቱ <b>TOP 10 ጀግኖች (Leaderboard)</b> ይፋ ይሆናል!\n\n"
            "👇 <b>ለማረጋገጥ፦</b> ግምገማውን ሲጨርሱ <b>'ዝግጁ'</b> በሉ!"
        )
    },
}

FOUR_WEEK_MISSIONS = (
    WEEK_1_MISSIONS,
    WEEK_2_MISSIONS,
    WEEK_3_MISSIONS,
    WEEK_4_MISSIONS,
)

# Backwards-compatible alias
WEEKLY_MISSIONS = WEEK_1_MISSIONS

VALID_KEYWORDS = ["ዝግጁ", "done", "ready", "አጠናቅቄያለሁ", "ጀመርኩ", "አጠናቀቅኩ", "እኔ", "yes"]

DAILY_MISSION_THREAD_ID = 4  # የዕለቱ ተልዕኮ topic thread ID


def get_mission_for_datetime(now: datetime | None = None) -> tuple[int, int, dict[str, str] | None]:
    """Return (week_number_1_to_4, weekday_0_to_6, mission_dict) for Addis Ababa time."""
    dt = now.astimezone(ADDIS_TZ) if now else datetime.now(ADDIS_TZ)
    days_since_anchor = (dt.date() - ROTATION_ANCHOR_MONDAY).days
    week_idx = (days_since_anchor // 7) % len(FOUR_WEEK_MISSIONS)
    weekday = dt.weekday()
    return week_idx + 1, weekday, FOUR_WEEK_MISSIONS[week_idx].get(weekday)


# ─────────────────────────────────────────
# CORE: POST DAILY MISSION
# ─────────────────────────────────────────
async def post_daily_mission(bot: Bot, db: Database) -> int | None:
    try:
        now = datetime.now(ADDIS_TZ)
        week_num, today, mission = get_mission_for_datetime(now)
        if not mission:
            logger.warning(f"No mission configured for week {week_num}, weekday {today}")
            return None

        await bot.send_message(
            chat_id=settings.CLUB_GROUP_ID,
            message_thread_id=DAILY_MISSION_THREAD_ID,
            text=mission["text"],
            parse_mode="HTML",
        )
        logger.info(f"Daily mission posted for Week {week_num}/4, weekday {today}")
        return week_num
    except Exception as e:
        logger.error(f"Failed to post daily mission: {e}")
        return None


# ─────────────────────────────────────────
# CORE: POST SUNDAY LEADERBOARD (FOMO GENERATOR)
# ─────────────────────────────────────────
async def post_weekly_leaderboard(bot: Bot, db: Database):
    try:
        rows = await db._pool.fetch("""
            SELECT u.full_name, COUNT(*) as days
            FROM club_checkins c
            JOIN users u ON u.telegram_id = c.user_id
            WHERE c.checkin_date >= CURRENT_DATE - INTERVAL '6 days'
            GROUP BY u.full_name
            ORDER BY days DESC, max(c.checkin_date) ASC
            LIMIT 10
        """)

        if not rows:
            logger.info("No check-ins this week, skipping leaderboard.")
            return

        medals = ["🥇", "🥈", "🥉"]
        lines = [
            "📊 <b>የሳምንቱ የጀግኖች ሰንጠረዥ (Weekly Consistency Leaderboard)</b>\n",
            "በዚህ ሳምንት አንድም ቀን ሳይዛነፉ እለታዊ ሚሽኖችን በትጋት ያጠናቀቁ የክለባችን ምርጥ አትሌቶች፦\n",
        ]

        for i, row in enumerate(rows):
            name = row["full_name"] or "አትሌት"
            days = row["days"]
            medal = medals[i] if i < 3 else f"{i + 1}."
            fire = "🔥" if days == 7 else "💪" if days >= 5 else "👍"
            lines.append(f"{medal} {name} — {days}/7 ቀናት {fire}")

        lines.append(
            "\n💥 ቀጣይነት ለውጥ ያመጣል! "
            "በሚቀጥለው ሳምንት በዚህ ሰንጠረዥ ላይ ማን ቀዳሚ ይሆናል? በርትቱ! 🏋️‍♂️"
        )

        await bot.send_message(
            chat_id=settings.CLUB_GROUP_ID,
            message_thread_id=DAILY_MISSION_THREAD_ID,
            text="\n".join(lines),
            parse_mode="HTML",
        )
        logger.info("Weekly leaderboard posted.")
    except Exception as e:
        logger.error(f"Failed to post leaderboard: {e}")


# ─────────────────────────────────────────
# SCHEDULER LOOP (RUNS ASYNCHRONOUSLY)
# ─────────────────────────────────────────
async def daily_mission_loop(bot: Bot, db: Database):
    last_mission_date = None
    last_leaderboard_date = None

    while True:
        try:
            # Forces the current time into Addis Ababa time, bypassing Render's clock
            now = datetime.now(ADDIS_TZ)

            # Post mission at 6:00 AM every day Addis time
            if now.hour == 6 and now.minute == 0:
                today = now.date()
                if last_mission_date != today:
                    await post_daily_mission(bot, db)
                    last_mission_date = today

            # Post leaderboard at 9:00 PM every Sunday (Weekday 6) Addis time
            if now.weekday() == 6 and now.hour == 21 and now.minute == 0:
                today = now.date()
                if last_leaderboard_date != today:
                    await post_weekly_leaderboard(bot, db)
                    last_leaderboard_date = today

        except Exception as e:
            logger.error(f"daily_mission_loop error: {e}")

        await asyncio.sleep(55)


# ─────────────────────────────────────────
# ADMIN MANUAL TRIGGERS FOR TESTING
# ─────────────────────────────────────────
@router.message(Command("post_mission"), F.from_user.id.in_(settings.ADMIN_IDS))
async def manual_post_mission(message: types.Message, bot: Bot, db: Database):
    week_num = await post_daily_mission(bot, db)
    if week_num:
        await message.reply(f"✅ Mission posted (Week {week_num}/4).")
    else:
        await message.reply("⚠️ Could not post mission — check logs.")


@router.message(Command("post_leaderboard"), F.from_user.id.in_(settings.ADMIN_IDS))
async def manual_post_leaderboard(message: types.Message, bot: Bot, db: Database):
    await post_weekly_leaderboard(bot, db)
    await message.reply("✅ Leaderboard posted.")


# ─────────────────────────────────────────
# CLEAN REACTION-ONLY CHECK-IN HANDLER
# ─────────────────────────────────────────
@router.message(
    F.chat.id == settings.CLUB_GROUP_ID,
    ~F.text.startswith("/"),
)
async def handle_mission_checkin(message: types.Message, db: Database):
    """
    Silently tracks member check-ins for ANY post inside the group (text, photo, video)
    and reacts with a 👍 to confirm without cluttering the group chat.
    """
    # Skip bots (@CoachHilaweBot, etc.), anonymous admins, linked channels, and service messages
    if not message.from_user or message.from_user.is_bot or message.sender_chat is not None:
        return

    uid = message.from_user.id
    today = datetime.now(ADDIS_TZ).date()

    # 1. Prevent double check-in on the exact same day
    already = await db._pool.fetchval("""
        SELECT 1 FROM club_checkins
        WHERE user_id = $1 AND checkin_date = $2
    """, uid, today)

    if already:
        try:
            await message.react([types.ReactionTypeEmoji(emoji="👍")])
        except Exception:
            pass
        return

    # 2. Log check-in only if user exists in users table (prevents FK crashes)
    res = await db._pool.execute("""
        INSERT INTO club_checkins (user_id, checkin_date)
        SELECT $1, $2
        WHERE EXISTS (SELECT 1 FROM users WHERE telegram_id = $1)
        ON CONFLICT DO NOTHING
    """, uid, today)

    if res == "INSERT 0 0":
        return

    # 3. Clean & Silent Confirmation — Thumbs Up Emoji Reaction only!
    try:
        await message.react([types.ReactionTypeEmoji(emoji="👍")])
    except Exception as e:
        logger.error(f"Failed to set 👍 reaction for user {uid}: {e}")
