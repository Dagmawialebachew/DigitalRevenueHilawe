from __future__ import annotations

import base64
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
from html import escape
from pathlib import Path
from typing import Any

from .copy import copy_for, slot_label, day_label, profile_label, format_training_summary
from .helpers import (
    local_food_name,
    local_category_name,
    local_recipe_name,
    local_template_name,
    local_purchase_quantity,
    local_warning,
    rounded,
    review_warning_lines,
)
from .models import DocumentContext
from meal_plan.generation.formatting import familiar_portion


_FONTS_CACHE: str | None = None
MAX_CONCURRENT_PDF_RENDERS = int(os.getenv("MAX_CONCURRENT_PDF_RENDERS", "3"))
_RENDER_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_PDF_RENDERS)


def _get_embedded_fonts_css() -> str:
    """Generate @font-face rules with inlined base64 fonts for zero external dependency."""
    global _FONTS_CACHE
    if _FONTS_CACHE is not None:
        return _FONTS_CACHE

    fonts_dir = Path(__file__).parent / "fonts"
    font_files = {
        ("NotoSerifCustom", 400): fonts_dir / "NotoSerifEthiopic-Regular.ttf",
        ("NotoSerifCustom", 500): fonts_dir / "NotoSerifEthiopic-Medium.ttf",
        ("NotoSerifCustom", 700): fonts_dir / "NotoSerifEthiopic-Bold.ttf",
        ("NotoSansCustom", 400): fonts_dir / "NotoSansEthiopic-Regular.ttf",
        ("NotoSansCustom", 500): fonts_dir / "NotoSansEthiopic-Medium.ttf",
        ("NotoSansCustom", 700): fonts_dir / "NotoSansEthiopic-Bold.ttf",
    }

    css_rules = []
    for (family, weight), font_path in font_files.items():
        if font_path.exists():
            b64 = base64.b64encode(font_path.read_bytes()).decode("ascii")
            alias = "Noto Serif Ethiopic" if "Serif" in family else "Noto Sans Ethiopic"
            css_rules.append(f"""
@font-face {{
  font-family: '{family}';
  src: url('data:font/truetype;charset=utf-8;base64,{b64}') format('truetype');
  font-weight: {weight};
  font-style: normal;
  font-display: block;
}}
@font-face {{
  font-family: '{alias}';
  src: url('data:font/truetype;charset=utf-8;base64,{b64}') format('truetype');
  font-weight: {weight};
  font-style: normal;
  font-display: block;
}}""")

    _FONTS_CACHE = "\n".join(css_rules)
    return _FONTS_CACHE


_COACH_PHOTO_B64: str | None = None


def _get_coach_photo_base64() -> str:
    """Return base64 data URI of Coach Hilawe photo for zero-dependency HTML rendering."""
    global _COACH_PHOTO_B64
    if _COACH_PHOTO_B64 is not None:
        return _COACH_PHOTO_B64

    from .helpers import find_coach_image_path
    p = find_coach_image_path()
    if p and p.exists():
        try:
            raw_bytes = p.read_bytes()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            mime = "data:image/jpeg;base64," if raw_bytes.startswith(b"\xff\xd8") or b64.startswith("/9j/") else "data:image/webp;base64,"
            _COACH_PHOTO_B64 = f"{mime}{b64}"
            return _COACH_PHOTO_B64
        except Exception:
            pass
    return ""


def find_chromium_executable() -> str | None:
    """Auto-detect Chromium-based browser (Chrome, Edge, Brave) across platforms."""
    # 1. Check environment variables
    for env_var in ("CHROME_PATH", "CHROMIUM_PATH", "EDGE_PATH", "BRAVE_PATH"):
        val = os.environ.get(env_var)
        if val and Path(val).exists():
            return val

    # 2. Check PATH
    for name in ("chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge", "edge", "brave", "brave-browser"):
        found = shutil.which(name)
        if found and Path(found).exists():
            return found

    # 3. Known Windows locations
    win_paths = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe")),
        Path(r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe"),
        Path(r"C:\Program Files (x86)\BraveSoftware\Brave-Browser\Application\brave.exe"),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe")),
    ]
    for p in win_paths:
        if p.exists():
            return str(p)

    # 4. Known Linux locations
    linux_paths = [
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/google-chrome-stable"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
        Path("/snap/bin/chromium"),
        Path("/usr/bin/microsoft-edge"),
        Path("/usr/bin/brave-browser"),
    ]
    for p in linux_paths:
        if p.exists():
            return str(p)

    # 5. Known macOS locations
    mac_paths = [
        Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
        Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
        Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    ]
    for p in mac_paths:
        if p.exists():
            return str(p)

    return None



# Daily coaching wisdom tips to keep meal pages balanced and aesthetically full
_DAILY_COACH_TIPS_AM = [
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · የምግብ መፈጨት እና እንጀራ",
        "text": "እንጀራ ከጤፍ ስለሚዘጋጅ የተፈጥሮ ማዕድናትና ውስብስብ ካርቦሃይድሬት በብዛት ይዟል። በፕላኑ ላይ የተቀመጠውን መጠን ሳይጨምሩ በልክ መመገብ እና ከምግብ በኋላ 10 ደቂቃ በእግር መጓዝ ለቀሊል መፈጨት ይረዳል።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · የአካል ብቃት እንቅስቃሴ እና ፕሮቲን",
        "text": "የልምምድ ሰዓትዎ ከመድረሱ 1-2 ሰዓት በፊት ቀለል ያለ ካርቦሃይድሬት ይውሰዱ። ከልምምድ በኋላ ደግሞ በፕላኑ ላይ የተመደበውን ፕሮቲን መመገብ የጡንቻ ጥገናን እና ማገገምን ያፋጥናል።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · የውሃ አወሳሰድ",
        "text": "ከምግብ ጋር ውሃ መጠጣት ምንም ችግር የለውም — የምግብ መፈጨትን አያዳክምም። በምግብ ሰዓትም ሆነ በምግቦች መካከል በሚስማማዎት መጠን ውሃ ይጠጡ፤ ለሆድዎ ምቾት ቀስ ብለው ይጠጡ።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · የረሃብ ስሜት መቆጣጠሪያ ዘዴዎች",
        "text": "በቀን ውስጥ ድንገተኛ የረሃብ ስሜት ከተሰማዎት መጀመሪያ አንድ ትልቅ ብርጭቆ ለብ ያለ ውሃ ይጠጡ። ብዙ ጊዜ የሰውነታችን የውሃ ጥም ምልክት በስህተት እንደ ምግብ ረሃብ ሊሰማን ይችላል።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · አትክልቶች እና የፋይበር ጥንካሬ",
        "text": "በምሳ እና በእራትዎ ላይ የተካተቱት ትኩስ አትክልቶችና ሰላጣዎች ሆድ እንዳይደነድን እና የምግብ ስርዓትዎ ሚዛናዊ እንዲሆን ከፍተኛ አስተዋጽኦ ያደርጋሉ። በቂ ፋይበር የሙሉነት ስሜትን ያረዝማል።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · እንቅልፍ እና የሰውነት ማገገም",
        "text": "በቀን ከ7-8 ሰዓት ጥራት ያለው እንቅልፍ ማግኘት የጡንቻ ማገገምን፣ የጂም አፈጻጸምን እና የረሃብ ሆርሞኖችን ሚዛን ይደግፋል — ይህም ፕላንዎን በቋሚነት ለመከተል ቀላል ያደርገዋል።",
    },
    {
        "title": "የቀኑ የህላዌ ወርቃማ ምክር · ሳምንታዊ ወጥነት እና ግስጋሴ",
        "text": "ስኬት የሚገነባው በአንድ ቀን ፍጹምነት ሳይሆን በሳምንታት ወጥነት ነው። ይህንን ሳምንት በሚገባ በማጠናቀቅዎ እንኳን ደስ አለዎት! ለሚቀጥለው ሳምንት የገበያ ዝርዝርዎን አስቀድመው ያዘጋጁ።",
    },
]

_DAILY_COACH_TIPS_EN = [
    {
        "title": "Daily Coach Hilawe Insight · Digestion & Complex Carbs",
        "text": "Complex carbohydrates like oats, brown rice, and potatoes provide steady, sustained glycogen and fiber. Sticking to your prescribed portion and taking a light 10-minute walk post-meal supports optimal digestion and nutrient partitioning.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Pre & Post-Workout Fueling",
        "text": "Consume complex carbs 1-2 hours prior to training for sustained glycogen. Consuming your designated protein source within 90 minutes post-workout maximizes muscle protein synthesis.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Flexible Hydration",
        "text": "Drinking water with meals is completely fine and does not hinder digestion. Sip fluids comfortably both with and between meals according to thirst.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Mastering Cravings",
        "text": "If sudden hunger strikes outside planned meals, drink a large glass of water first. Mild dehydration is frequently misinterpreted by the brain as appetite.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Vegetables & Satiety",
        "text": "Greens, cabbage, and salads provide essential micronutrients and dietary fiber that slow gastric emptying, keeping you energized and full for hours.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Sleep & Recovery",
        "text": "Prioritize 7–8 hours of quality sleep to support training recovery, gym performance, and appetite regulation—making consistent adherence much easier.",
    },
    {
        "title": "Daily Coach Hilawe Insight · Consistency Over Perfection",
        "text": "Transformation is a repeatable system. Congratulations on completing this core week! Prep your groceries ahead for the upcoming cycle to maintain momentum.",
    },
]


def _build_css() -> str:
    fonts_css = _get_embedded_fonts_css()
    return f"""
{fonts_css}

@page {{
  size: A4 portrait;
  margin: 0;
}}

* {{
  box-sizing: border-box;
  margin: 0;
  padding: 0;
}}

body {{
  font-family: 'NotoSansCustom', 'Noto Sans Ethiopic', 'Nyala', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
  color: #0F172A;
  background: #FFFFFF;
  font-size: 13.5px;
  line-height: 1.45;
  -webkit-font-smoothing: antialiased;
  -webkit-print-color-adjust: exact;
  print-color-adjust: exact;
}}

.page {{
  width: 210mm;
  height: 297mm;
  max-height: 297mm;
  padding: 11mm 14mm 10mm 14mm;
  box-sizing: border-box;
  page-break-after: always;
  position: relative;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  background: #FFFFFF;
  overflow: hidden;
}}

.page::before {{
  content: 'Coach Hilawe';
  position: absolute;
  top: 50%;
  left: 50%;
  transform: translate(-50%, -50%) rotate(-35deg);
  font-family: 'NotoSerifCustom', serif;
  font-size: 72pt;
  font-weight: 700;
  letter-spacing: 0.18em;
  color: rgba(15, 23, 42, 0.038);
  text-transform: uppercase;
  white-space: nowrap;
  pointer-events: none;
  z-index: 0;
}}

.page > * {{
  position: relative;
  z-index: 1;
}}

.page:last-child {{
  page-break-after: auto;
}}

/* Header & Footer */
.running-header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-bottom: 2.2mm;
  border-bottom: 1px solid #E2E8F0;
  margin-bottom: 3.5mm;
  font-size: 10.5px;
  color: #64748B;
  letter-spacing: 0.2px;
}}

.running-header .brand {{
  font-family: 'NotoSerifCustom', serif;
  font-weight: 700;
  color: #0F172A;
  font-size: 11px;
}}

.running-header .badge {{
  background: #FEF3C7;
  color: #B45309;
  padding: 2px 7px;
  border-radius: 4px;
  font-weight: 700;
  font-size: 9.5px;
}}

.running-footer {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 2.2mm;
  border-top: 1px solid #E2E8F0;
  margin-top: 3.5mm;
  font-size: 9.5px;
  color: #64748B;
}}

.running-footer .notice {{
  max-width: 82%;
  line-height: 1.35;
}}

.running-footer .page-num {{
  font-family: 'NotoSansCustom', sans-serif;
  font-weight: 700;
  color: #0F172A;
  background: #F1F5F9;
  padding: 2px 8px;
  border-radius: 4px;
}}

/* Typography */
h1.page-title, h1, h2, h3, h4 {{
  font-family: 'NotoSansCustom', 'Noto Sans Ethiopic', 'Nyala', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, serif;
  font-size: 24px;
  font-weight: 700;
  color: #0F172A;
  line-height: 1.25;
  margin-bottom: 2mm;
}}

.kicker {{
  font-family: 'NotoSansCustom', sans-serif;
  font-size: 10.5px;
  font-weight: 700;
  color: #D97706;
  text-transform: uppercase;
  letter-spacing: 0.8px;
  margin-bottom: 1.2mm;
}}

.page-intro {{
  font-size: 12.5px;
  color: #475569;
  line-height: 1.45;
  margin-bottom: 3.5mm;
}}

/* Cards & Layouts */
.card {{
  background: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 8px;
  padding: 3.5mm 4.5mm;
}}

.card-subtle {{
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  border-radius: 8px;
  padding: 3.5mm 4.5mm;
}}

/* Macro Pills Banner */
.macro-banner {{
  display: flex;
  gap: 2.5mm;
  margin-bottom: 3.5mm;
}}

.macro-pill {{
  flex: 1;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  border-radius: 6px;
  padding: 2mm 2.5mm;
  text-align: center;
}}

.macro-pill .label {{
  font-size: 9.5px;
  color: #64748B;
  font-weight: 500;
  margin-bottom: 0.8mm;
}}

.macro-pill .val {{
  font-size: 13px;
  font-weight: 700;
  color: #0F172A;
}}

/* Meal Blocks */
.meals-container {{
  display: flex;
  flex-direction: column;
  gap: 1.8mm;
  flex: 1;
}}

.meal-card {{
  background: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 7px;
  padding: 2.2mm 3.2mm;
  margin-bottom: 1.2mm;
  box-shadow: 0 1px 2px rgba(0,0,0,0.02);
}}

.meal-header {{
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.8mm;
}}

.meal-title-group {{
  display: flex;
  align-items: center;
  gap: 2.5mm;
}}

.slot-tag {{
  background: #FEF3C7;
  color: #B45309;
  font-size: 9.5px;
  font-weight: 700;
  padding: 1.5px 6.0px;
  border-radius: 4px;
}}

.meal-title {{
  font-family: 'NotoSerifCustom', serif;
  font-size: 14px;
  font-weight: 700;
  color: #0F172A;
}}

.meal-macros {{
  font-size: 10.5px;
  color: #64748B;
  font-weight: 500;
}}

.meal-items {{
  margin-top: 1.0mm;
  padding-left: 2mm;
}}

.meal-item-line {{
  font-size: 11.5px;
  color: #334155;
  margin-bottom: 0.5mm;
  line-height: 1.3;
}}

.meal-item-line strong {{
  color: #0F172A;
  font-weight: 700;
}}

.meal-swap {{
  margin-top: 1.0mm;
  background: #FFFBEB;
  border: 1px dashed #FCD34D;
  border-radius: 5px;
  padding: 1.2mm 2.2mm;
  font-size: 10.5px;
  color: #92400E;
}}

/* Coach Tip Box */
.coach-tip-card {{
  background: #F8FAFC;
  border-left: 3.5px solid #D97706;
  border-radius: 4px;
  padding: 1.8mm 2.8mm;
  margin-top: 1.5mm;
}}

.coach-tip-card .tip-header {{
  font-family: 'NotoSerifCustom', serif;
  font-size: 11.5px;
  font-weight: 700;
  color: #B45309;
  margin-bottom: 0.8mm;
}}

.coach-tip-card .tip-content {{
  font-size: 11px;
  color: #334155;
  line-height: 1.4;
}}

/* Hydration tracker */
.hydration-check-box {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  border-radius: 5px;
  padding: 1.8mm 3mm;
  margin-top: 2mm;
}}

.hydration-check-box .htitle, .water-tracker-label {{
  font-size: 10.5px;
  font-weight: 700;
  color: #166534;
  white-space: nowrap;
}}

.hydration-cups {{
  display: flex;
  gap: 2mm;
}}

.cup-circle {{
  width: 14px;
  height: 14px;
  border: 1.5px solid #16A34A;
  border-radius: 50%;
  display: inline-block;
  box-sizing: border-box;
  flex-shrink: 0;
  background: #FFFFFF;
}}

/* Tables */
table, th, td, .modern-table, .modern-table th, .modern-table td {{
  font-family: 'NotoSansCustom', 'Noto Sans Ethiopic', 'Nyala', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Helvetica, Arial, sans-serif;
}}

.modern-table {{
  width: 100%;
  border-collapse: collapse;
  margin-top: 2mm;
}}

.modern-table th {{
  background: #0F172A;
  color: #FFFFFF;
  font-size: 11.5px;
  font-weight: 700;
  padding: 2.5mm 3.5mm;
  text-align: left;
}}

.modern-table td {{
  padding: 2.2mm 3.5mm;
  font-size: 11.5px;
  border-bottom: 1px solid #E2E8F0;
  color: #334155;
}}

.modern-table tr:nth-child(even) td {{
  background: #F8FAFC;
}}

/* Cover Specifics */
.cover-page {{
  padding: 18mm 20mm;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  height: 297mm;
}}

.cover-brand-seal {{
  display: flex;
  align-items: center;
  gap: 3.5mm;
  padding-bottom: 5mm;
  border-bottom: 2px solid #0F172A;
}}

.brand-monogram {{
  width: 48px;
  height: 48px;
  background: #D97706;
  color: #FFFFFF;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-family: 'NotoSerifCustom', serif;
  font-size: 22px;
  font-weight: 700;
}}

.brand-coach-avatar {{
  width: 48px;
  height: 48px;
  border-radius: 50%;
  object-fit: cover;
  border: 2.5px solid #D97706;
  box-shadow: 0 3px 10px rgba(217, 119, 6, 0.28);
  display: block;
}}

.brand-text-hilawe {{
  font-family: 'NotoSerifCustom', serif;
  font-size: 19px;
  font-weight: 700;
  color: #0F172A;
  letter-spacing: 0.3px;
}}

.brand-sub-hilawe {{
  font-size: 11px;
  color: #64748B;
  letter-spacing: 0.5px;
}}

.cover-hero {{
  margin: 10mm 0;
}}

.cover-tag {{
  display: inline-block;
  background: #FEF3C7;
  color: #B45309;
  font-weight: 700;
  font-size: 11.5px;
  padding: 3px 10px;
  border-radius: 5px;
  margin-bottom: 4mm;
}}

.cover-main-title {{
  font-family: 'NotoSerifCustom', serif;
  font-size: 34px;
  font-weight: 700;
  color: #0F172A;
  line-height: 1.25;
  margin-bottom: 4mm;
}}

.cover-client-card {{
  background: #F8FAFC;
  border: 1.5px solid #E2E8F0;
  border-radius: 10px;
  padding: 6mm 8mm;
  margin-top: 6mm;
}}

.cover-field-grid {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4.5mm 8mm;
  margin-top: 4mm;
}}

.cover-field-label {{
  font-size: 11px;
  color: #64748B;
  margin-bottom: 1mm;
}}

.cover-field-val {{
  font-size: 15px;
  font-weight: 700;
  color: #0F172A;
}}

.cover-security-seal {{
  background: #FFFFFF;
  border: 1px dashed #CBD5E1;
  border-radius: 8px;
  padding: 4mm 6mm;
  display: flex;
  align-items: center;
  gap: 4mm;
  margin-top: 8mm;
}}

.shield-icon {{
  font-size: 22px;
  color: #16A34A;
}}

.security-text {{
  font-size: 11px;
  color: #475569;
  line-height: 1.35;
}}

.cover-disclaimer-card {{
  margin-top: 3.5mm;
  padding: 2.5mm 4mm;
  background: #FFFBEB;
  border-left: 3.5px solid #D97706;
  border-radius: 5px;
  font-size: 10px;
  line-height: 1.4;
  color: #92400E;
}}

.phase-card {{
  background: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-left: 4.5px solid #D97706;
  border-radius: 8px;
  padding: 3.5mm 5mm;
  margin-bottom: 3mm;
}}

.phase-header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 1.8mm;
}}

.phase-badge {{
  font-weight: 700;
  font-size: 10px;
  padding: 2px 7px;
  border-radius: 4px;
}}

.phase-title {{
  font-family: 'NotoSerifCustom', serif;
  font-size: 13px;
  font-weight: 700;
  color: #0F172A;
}}

.phase-bullets {{
  font-size: 10.5px;
  color: #475569;
  line-height: 1.45;
  margin: 0;
  padding-left: 4.5mm;
}}

.phase-grid {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 3mm;
  margin-top: 3mm;
  margin-bottom: 3.5mm;
}}

.worksheet-grid {{
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 4mm;
  margin-top: 4mm;
  margin-bottom: 4mm;
}}

.worksheet-card {{
  background: #FFFFFF;
  border: 1px solid #E2E8F0;
  border-radius: 8px;
  padding: 4mm 4.5mm;
  box-shadow: 0 1px 3px rgba(0, 0, 0, 0.02);
}}

.worksheet-card-header {{
  display: flex;
  justify-content: space-between;
  align-items: center;
  border-bottom: 1px solid #F1F5F9;
  padding-bottom: 2mm;
  margin-bottom: 2.5mm;
}}

.worksheet-card-title {{
  font-family: 'NotoSansCustom', 'NotoSerifCustom', serif;
  font-size: 11px;
  font-weight: 700;
  color: #0F172A;
  white-space: nowrap;
}}

.worksheet-card-badge {{
  font-size: 9.5px;
  font-weight: 700;
  padding: 1.5px 6.5px;
  border-radius: 4px;
}}

.worksheet-field {{
  margin-bottom: 2.2mm;
  font-size: 10.5px;
  color: #334155;
  line-height: 1.4;
}}

.worksheet-line {{
  display: inline-block;
  border-bottom: 1.5px dotted #94A3B8;
  width: 52%;
  margin-left: 2mm;
  vertical-align: middle;
}}

.worksheet-scale {{
  display: flex;
  gap: 1.5mm;
  margin-top: 1mm;
}}

.worksheet-scale-box {{
  flex: 1;
  height: 13px;
  border: 1px solid #CBD5E1;
  border-radius: 2px;
  font-size: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  color: #64748B;
  font-weight: 600;
}}
"""


def _render_running_header(context: DocumentContext, c: dict[str, str], is_client: bool) -> str:
    brand = "አሰልጣኝ ህላዌ ሰማ · ይፋዊ የግል የአመጋገብ ፕላን" if context.normalized_language == "AM" else "Coach Hilawe Semma · Official Nutrition Plan"
    if is_client or context.client_name:
        badge = f"{context.client_name}"
    else:
        badge = f"{context.plan_public_id} · V{context.version_number}"
    return f"""
    <div class="running-header">
      <div class="brand">{escape(brand)}</div>
      <div class="badge">{escape(badge)}</div>
    </div>
    """


def _render_running_footer(context: DocumentContext, page_num: int, total_pages: int, is_client: bool) -> str:
    from meal_plan.documents.helpers import sanitize_display_text
    client_name = sanitize_display_text(context.client_name)
    if context.normalized_language == "AM":
        notice = f"ይህ ፕላን የተዘጋጀው ለ {escape(client_name)} ብቻ ነው። ያለ አሰልጣኝ ህላዌ ሰማ ፈቃድ ማባዛት፣ ማሰራጨት ወይም መሸጥ በህግ ያስቀጣል።"
        pg_label = f"ገጽ {page_num} / {total_pages}"
    else:
        notice = f"Prepared exclusively for {escape(client_name)}. Unauthorized redistribution or resale is strictly prohibited."
        pg_label = f"Page {page_num} / {total_pages}"
    return f"""
    <div class="running-footer">
      <div class="notice" style="font-variant-ligatures: none; letter-spacing: 0.15px;">{notice}</div>
      <div class="page-num">{pg_label}</div>
    </div>
    """


def build_cover_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], is_client: bool) -> str:
    duration = int((plan.get("product") or {}).get("duration_days") or 7)
    profile = plan.get("profile_summary") or {}
    targets = plan.get("nutrition_targets") or {}
    is_am = context.normalized_language == "AM"

    title = "የምግብ እቅድ" if is_am else "Meal Plan"
    sub_title = f"{duration} ቀን · {c.get('nutrition_system', 'የአመጋገብ ስርዓት')}" if is_am else f"{duration} Day · {c.get('nutrition_system', 'Nutrition System')}"
    raw_goal = str(profile.get("goal") or "MUSCLE_GAIN").upper()
    cur_w = float(profile.get("current_weight_kg") or (context.client_profile or {}).get("current_weight_kg") or 71.0)
    tgt_w = float(profile.get("primary_target_weight") or profile.get("target_weight_kg") or (context.client_profile or {}).get("target_weight_kg") or 83.0)
    if "MUSCLE" in raw_goal or "BULK" in raw_goal or "RECOMP" in raw_goal:
        goal_lbl = f"የጡንቻ ግንባታ ({cur_w:.1f} ኪ.ግ ➔ {tgt_w:.1f} ኪ.ግ)" if is_am else f"Muscle Gain ({cur_w:.1f} kg ➔ {tgt_w:.1f} kg)"
    else:
        goal_lbl = profile_label(raw_goal, context.normalized_language)
    raw_cuisine = profile.get("cuisine_style") or profile.get("cuisine") or "ethiopian"
    cuisine_lbl = profile_label(raw_cuisine, context.normalized_language)
    if not cuisine_lbl or cuisine_lbl == "-":
        cuisine_lbl = "የሀበሻ ምግቦች" if is_am else "Habesha / Traditional"
    cal_val = targets.get("target_kcal") or targets.get("daily_calories") or targets.get("calories") or (plan.get("nutrition_profile") or {}).get("daily_calories") or (plan.get("nutrition_profile") or {}).get("target_kcal") or 1750
    target_kcal = f"{rounded(cal_val)} {c.get('macro_kcal', 'ካሎሪ' if is_am else 'kcal')}"
    prot_val = targets.get("protein_g") or targets.get("protein") or (plan.get("nutrition_profile") or {}).get("protein_g") or 139
    protein_g = f"{rounded(prot_val)} {c.get('g_unit', 'ግ' if is_am else 'g')}"

    brand_title = "አሰልጣኝ ህላዌ ሰማ" if is_am else "Coach Hilawe Semma"
    brand_sub = "የአካል ብቃት እና የአመጋገብ ስርዓት" if is_am else "Fitness & Nutrition System"

    coach_photo = _get_coach_photo_base64()
    if coach_photo:
        seal_avatar_html = f'<img class="brand-coach-avatar" src="{coach_photo}" alt="" style="object-fit: cover;" />'
    else:
        seal_avatar_html = '<div class="brand-monogram">ህ</div>'

    if context.client_name:
        footer_meta = f"{context.client_name} · የአመጋገብ ፕላን" if is_am else f"{context.client_name} · Meal Plan"
    elif is_client:
        footer_meta = f"ስሪት {context.version_number}" if is_am else f"Version {context.version_number}"
    else:
        footer_meta = f"{context.plan_public_id} · V{context.version_number}"

    return f"""
    <div class="page cover-page">
      <div class="cover-brand-seal">
        {seal_avatar_html}
        <div>
          <div class="brand-text-hilawe">{escape(brand_title)}</div>
          <div class="brand-sub-hilawe">{escape(brand_sub)}</div>
        </div>
      </div>

      <div class="cover-hero">
        <div class="cover-tag">{escape(sub_title)}</div>
        <div class="cover-main-title">{escape(title)}</div>
        <p style="font-size: 14px; color: #475569; line-height: 1.5;">
          {"ለተሻለ ጤና፣ ቅልጥፍና እና የሰውነት ቅርጽ በሳይንሳዊ መንገድ የተዘጋጀ የግል መመሪያ።" if is_am else "Scientifically calibrated nutrition guide engineered for sustainable transformation."}
        </p>

        <div class="cover-client-card">
          <div style="font-size: 11px; font-weight: 700; color: #D97706; text-transform: uppercase; letter-spacing: 0.8px;">
            {"የደንበኛ መረጃ እና የፕላኑ መዋቅር" if is_am else "CLIENT PROFILE & ARCHITECTURE"}
          </div>
          <div class="cover-field-grid">
            <div>
              <div class="cover-field-label">{"የተዘጋጀለት ደንበኛ" if is_am else "Prepared For"}</div>
              <div class="cover-field-val">{escape(context.client_name)}</div>
            </div>
            <div>
              <div class="cover-field-label">{"ዋና ዓላማ" if is_am else "Primary Goal"}</div>
              <div class="cover-field-val">{escape(goal_lbl)}</div>
            </div>
            <div>
              <div class="cover-field-label">{"የቀን ካሎሪ ኢላማ" if is_am else "Daily Energy"}</div>
              <div class="cover-field-val">{escape(target_kcal)}</div>
            </div>
            <div>
              <div class="cover-field-label">{"የቀን ፕሮቲን ኢላማ" if is_am else "Daily Protein"}</div>
              <div class="cover-field-val">{escape(protein_g)}</div>
            </div>
            <div>
              <div class="cover-field-label">{"የምግብ ባህል" if is_am else "Cuisine Style"}</div>
              <div class="cover-field-val">{escape(cuisine_lbl)}</div>
            </div>
            <div>
              <div class="cover-field-label">{"የፕላኑ ቆይታ" if is_am else "Duration"}</div>
              <div class="cover-field-val">{duration} {"ቀናት" if is_am else "Days"}</div>
            </div>
          </div>
        </div>

        <div class="cover-security-seal">
          <div class="shield-icon">✓</div>
          <div class="security-text">
            <strong>{"ይፋዊ የተረጋገጠ ሰነድ" if is_am else "Officially Certified Document"}</strong><br>
            {"ይህ ፕላን በአሰልጣኝ ህላዌ ሰማ ቀጥተኛ ክትትል የተረጋገጠ ሲሆን ለተጠቃሚው ብቻ የተሰጠ የግል ፍቃድ ነው። ማባዛት ወይም ለሶስተኛ ወገን ማስተላለፍ በጥብቅ የተከለከለ ነው።" if is_am else "Verified under Coach Hilawe Semma supervision. Issued exclusively to the designated client. Unauthorized transfer prohibited."}
          </div>
        </div>

        <div class="cover-disclaimer-card">
          <strong>{"የህክምና ማስታወሻ፦" if is_am else "Medical Notice:"}</strong>
          {"ይህ ፕላን ለአጠቃላይ የአካል ብቃት እና የአመጋገብ ግንዛቤ የተዘጋጀ ሲሆን የህክምና ምክርን ወይም የክሊኒካል ህክምናን አይተካም። ማንኛውንም አዲስ የአመጋገብ ፕሮግራም ከመጀመርዎ በፊት ሀኪምዎን ያማክሩ።" if is_am else "This nutrition plan is designed for general fitness and nutritional guidance and does not replace clinical medical advice. Consult your physician before starting any new nutrition program."}
        </div>
      </div>

      <div style="display: flex; justify-content: space-between; align-items: flex-end; border-top: 1px solid #E2E8F0; padding-top: 4mm; font-size: 11px; color: #64748B;">
        <div>
          <strong>{escape(brand_title)}</strong>
        </div>
        <div>
          {escape(footer_meta)}
        </div>
      </div>
    </div>
    """


def build_glance_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], is_client: bool, page_num: int, total_pages: int) -> str:
    targets = plan.get("nutrition_targets") or {}
    product = plan.get("product") or {}
    profile = plan.get("profile_summary") or {}
    client = context.client_profile or plan.get("client_profile") or profile or plan.get("answers") or {}
    is_am = context.normalized_language == "AM"

    kg_lbl = c.get("kg_unit", "ኪ.ግ" if is_am else "kg")
    kcal_lbl = c.get("macro_kcal", "ካሎሪ" if is_am else "kcal")
    g_lbl = c.get("g_unit", "ግ" if is_am else "g")

    cur_w_val = float(client.get("current_weight_kg") or profile.get("current_weight_kg") or 71.0)
    tgt_w_val = float(client.get("primary_target_weight") or client.get("target_weight_kg") or profile.get("primary_target_weight") or profile.get("target_weight_kg") or 83.0)
    meso_w_val = float(client.get("mesocycle_target_weight") or profile.get("mesocycle_target_weight") or round(cur_w_val + 3.5, 1))

    if tgt_w_val > cur_w_val:
        target_lbl = c.get("target_weight", "የታለመ ክብደት")
        target_display = f"{tgt_w_val:.1f} {kg_lbl} (Phase 1: {meso_w_val:.1f} {kg_lbl})" if not is_am else f"{tgt_w_val:.1f} {kg_lbl} (ምዕራፍ 1: {meso_w_val:.1f} {kg_lbl})"
    elif tgt_w_val < cur_w_val:
        target_lbl = "የረጅም ጊዜ የክብደት ግብ" if is_am else "Long-Term Weight Goal"
        target_display = f"{tgt_w_val:.1f} {kg_lbl}"
    else:
        target_lbl = c.get("target_weight", "የታለመ ክብደት")
        target_display = f"{tgt_w_val:.1f} {kg_lbl}"

    cal_val = targets.get("target_kcal") or targets.get("daily_calories") or targets.get("calories") or (plan.get("nutrition_profile") or {}).get("daily_calories") or (plan.get("nutrition_profile") or {}).get("target_kcal") or 1750
    prot_val = targets.get("protein_g") or targets.get("protein") or (plan.get("nutrition_profile") or {}).get("protein_g") or 139

    metrics = [
        (c.get("current_weight", "የአሁኑ ክብደት"), f"{cur_w_val:.1f} {kg_lbl}" if client.get("current_weight_kg") else c.get("not_provided", "አልተጠቀሰም")),
        (target_lbl, target_display if client.get("target_weight_kg") else c.get("not_provided", "አልተጠቀሰም")),
        (c.get("daily_energy", "የቀን ካሎሪ"), f"{rounded(cal_val)} {kcal_lbl}"),
        (c.get("protein", "ፕሮቲን"), f"{rounded(prot_val)} {g_lbl}"),
        (c.get("meals_day", "ምግብ / ቀን"), f"{product.get('meals_per_day', 4)} {'ምግቦች' if is_am else 'meals'}"),
        (c.get("food_style", "የምግብ ምርጫ"), profile_label(profile.get("cuisine_style"), context.normalized_language)),
    ]

    metric_cards = "".join(f"""
      <div class="card-subtle" style="text-align: center;">
        <div style="font-size: 11px; color: #64748B; margin-bottom: 1.5mm;">{escape(label)}</div>
        <div style="font-size: 18px; font-weight: 700; color: #0F172A;">{escape(val)}</div>
      </div>
    """ for label, val in metrics)

    raw_goal = str(profile.get("goal") or "MUSCLE_GAIN").upper()
    if "MUSCLE" in raw_goal or "BULK" in raw_goal or "RECOMP" in raw_goal:
        clean_goal_lbl = f"የጡንቻ ግንባታ (ዋና ኢላማ: {tgt_w_val:.1f} ኪ.ግ | ምዕራፍ 1: {meso_w_val:.1f} ኪ.ግ)" if is_am else f"Muscle Gain (Target: {tgt_w_val:.1f} kg | Phase 1 Gate: {meso_w_val:.1f} kg)"
    else:
        clean_goal_lbl = profile_label(raw_goal, context.normalized_language)

    summary_rows = [
        (c.get("goal", "ዓላማ"), clean_goal_lbl),
        (c.get("training", "የአካል ብቃት እንቅስቃሴ"), format_training_summary(profile.get("training_days_per_week"), profile.get("training_type"), context.normalized_language)),
        (c.get("budget", "የገበያ በጀት"), profile_label(profile.get("grocery_budget"), context.normalized_language)),
        (c.get("diet", "የአመጋገብ ስርዓት"), profile_label(profile.get("dietary_pattern"), context.normalized_language)),
        (c.get("fasting", "ጾም"), profile_label(profile.get("orthodox_fasting"), context.normalized_language)),
    ]

    clean_summary_rows = []
    for k, v in summary_rows:
        v_str = str(v or "").strip()
        if not v_str or v_str in ("-", "|", "||", "| |", "PAG", "| | PAG"):
            continue
        v_str = re.sub(r'\|\s*\|\s*PAG', '', v_str).strip()
        if not v_str or v_str == "-":
            continue
        clean_summary_rows.append((k, v_str))

    summary_table_rows = "".join(f"""
      <tr>
        <td style="font-weight: 700; width: 35%; background: #F8FAFC; color: #0F172A;">{escape(k)}</td>
        <td style="color: #334155;">{escape(v)}</td>
      </tr>
    """ for k, v in clean_summary_rows)

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 01" if is_am else "SECTION 01"}</div>
        <h1 class="page-title">{escape(c.get("plan_glance", "የፕላንዎ አጭር ማጠቃለያ"))}</h1>
        <div class="page-intro">
          {"ይህ ገጽ የእርስዎን ቁልፍ የሰውነት መለኪያዎች፣ የቀን የሃይል ግቦችን እና በሳይንሳዊ መንገድ የተሰሉ የማክሮ ንጥረ ነገሮች ስሌትን ያጠቃልላል።" if is_am else "Overview of key physiological metrics, calibrated target energy expenditure, and macronutrient distributions."}
        </div>

        <div style="display: grid; grid-template-columns: repeat(3, 1fr); gap: 3mm; margin-bottom: 5mm;">
          {metric_cards}
        </div>

        <div class="card" style="padding: 0; overflow: hidden; margin-bottom: 5mm;">
          <table class="modern-table" style="margin-top: 0;">
            <thead>
              <tr>
                <th colspan="2">{"የደንበኛ የአኗኗር ዘይቤ እና ምርጫዎች" if is_am else "CLIENT PROFILE SPECIFICATIONS"}</th>
              </tr>
            </thead>
            <tbody>
              {summary_table_rows}
            </tbody>
          </table>
        </div>

        <div class="coach-tip-card">
          <div class="tip-header">{"የአሰልጣኝ ህላዌ ወርቃማ መመሪያ" if is_am else "Coach Hilawe Core Principle"}</div>
          <div class="tip-content">
            {"«ውጤታማነት የሚመጣው ከወጥነት ነው። በፕላኑ ላይ የተቀመጡትን መጠኖች በትክክል መመገብ፣ በቂ ውሃ መጠጣት እና እንቅልፍን በአግባቡ መውሰድ የታለመውን ግብ በአጭር ጊዜ ውስጥ ለማሳካት ወሳኝ ነው።»" if is_am else "Transformation is built by consistency, not perfection. Follow the structure, use the approved swaps when needed, and judge progress across time rather than one meal."}
          </div>
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def build_how_to_use_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], is_client: bool, page_num: int, total_pages: int) -> str:
    is_am = context.normalized_language == "AM"
    steps = [
        ("01", c.get("how_1_title", "የቀኑን መዋቅር ይከተሉ"), c.get("how_1", "በየቀኑ የተጻፉትን ምግቦች እና መጠኖች እንደ ዋና መመሪያዎ ይጠቀሙ።")),
        ("02", c.get("how_2_title", "ሲያስፈልግ ተቀያሪ ይጠቀሙ"), c.get("how_2", "የተፈቀዱ ተቀያሪዎች ፕላኑን ወደ ግምት ሳይቀይሩ ምቾት ይሰጡዎታል።")),
        ("03", c.get("how_3_title", "ወጥነት ከፍጹምነት ይበልጣል"), c.get("how_3", "አብዛኛውን ጊዜ መዋቅሩን ይከተሉ እና ፕላኑን እንደ ቋሚ ስርዓት ይጠቀሙበት።")),
    ]

    steps_html = "".join(f"""
      <div class="card" style="display: flex; gap: 4.5mm; align-items: flex-start; margin-bottom: 3.5mm;">
        <div style="background: #0F172A; color: #FFFFFF; font-size: 16px; font-weight: 700; width: 36px; height: 36px; border-radius: 6px; display: flex; align-items: center; justify-content: center; flex-shrink: 0;">
          {num}
        </div>
        <div>
          <div style="font-family: 'NotoSerifCustom', serif; font-size: 15px; font-weight: 700; color: #0F172A; margin-bottom: 1.2mm;">
            {escape(title)}
          </div>
          <div style="font-size: 13px; color: #475569; line-height: 1.45;">
            {escape(desc)}
          </div>
        </div>
      </div>
    """ for num, title, desc in steps)

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 02" if is_am else "SECTION 02"}</div>
        <h1 class="page-title">{escape(c.get("how_to_use", "ፕላኑን እንዴት ይጠቀሙ?"))}</h1>
        <div class="page-intro">
          {"ይህ የአመጋገብ ፕላን የተዘጋጀው ለዕለታዊ ኑሮዎ ምቹ፣ ተግባራዊ እና በቀላሉ የሚተገበር ሆኖ ነው። የሚከተሉትን 3 ዋና ደረጃዎች ያክብሩ።" if is_am else "This nutrition system is engineered to seamlessly integrate into your daily life. Adhere to these three operational principles."}
        </div>

        {steps_html}

        <div class="card-subtle" style="margin-top: 3.5mm; border-left: 3.5px solid #16A34A; padding: 3.5mm 4.5mm;">
          <div style="font-weight: 700; color: #166534; font-size: 12.5px; margin-bottom: 1.5mm;">
            {"ሳምንታዊ የቅድመ-ዝግጅት ምክሮች" if is_am else "Weekly Preparation Checklist"}
          </div>
          <div style="font-size: 11.5px; color: #334155; line-height: 1.55;">
            {"1. እንደ ሽሮ፣ ፉል እና አትክልት ያሉ ምግቦችን ለ2-3 ቀናት አስቀድመው በማብሰል በማቀዝቀዣ ያስቀምጡ።<br>2. ጥራጥሬዎችን እና የሶያ ስጋን አስቀድመው ዘፍቀው በማስቀመጥ የዝግጅት ሰዓትዎን ያሳጥሩ።<br>3. አትክልቶችን አስቀድመው አጥበውና ከታትፈው በማዘጋጀት በቀላሉ ለመጠቀም ዝግጁ ያድርጉ።" if is_am else "1. Batch-cook staple meals (Shiro, beans, veggies) in advance for 2–3 days.<br>2. Prep and soak soy chunks / legumes in advance for fast morning prep.<br>3. Wash and portion fresh vegetables and complex carbs ahead of busy workdays."}
          </div>
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def build_recipes_page_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], is_client: bool, page_num: int, total_pages: int) -> str:
    """Dedicated spacious page for standardized batch & single-serving recipes actually used in this plan."""
    is_am = context.normalized_language == "AM"
    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 02 · አዘገጃጀት" if is_am else "SECTION 02 · RECIPES"}</div>
        <h1 class="page-title">{"መደበኛ የምግብ አዘገጃጀት መመሪያ" if is_am else "Standardized Recipe Reference"}</h1>
        <div class="page-intro">
          {"ከዚህ በታች ያሉት በዚህ ሳምንት ፕላን ውስጥ ብቻ የተጠቀሱ ምግቦች ናቸው — የ1 ድስት (ባች) እና የ1 ሰው (ድርሻ) ግብዓቶችን ከአሰራር ጋር ያጠቃልላል። ሁልጊዜ በየቀኑ የተጻፈውን የበሰለ ግራም በሚዛን ይመዝኑ።" if is_am else "Only recipes actually used in this plan appear below, with both batch and single-serving ingredient quantities plus prep instructions. Always weigh the cooked grams listed on each day's menu."}
        </div>

        <div class="card" style="margin-top: 2.5mm; padding: 3mm 3.5mm;">
          {_build_dynamic_recipes_table_html(plan, is_am, c)}
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def _build_dynamic_recipes_table_html(plan: dict[str, Any], is_am: bool, c: dict[str, str]) -> str:
    """Render standardized recipes ONLY for recipe_ids actually used in core_week."""
    g_u = c.get("g_unit", "ግ" if is_am else "g")
    # Standardized recipe catalog (ingredients, oil, yield, serving, short method)
    RECIPES: dict[str, tuple[str, str, str, str, str, str]] = {
        "R001": ("ሽሮ ወጥ", "Shiro Wot", "1 ድስት (900 ግ)፦ 200 ግ ሽሮ ዱቄት + 300 ግ ሽንኩርት + 200 ግ ቲማቲም + 50 ግ ፔስት + 30 ግ ዘይት + 10 ግ በርበሬ | 1 ድርሻ (225 ግ)፦ 50 ግ ሽሮ + 75 ግ ሽንኩርት + 50 ግ ቲማቲም + 12 ግ ፔስት + 7 ግ ዘይት", "Batch (900g): 200g shiro + 300g onion + 200g tomato + 50g paste + 30g oil | 1 srv (225g): 50g shiro + 75g onion + 50g tomato + 12g paste + 7g oil", f"900 {g_u}", f"225 {g_u}"),
        "R002": ("ምስር ወጥ", "Misir Wot", "1 ድስት (1,200 ግ)፦ 800 ግ የበሰለ ምስር + 250 ግ ሽንኩርት + 180 ግ ቲማቲም + 25 ግ ዘይት + 40 ግ ፔስት + 12 ግ በርበሬ | 1 ድርሻ (300 ግ)፦ 200 ግ ምስር + 62 ግ ሽንኩርት + 45 ግ ቲማቲም + 10 ግ ፔስት + 6 ግ ዘይት", "Batch (1,200g): 800g cooked lentils + 250g onion + 180g tomato + 40g paste + 25g oil | 1 srv (300g): 200g lentils + 62g onion + 45g tomato + 10g paste + 6g oil", f"1,200 {g_u}", f"300 {g_u}"),
        "R009": ("የጾም ፉል", "Fasting Ful Bowl", "1 ድስት (1,100 ግ)፦ 800 ግ የበሰለ ባቄላ + 150 ግ ቲማቲም + 100 ግ ሽንኩርት + 40 ግ ቃሪያ + 15 ግ ዘይት + 25 ግ ሎሚ | 1 ድርሻ (275 ግ)፦ 200 ግ ባቄላ + 38 ግ ቲማቲም + 25 ግ ሽንኩርት + 10 ግ ቃሪያ + 4 ግ ዘይት", "Batch (1,100g): 800g fava beans + 150g tomato + 100g onion + 40g pepper + 15g oil | 1 srv (275g): 200g beans + 38g tomato + 25g onion + 10g pepper + 4g oil", f"1,100 {g_u}", f"275 {g_u}"),
        "R012": ("የሶያ ጥብስ", "Soy Tibs", "1 ድርሻ (90 ግ ደረቅ ሶያ)፦ ከመዘፈቁ በፊት ደረቁን ይመዝኑ፣ በሙቅ ውሃ 10 ደቂቃ ዘፍቀው ይጭመቁ፤ 60 ግ ሽንኩርት + 40 ግ ቃሪያ + 10 ግ ዘይት + ቅመም", "1 serving (90g dry soy): Weigh dry before soaking, soak 10 min in hot water & squeeze dry; sauté with 60g onion + 40g pepper + 10g oil", f"~290 {g_u}", f"90 {g_u} ደረቅ"),
        "R015": ("የተጠበሰ የቲላፒያ ዓሣ", "Grilled Tilapia Fillet", "1 ድስት (840 ግ)፦ 800 ግ የበሰለ ቲላፒያ + 10 ግ የወይራ ዘይት + 30 ግ ሎሚ | 1 ድርሻ (210–220 ግ)፦ 200–210 ግ ዓሣ + 3 ግ ዘይት + 8 ግ ሎሚ", "Batch (840g): 800g cooked tilapia + 10g olive oil + 30g lemon | 1 srv (210–220g): 200–210g fish + 3g oil + 8g lemon", f"840 {g_u}", f"210 {g_u}"),
        "R017": ("የበሬ ስጋ ወጥ", "Siga Wot", "1 ድስት (1,700 ግ)፦ 800 ግ ስጋ + 550 ግ ሽንኩርት + 180 ግ ቲማቲም + 30 ግ ዘይት + 20 ግ በርበሬ | 1 ድርሻ (300 ግ)፦ 140 ግ ስጋ + 97 ግ ሽንኩርት + 32 ግ ቲማቲም + 5 ግ ዘይት", "Batch (1,700g): 800g beef + 550g onion + 180g tomato + 30g oil | 1 srv (300g): 140g beef + 97g onion + 32g tomato + 5g oil", f"1,700 {g_u}", f"300 {g_u}"),
        "R018": ("የበሬ ስጋ ጥብስ", "Beef Tibs", "1 ድስት (1,200 ግ)፦ 800 ግ ስጋ + 160 ግ ሽንኩርት + 140 ግ ቃሪያ + 80 ግ ቲማቲም + 30 ግ ዘይት | 1 ድርሻ (250 ግ)፦ 167 ግ ስጋ + 33 ግ ሽንኩርት + 29 ግ ቃሪያ + 17 ግ ቲማቲም + 6 ግ ዘይት", "Batch (1,200g): 800g beef + 160g onion + 140g pepper + 80g tomato + 30g oil | 1 srv (250g): 167g beef + 33g onion + 29g pepper + 6g oil", f"1,200 {g_u}", f"250 {g_u}"),
        "R020": ("ምንቸት አብሽ", "Minchet Abish", "1 ድስት (1,400 ግ)፦ 800 ግ የተፈጨ ስጋ + 350 ግ ሽንኩርት + 160 ግ ቲማቲም + 30 ግ ዘይት + 15 ግ በርበሬ | 1 ድርሻ (260 ግ)፦ 149 ግ ስጋ + 65 ግ ሽንኩርት + 30 ግ ቲማቲም + 6 ግ ዘይት", "Batch (1,400g): 800g lean ground beef + 350g onion + 160g tomato + 30g oil | 1 srv (260g): 149g beef + 65g onion + 30g tomato + 6g oil", f"1,400 {g_u}", f"260 {g_u}"),
        "R021": ("የእንቁላል ፍርፍር", "Egg Firfir", "1 ድስት (1,200 ግ)፦ 400 ግ እንቁላል + 400 ግ እንጀራ + 150 ግ ሽንኩርት + 180 ግ ቲማቲም + 20 ግ ዘይት | 1 ድርሻ (260 ግ)፦ 87 ግ እንቁላል + 87 ግ እንጀራ + 33 ግ ሽንኩርት + 39 ግ ቲማቲም + 4 ግ ዘይት", "Batch (1,200g): 400g eggs + 400g injera + 150g onion + 180g tomato + 20g oil | 1 srv (260g): 87g eggs + 87g injera + 33g onion + 39g tomato + 4g oil", f"1,200 {g_u}", f"260 {g_u}"),
        "R023": ("ቀይ ወጥ", "Beef Key Wot", "1 ድስት (1,600 ግ)፦ 700 ግ ስጋ + 400 ግ ድንች + 250 ግ ሽንኩርት + 150 ግ ካሮት + 20 ግ ዘይት | 1 ድርሻ (320 ግ)፦ 140 ግ ስጋ + 80 ግ ድንች + 50 ግ ሽንኩርት + 30 ግ ካሮት + 4 ግ ዘይት", "Batch (1,600g): 700g beef + 400g potato + 250g onion + 150g carrot + 20g oil | 1 srv (320g): 140g beef + 80g potato + 50g onion + 30g carrot + 4g oil", f"1,600 {g_u}", f"320 {g_u}"),
        "R027": ("የቱና ፓስታ", "Tuna Pasta", "1 ድስት (1,600 ግ)፦ 600 ግ ቱና + 800 ግ ፓስታ + 100 ግ ቲማቲም + 80 ግ ኪያር + 20 ግ ዘይት | 1 ድርሻ (400 ግ)፦ 150 ግ የተጣራ ቱና + 200 ግ ፓስታ + 25 ግ ቲማቲም + 20 ግ ኪያር + 5 ግ ዘይት", "Batch (1,600g): 600g tuna + 800g pasta + 100g tomato + 80g cucumber + 20g oil | 1 srv (400g): 150g tuna + 200g pasta + 25g tomato + 20g cucumber + 5g oil", f"1,600 {g_u}", f"400 {g_u}"),
    }
    METHODS_AM = {
        "R001": "ሽንኩርትና ቲማቲም በዘይት ጠብሰው፣ ዱቄቱን በውሃ እያበጠሩ 15 ደቂቃ ያብስሉ።",
        "R002": "ሽንኩርት፣ በርበሬና ቲማቲም ጠብሰው ምስሩን ጨምረው 20 ደቂቃ ያንተከትኩ።",
        "R009": "ባቄላውን አፍልተው፣ ቲማቲም፣ ሽንኩርት፣ ቃሪያ፣ ዘይትና ሎሚ ቀላቅለው ያቅርቡ።",
        "R012": "ደረቅ ሶያውን መዝነው በሙቅ ውሃ ዘፍቀው ይጭመቁ፤ ከሽንኩርት፣ ቃሪያና ዘይት ጋር 6–8 ደቂቃ ይጥበሱ።",
        "R015": "ዓሣውን በሎሚና ትንሽ ዘይት ቀብተው በምጣድ ወይም መጋገሪያ 6–8 ደቂቃ ይጥበሱ።",
        "R017": "ሽንኩርቱንና በርበሬውን አብስለው ስጋውን ጨምረው በዝቅተኛ እሳት ያብስሉ።",
        "R018": "ስጋውን በመጠነኛ ዘይትና ሽንኩርት በከፍተኛ እሳት 8–10 ደቂቃ ይጥበሱ።",
        "R020": "ሽንኩርት፣ በርበሬና የተፈጨ ስጋ አብስለው እስኪበስል በዝቅተኛ እሳት ያንተከትኩ።",
        "R021": "ሽንኩርትና ቲማቲም በዘይት ጠብሰው፣ የተቀቀለ እንቁላልና እንጀራ ጨምረው ያቀላቅሉ።",
        "R023": "ስጋውን ከሽንኩርትና ዘይት ጋር አብስለው፣ ድንችና ካሮት ጨምረው ያብስሉ።",
        "R027": "የበሰለ ፓስታ፣ ቱና (ውሃው የተጣራ)፣ ቲማቲም፣ ኪያርና የወይራ ዘይት ይቀላቅሉ።",
    }
    METHODS_EN = {
        "R001": "Sauté onion & tomato in oil, whisk in shiro flour with water, simmer 15 min.",
        "R002": "Cook onion, berbere & tomato, add lentils, simmer 20 min.",
        "R009": "Warm fava beans, mash lightly, top with diced tomato, onion, pepper, oil & lemon.",
        "R012": "Weigh dry soy, soak 10 min in hot water, squeeze dry, sear with onion, pepper & oil 6–8 min.",
        "R015": "Brush fillet with lemon & oil, grill or pan-sear 6–8 min until flaky.",
        "R017": "Simmer onion & berbere in oil, add lean beef, cook until tender.",
        "R018": "Sear lean beef with onion, pepper & oil over medium-high heat 8–10 min.",
        "R020": "Brown minced lean beef with onion, berbere, garlic & tomato; simmer until done.",
        "R021": "Sauté onion & tomato in oil, fold in boiled eggs & torn injera, warm through.",
        "R023": "Cook beef with onion, garlic & oil; add potato & carrot until tender.",
        "R027": "Toss cooked pasta with drained tuna, tomato, cucumber & olive oil.",
    }
    used_rids: list[str] = []
    has_soy = False
    for d in plan.get("core_week") or []:
        for m in d.get("meals") or []:
            for it in m.get("items") or []:
                rid = str(it.get("recipe_id") or "")
                fid = str(it.get("food_id") or "")
                if fid == "P009":
                    has_soy = True
                if rid in RECIPES and rid not in used_rids:
                    used_rids.append(rid)
    if has_soy and "R012" not in used_rids:
        used_rids.append("R012")
    if not used_rids:
        used_rids = ["R001", "R002", "R023"]
    rows = []
    for rid in used_rids:
        name_am, name_en, ing_am, ing_en, yld, srv = RECIPES[rid]
        nm = name_am if is_am else name_en
        ing = ing_am if is_am else ing_en
        meth = (METHODS_AM if is_am else METHODS_EN).get(rid, "")
        rows.append(
            f'<tr>'
            f'<td style="padding: 1.0mm 1.5mm; font-weight: 700; white-space: nowrap;">{nm}</td>'
            f'<td style="padding: 1.0mm 1.5mm; line-height: 1.25;">{ing}<br><span style="color:#64748B;">{meth}</span></td>'
            f'<td style="padding: 1.0mm 1.5mm; font-weight: 700; white-space: nowrap;">{yld}</td>'
            f'<td style="padding: 1.0mm 1.5mm; font-weight: 700; color: #0369A1; white-space: nowrap;">{srv}</td>'
            f'</tr>'
        )
    return (
        '<table class="modern-table" style="margin-top: 0; font-size: 8.4px;">'
        '<thead><tr>'
        f'<th style="padding: 1.1mm 1.5mm;">{"ምግብ" if is_am else "Dish"}</th>'
        f'<th style="padding: 1.1mm 1.5mm;">{"ግብዓቶች፣ ዘይት እና አሰራር (ለ1 ድስት)" if is_am else "Ingredients, Oil & Prep (1 Batch)"}</th>'
        f'<th style="padding: 1.1mm 1.5mm;">{"ምርት" if is_am else "Yield"}</th>'
        f'<th style="padding: 1.1mm 1.5mm;">{"መደበኛ ድርሻ" if is_am else "Std. Serving"}</th>'
        '</tr></thead>'
        f'<tbody>{"".join(rows)}</tbody></table>'
    )


def build_rotation_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], is_client: bool, page_num: int, total_pages: int) -> str:
    is_am = context.normalized_language == "AM"
    rotation = plan.get("rotation") or []
    weeks: dict[int, set[str]] = {}
    for row in rotation:
        weeks.setdefault(int(row.get("week") or 1), set()).add(str(row.get("mode") or "PRIMARY"))
    if not weeks:
        weeks = {1: {"PRIMARY"}}

    rows_html = []
    for week, modes in sorted(weeks.items()):
        mode = "SWAP" if "SWAP" in modes else "PRIMARY"
        mode_text = c.get("swap_rotation", "የልውውጥ ሳምንት") if mode == "SWAP" else c.get("primary", "ዋና ሳምንት")
        badge_style = "background: #FEF3C7; color: #B45309;" if mode == "SWAP" else "background: #E0F2FE; color: #0369A1;"
        rows_html.append(f"""
          <tr>
            <td style="font-weight: 700; width: 30%;">
              {c.get('week', 'ሳምንት' if is_am else 'Week')} {week}
            </td>
            <td>
              <span style="display: inline-block; padding: 2px 8px; border-radius: 4px; font-weight: 700; font-size: 11px; {badge_style}">
                {escape(mode_text)}
              </span>
            </td>
          </tr>
        """)

    fasting_dates = [str(row.get("date")) for row in rotation if row.get("core_source") == "FASTING"]
    fasting_banner = ""
    if fasting_dates:
        lbl = "የወቅታዊ ጾም መዋቅር የሚጠቀሙ ቀናት: " if is_am else "Dates designated for seasonal fasting core: "
        fasting_banner = f"""
        <div style="margin-top: 4mm; background: #FEF2F2; border: 1px solid #FECACA; border-radius: 6px; padding: 2.5mm 3.5mm; font-size: 11.5px; color: #991B1B;">
          <strong>{lbl}</strong> {escape(", ".join(fasting_dates))}
        </div>
        """

    duration_days = int((plan.get("product") or {}).get("duration_days") or 7)
    total_weeks = max(1, duration_days // 7)
    train_days = int(
        (plan.get("profile_summary") or {}).get("training_days_per_week")
        or (plan.get("answers") or {}).get("training_days_per_week")
        or 3
    )
    train_days = max(1, min(7, train_days))

    all_phase_cards = [
        {
            "week_title": "ሳምንት 01" if is_am else "Week 01",
            "badge_title": "ምዕራፍ 1" if is_am else "Phase 1",
            "badge_style": "background: #E0F2FE; color: #0369A1;",
            "sub": "መሰረታዊ ግንባታ" if is_am else "Foundation",
            "bullets": [
                "ወጥ የሆነ የምግብ ሰዓትና የውሃ አወሳሰድ ልማድ መመስረት።" if is_am else "Establish meal timing consistency and hydration baseline.",
                "የምግብ መጠኖችን በመዳፍ እና ሲኒ መለካት መልመድ።" if is_am else "Measure consistent portions using familiar household utensils.",
            ],
        },
        {
            "week_title": "ሳምንት 02" if is_am else "Week 02",
            "badge_title": "ምዕራፍ 2" if is_am else "Phase 2",
            "badge_style": "background: #FEF3C7; color: #B45309;",
            "sub": "ልውውጥ እና ቅልጥፍና" if is_am else "Swap Diversity",
            "bullets": [
                "ተመሳሳይ ምግቦችን ያለ ማክሮ መዛባት መለዋወጥ።" if is_am else "Introduce calculated food swaps without macro deviation.",
                "የስራና የልምምድ ቀናትን የሃይል ሚዛን መጠበቅ።" if is_am else "Optimize daily energy availability and recovery.",
            ],
        },
        {
            "week_title": "ሳምንት 03" if is_am else "Week 03",
            "badge_title": "ምዕራፍ 3" if is_am else "Phase 3",
            "badge_style": "background: #DCFCE7; color: #15803D;",
            "sub": "የ3ኛ ሳምንት ግምገማ" if is_am else "Week 3 Trend Review",
            "bullets": [
                "የ2–3 ሳምንታት የጠዋት ክብደትና የወገብ አማካይ ለውጥን መገምገም።" if is_am else "Review 2–3 week averages of morning weight, waist, steps, and energy.",
                "ውጤት እየቀጠለ ከሆነ ካሎሪውን ማስቀጠል፤ ለ2–3 ሳምንታት ከቆመ ከአሰልጣኝዎ ማረጋገጫ በኋላ ብቻ 100–150 ኪ.ካሎሪ መቀነስ።" if is_am else "Keep current calories if trending down; only trim 100–150 kcal after coach approval if flat for 2–3 weeks.",
            ],
        },
        {
            "week_title": "ሳምንት 04" if is_am else "Week 04",
            "badge_title": "ምዕራፍ 4" if is_am else "Phase 4",
            "badge_style": "background: #F3E8FF; color: #7E22CE;",
            "sub": "ከፍተኛ ውጤት" if is_am else "Peak Conditioning",
            "bullets": [
                "የተገኙትን ውጤቶች ማጠናከር እና ዘላቂ ልማድ ማድረግ።" if is_am else "Consolidate body composition into permanent habits.",
                "ለቀጣዩ የለውጥ ምዕራፍ የሰውነት ዝግጁነት ማረጋገጥ።" if is_am else "Finalize milestone assessments for long-term lifestyle.",
            ],
        },
    ]

    active_phase_cards = all_phase_cards[:total_weeks]
    grid_style = "grid-template-columns: 1fr;" if total_weeks == 1 else "grid-template-columns: 1fr 1fr;"
    phase_cards_html = []
    for p in active_phase_cards:
        b_items = "".join(f"<li>{b}</li>" for b in p["bullets"])
        phase_cards_html.append(f"""
            <div class="phase-card">
              <div class="phase-header">
                <span class="phase-title">{p['week_title']}</span>
                <span class="phase-badge" style="{p['badge_style']}">{p['badge_title']}</span>
              </div>
              <div style="font-size: 10.5px; font-weight: 700; color: #0F172A; margin-bottom: 1mm;">{p['sub']}</div>
              <ul class="phase-bullets">
                {b_items}
              </ul>
            </div>
        """)

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 03" if is_am else "SECTION 03"}</div>
        <h1 class="page-title">{escape(c.get("month_map", "የፕላንዎ ካርታ"))}</h1>
        <div class="page-intro">
          {escape(c.get("core_rotation_note", "7 ቀናት = አንድ የተገመገመ ዋና ሳምንት። የ14 እና 30 ቀን ፕላኖች ይህንኑ የተረጋገጠ መዋቅር በሳምንታዊ ዑደት ይጠቀማሉ።"))}
        </div>

        <div class="card" style="padding: 0; overflow: hidden; margin-bottom: 3.5mm;">
          <table class="modern-table" style="margin-top: 0;">
            <thead>
              <tr>
                <th>{"ሳምንት" if is_am else "Week"}</th>
                <th>{"የሳምንቱ አወቃቀር" if is_am else "Rotation Structure"}</th>
              </tr>
            </thead>
            <tbody>
              {"".join(rows_html)}
            </tbody>
          </table>
        </div>

        {fasting_banner}

        <div style="margin-top: 3.5mm;">
          <div style="font-family: 'NotoSerifCustom', serif; font-size: 12.5px; font-weight: 700; color: #0F172A; margin-bottom: 2mm;">
            {"የሳምንታት የለውጥ ጉዞ እና የደረጃ ካርታ" if is_am else "Multi-Week Progression Roadmap"}
          </div>
          <div class="phase-grid" style="{grid_style}">
            {"".join(phase_cards_html)}
          </div>
        </div>

        <div class="card-subtle" style="margin-top: 3mm;">
          <div style="font-weight: 700; color: #0F172A; font-size: 12px; margin-bottom: 1mm;">
            {"የምግብ ዑደት ስትራቴጂ" if is_am else "Rotation Strategy"}
          </div>
          <div style="font-size: 11px; color: #475569; line-height: 1.4;">
            {("የምግብ ዑደቱ ዋና ዓላማ ሰውነት በአንድ አይነት ምግብ እንዳይሰለችና የተለያዩ ንጥረ ነገሮችን እንዲያገኝ ማድረግ ነው። በዋናው ሳምንት የተዘረዘሩትን ምግቦች ከለመዱ በኋላ በልውውጥ ሳምንት አማራጭ ምግቦችን በቀላሉ መተካት ይችላሉ።" + (" <strong>በ30-ቀን ፕላን ላይ ቀናት 29–30 የቀን 01 እና የቀን 02 ድግግሞሽ ናቸው።</strong>" if duration_days >= 29 else "")) if is_am else ("The purpose of structured rotation is dietary variety without macro drift. Once the primary week is familiar, swap rotations provide flavor diversity while keeping targets steady." + (" <strong>Days 29–30 repeat Days 01 and 02.</strong>" if duration_days >= 29 else ""))}
          </div>
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def build_day_html(
    day: dict[str, Any],
    day_idx: int,
    context: DocumentContext,
    c: dict[str, str],
    is_client: bool,
    page_num: int,
    total_pages: int,
    is_fasting_core: bool = False,
) -> str:
    is_am = context.normalized_language == "AM"
    totals = day.get("totals") or {}
    meals = day.get("meals") or []
    day_num = int(day.get("day_index", day_idx)) + 1
    raw_day_name = str(day.get("day_name") or "").strip()
    date_str = str(day.get("date") or "").strip()

    if (not raw_day_name or raw_day_name.lower() in ("day", "none", "")) and date_str:
        try:
            from datetime import datetime
            dt = datetime.strptime(date_str, "%Y-%m-%d")
            raw_day_name = dt.strftime("%A")
        except Exception:
            raw_day_name = "Monday"

    day_name = day_label(raw_day_name or "Monday", context.normalized_language)
    prefix = (c.get("day_prefix") or ("ቀን" if is_am else "DAY")).strip()
    if is_fasting_core:
        title_text = f"የገና ጾም ተዘዋዋሪ ፕላን · {prefix} {day_num:02d} · {day_name}" if is_am else f"Gena Fasting Plan · Day {day_num:02d} · {day_name}"
    else:
        title_text = f"{prefix} {day_num:02d} · {day_name}"
        if date_str:
            title_text += f" ({date_str})"

    fasting_chip = ""
    if day.get("fasting") or is_fasting_core:
        fasting_chip = f'<span style="background: #FEF3C7; color: #B45309; font-size: 10px; font-weight: 700; padding: 2px 7px; border-radius: 4px; margin-left: 2mm;">{escape(c.get("fasting_day", "የጾም ቀን"))}</span>'

    # Macro pills - exactly sum visible meal card integers so headers match cards perfectly
    m_kcals = [int(round(float((m.get('macros') or m.get('totals') or {}).get('kcal') or 0))) for m in meals]
    m_prots = [int(round(float((m.get('macros') or m.get('totals') or {}).get('protein') or 0))) for m in meals]
    m_carbs = [int(round(float((m.get('macros') or m.get('totals') or {}).get('carbs') or 0))) for m in meals]
    m_fats = [int(round(float((m.get('macros') or m.get('totals') or {}).get('fat') or 0))) for m in meals]

    k_num = sum(m_kcals) if m_kcals else (totals.get('kcal') or 0)
    p_num = sum(m_prots) if m_prots else (totals.get('protein') or 0)
    c_num = sum(m_carbs) if m_carbs else (totals.get('carbs') or 0)
    f_num = sum(m_fats) if m_fats else (totals.get('fat') or 0)

    kcal_val = f"{rounded(k_num)} {c.get('macro_kcal', 'ካሎሪ' if is_am else 'kcal')}"
    prot_val = f"{rounded(p_num)} {c.get('g_unit', 'ግ' if is_am else 'g')}"
    carb_val = f"{rounded(c_num)} {c.get('g_unit', 'ግ' if is_am else 'g')}"
    fat_val = f"{rounded(f_num)} {c.get('g_unit', 'ግ' if is_am else 'g')}"

    macro_banner_html = f"""
    <div class="macro-banner">
      <div class="macro-pill">
        <div class="label">{"የቀን ካሎሪ" if is_am else "Calories"}</div>
        <div class="val">{kcal_val}</div>
      </div>
      <div class="macro-pill">
        <div class="label">{"ፕሮቲን" if is_am else "Protein"}</div>
        <div class="val">{prot_val}</div>
      </div>
      <div class="macro-pill">
        <div class="label">{"ካርቦሃይድሬት" if is_am else "Carbs"}</div>
        <div class="val">{carb_val}</div>
      </div>
      <div class="macro-pill">
        <div class="label">{"ቅባት" if is_am else "Fat"}</div>
        <div class="val">{fat_val}</div>
      </div>
    </div>
    """

    # Build meal cards
    g_lbl = c.get("g_unit", "ግ" if is_am else "g")
    meal_cards_html = []
    for meal in meals:
        slot = slot_label(str(meal.get("slot") or "Meal"), context.normalized_language)
        meal_title = str(meal.get("meal_name") or "Meal")
        template_id = str(meal.get("template_id") or "")
        if is_am:
            if template_id:
                meal_title = local_template_name(template_id, meal_title, context.normalized_language)
            elif meal.get("recipe_ids"):
                meal_title = local_recipe_name(meal["recipe_ids"][0], meal_title, context.normalized_language)
            else:
                items = meal.get("items") or []
                if items:
                    meal_title = local_food_name(str(items[0].get("food_id") or ""), meal_title, context.normalized_language)
        if "ፋል" in meal_title:
            meal_title = meal_title.replace("የጾም ፋል", "የጾም ፉል").replace("ፋል", "ፉል")

        meal_fids = {str(it.get("food_id") or "") for it in (meal.get("items") or [])}
        if "A015" in meal_fids and "P014" not in meal_fids:
            if "የአኩሪ አተር ወተት" in meal_title:
                meal_title = meal_title.replace("የአኩሪ አተር ወተት", "ወተት")
            if "soy milk" in meal_title.lower():
                meal_title = re.sub(r"soy milk", "milk", meal_title, flags=re.I)
        if "A015" in meal_fids and "A014" not in meal_fids:
            if "እርጎ" in meal_title or template_id in ("MN-B02", "MF-B02", "MF-B07", "R025") or "yogurt" in meal_title.lower():
                meal_title = "አጃ (ኦትስ) ከወተት፣ ሙዝ እና ለውዝ ጋር" if is_am else "Oatmeal with milk, banana and peanuts"

        m_macros = meal.get("macros") or {}
        if is_am:
            macro_sub = f"{rounded(m_macros.get('kcal'))} ካሎሪ · ፕሮቲን {rounded(m_macros.get('protein'))}ግ · ካርቦሃይድሬት {rounded(m_macros.get('carbs'))}ግ · ቅባት {rounded(m_macros.get('fat'))}ግ"
        else:
            macro_sub = f"{rounded(m_macros.get('kcal'))} kcal · P {rounded(m_macros.get('protein'))}g · C {rounded(m_macros.get('carbs'))}g · F {rounded(m_macros.get('fat'))}g"

        # Food items
        item_lines = []
        for item in meal.get("items") or []:
            fid = str(item.get("food_id") or "")
            if item.get("recipe_id"):
                name = local_recipe_name(item["recipe_id"], str(item.get("recipe_name") or item.get("food_name") or "Recipe"), context.normalized_language)
            else:
                name = local_food_name(fid, str(item.get("food_name") or "Food"), context.normalized_language)
                if fid in ("T001", "T002"):
                    m_title_lower = meal_title.lower()
                    has_cooked = any(w in m_title_lower for w in ("wot", "tibs", "firfir", "stew", "alicha", "shiro", "misir", "ወጥ", "ጥብስ", "ፍርፍር", "አልጫ", "እንቁላል", "የበሬ", "የዶሮ", "ስጋ", "ዓሣ", "የተጠበሰ", "tilapia", "fish"))
                    if has_cooked:
                        name = ("የሱፍ ዘይት (ለማብሰያ)" if fid == "T002" else "የወይራ ዘይት (ለማብሰያ)") if is_am else ("Sunflower oil (for cooking)" if fid == "T002" else "Olive oil (for cooking)")

            raw_grams = float(item.get('grams') or 0)
            if not raw_grams or raw_grams <= 0:
                raw_grams = float(item.get("prepared_grams") or item.get("standard_grams") or 100.0)

            if item.get("recipe_id") == "R026":
                raw_grams = 450.0
                grams = f"450 {g_lbl}"
            elif fid == "A011":
                egg_cnt = max(1, int(round(raw_grams / 50.0)))
                grams_clean = egg_cnt * 50
                grams = f"{grams_clean} {g_lbl}"
                familiar_str = f"{egg_cnt} ፍሬ" if is_am else f"{egg_cnt} whole eggs"
            elif fid in ("A015", "P014"):
                grams = f"{rounded(raw_grams)} {g_lbl}"
                if round(raw_grams) == 200:
                    familiar_str = "በግምት ሶስት አራተኛ ትልቅ ብርጭቆ" if is_am else "about ¾ large glass"
                elif 240 <= round(raw_grams) <= 260:
                    familiar_str = "በግምት 1 ትልቅ ብርጭቆ" if is_am else "about 1 large glass"
                else:
                    familiar_str = familiar_portion(raw_grams / 250.0, "1 large glass", language="AM" if is_am else "EN")
            else:
                grams = f"{rounded(raw_grams)} {g_lbl}"
                if fid == "C001":
                    inj_g = round(raw_grams)
                    if inj_g >= 200:
                        familiar_str = "2 መካከለኛ የተጠቀለለ እንጀራ" if is_am else "2 medium rolled pieces"
                    elif inj_g >= 150:
                        familiar_str = "1 ከግማሽ መካከለኛ የተጠቀለለ እንጀራ" if is_am else "1 ½ medium rolled pieces"
                    elif inj_g >= 100:
                        familiar_str = "1 መካከለኛ የተጠቀለለ እንጀራ" if is_am else "1 medium rolled piece"
                    else:
                        familiar_str = "ግማሽ መካከለኛ የተጠቀለለ እንጀራ" if is_am else "½ medium rolled piece"
                elif fid == "C020":
                    cakes = max(1, int(round(raw_grams / 10.0)))
                    familiar_str = f"{cakes} የሩዝ ኬክ" if is_am else (f"{cakes} rice cake" if cakes == 1 else f"{cakes} rice cakes")
                elif fid in ("A016", "A018"):
                    familiar_str = "በሚዛን ይመዝኑ።" if is_am else "weigh on kitchen scale"
                elif fid == "P009":
                    familiar_str = "ከመዘፈቁ በፊት በደረቁ ይመዝኑ።" if is_am else "weigh dry before soaking"
                elif fid in ("T001", "T002"):
                    if raw_grams <= 6.0:
                        familiar_str = "about 1 teaspoon" if not is_am else "1 የሻይ ማንኪያ"
                    else:
                        tbsp = max(0.25, round((raw_grams / 14.0) * 4) / 4)
                        u = "level tablespoon" if tbsp <= 1.0 else "level tablespoons"
                        familiar_str = f"about {tbsp:g} {u}" if not is_am else f"{tbsp:g} የተስተካከለ የሾርባ ማንኪያ"
                elif fid == "C007":
                    if raw_grams >= 90.0:
                        familiar_str = "በግምት 1 ከሩብ ሲኒ ጥሬ" if is_am else "about 1 ¼ cups dry"
                    elif raw_grams >= 72.0:
                        familiar_str = "1 ሲኒ ጥሬ" if is_am else "1 cup dry"
                    elif raw_grams >= 52.0:
                        familiar_str = "ሶስት አራተኛ ሲኒ ጥሬ" if is_am else "¾ cup dry"
                    elif raw_grams >= 35.0:
                        familiar_str = "ግማሽ ሲኒ ጥሬ" if is_am else "½ cup dry"
                    else:
                        familiar_str = "ሩብ ሲኒ ጥሬ" if is_am else "¼ cup dry"
                elif fid == "T003" and 35.0 <= raw_grams <= 45.0:
                    familiar_str = "about 1.5 small handfuls" if not is_am else "1 ከግማሽ አነስተኛ ጭብጥ"
                elif fid == "F012" and 60.0 <= raw_grams <= 85.0:
                    familiar_str = "about 5–6 large dates" if not is_am else "5–6 ትላልቅ ቴምር"
                else:
                    familiar = str(item.get("familiar_am") or item.get("familiar") or "").strip()
                    if "goat" in familiar.lower() or "oats (dry)" in familiar.lower():
                        familiar_str = "about 1 cup dry" if not is_am else "1 ሲኒ ጥሬ"
                    elif "roasted peanuts" in familiar.lower() and re.search(r"\d+\s*g", familiar):
                        familiar_str = "about 1.5 small handfuls" if not is_am else "1 ከግማሽ አነስተኛ ጭብጥ"
                    elif "dates (dried)" in familiar.lower() and re.search(r"\d+\s*g", familiar):
                        familiar_str = "about 5–6 large dates" if not is_am else "5–6 ትላልቅ ቴምር"
                    elif familiar:
                        if is_am:
                            familiar_str = familiar_portion(1.0, familiar, language="AM")
                        else:
                            familiar_str = familiar
                    else:
                        familiar_str = ""

            # Sub-recipe clarity for composite items
            if "tuna pasta" in name.lower() or item.get("recipe_id") == "R027":
                familiar_str = (
                    "150g drained tuna + 200g cooked whole-wheat pasta + 25g tomato + 20g cucumber + 5g olive oil"
                    if not is_am
                    else "150ግ የተጣራ ቱና + 200ግ የበሰለ የሙሉ ስንዴ ፓስታ + 25ግ ቲማቲም + 20ግ ኪያር + 5ግ የወይራ ዘይት"
                )
            elif "avocado toast" in name.lower() or item.get("recipe_id") == "R028":
                familiar_str = "2 whole eggs + 2 slices bread + 0.5 avocado" if not is_am else "2 እንቁላል + 2 ስላይስ ዳቦ + ግማሽ አቮካዶ"
            elif "chicken rice bowl" in name.lower() or item.get("recipe_id") == "R026":
                familiar_str = "150g cooked chicken breast + 300g cooked rice" if not is_am else "150ግ የበሰለ የዶሮ ስጋ + 300ግ የበሰለ ሩዝ"
            elif "lentil rice bowl" in name.lower() or item.get("recipe_id") == "R011":
                familiar_str = "250g cooked lentils + 350g cooked brown rice" if not is_am else "250ግ የበሰለ ምስር + 350ግ የበሰለ ቡናማ ሩዝ"
            elif "yogurt oat bowl" in name.lower() or item.get("recipe_id") == "R025":
                familiar_str = "1 large bowl yogurt with oats & fruit" if not is_am else "1 ትልቅ ሰሃን እርጎ በአጃና ፍራፍሬ"
            elif (
                item.get("recipe_id") in ("R001", "R002", "R003", "R004", "R005", "R006", "R007", "R008", "R014", "R016", "R017", "R020", "R023")
                or "ladle" in familiar_str.lower()
                or "ጭልፋ" in familiar_str
                or "weigh after cooking" in familiar_str.lower()
            ):
                familiar_str = "ከበሰለ በኋላ በሚዛን ይመዝኑ።" if is_am else "weigh cooked portion on kitchen scale"
            elif familiar_str:
                m_srv = re.search(r"about\s+([\d.]+)\s+standard\s+serving", familiar_str, flags=re.I)
                if m_srv:
                    val = float(m_srv.group(1))
                    q = max(1.0, round(val * 4) / 4)
                    familiar_str = f"about {q:g} standard serving"

            if familiar_str:
                familiar_str = familiar_str.strip()
                if familiar_str.startswith("(") and familiar_str.endswith(")"):
                    familiar_str = familiar_str[1:-1].strip()
                m_nest = re.search(r"በግምት\s*\d+\s*ግ\s*\((በግምት\s*[^)]+)\)", familiar_str)
                if m_nest:
                    familiar_str = m_nest.group(1).strip()
                m_nest2 = re.search(r"\((በግምት\s*[^)]+)\)", familiar_str)
                if m_nest2:
                    familiar_str = m_nest2.group(1).strip()
                familiar_str = re.sub(r"^በግምት\s*\d+\s+(?=(?:ከመዘፈቁ|በሚዛን|ከበሰለ))", "", familiar_str).strip()
                line_html = f'<div class="meal-item-line">• <strong>{escape(name)}</strong> — {grams} <span style="color: #64748B;">({escape(familiar_str)})</span></div>'
            else:
                line_html = f'<div class="meal-item-line">• <strong>{escape(name)}</strong> — {grams}</div>'

            # Clean double em-dashes and any nested parentheses
            line_html = re.sub(r"\(በግምት\s*\d+\s*ግ\s*\((በግምት\s*[^)]+)\)\)", r"(\1)", line_html)
            line_html = re.sub(r"\(\(([^()]+)\)\)", r"(\1)", line_html)
            line_html = re.sub(r"—{2,}", " — ", line_html)
            line_html = re.sub(r"—\s*—", " — ", line_html)
            line_html = re.sub(r"--+", " — ", line_html)
            line_html = re.sub(r"\s+—\s+", " — ", line_html)
            item_lines.append(line_html)

        # Swap option
        swap_html = ""
        exchanges = meal.get("exchange_options") or meal.get("exchanges") or []
        meal_fids = {str(it.get("food_id") or "") for it in (meal.get("items") or [])}

        chosen_ex = None
        # 1. Look for primary carb swap first (Injera, Potato, Rice, Oats, Bread)
        for ex in exchanges:
            for_fid = str(ex.get("for_food_id") or "")
            if for_fid in ("C001", "C010", "C011", "C003", "C007", "C005", "C008") and ex.get("options"):
                valid_opts = [o for o in ex["options"] if str(o.get("food_id") or "") not in meal_fids]
                if valid_opts:
                    chosen_ex = dict(ex)
                    chosen_ex["options"] = valid_opts
                    break

        # 2. Look for primary protein swap (Ayib, Eggs, Meat, Fish)
        if not chosen_ex:
            for ex in exchanges:
                for_fid = str(ex.get("for_food_id") or "")
                if for_fid in ("A018", "A011", "A001", "A002", "A007", "A008", "P010", "P001") and ex.get("options"):
                    valid_opts = [o for o in ex["options"] if str(o.get("food_id") or "") not in meal_fids]
                    if valid_opts:
                        chosen_ex = dict(ex)
                        chosen_ex["options"] = valid_opts
                        break

        # 3. Fallback to any valid swap
        if not chosen_ex and exchanges:
            for ex in exchanges:
                valid_opts = [o for o in ex.get("options", []) if str(o.get("food_id") or "") not in meal_fids]
                if valid_opts:
                    chosen_ex = dict(ex)
                    chosen_ex["options"] = valid_opts
                    break

        if chosen_ex and chosen_ex.get("options"):
            from .helpers import format_swap_text
            opt = dict(chosen_ex["options"][0])
            opt["for_food_id"] = chosen_ex.get("for_food_id") or ""
            if opt.get("recipe_id"):
                opt["food_name"] = local_recipe_name(opt["recipe_id"], str(opt.get("recipe_name") or opt.get("food_name") or ""), "EN")
                opt["food_name_am"] = local_recipe_name(opt["recipe_id"], str(opt.get("recipe_name") or opt.get("food_name") or ""), "AM")
            else:
                fid = str(opt.get("food_id") or "")
                opt["food_name"] = local_food_name(fid, str(opt.get("food_name") or ""), "EN")
                opt["food_name_am"] = local_food_name(fid, str(opt.get("food_name_am") or opt.get("food_name") or ""), "AM")

            if not opt.get("swap_type"):
                opt["swap_type"] = chosen_ex.get("swap_type") or ""

            swap_text = format_swap_text(meal, opt, is_am=is_am)
            swap_text = re.sub(r"—{2,}", " — ", swap_text)
            swap_text = re.sub(r"—\s*—", " — ", swap_text)
            swap_text = re.sub(r"--+", " — ", swap_text)
            swap_text = re.sub(r"\s+—\s+", " — ", swap_text)
            swap_html = f'<div class="meal-swap">{escape(swap_text)}</div>'

        meal_cards_html.append(f"""
        <div class="meal-card">
          <div class="meal-header">
            <div class="meal-title-group">
              <span class="slot-tag">{escape(slot)}</span>
              <span class="meal-title">{escape(meal_title)}</span>
            </div>
            <div class="meal-macros">{macro_sub}</div>
          </div>
          <div class="meal-items">
            {"".join(item_lines)}
          </div>
          {swap_html}
        </div>
        """)

    # Pick daily coach wisdom tip (mod by day index)
    tips_pool = _DAILY_COACH_TIPS_AM if is_am else _DAILY_COACH_TIPS_EN
    tip = tips_pool[day_idx % len(tips_pool)]

    # Dynamic hydration range (baseline adjusted for heat, sweat, and training load)
    water_target_l = float(getattr(context, "hydration_target_l", None) or 2.5)
    water_low_l = max(2.2, round(water_target_l - 0.7, 1))
    glasses_count = int(round(water_target_l / 0.25))
    droplet_svg = '<svg style="vertical-align: -2px; margin-right: 5px; display: inline-block;" width="14" height="14" viewBox="0 0 24 24" fill="#0284C7"><path d="M12 2.69l5.66 5.66a8 8 0 1 1-11.31 0z"/></svg>'
    h_cups = "".join('<span class="cup-circle"></span>' for _ in range(min(glasses_count, 16)))
    htitle = f"{droplet_svg} {water_low_l:.1f}–{water_target_l:.1f} ሊትር / ቀን (በሙቀት፣ ላብ እና ልምምድ ይለያያል · በምግብ ጊዜም ይቻላል)" if is_am else f"{droplet_svg} {water_low_l:.1f}–{water_target_l:.1f} L / day (adjust for heat, sweat & training · water with meals is fine)"

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div style="display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 2mm;">
          <h1 class="page-title" style="margin-bottom: 0;">{escape(title_text)}</h1>
          <div style="display: flex; align-items: center; gap: 8px;">
            {fasting_chip}
            <span style="font-size: 11px; color: #64748B; font-weight: 700;">{"የተመጣጠነ ምግብ" if is_am else "BALANCED"}</span>
          </div>
        </div>

        {macro_banner_html}

        <div class="meals-container">
          {"".join(meal_cards_html)}
        </div>

        <div class="coach-tip-card">
          <div class="tip-header">{escape(tip["title"])}</div>
          <div class="tip-content">{escape(tip["text"])}</div>
        </div>

        <div class="hydration-check-box">
          <div class="htitle water-tracker-label">{htitle}</div>
          <div class="hydration-cups">{h_cups}</div>
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def build_checkin_worksheet_html(
    plan: dict[str, Any],
    context: DocumentContext,
    c: dict[str, str],
    is_client: bool,
    page_num: int,
    total_pages: int,
) -> str:
    is_am = context.normalized_language == "AM"
    scale_boxes = "".join(f'<div class="worksheet-scale-box">{i}</div>' for i in range(1, 11))

    duration_days = int((plan.get("product") or {}).get("duration_days") or 7)
    total_weeks = max(1, duration_days // 7)
    train_days = int(
        (plan.get("profile_summary") or {}).get("training_days_per_week")
        or (plan.get("answers") or {}).get("training_days_per_week")
        or 3
    )
    train_days = max(1, min(7, train_days))

    milestones_data = [
        {
            "color": "#0284C7",
            "title": "ሳምንት 01 · ቀን 07 ሳምንታዊ ግምገማ" if is_am else "Week 01 · Day 07 Check-In",
            "badge": "ምዕራፍ 1" if is_am else "Phase 1",
            "badge_bg": "#E0F2FE", "badge_fg": "#0369A1",
        },
        {
            "color": "#D97706",
            "title": "ሳምንት 02 · ቀን 14 ሳምንታዊ ግምገማ" if is_am else "Week 02 · Day 14 Check-In",
            "badge": "ምዕራፍ 2" if is_am else "Phase 2",
            "badge_bg": "#FEF3C7", "badge_fg": "#B45309",
        },
        {
            "color": "#16A34A",
            "title": "ሳምንት 03 · ቀን 21 ሳምንታዊ ግምገማ" if is_am else "Week 03 · Day 21 Check-In",
            "badge": "ምዕራፍ 3" if is_am else "Phase 3",
            "badge_bg": "#DCFCE7", "badge_fg": "#15803D",
        },
        {
            "color": "#7E22CE",
            "title": "ቀን 30 · የመጨረሻ ግምገማ" if is_am else "Day 30 · Final Assessment",
            "badge": "ማጠቃለያ" if is_am else "Final",
            "badge_bg": "#F3E8FF", "badge_fg": "#7E22CE",
        },
    ]

    w_lbl = "የ7-ቀን አማካይ ክብደት፦" if is_am else "7-Day Avg. Weight:"
    kg_lbl = "ኪ.ግ" if is_am else "kg"
    waist_lbl = "የወገብ ስፋት፦" if is_am else "Waist:"
    cm_lbl = "ሳ.ሜ" if is_am else "cm"
    steps_lbl = "አማካይ የዕለት እርምጃ፦" if is_am else "Avg. Daily Steps:"
    train_lbl = "የልምምድ መጠናቀቅ፦" if is_am else "Training Completed:"
    adh_lbl = "የፕላኑ ተገዢነት፦" if is_am else "Plan Adherence:"
    sleep_lbl = "እንቅልፍ (ሰዓት / ጥራት 1-10)፦" if is_am else "Sleep (hrs / quality 1-10):"
    hunger_lbl = "ረሃብ / አምሮት (1-10)፦" if is_am else "Hunger / Cravings (1-10):"
    dig_lbl = "መፈጨት / ጭንቀት (1-10)፦" if is_am else "Digestion / Stress (1-10):"
    notes_lbl = "ማስታወሻ፦" if is_am else "Notes:"

    active_milestones = milestones_data[:total_weeks]
    grid_style = "grid-template-columns: 1fr;" if total_weeks == 1 else "grid-template-columns: 1fr 1fr;"
    milestone_cards_html = []
    for m in active_milestones:
        m_title = m["title"]
        m_badge = m["badge"]
        m_badge_bg = m["badge_bg"]
        m_badge_fg = m["badge_fg"]
        m_color = m["color"]
        milestone_cards_html.append(f"""
          <div class="worksheet-card" style="border-left: 4px solid {m_color}; padding: 2.6mm 3mm;">
            <div class="worksheet-card-header" style="margin-bottom: 1.5mm;">
              <span class="worksheet-card-title" style="font-size: 10.5px;">{m_title}</span>
              <span class="worksheet-card-badge" style="background: {m_badge_bg}; color: {m_badge_fg};">{m_badge}</span>
            </div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">⚖️ <strong>{w_lbl}</strong> <span class="worksheet-line"></span> {kg_lbl}</div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">📏 <strong>{waist_lbl}</strong> <span class="worksheet-line"></span> {cm_lbl}</div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">🚶 <strong>{steps_lbl}</strong> <span class="worksheet-line"></span></div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">🏋️ <strong>{train_lbl}</strong> <span class="worksheet-line"></span> / {train_days}</div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">🎯 <strong>{adh_lbl}</strong> <span class="worksheet-line"></span> %</div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">😴 <strong>{sleep_lbl}</strong> <span class="worksheet-line"></span></div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">🍽️ <strong>{hunger_lbl}</strong> <span class="worksheet-line"></span> / <span class="worksheet-line"></span></div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-bottom: 1.3mm;">🌿 <strong>{dig_lbl}</strong> <span class="worksheet-line"></span> / <span class="worksheet-line"></span></div>
            <div class="worksheet-field" style="font-size: 9.2px; margin-top: 1.2mm;">
              📝 <strong>{notes_lbl}</strong>
              <div style="border-bottom: 1.5px dotted #94A3B8; margin-top: 3mm;"></div>
            </div>
          </div>
        """)

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 04" if is_am else "SECTION 04"}</div>
        <h1 class="page-title">{"ሳምንታዊ የለውጥ መከታተያ ቅጽ" if is_am else "Weekly Transformation Tracker"}</h1>
        <div class="page-intro">
          {"ውጤት የሚመጣው እድገትን በተጨባጭ ከመለካት ነው። እያንዳንዱን ሳምንት ሲያጠናቅቁ ክብደትዎን፣ የወገብ ስፋትዎን እና የሰውነት ስሜትዎን እዚህ ቅጽ ላይ ይመዝግቡ።" if is_am else "Real transformation is built on measurable consistency. At the end of each milestone week, record your biometric indicators, energy levels, and adherence notes here."}
        </div>

        <div class="worksheet-grid" style="{grid_style}">
          {"".join(milestone_cards_html)}
        </div>

        <div class="card" style="background: #FFFBEB; border: 1.5px solid #FCD34D; padding: 3mm 4.5mm; margin-top: 2.5mm;">
          <div style="font-size: 10.5px; color: #92400E; line-height: 1.4;">
            <strong>{"የአሰልጣኝ ህላዌ የመጀመሪያ ግምገማ መመሪያ፦" if is_am else "Coach Hilawe Check-In Decision Rule:"}</strong>
            {" ሁለት የ7-ቀን አማካዮችን ያወዳድሩ፦ የጠዋት ክብደት፣ የእምብርት ትይዩ የወገብ ልኬት፣ የዕለት እርምጃ፣ የረሃብ ስሜት እና የጂም ብቃት። ክብደት እየቀነሰና ልምምድ ጥሩ ከሆነ ካሎሪውን በነበረበት ይቀጥሉ። ከተመሳሳይ መጠንና እርምጃ ጋር ክብደትና ወገብ ለ2–3 ሳምንታት ካልተቀየሩ <strong>ከአሰልጣኝዎ ጋር በመመካከር ብቻ</strong> የቀን አማካዩን በ100–150 ኪ.ካሎሪ ይቀንሱ።" if is_am else " Compare two 7-day averages of morning weight, waist at the navel, daily steps, hunger, and gym performance. If weight trends down and training feels good, keep your current calories. If weight and waist stay flat for 2–3 weeks despite consistent portions and steps, review with your coach before reducing daily intake by 100–150 kcal."}
          </div>
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def balanced_chunks(items: list[Any], max_per_page: int = 25) -> list[list[Any]]:
    """Distribute items evenly across pages so there are no trailing orphan rows."""
    if not items:
        return []
    total = len(items)
    if total <= max_per_page:
        return [items]
    num_pages = (total + max_per_page - 1) // max_per_page
    avg = total // num_pages
    rem = total % num_pages
    chunks = []
    start = 0
    for i in range(num_pages):
        size = avg + (1 if i < rem else 0)
        chunks.append(items[start:start + size])
        start += size
    return chunks


def dedup_grocery_items(grocery_data: list[dict[str, Any]], context: DocumentContext) -> list[dict[str, Any]]:
    """Deduplicate and aggregate identical grocery rows by name and category."""
    if not grocery_data:
        return []
    is_am = context.normalized_language == "AM"
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for row in grocery_data:
        item_name = local_food_name(str(row.get("food_id") or ""), str(row.get("buy_item") or ""), context.normalized_language)
        category = local_category_name(str(row.get("category") or ""), context.normalized_language)
        if "plant" in category.lower() and "milk" in category.lower():
            category = "Plant-based milk" if not is_am else "የዕፅዋት ወተት"
        elif "soy" in category.lower() or "say" in category.lower():
            category = "Plant protein & soy" if not is_am else "የጾም ውጤቶች"
        elif any(k in category.lower() for k in ("meat", "poultry", "animal", "ስጋ")):
            category = "Meat & poultry" if not is_am else "ስጋ እና የዶሮ ውጤቶች"

        raw_qty = str(row.get("purchase_quantity_am") or row.get("purchase_quantity") or "") if is_am else str(row.get("purchase_quantity_en") or row.get("purchase_quantity") or "")
        if "dry" in raw_qty.lower() or "ጥሬ" in raw_qty:
            if "(Dry)" in item_name:
                item_name = item_name.replace("(Dry)", "(Cooked)")
            elif "(ጥሬ)" in item_name:
                item_name = item_name.replace("(ጥሬ)", "(የበሰለ)")

        if "ፉል" in item_name:
            item_name = "ፉል / ባቄላ (የበሰለ)" if is_am else "Cooked ful / fava beans"
        item_name = re.sub(r"\(የበሰለ\)\s*\(የበሰለ\)", "(የበሰለ)", item_name)

        key = (item_name.strip(), category.strip())
        if key not in merged:
            m = dict(row)
            m["_resolved_name"] = item_name
            m["_resolved_category"] = category
            m["_planned_grams"] = float(row.get("planned_grams") or 0.0)
            m["_buy_weight_g"] = float(row.get("buy_weight_g") or 0.0)
            merged[key] = m
        else:
            merged[key]["_planned_grams"] += float(row.get("planned_grams") or 0.0)
            merged[key]["_buy_weight_g"] += float(row.get("buy_weight_g") or 0.0)
            p_g = merged[key]["_planned_grams"]
            row_fid = str(row.get("food_id") or "")
            raw_buy_l = str(row.get("buy_item") or "").lower()
            if row_fid == "A012" or "egg white" in raw_buy_l or "የእንቁላል ነጭ" in item_name:
                ew_cnt = max(1, math.ceil(p_g / 33.0))
                merged[key]["purchase_quantity_am"] = f"~{ew_cnt} ትልቅ የእንቁላል ነጭ ({round(p_g)} ግ)"
                merged[key]["purchase_quantity_en"] = f"~{ew_cnt} large egg whites ({round(p_g)} g)"
            elif row_fid == "A011" or ("egg" in raw_buy_l and "white" not in raw_buy_l):
                egg_cnt = max(1, int(round(p_g / 50.0)))
                merged[key]["purchase_quantity_am"] = "1 ካርቶን (10–12 ፍሬ)" if egg_cnt <= 12 else f"1–2 ካርቶን ({egg_cnt} ፍሬ)"
                merged[key]["purchase_quantity_en"] = "1 carton (10–12 eggs)" if egg_cnt <= 12 else f"1–2 cartons ({egg_cnt} eggs)"
            elif "meat" in category.lower() or "ስጋ" in category or "ስጋ" in item_name:
                buy_g = math.ceil((p_g * 1.38) / 10.0) * 10.0
                buy_kg = buy_g / 1000.0
                merged[key]["_buy_weight_g"] = buy_g
                merged[key]["purchase_quantity_am"] = f"~ {buy_kg:.1f} ኪ.ግ ጥሬ" if buy_kg >= 1.0 else f"~ {round(buy_g)} ግ ጥሬ"
                merged[key]["purchase_quantity_en"] = f"~ {buy_kg:.1f} kg (raw cut)" if buy_kg >= 1.0 else f"~ {round(buy_g)} g (raw cut)"

    res = list(merged.values())
    CATEGORY_SORT_ORDER = {
        "ስጋ እና የዶሮ ውጤቶች": 1, "Meat & poultry": 1, "Lean animal protein": 1, "Animal protein": 1,
        "ዓሣ እና የባህር ምግቦች": 2, "Fish & seafood": 2,
        "እንቁላል": 3, "Eggs": 3,
        "የወተት ተዋጽኦዎች": 4, "Dairy products": 4, "Dairy protein": 4,
        "የዕፅዋት ወተት": 5, "Plant-based milk": 5,
        "የጾም ውጤቶች": 6, "የአኩሪ አተር እና የዕፅዋት ፕሮቲን": 6, "Plant protein & soy": 6, "Plant protein": 6,
        "ጥራጥሬዎች እና የዕፅዋት ፕሮቲን": 7, "Legumes & plant protein": 7,
        "እህሎች እና ካርቦሃይድሬት": 8, "Grains & starches": 8,
        "ስራስር እና ድንች": 9, "Root vegetables & tubers": 9,
        "አትክልቶች": 10, "Vegetables": 10,
        "ትኩስ ፍራፍሬዎች": 11, "Fresh fruits": 11,
        "የደረቁ ፍራፍሬዎች": 12, "Dried fruits": 12,
        "ጤናማ ቅባት ያላቸው ፍራፍሬዎች": 13, "Healthy fat fruits": 13,
        "ለውዝ እና የለውዝ ቅቤ": 14, "Nuts & nut butters": 14,
        "ዘይት እና ቅባቶች": 15, "Added fat & oils": 15,
        "ቅመማ ቅመሞች እና ማጣፈጫዎች": 16, "Aromatics & seasonings": 16,
        "ማባያዎች እና መረቆች": 17, "Condiments & sauces": 17,
    }
    res.sort(key=lambda x: (CATEGORY_SORT_ORDER.get(x.get("_resolved_category", ""), 99), str(x.get("_resolved_name", ""))))
    return res


def build_grocery_pages(
    plan: dict[str, Any],
    context: DocumentContext,
    c: dict[str, str],
    is_client: bool,
    start_page: int,
    total_pages: int,
    is_fasting: bool = False,
    max_per_page: int = 25,
) -> tuple[list[str], int]:
    """Render grocery items chunked gracefully into distinct A4 pages."""
    is_am = context.normalized_language == "AM"
    raw_grocery = (plan.get("fasting_grocery") if is_fasting else plan.get("grocery")) or []
    grocery_data = dedup_grocery_items(raw_grocery, context)
    g_lbl = c.get("g_unit", "ግ" if is_am else "g")

    kicker = "ክፍል 05" if is_am else "SECTION 05"
    base_title = c.get("fasting_grocery" if is_fasting else "grocery", "የገበያ ዝርዝር")

    if not grocery_data:
        html = f"""
        <div class="page">
          <div>
            {_render_running_header(context, c, is_client)}
            <div class="kicker">{kicker}</div>
            <h1 class="page-title">{escape(base_title)}</h1>
            <div class="card" style="padding: 5mm; text-align: center; color: #64748B;">
              {"ምንም የተመዘገበ የገበያ ዝርዝር የለም።" if is_am else "No grocery items recorded."}
            </div>
          </div>
          {_render_running_footer(context, start_page, total_pages, is_client)}
        </div>
        """
        return [html], start_page + 1

    chunks = balanced_chunks(grocery_data, max_per_page=max_per_page)
    pages_html = []
    current_page = start_page

    for chunk_idx, chunk in enumerate(chunks):
        part_suffix = f" ({c.get('part', 'ክፍል' if is_am else 'Part')} {chunk_idx + 1})" if len(chunks) > 1 else ""
        page_title = f"{base_title}{part_suffix}"

        table_rows = []
        for row in chunk:
            item_name = row.get("_resolved_name") or local_food_name(str(row.get("food_id") or ""), str(row.get("buy_item") or ""), context.normalized_language)
            category = row.get("_resolved_category") or local_category_name(str(row.get("category") or ""), context.normalized_language)
            planned_val = float(row.get("_planned_grams") if "_planned_grams" in row else (row.get("planned_grams") or 0.0))
            raw_qty = str(row.get("purchase_quantity_am") or row.get("purchase_quantity") or "") if is_am else str(row.get("purchase_quantity_en") or row.get("purchase_quantity") or "")

            fid = str(row.get("food_id") or "")
            buy_item_l = str(row.get("buy_item") or "").lower()
            if fid == "A012" or "egg white" in buy_item_l or "የእንቁላል ነጭ" in item_name:
                ew_cnt = max(1, math.ceil(planned_val / 33.0))
                planned = f"{ew_cnt} የእንቁላል ነጭ ({round(planned_val)} {g_lbl})" if is_am else f"{ew_cnt} large egg whites ({round(planned_val)} g)"
                buy_qty = f"~{ew_cnt} ትልቅ እንቁላል (ነጩ ብቻ)" if is_am else f"~{ew_cnt} large eggs (whites used)"
            elif fid == "A011" or ("egg" in buy_item_l and "white" not in buy_item_l):
                egg_cnt = max(1, int(round(planned_val / 50.0)))
                planned = f"{egg_cnt} ፍሬ" if is_am else f"{egg_cnt} eggs"
                buy_qty = local_purchase_quantity(raw_qty, context.normalized_language) if raw_qty else ("1 ካርቶን (10–12 ፍሬ)" if is_am else "1 carton (10–12 eggs)")
            elif fid == "A007":
                planned_rounded = round(planned_val / 10.0) * 10.0
                planned = f"{planned_rounded:,.0f} {g_lbl} (የበሰለ)" if is_am else f"{planned_rounded:,.0f} g (cooked)"
                buy_qty = local_purchase_quantity(raw_qty, context.normalized_language)
            elif fid == "V001":
                planned_rounded = round(planned_val / 10.0) * 10.0
                planned = f"{planned_rounded:,.0f} {g_lbl}"
                bags = max(1, math.ceil(planned_rounded / 500.0))
                buy_qty = f"{bags} መረብ ሽንኩርት (~ {bags*0.5:.1f} ኪ.ግ)" if is_am else f"{bags} net bag{'s' if bags > 1 else ''} (~ {bags*0.5:.1f} kg)"
            else:
                planned_rounded = round(planned_val / 10.0) * 10.0
                planned = f"{planned_rounded:,.0f} {g_lbl}"
                buy_qty = local_purchase_quantity(raw_qty, context.normalized_language)

            table_rows.append(f"""
              <tr>
                <td style="font-weight: 700; color: #0F172A;">{escape(item_name)}</td>
                <td><span style="background: #F1F5F9; padding: 1.5px 6px; border-radius: 4px; font-size: 10px; color: #475569;">{escape(category)}</span></td>
                <td>{planned}</td>
                <td style="font-weight: 700; color: #0F172A;">{escape(buy_qty)}</td>
              </tr>
            """)

        has_tofu_or_soy = any(str(r.get("food_id") or "") in ("P009", "P010") for r in grocery_data)
        if not has_tofu_or_soy:
            tip_pro_text = "• አትክልቶችን በሳምንት ሁለት ጊዜ ትኩስ ሆነው ቢገዙ የተመጣጠነ ንጥረ ነገራቸውን ሳይለቁ ለመጠቀም ይረዳል።<br>• ጥራጥሬዎችን (ሽሮ፣ ቦሎቄ፣ አተር፣ ጓያ) በደረቁ በንጹህ እቃ አስቀምጠው ይጠቀሙ።<br>• አይብ፣ ስጋ፣ ዓሣና የተቀቀሉ እንቁላሎችን በፍሪጅ ውስጥ ያስቀምጡ። የፍሪጁ ሙቀት 4°C ወይም ከዚያ በታች ይሁን።" if is_am else "• Purchase produce twice weekly to retain maximum micronutrient potency.<br>• Store dry legumes in airtight jars away from humidity.<br>• Store ayib, meat, fish, and boiled eggs in the refrigerator at 4°C or below."
        else:
            tip_pro_text = "• አትክልቶችን በሳምንት ሁለት ጊዜ ትኩስ ሆነው ቢገዙ የተመጣጠነ ንጥረ ነገራቸውን ሳይለቁ ለመጠቀም ይረዳል።<br>• ጥራጥሬዎችን (ሽሮ፣ ቦሎቄ፣ አተር፣ ጓያ) በደረቁ በንጹህ እቃ አስቀምጠው ይጠቀሙ።<br>• የደረቀ የሶያ ስጋን በደረቅ ስፍራ፣ ትኩስ ቶፉን ግን በፍሪጅ ውስጥ በማስቀመጥ ትኩስነቱን ይጠብቁ።" if is_am else "• Purchase produce twice weekly to retain maximum micronutrient potency.<br>• Store dry legumes in airtight jars away from humidity.<br>• Keep dried soy chunks in cool dry storage and refrigerate fresh tofu."

        tips_card = ""
        if chunk_idx == len(chunks) - 1:
            tips_card = f"""
            <div class="card-subtle" style="border-left: 3.5px solid #D97706; margin-top: 3mm;">
              <div style="font-weight: 700; color: #B45309; font-size: 12px; margin-bottom: 1.2mm;">
                {"የገበያ እና የምግብ አያያዝ ጠቃሚ ምክሮች" if is_am else "Shopping & Storage Pro Tips"}
              </div>
              <div style="font-size: 11px; color: #334155; line-height: 1.4;">
                {tip_pro_text}
              </div>
            </div>
            """

        p_html = f"""
        <div class="page">
          <div>
            {_render_running_header(context, c, is_client)}
            <div class="kicker">{kicker}</div>
            <h1 class="page-title">{escape(page_title)}</h1>
            <div class="page-intro">
              {escape(c.get("grocery_intro", "የተገመገሙት የግዢ መጠኖች ለሳምንታዊ ዝግጅት የተሰሉ ናቸው። እንደ ቤተሰብዎ ፍላጎትና ፓኬት መጠን ማስተካከል ይችላሉ።"))}
            </div>

            <div class="card" style="padding: 0; overflow: hidden; margin-bottom: 2mm;">
              <table class="modern-table" style="margin-top: 0;">
                <thead>
                  <tr>
                    <th>{escape(c.get("item", "የምግብ አይነት"))}</th>
                    <th>{escape(c.get("category", "ምድብ"))}</th>
                    <th>{escape(c.get("planned", "በፕላኑ"))}</th>
                    <th>{escape(c.get("buy", "የሚገዛ"))}</th>
                  </tr>
                </thead>
                <tbody>
                  {"".join(table_rows)}
                </tbody>
              </table>
            </div>

            {tips_card}
          </div>

          {_render_running_footer(context, current_page, total_pages, is_client)}
        </div>
        """
        pages_html.append(p_html)
        current_page += 1

    return pages_html, current_page


def build_hydration_html(context: DocumentContext, c: dict[str, str], is_client: bool, page_num: int, total_pages: int) -> str:
    is_am = context.normalized_language == "AM"
    target_l = float(context.hydration_target_l or 2.5)
    low_l = max(2.2, round(target_l - 0.7, 1))
    water_val = f"{target_l:.1f}".rstrip('0').rstrip('.')
    low_val = f"{low_l:.1f}".rstrip('0').rstrip('.')

    brand_name = "አሰልጣኝ ህላዌ ሰማ" if is_am else "Coach Hilawe Semma"

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, is_client)}
        <div class="kicker">{"ክፍል 06" if is_am else "SECTION 06"}</div>
        <h1 class="page-title">{escape(c.get("portion_hydration", "የውሃ እና የአኗኗር መመሪያ"))}</h1>
        <div class="page-intro">
          {"ውሃ ለሰውነት ሜታቦሊዝም፣ ለስብ ማቃጠል እና ለሰውነት ጥንካሬ ዋናው መሰረት ነው። በሙቀት፣ በላብ እና በልምምድ መጠን መሰረት የውሃ አወሳሰድዎን ያስተካክሉ።" if is_am else "Hydration supports energy, recovery, and workout quality. Adjust daily fluid intake flexibly based on heat, sweat rate, and training days."}
        </div>

        <div class="card-subtle" style="display: flex; align-items: center; justify-content: space-between; padding: 6mm 8mm; margin-bottom: 5mm; border-left: 5px solid #0284C7;">
          <div>
            <div style="font-size: 12px; color: #0284C7; font-weight: 700; text-transform: uppercase;">
              {"የቀን የውሃ መነሻ ክልል (በሙቀት፣ ላብ እና ልምምድ የሚለያይ)" if is_am else "DAILY HYDRATION BASELINE (HEAT, SWEAT & TRAINING ADJUSTED)"}
            </div>
            <div style="font-size: 30px; font-weight: 700; color: #0F172A; margin: 1mm 0;">
              {low_val}–{water_val} {c.get('l_day', 'ሊትር / ቀን' if is_am else 'L / day')}
            </div>
            <div style="font-size: 11.5px; color: #64748B; line-height: 1.4;">
              {f"መደበኛ መነሻ ~{low_val} ሊትር፤ በሞቃት ቀናት እና ከባድ ልምምድ እስከ {water_val} ሊትር ያሳድጉ። ከምግብ ጋር ውሃ መጠጣትም ምንም ችግር የለውም።" if is_am else f"Baseline ~{low_val} L daily; increase toward {water_val} L on hot days or heavy training sessions. Drinking water with meals is completely fine."}
            </div>
          </div>
          <div style="font-size: 44px; color: #0284C7;">
            💧
          </div>
        </div>

        <div class="card" style="margin-bottom: 5mm;">
          <div style="font-family: 'NotoSerifCustom', serif; font-size: 15px; font-weight: 700; color: #0F172A; margin-bottom: 2.5mm;">
            {"የመለኪያ እና የአመጋገብ መመሪያዎች" if is_am else "Measurement Principles"}
          </div>
          <div style="font-size: 12.5px; color: #475569; line-height: 1.5;">
            {escape(c.get("portion_note", "እያንዳንዱ ምግብ ትክክለኛ ግራም እና በኢትዮጵያ የተለመዱ የቤት ውስጥ መለኪያዎችን (የእጅ መዳፍ፣ ሲኒ፣ የተጠቀለለ እንጀራ) አጣምሮ ያሳያል።"))}
            <br><br>
            {"በሚመገቡበት ወቅት የሚከተሉትን ያስተውሉ፡<br>• <strong>የእጅ መዳፍ (የመዳፍ ስፋት):</strong> ለቶፉ፣ ለሶያ ስጋ ወይም ለፕሮቲን መለኪያ ይጠቅማል።<br>• <strong>ሲኒ / የሻይ ኩባያ (የሲኒ መጠን):</strong> ለበሰለ ሩዝ፣ ጥራጥሬ እና አጃ መለኪያ ይጠቅማል።<br>• <strong>የተጠቀለለ እንጀራ:</strong> 1 መካከለኛ ጥቅል እንጀራ በግምት 120 ግራም ነው።" if is_am else "• <strong>Palm:</strong> Standard measure for tofu / plant protein portioning.<br>• <strong>Cup:</strong> Standard measure for cooked grains and legumes.<br>• <strong>Rolled Injera:</strong> 1 medium rolled piece represents ~120 grams."}
          </div>
        </div>

        <div class="card" style="background: #FFFBEB; border: 1.5px solid #FCD34D; padding: 5mm 6mm;">
          <div style="font-family: 'NotoSerifCustom', serif; font-size: 14px; font-weight: 700; color: #B45309; margin-bottom: 2mm;">
            {"የአሰልጣኝ ህላዌ ሰማ ማጠቃለያ ማሳሰቢያ" if is_am else "Coach Hilawe Final Note"}
          </div>
          <div style="font-size: 12.5px; color: #78350F; line-height: 1.5;">
            {escape(c.get("coach_text", "ለውጥ የሚመጣው ከወጥነት እንጂ ከአንድ ቀን ፍጹምነት አይደለም። መዋቅሩን ይከተሉ፣ አስፈላጊ ሲሆን የተፈቀዱትን አማራጮች ይጠቀሙ፣ እና እድገትዎን በሳምንታት ሂደት ይመዝኑ።"))}
          </div>
          <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 4mm; padding-top: 3mm; border-top: 1px dashed #FCD34D; font-size: 11px; color: #92400E;">
            <div style="display: flex; align-items: center; gap: 8px;">
              {f'<img src="{_get_coach_photo_base64()}" alt="Coach Hilawe" style="width: 24px; height: 24px; border-radius: 50%; object-fit: cover; border: 1.5px solid #D97706;" />' if _get_coach_photo_base64() else ''}
              <strong>{escape(brand_name)}</strong>
            </div>
            <div>{"ይፋዊ የደንበኛ ሰነድ" if is_am else "Official Client Document"}</div>
          </div>
        </div>

        <div style="margin-top: 3mm; padding: 2.5mm 4mm; background: #F8FAFC; border: 1px solid #E2E8F0; border-radius: 6px; font-size: 9.5px; color: #64748B; line-height: 1.4;">
          <strong>{"የህክምና እና የህግ ማሳሰቢያ፦" if is_am else "Medical & Legal Notice:"}</strong>
          {" ይህ ፕላን ለአጠቃላይ የአካል ብቃት እና የአመጋገብ ግንዛቤ የተዘጋጀ ሲሆን የህክምና ምክርን ወይም የክሊኒካል ህክምናን አይተካም። ማንኛውንም አዲስ የአመጋገብ ፕሮግራም ከመጀመርዎ በፊት ሀኪምዎን ያማክሩ።" if is_am else " This meal plan is prepared for general fitness and nutritional guidance and does not replace professional medical advice. Consult your physician before initiating any new dietary program."}
        </div>
      </div>

      {_render_running_footer(context, page_num, total_pages, is_client)}
    </div>
    """


def build_review_html(plan: dict[str, Any], context: DocumentContext, c: dict[str, str], page_num: int, total_pages: int) -> str:
    is_am = context.normalized_language == "AM"
    values = [
        (c.get("plan_id", "የፕላን መለያ"), context.plan_public_id),
        (c.get("version", "ስሪት"), f"V{context.version_number}"),
        (c.get("status", "ሁኔታ"), context.status),
        (c.get("engine", "ሞተር"), str(plan.get("engine_version") or "-")),
        (c.get("dataset", "መረጃ ቋት"), str(plan.get("dataset_version") or "-")),
    ]
    if context.approved_by:
        values.append((c.get("approved_by", "ያጸደቀው"), context.approved_by))
    if context.approved_at:
        values.append((c.get("approved_at", "የጸደቀበት ቀን"), context.approved_at))

    rows_html = "".join(f"""
      <tr>
        <td style="font-weight: 700; width: 35%; background: #F8FAFC;">{escape(k)}</td>
        <td>{escape(v)}</td>
      </tr>
    """ for k, v in values)

    warnings = review_warning_lines(plan, language=context.normalized_language)
    warnings_html = ""
    if warnings:
        warn_items = "".join(f"<li>{escape(w)}</li>" for w in warnings)
        warnings_html = f"""
        <div style="margin-top: 5mm; background: #FEF2F2; border: 1px solid #FECACA; border-radius: 6px; padding: 4mm 5mm;">
          <div style="font-weight: 700; color: #991B1B; font-size: 12px; margin-bottom: 2mm;">
            {escape(c.get("warning", "የግምገማ ማስታወሻዎች"))}
          </div>
          <ul style="padding-left: 5mm; font-size: 11.5px; color: #7F1D1D; line-height: 1.45;">
            {warn_items}
          </ul>
        </div>
        """

    return f"""
    <div class="page">
      <div>
        {_render_running_header(context, c, False)}
        <div class="kicker">{"ክፍል 06" if is_am else "SECTION 06"}</div>
        <h1 class="page-title">{escape(c.get("review", "የፕላን ግምገማ እና ስሪት"))}</h1>
        <div class="page-intro" style="color: #D97706; font-weight: 700;">
          {escape(c.get("review_required", "ይህ ፕላን ለደንበኛው ከመሰጠቱ በፊት የባለሙያ ግምገማ ያስፈልገዋል።"))}
        </div>

        <div class="card" style="padding: 0; overflow: hidden;">
          <table class="modern-table" style="margin-top: 0;">
            <thead>
              <tr>
                <th colspan="2">{"የስርዓት ዝርዝሮች እና ኦዲት" if is_am else "SYSTEM AUDIT TRAIL"}</th>
              </tr>
            </thead>
            <tbody>
              {rows_html}
            </tbody>
          </table>
        </div>

        {warnings_html}
      </div>

      {_render_running_footer(context, page_num, total_pages, False)}
    </div>
    """


def render_html_document(plan: dict[str, Any], context: DocumentContext, *, is_client_delivery: bool = False) -> str:
    """Compile the complete multi-page document into self-contained HTML5."""
    c = copy_for(context.normalized_language)
    if not getattr(context, "hydration_target_l", None):
        n_prof = plan.get("nutrition_profile") or plan.get("nutrition_targets") or {}
        try:
            object.__setattr__(context, "hydration_target_l", float(n_prof.get("water_target_l") or 2.5))
        except Exception:
            pass

    core_days = plan.get("core_week") or []
    fasting_core = plan.get("fasting_core_week") or []
    grocery_data = plan.get("grocery") or []
    fasting_grocery = plan.get("fasting_grocery") or []

    # Calculate exact grocery chunk counts
    deduped_g = dedup_grocery_items(grocery_data, context)
    deduped_fg = dedup_grocery_items(fasting_grocery, context)
    grocery_chunks_count = len(balanced_chunks(deduped_g, max_per_page=25)) if deduped_g else 1
    fasting_grocery_chunks_count = len(balanced_chunks(deduped_fg, max_per_page=25)) if deduped_fg else 0

    total_pages = 1 + 1 + 1 + 1 + 1 + len(core_days)
    if fasting_core:
        total_pages += len(fasting_core)
    total_pages += 1  # Weekly transformation tracking worksheet
    total_pages += grocery_chunks_count
    total_pages += fasting_grocery_chunks_count
    total_pages += 1  # hydration

    current_page = 1
    pages_html = []

    # Page 1: Cover
    pages_html.append(build_cover_html(plan, context, c, is_client_delivery))
    current_page += 1

    # Page 2: Glance
    pages_html.append(build_glance_html(plan, context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    # Page 3: How to use
    pages_html.append(build_how_to_use_html(plan, context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    # Page 4: Dedicated Standardized Recipes
    pages_html.append(build_recipes_page_html(plan, context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    # Page 4: Rotation
    pages_html.append(build_rotation_html(plan, context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    # Daily meal pages
    for i, day in enumerate(core_days):
        pages_html.append(build_day_html(day, i, context, c, is_client_delivery, current_page, total_pages))
        current_page += 1

    # Fasting core meal pages
    if fasting_core:
        for i, day in enumerate(fasting_core):
            pages_html.append(build_day_html(day, i, context, c, is_client_delivery, current_page, total_pages, is_fasting_core=True))
            current_page += 1

    # Weekly Transformation Tracking Worksheet
    pages_html.append(build_checkin_worksheet_html(plan, context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    # Grocery pages
    g_pages, current_page = build_grocery_pages(plan, context, c, is_client_delivery, current_page, total_pages, is_fasting=False, max_per_page=25)
    pages_html.extend(g_pages)

    if fasting_grocery:
        fg_pages, current_page = build_grocery_pages(plan, context, c, is_client_delivery, current_page, total_pages, is_fasting=True, max_per_page=25)
        pages_html.extend(fg_pages)

    # Hydration & Rules
    pages_html.append(build_hydration_html(context, c, is_client_delivery, current_page, total_pages))
    current_page += 1

    css = _build_css()
    from meal_plan.documents.helpers import sanitize_display_text
    body_content = sanitize_display_text("\n".join(pages_html))

    clean_name = sanitize_display_text(context.client_name)
    doc_title = f"{clean_name} - የምግብ እቅድ" if context.normalized_language == "AM" else f"{clean_name} - Coach Hilawe Meal Plan"

    return f"""<!DOCTYPE html>
<html lang="{'am' if context.normalized_language == 'AM' else 'en'}">
<head>
  <meta charset="utf-8">
  <title>{escape(doc_title)}</title>
  <style>
{css}
  </style>
</head>
<body>
{body_content}
</body>
</html>
"""


def render_html_pdf(
    plan: dict[str, Any],
    context: DocumentContext,
    output_pdf_path: str | Path,
    *,
    is_client_delivery: bool = False,
    keep_html: bool = True,
) -> Path:
    """Render ultra-modern PDF via Headless Chromium."""
    pdf_path = Path(output_pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    browser = find_chromium_executable()
    if not browser:
        raise RuntimeError("No Chromium-based browser (Chrome or Edge) found on the system.")

    html_content = render_html_document(plan, context, is_client_delivery=is_client_delivery)

    html_path = pdf_path.with_suffix(".html") if keep_html else Path(tempfile.mktemp(suffix=".html"))
    html_path.write_text(html_content, encoding="utf-8")

    import uuid
    import shutil

    target_tmp_pdf = pdf_path.with_name(f"{pdf_path.stem}_render_{uuid.uuid4().hex[:6]}.pdf")

    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-sandbox",
        "--disable-dev-shm-usage",
        "--disable-software-rasterizer",
        "--disable-extensions",
        "--disable-background-networking",
        "--no-first-run",
        "--hide-scrollbars",
        "--run-all-compositor-stages-before-draw",
        "--font-render-hinting=none",
        "--disable-threaded-animation",
        "--no-pdf-header-footer",
        f"--print-to-pdf={target_tmp_pdf.resolve()}",
        str(html_path.resolve()),
    ]

    with _RENDER_SEMAPHORE:
        res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=150)
    if res.returncode != 0 or not target_tmp_pdf.exists() or target_tmp_pdf.stat().st_size == 0:
        err_msg = res.stderr or res.stdout or f"Chromium exited with code {res.returncode}"
        raise RuntimeError(f"Headless Chromium PDF print failed: {err_msg}")

    # Atomically replace target PDF. If locked by an external PDF viewer, fall back gracefully
    try:
        shutil.move(str(target_tmp_pdf), str(pdf_path))
    except (PermissionError, OSError):
        saved = False
        candidates = [
            pdf_path.with_name(f"{pdf_path.stem}_LATEST.pdf"),
            pdf_path.with_name(f"{pdf_path.stem}_NEW.pdf"),
            pdf_path.with_name(f"{pdf_path.stem}-PERFECT.pdf"),
        ]
        for cand in candidates:
            try:
                shutil.copyfile(str(target_tmp_pdf), str(cand))
                target_tmp_pdf.unlink(missing_ok=True)
                pdf_path = cand
                saved = True
                break
            except (PermissionError, OSError):
                continue
        if not saved:
            pdf_path = target_tmp_pdf

    if not keep_html and html_path.exists():
        try:
            html_path.unlink()
        except OSError:
            pass

    return pdf_path


def render_plan_to_pdf(
    plan: dict[str, Any],
    output_pdf_path: str | Path,
    *,
    language: str | None = None,
    client_name: str | None = None,
) -> Path:
    """Convenience helper to render a meal plan directly to PDF."""
    from meal_plan.documents.models import DocumentContext
    from meal_plan.documents.helpers import sanitize_display_text
    profile = plan.get("profile_summary") or plan.get("nutrition_profile") or {}
    meta = plan.get("client_profile") or {}
    answers = plan.get("answers") or {}
    raw_name = client_name or answers.get("full_name") or profile.get("client_name") or meta.get("full_name") or "Yohannes"
    c_name = sanitize_display_text(raw_name)
    lang = language or answers.get("language") or plan.get("language") or "EN"
    hydration_target = float(profile.get("water_target_l") or profile.get("hydration_target_l") or 3.5)

    context = DocumentContext(
        plan_public_id=plan.get("plan_id") or "MP-000016",
        client_name=c_name,
        client_profile=answers or meta or profile,
        language=lang,
        version_number=1,
        status="APPROVED",
        hydration_target_l=hydration_target,
    )
    return render_html_pdf(plan, context, output_pdf_path, is_client_delivery=True)
