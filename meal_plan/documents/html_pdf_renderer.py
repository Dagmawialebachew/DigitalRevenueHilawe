"""Production Meal Plan HTML/Chromium PDF renderer using the Codex Editorial Template.

Features:
- Full Amharic (AM) and English (EN) support across 7, 14, and 30-day plans
- Embedded SurGraphics (Ethiopic display) + Noto Serif/Sans Ethiopic fallback fonts
- Optimized bundled Ethiopian food & market photography (`meal_plan/documents/assets/*.jpg`)
- Alternating editorial day spreads, clickable calendar links, fillable logbook & grocery
  checkboxes (when PyMuPDF is installed; gracefully skipped otherwise)
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from datetime import date, datetime
from html import escape
from pathlib import Path
from typing import Any

from .copy import copy_for, day_label, profile_label, slot_label
from .helpers import (
    find_coach_image_path,
    format_swap_text,
    local_category_name,
    local_food_name,
    local_purchase_quantity,
    local_recipe_name,
    local_template_name,
    rounded,
    sanitize_display_text,
)
from .models import DocumentContext
from meal_plan.generation.formatting import familiar_portion

logger = logging.getLogger(__name__)

_BASE_DIR = Path(__file__).resolve().parent
_FONTS_DIR = _BASE_DIR / "fonts"
_ASSETS_DIR = _BASE_DIR / "assets"
_DATASET_PATH = _BASE_DIR.parent / "data" / "hilawe_v1_3_dataset.json"

_FONTS_CACHE: str | None = None
_COACH_PHOTO_B64: str | None = None
_DATASET_CACHE: dict[str, Any] | None = None

MAX_CONCURRENT_PDF_RENDERS = int(os.getenv("MAX_CONCURRENT_PDF_RENDERS", "3"))
_RENDER_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_PDF_RENDERS)

_SCALE_AM = "ከበሰለ በኋላ በሚዛን ይመዝኑ"
_SCALE_EN = "Weigh cooked portion on a scale"
_NOTICE_AM = (
    "ይህ የምግብ ዕቅድ ለአጠቃላይ መመሪያ የተዘጋጀ ነው። የሕክምና ምክርን አይተካም። "
    "የጤና ችግር ወይም የምግብ አለርጂ ካለዎት ዕቅዱን ከመጀመርዎ በፊት ሐኪምዎን ያማክሩ።"
)
_NOTICE_EN = (
    "This meal plan is for general fitness and educational guidance only and does not replace "
    "medical or Registered Dietitian advice. Consult a qualified healthcare provider before "
    "making dietary changes, especially if you have allergies or medical conditions."
)
_DAILY_NOTES_AM = [
    "ለነገ ቁርስ የሚሆነውን አጃ በደረቁ ይመዝኑ።",
    "ለነገ የሚሆኑ ዋና ግብዓቶችን ዛሬ ማታ ያዘጋጁ።",
    "ደረቅ ጥራጥሬ ወይም የሶያ ስጋ ከመዘፈቁ በፊት ይመዝኑ።",
    "ለምሳ ወጡን ከእንጀራው ለይተው ይመዝኑ።",
    "ለወጡ ዘይቱን በሾርባ ማንኪያ ወይም በሚዛን ይለኩ።",
    "ሩዝና ፓስታን ከበሰለ በኋላ ይመዝኑ።",
    "የሳምንቱን ውጤት በመዝገብ ገጹ ላይ ይመዝግቡ።",
]
_DAILY_NOTES_EN = [
    "Weigh dry oats tonight for an effortless morning breakfast.",
    "Prep key stew and protein portions ahead for tomorrow.",
    "Weigh dry legumes or soy chunks before soaking.",
    "Weigh cooked stew separately from injera on a kitchen scale.",
    "Measure cooking oil carefully with a spoon or scale.",
    "Weigh rice and pasta after cooking for consistent calories.",
    "Log your weekly progress metrics on the tracking sheet.",
]


def _load_dataset_cached() -> dict[str, Any]:
    global _DATASET_CACHE
    if _DATASET_CACHE is None:
        if _DATASET_PATH.exists():
            _DATASET_CACHE = json.loads(_DATASET_PATH.read_text(encoding="utf-8"))
        else:
            _DATASET_CACHE = {"foods": [], "recipes": [], "recipe_ingredients": []}
    return _DATASET_CACHE


def _get_embedded_fonts_css() -> str:
    """Inline Noto Serif/Sans Ethiopic + SurGraphics Ethiopic display font rules."""
    global _FONTS_CACHE
    if _FONTS_CACHE is not None:
        return _FONTS_CACHE

    font_files = {
        ("NotoSerifCustom", 400): _FONTS_DIR / "NotoSerifEthiopic-Regular.ttf",
        ("NotoSerifCustom", 500): _FONTS_DIR / "NotoSerifEthiopic-Medium.ttf",
        ("NotoSerifCustom", 700): _FONTS_DIR / "NotoSerifEthiopic-Bold.ttf",
        ("NotoSansCustom", 400): _FONTS_DIR / "NotoSansEthiopic-Regular.ttf",
        ("NotoSansCustom", 500): _FONTS_DIR / "NotoSansEthiopic-Medium.ttf",
        ("NotoSansCustom", 700): _FONTS_DIR / "NotoSansEthiopic-Bold.ttf",
    }

    css_rules: list[str] = []
    for (family, weight), font_path in font_files.items():
        if font_path.exists():
            uri = font_path.resolve().as_uri()
            alias = "Noto Serif Ethiopic" if "Serif" in family else "Noto Sans Ethiopic"
            css_rules.append(
                f"@font-face{{font-family:'{family}';src:url('{uri}') format('truetype');font-weight:{weight};font-style:normal;font-display:block;}}"
            )
            css_rules.append(
                f"@font-face{{font-family:'{alias}';src:url('{uri}') format('truetype');font-weight:{weight};font-style:normal;font-display:block;}}"
            )

    sur_files = [
        (400, _FONTS_DIR / "Sur_Graphics_Regular_5752140c8e.ttf"),
        (700, _FONTS_DIR / "Sur_Graphics_Bold_bb647da03d.ttf"),
        (900, _FONTS_DIR / "Sur_Graphics_Extra_Bold_400099f08e.ttf"),
    ]
    for weight, font_path in sur_files:
        if font_path.exists():
            uri = font_path.resolve().as_uri()
            css_rules.append(
                f"@font-face{{font-family:'Sur';font-weight:{weight};src:url('{uri}') format('truetype');unicode-range:U+1200-137F;font-display:block;}}"
            )

    _FONTS_CACHE = "\n".join(css_rules)
    return _FONTS_CACHE


def _get_coach_photo_base64() -> str:
    """Return base64 data URI of Coach Hilawe portrait."""
    global _COACH_PHOTO_B64
    if _COACH_PHOTO_B64 is not None:
        return _COACH_PHOTO_B64

    p = find_coach_image_path()
    if p and p.exists():
        try:
            raw_bytes = p.read_bytes()
            b64 = base64.b64encode(raw_bytes).decode("ascii")
            mime = (
                "data:image/jpeg;base64,"
                if raw_bytes.startswith(b"\xff\xd8") or b64.startswith("/9j/")
                else "data:image/webp;base64,"
            )
            _COACH_PHOTO_B64 = f"{mime}{b64}"
            return _COACH_PHOTO_B64
        except Exception:
            pass
    return ""


def _asset_uri(name: str) -> str:
    jpg = _ASSETS_DIR / f"{name}.jpg"
    if jpg.exists():
        return jpg.as_uri()
    png = _ASSETS_DIR / f"{name}.png"
    if png.exists():
        return png.as_uri()
    return ""


def find_chromium_executable() -> str | None:
    """Auto-detect Chromium-based browser (Chrome, Edge, Brave) across platforms."""
    for env_var in ("CHROME_PATH", "CHROMIUM_PATH", "EDGE_PATH", "BRAVE_PATH"):
        val = os.environ.get(env_var)
        if val and Path(val).exists():
            return val

    for name in (
        "chrome",
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "msedge",
        "edge",
        "brave",
        "brave-browser",
    ):
        found = shutil.which(name)
        if found and Path(found).exists():
            return found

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


def balanced_chunks(items: list[Any], max_per_page: int = 21) -> list[list[Any]]:
    """Distribute items evenly across pages so there are no trailing orphan rows."""
    if not items:
        return []
    total = len(items)
    if total <= max_per_page:
        return [items]
    num_pages = (total + max_per_page - 1) // max_per_page
    avg = total // num_pages
    rem = total % num_pages
    chunks: list[list[Any]] = []
    start = 0
    for i in range(num_pages):
        size = avg + (1 if i < rem else 0)
        chunks.append(items[start : start + size])
        start += size
    return chunks


def dedup_grocery_items(grocery_data: list[dict[str, Any]], context: DocumentContext) -> list[dict[str, Any]]:
    """Deduplicate and aggregate identical grocery rows by name and category."""
    if not grocery_data:
        return []
    is_am = context.normalized_language == "AM"
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for row in grocery_data:
        item_name = local_food_name(
            str(row.get("food_id") or ""),
            str(row.get("buy_item") or ""),
            context.normalized_language,
        )
        category = local_category_name(str(row.get("category") or ""), context.normalized_language)
        if "plant" in category.lower() and "milk" in category.lower():
            category = "Plant-based milk" if not is_am else "የዕፅዋት ወተት"
        elif "soy" in category.lower() or "say" in category.lower():
            category = "Plant protein & soy" if not is_am else "የጾም ውጤቶች"
        elif any(k in category.lower() for k in ("meat", "poultry", "animal", "ስጋ")):
            category = "Meat & poultry" if not is_am else "ስጋ እና የዶሮ ውጤቶች"

        raw_qty = (
            str(row.get("purchase_quantity_am") or row.get("purchase_quantity") or "")
            if is_am
            else str(row.get("purchase_quantity_en") or row.get("purchase_quantity") or "")
        )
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
                merged[key]["purchase_quantity_am"] = (
                    "1 ካርቶን (10–12 ፍሬ)" if egg_cnt <= 12 else f"1–2 ካርቶን ({egg_cnt} ፍሬ)"
                )
                merged[key]["purchase_quantity_en"] = (
                    "1 carton (10–12 eggs)" if egg_cnt <= 12 else f"1–2 cartons ({egg_cnt} eggs)"
                )
            elif "meat" in category.lower() or "ስጋ" in category or "ስጋ" in item_name:
                buy_g = math.ceil((p_g * 1.38) / 10.0) * 10.0
                buy_kg = buy_g / 1000.0
                merged[key]["_buy_weight_g"] = buy_g
                merged[key]["purchase_quantity_am"] = (
                    f"~ {buy_kg:.1f} ኪ.ግ ጥሬ" if buy_kg >= 1.0 else f"~ {round(buy_g)} ግ ጥሬ"
                )
                merged[key]["purchase_quantity_en"] = (
                    f"~ {buy_kg:.1f} kg (raw cut)" if buy_kg >= 1.0 else f"~ {round(buy_g)} g (raw cut)"
                )

    res = list(merged.values())
    cat_order = {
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
    res.sort(key=lambda x: (cat_order.get(x.get("_resolved_category", ""), 99), str(x.get("_resolved_name", ""))))
    return res


def _build_codex_css() -> str:
    return """
@page{size:A4;margin:0}
*{box-sizing:border-box;-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;--ink:#102e25;--red:#af4018;--lime:#e4ef83;--paper:#faf9f2;--line:#bbc5b8;color:var(--ink);font:12pt/1.44 Sur,NotoSansCustom,"Segoe UI Symbol",sans-serif}
section{height:296.8mm;padding:10mm 14mm 8mm;display:flex;flex-direction:column;break-after:page;background:var(--paper);overflow:hidden}
section:last-child{break-after:auto}
header,footer,.flex,.pair{display:flex;align-items:center;justify-content:space-between}
header,footer,small,.tag{font:bold 7.8pt/1.4 Sur,Arial,NotoSansCustom;letter-spacing:1.5px;text-transform:uppercase}
header{border:0;padding:0}
header b{font:bold 22pt Georgia;letter-spacing:-1.5px;text-transform:none}
header b span{color:var(--red)}
svg.weave{width:28mm;display:block;flex:none}
footer{border-top:.7pt solid var(--line);padding-top:2.8mm;margin-top:auto;font-size:7pt;letter-spacing:1px}
footer b{font:italic 12pt Georgia;letter-spacing:0;text-transform:none}
a{color:inherit;text-decoration:none}
main{flex:1;display:flex;flex-direction:column;justify-content:space-between;padding:8mm 0;min-height:min-content}
h1,h2,h3,p{margin:0}
h1{font:900 39pt/1.16 Sur,NotoSansCustom;color:var(--ink)}
h2{font-size:19pt;line-height:1.28}
h3{font-size:14pt}
.red,small,.tag{color:var(--red)}
.serif{font:normal 25pt/1.12 Georgia}
.split{display:grid;grid-template-columns:1fr 2.1fr;gap:6mm}
.rule,.row{border-top:.55pt solid var(--line);padding-top:3mm}
.strong{border-top:1.3pt solid;padding-top:4mm}
.row{display:flex;justify-content:space-between;padding:3mm 0}
.grid{display:grid;grid-template-columns:repeat(4,1fr);gap:4mm}
.note{font-size:10.5pt;line-height:1.55}
.front{padding:0}
.platter{height:218mm;flex:none;background-size:cover;background-position:50% 25%;color:var(--paper);padding:10mm 14mm}
.platter .flex{border-bottom:1px solid #ffffff8c;padding-bottom:3mm}
.platter b{font:bold 19pt Georgia;letter-spacing:-1px}
.platter svg.weave,.platter small{color:var(--lime)}
.platter h1{font-size:74pt;color:var(--paper);margin:3mm 0 0;line-height:1.12}
.byline{font:italic 22pt Georgia;color:var(--lime)}
.identity{padding:7mm 14mm 0;flex:1;display:flex;flex-direction:column;justify-content:space-between;padding-bottom:7mm}
.identity .flex{gap:7mm}
.identity .serif{font:31pt/1.1 Georgia;letter-spacing:-1.2px;margin:1mm 0}
.identity img{width:32mm;height:36mm;object-fit:cover;object-position:center top}
.identity .note{font-size:9.5pt;margin-top:4mm;line-height:1.5}
.seal{width:27mm;height:27mm;display:grid;place-content:center;text-align:center;border:3px double;border-radius:50%;color:var(--red);transform:rotate(-9deg);font:bold 6pt Arial;letter-spacing:.5px;flex:none}
.seal b{font:italic 22pt Georgia}
table{border-collapse:collapse;width:100%;text-align:left;font-size:11pt}
td,th{border-bottom:.55pt solid var(--line);padding:2mm 1mm}
th{border-top:1.2pt solid var(--ink);color:var(--red)}
td:last-child,th:last-child{text-align:right}
.p2{background:var(--ink);color:var(--paper);--red:var(--lime);--line:#648071}
.p2 h1,.p2 header svg.weave,.p2 .flex>div:first-child{color:var(--lime)}
.p2 td{color:var(--paper)}
.p2 td,.p2 th{font-size:12.5pt;padding:2.8mm 0}
.p2 .strong,.p2 th{border-color:var(--line)}
.p2 .split .row:first-child{border:0;padding-top:0}
.lead{display:flex;margin:0 -14mm;background:var(--ink);color:var(--paper);height:66mm;flex:none;justify-content:space-between}
.lead>div:first-child{padding:8mm 14mm;flex:auto;display:flex;flex-direction:column;justify-content:space-between}
.lead h1,.lead small{color:inherit}
.lead small,.lead svg.weave{color:var(--lime)}
.shot{height:100%;aspect-ratio:1.65;background-size:204% auto;flex:none;background-color:#1c3027}
.menu,.shop,.kitchen,.closing{padding-top:0}
.menu main,.shop main,.kitchen main,.closing main{padding:0 0 5mm}
.menu .lead{height:51mm}
.menu .lead>div:first-child{padding:6mm 14mm}
.menu .lead h1{font-size:40pt;line-height:1.12}
.menu .lead svg.weave{width:22mm}
.menu .lead.rev{flex-direction:row-reverse}
.menu .lead.rev>div:first-child{padding-right:10mm}
.menu .grid{border:0;padding:0;font-size:10pt;grid-template-columns:1.2fr 1fr 1.3fr .65fr}
.menu .serif{font:24pt/1.15 Georgia;letter-spacing:-1px}
.menu footer a{font:700 10pt Sur,NotoSansCustom;letter-spacing:0}
.menu.fast .lead svg.weave{display:none}
.meal{display:grid;grid-template-columns:37mm 1fr;gap:3mm;border-top:.8pt solid var(--ink);padding-top:2mm}
.meal h2{font-size:16.5pt;color:var(--ink)}
.food{display:grid;grid-template-columns:42% 14% 44%;font-size:10.6pt;line-height:1.5;border:0}
.food b{font-variant-numeric:tabular-nums}
.food span:last-child{text-align:right;color:#455848;font-size:9.8pt}
.macro{font:9.3pt/1.6 NotoSansCustom;color:#455848}
.swap{font-size:10pt;color:var(--red);padding-top:1mm}
.menu .strong{padding-top:2.4mm}
.fast{--red:#256140}
.fast .lead,.kitchen .lead,.shop.first .lead{background:var(--lime);color:var(--ink)}
.fast .lead small,.fast .lead svg.weave,.kitchen .lead small,.shop.first .lead small{color:var(--ink)}
.kitchen h1,.closing h1{font-size:35pt;line-height:1.18}
.kitchen .shot,.closing .shot{aspect-ratio:1.32}
.kitchen .rule h3{font-size:16.5pt}
.kitchen .rule b{font-size:13pt}
.kitchen .strong h2{margin-bottom:2mm}
.rot table{table-layout:fixed}
.rot td a{display:block}
.rot th,.rot td{text-align:center;padding:3.2mm 0}
.rot td{font:15.5pt Georgia}
.rot td:first-child{font:italic 12.5pt Georgia;color:#647a6d}
.rot td.fast-col{background:#e3eebf;color:#173e26}
.rot td b{font-weight:normal;color:inherit}
.rot h3{color:var(--red)}
.logpage,.shop{background:#fff}
.log th{background:var(--ink);color:#fff;height:13mm;text-align:center}
.log td{height:15mm;text-align:center}
.log td+td,.log th+th{border-left:.5pt solid var(--line)}
.log td:first-child,.log th:first-child{text-align:left;width:32%;font-weight:bold}
.shop .lead{height:34mm}
.shop .lead>div:first-child{padding:5mm 14mm}
.shop .lead h1{font-size:28pt}
.shop .shot{aspect-ratio:2.1}
.shop table{font-size:10pt}
.shop td{height:7.9mm;padding:0.9mm 1mm}
.shop td:nth-child(4){font-weight:bold}
.shop td:nth-child(3){color:#51564e;font-size:9.3pt}
.shop .strong{padding-top:2mm}
.box{width:3.4mm;height:3.4mm;border:.7pt solid #555;display:block}
.closing{background:#f2f1e6}
.closing .lead{height:70mm}
.closing .strong .row:first-child{border:0;padding-top:0}
"""


def _weave_svg() -> str:
    cells = "".join(
        f'<rect x="{x}" y="{y}" width="1" height="1"/>'
        for x in range(12)
        for y in range(9)
        if abs(x - 6) + abs(y - 4) in (0, 2, 4, 7)
    )
    groups = "".join(f'<g transform="translate({12 * i} 0)">{cells}</g>' for i in range(5))
    return f'<svg class="weave" viewBox="0 0 60 9" fill="currentColor">{groups}</svg>'


def _shot_html(key: int) -> str:
    sheet = "market" if key >= 4 else "kitchen"
    uri = _asset_uri(sheet)
    if not uri:
        return ""
    x, y = key % 2, (key % 4) // 2
    return (
        f'<div class="shot" style="background-image:url(\'{uri}\');'
        f'background-position:{1 + 98 * x}% {17 + 66 * y}%"></div>'
    )


def _table_html(rows: list[list[str]], style: str = "") -> str:
    out = []
    for j, row in enumerate(rows):
        tag = "td" if j else "th"
        out.append("<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in row) + "</tr>")
    return f'<table class="{style}">' + "".join(out) + "</table>"


def _pair_html(label: str, value: str) -> str:
    return f'<div class="row"><span>{label}</span><b>{value}</b></div>'


def _page_shell(
    page_num: int,
    total_pages: int,
    label: str,
    body: str,
    context: DocumentContext,
    *,
    style: str = "",
    show_header: bool = True,
    calendar_page_num: int = 4,
) -> str:
    is_am = context.normalized_language == "AM"
    header = f'<header><b>Hilawe<span>.</span></b><span>{label}</span>{_weave_svg()}</header>' if show_header else ""
    if "menu" in style.split():
        foot_mid = f'<a href="#p{calendar_page_num}">{"ወደ ቀን መቁጠሪያ" if is_am else "Back to calendar"}</a>'
    else:
        foot_mid = escape(f"{context.client_name}  /  {context.plan_public_id}")
    return (
        f'<section id="p{page_num}" class="p{page_num} {style}">{header}<main>{body}</main>'
        f'<footer><b>Hilawe Semma</b>{foot_mid}<span>{page_num:02d} &nbsp; / &nbsp; {total_pages:02d}</span></footer></section>'
    )


def _as_int(val: Any) -> int:
    try:
        return int(round(float(str(val).replace(",", ""))))
    except Exception:
        return 0


def _meal_macros(m: dict[str, Any]) -> list[int]:
    mm = m.get("macros") or m.get("totals") or {}
    return [_as_int(mm.get(k) or 0) for k in ("kcal", "protein", "carbs", "fat")]


def _day_totals(d: dict[str, Any]) -> list[int]:
    meals = d.get("meals") or []
    if not meals:
        t = d.get("totals") or {}
        return [_as_int(t.get(k) or 0) for k in ("kcal", "protein", "carbs", "fat")]
    return [sum(col) for col in zip(*(_meal_macros(m) for m in meals))]


def _fmt_date_range(start_str: str | None, end_str: str | None) -> str:
    try:
        s = date.fromisoformat(str(start_str)[:10])
        if end_str:
            e = date.fromisoformat(str(end_str)[:10])
            return f"{s.strftime('%d %b %y').upper()} — {e.strftime('%d %b %y').upper()}"
        return s.strftime("%d %b %Y").upper()
    except Exception:
        return str(start_str or "")


def _clean_food_name(fid: str, fallback: str, is_am: bool) -> str:
    if is_am:
        overrides = {"C010": "የተቀቀለ ድንች", "C007": "አጃ (ጥሬ)", "A018": "የአበሻ አይብ", "C020": "የሩዝ ኬክ"}
        if fid in overrides:
            return overrides[fid]
    return local_food_name(fid, fallback, "AM" if is_am else "EN")


def _format_portion(item: dict[str, Any], is_am: bool, foods_map: dict[str, Any], recipes_map: dict[str, Any]) -> tuple[str, int, str]:
    fid = str(item.get("food_id") or "")
    rid = str(item.get("recipe_id") or "")
    g = _as_int(item.get("grams") or item.get("prepared_grams") or item.get("standard_grams") or 100)
    scale_txt = _SCALE_AM if is_am else _SCALE_EN

    if rid:
        raw_rname = (recipes_map.get(rid) or {}).get("Local Name") or str(item.get("recipe_name") or "Recipe")
        name = local_recipe_name(rid, raw_rname, "AM" if is_am else "EN")
        return name, g, scale_txt

    raw_fname = str(item.get("food_name") or (foods_map.get(fid) or {}).get("Local / Amharic") or fid)
    name = _clean_food_name(fid, raw_fname, is_am)

    raw_fam = str(item.get("familiar_am") or item.get("familiar") or "").strip()
    if is_am and raw_fam:
        hint = (
            familiar_portion(1, raw_fam, "AM")
            .removeprefix("በግምት ")
            .replace("የተስተካከለ ", "")
            .replace("ጭብጥ / ", "")
        )
    else:
        hint = raw_fam

    if fid == "A011":
        n = max(1, round(g / 50))
        return name, n * 50, (f"{n} ፍሬ" if is_am else f"{n} whole eggs")
    if fid == "C001":
        pieces = max(1, min(4, round(g / 60)))
        g = pieces * 60
        if is_am:
            labels = ["ግማሽ", "1", "1 ከግማሽ", "2"]
            hint = f"{labels[pieces - 1]} የተጠቀለለ እንጀራ"
        else:
            labels = ["½", "1", "1½", "2"]
            hint = f"{labels[pieces - 1]} rolled injera"
        return name, g, hint
    if fid == "C020":
        cakes = max(1, min(4, round(g / 10)))
        return name, cakes * 10, (f"{cakes} የሩዝ ኬክ" if is_am else f"{cakes} rice cake{'s' if cakes != 1 else ''}")
    if fid in ("A016", "A018"):
        return name, g, scale_txt
    if fid == "P009":
        return name, g, ("ከመዘፈቁ በፊት ይመዝኑ" if is_am else "Weigh dry before soaking")
    if fid in ("T001", "T002"):
        # Standard oil level tablespoon ≈ 13.5g (half tbsp ≈ 6.8g, ¾ tbsp ≈ 10.1g)
        if g <= 6:
            hint = "1 የሻይ ማንኪያ" if is_am else "about 1 tsp"
        elif 8 <= g <= 11:
            hint = "በግምት ¾ የሾርባ ማንኪያ" if is_am else "about ¾ tbsp"
        elif 12 <= g <= 15:
            hint = "1 የሾርባ ማንኪያ" if is_am else "about 1 tbsp"
        else:
            tbsp = max(0.5, round((g / 13.5) * 4) / 4)
            hint = f"በግምት {tbsp:g} የሾርባ ማንኪያ" if is_am else f"about {tbsp:g} tbsp"
    elif fid in ("C003", "C004"):
        # Standard cooked rice cup = 150g everywhere (exact ratio matching Page 28!)
        if abs(g - 150) <= 2:
            hint = "1 ሲኒ የበሰለ" if is_am else "1 cup cooked"
        else:
            cups = round(g / 150.0, 2)
            hint = f"~{cups:g} ሲኒ የበሰለ" if is_am else f"~{cups:g} cups cooked"
    elif fid == "T004":
        # Standard peanut butter spoon = 15g per level tablespoon everywhere
        if g <= 11:
            hint = "2 የሻይ ማንኪያ" if is_am else "about 2 tsp"
        elif g <= 17:
            hint = "1 የሾርባ ማንኪያ" if is_am else "1 level tbsp"
        elif g <= 21:
            hint = "በግምት 1⅓ የሾርባ ማንኪያ" if is_am else "about 1⅓ tbsp"
        elif g <= 24:
            hint = "1 ከግማሽ የሾርባ ማንኪያ" if is_am else "1½ level tbsp"
        else:
            tbsp = round((g / 15.0) * 2) / 2
            hint = f"{tbsp:g} የሾርባ ማንኪያ" if is_am else f"{tbsp:g} level tbsp"
    elif fid == "C007":
        if g >= 90:
            hint = "1 ከሩብ ሲኒ ጥሬ" if is_am else "about 1¼ cups dry"
        elif g >= 72:
            hint = "1 ሲኒ ጥሬ" if is_am else "1 cup dry"
        elif g >= 52:
            hint = "ሶስት አራተኛ ሲኒ ጥሬ" if is_am else "¾ cup dry"
        elif g >= 35:
            hint = "ግማሽ ሲኒ ጥሬ" if is_am else "½ cup dry"
        else:
            hint = "ሩብ ሲኒ ጥሬ" if is_am else "¼ cup dry"
    return name, g, hint


def _render_meal_block(m: dict[str, Any], is_am: bool, foods_map: dict[str, Any], recipes_map: dict[str, Any]) -> str:
    kcal, p, c, f = _meal_macros(m)
    items = [_format_portion(i, is_am, foods_map, recipes_map) for i in (m.get("items") or [])]
    unit = "ግ" if is_am else "g"
    body = "".join(
        f'<div class="food"><span>{escape(name)}</span><b>{g} {unit}</b><span>{escape(hint)}</span></div>'
        for name, g, hint in items
    )

    swap_html = ""
    exchanges = m.get("exchange_options") or m.get("exchanges") or []
    meal_fids = {str(it.get("food_id") or "") for it in (m.get("items") or [])}
    for ex in exchanges:
        opts = [o for o in (ex.get("options") or []) if str(o.get("food_id") or "") not in meal_fids and str(o.get("food_id") or "") not in ("A016", "A008", "C018")]
        if opts:
            src_fid = str(ex.get("for_food_id") or "")
            src_item = next((it for it in (m.get("items") or []) if str(it.get("food_id") or "") == src_fid), None)
            opt = dict(opts[0])
            opt["for_food_id"] = src_fid
            if opt.get("recipe_id"):
                opt["food_name"] = local_recipe_name(opt["recipe_id"], str(opt.get("recipe_name") or ""), "EN")
                opt["food_name_am"] = local_recipe_name(opt["recipe_id"], str(opt.get("recipe_name") or ""), "AM")
            else:
                ofid = str(opt.get("food_id") or "")
                opt["food_name"] = local_food_name(ofid, str(opt.get("food_name") or ""), "EN")
                opt["food_name_am"] = local_food_name(ofid, str(opt.get("food_name_am") or opt.get("food_name") or ""), "AM")
            if not opt.get("swap_type"):
                opt["swap_type"] = ex.get("swap_type") or ""
            raw_sw = format_swap_text(m, opt, is_am=is_am)
            raw_sw = re.sub(r"^[\U0001F300-\U0001FAFF\u2600-\u27BF\ufe0f\s]+", "", raw_sw).strip()
            if src_item is not None:
                src_name = _clean_food_name(src_fid, str(src_item.get("food_name") or ""), is_am)
                rhs = raw_sw.split("፦")[-1].split(": ")[-1].split(" —")[0].strip()
                # Never truncate inside parentheses (fixes missing closing ')' in swap lines)
                open_diff = rhs.count("(") - rhs.count(")")
                if open_diff > 0:
                    rhs = rhs + (")" * open_diff)
                lbl = "ምትክ" if is_am else "Swap"
                swap_html = f'<div class="swap"><b>{lbl}</b> &nbsp; {escape(src_name)} ({rounded(src_item.get("grams"))} {unit}) &nbsp; ➔ &nbsp; {escape(rhs)}</div>'
            else:
                open_diff = raw_sw.count("(") - raw_sw.count(")")
                if open_diff > 0:
                    raw_sw = raw_sw + (")" * open_diff)
                swap_html = f'<div class="swap">{escape(raw_sw)}</div>'
            break

    slot = slot_label(str(m.get("slot") or "Meal"), "AM" if is_am else "EN")
    title = escape(local_template_name(str(m.get("template_id") or ""), str(m.get("meal_name") or "Meal"), "AM" if is_am else "EN"), quote=True)
    return (
        f'<div class="meal" aria-label="{title}">'
        f'<div><h2>{escape(slot)}</h2><b>{kcal} kcal</b><div class="macro">P {p} &nbsp; C {c} &nbsp; F {f}</div></div>'
        f'<div>{body}{swap_html}</div></div>'
    )


def _render_cover(plan: dict[str, Any], ctx: DocumentContext, core_days: list[dict[str, Any]], is_am: bool) -> str:
    product = plan.get("product") or {}
    profile = plan.get("profile_summary") or {}
    answers = ctx.client_profile or plan.get("answers") or {}
    duration = int(product.get("duration_days") or 30)
    goal_raw = str(profile.get("goal") or answers.get("primary_goal") or "FAT_LOSS")
    goal_lbl = profile_label(goal_raw, "AM" if is_am else "EN")
    age = answers.get("age")
    height_cm = answers.get("height_cm")
    cur_w = float(profile.get("current_weight_kg") or answers.get("current_weight_kg") or 0)
    tgt_w = float(profile.get("target_weight_kg") or answers.get("target_weight_kg") or cur_w)

    bits = [escape(goal_lbl)]
    if age:
        bits.append(f"{int(round(float(age)))} {'ዓመት' if is_am else 'yrs'}")
    if height_cm:
        bits.append(f"{float(height_cm):.0f} {'ሴ.ሜ' if is_am else 'cm'}")
    if cur_w > 0:
        if abs(tgt_w - cur_w) >= 0.2:
            bits.append(f"{cur_w:.0f} ➔ {tgt_w:.0f} {'ኪ.ግ' if is_am else 'kg'}")
        else:
            bits.append(f"{cur_w:.0f} {'ኪ.ግ' if is_am else 'kg'}")
    meta_line = " &nbsp; · &nbsp; ".join(bits)

    date_span = _fmt_date_range(product.get("start_date") or (core_days[0].get("date") if core_days else ""), product.get("ends_on"))
    top_kicker = f"የ{duration} ቀናት መመሪያ" if is_am else f"{duration}-DAY PROGRAM"
    if date_span:
        top_kicker += f" &nbsp; / &nbsp; {escape(date_span)}"

    digest = hashlib.sha256(f"{ctx.plan_public_id}:{ctx.version_number}:{ctx.client_name}".encode("utf-8")).hexdigest()[:10].upper()
    seal_tag = "VERIFIED" if ctx.status in ("APPROVED", "DELIVERED") else "REVIEW"
    platter_uri = _asset_uri("platter")
    bg_style = f"background-image:url('{platter_uri}')" if platter_uri else "background-color:#102e25"
    coach_img = _get_coach_photo_base64()
    avatar_html = f'<img src="{coach_img}" alt="Coach Hilawe">' if coach_img else ""
    notice = _NOTICE_AM if is_am else _NOTICE_EN
    brand_line = "አሰልጣኝ ህላዌ ሰማ &nbsp; / &nbsp; ለደንበኛ ብቻ" if is_am else "Coach Hilawe Semma &nbsp; / &nbsp; Client Copy"
    h1_title = "የምግብ ዕቅድ" if is_am else "Meal Plan"

    return (
        f'<section class="front">'
        f'<div class="platter" style="{bg_style}">'
        f'<div class="flex"><b>Hilawe Semma</b><small>Nutrition &nbsp; / &nbsp; {duration} Days</small>{_weave_svg()}</div>'
        f'<h1>{h1_title}</h1><div class="byline">The Ethiopian Table</div></div>'
        f'<div class="identity"><div class="flex">{avatar_html}<div style="flex:1">'
        f'<small>{top_kicker}</small>'
        f'<div class="serif">{escape(ctx.client_name)}</div>'
        f'<div>{meta_line}</div></div>'
        f'<div class="seal">{seal_tag}<b>HS</b>{digest}</div></div>'
        f'<div class="rule note"><b>{brand_line}</b> &nbsp; {notice}</div></div></section>'
    )


def render_html_document(
    plan: dict[str, Any],
    context: DocumentContext,
    *,
    is_client_delivery: bool = False,
) -> str:
    """Render full Codex Editorial HTML document from a meal plan snapshot."""
    is_am = context.normalized_language == "AM"
    c = copy_for(context.normalized_language)
    ds = _load_dataset_cached()
    foods_map = {f["Food ID"]: f for f in (ds.get("foods") or [])}
    recipes_map = {r["Recipe ID"]: r for r in (ds.get("recipes") or [])}

    product = plan.get("product") or {}
    targets = plan.get("nutrition_targets") or {}
    profile = plan.get("profile_summary") or {}
    answers = context.client_profile or plan.get("answers") or {}
    duration = int(product.get("duration_days") or 30)
    meals_per_day = int(product.get("meals_per_day") or 4)
    train_days = int(profile.get("training_days_per_week") or answers.get("training_days_per_week") or 4)
    pattern = str(answers.get("orthodox_fasting") or profile.get("orthodox_fasting") or "NONE").upper()
    fish_fast = bool(answers.get("fish_during_fast") if "fish_during_fast" in answers else False)
    water_l = float(context.hydration_target_l or targets.get("water_target_l") or profile.get("water_target_l") or 3.0)
    water_ml = int(round(water_l * 1000 / 100) * 100)

    core_days = (plan.get("core_week") or plan.get("days") or [])[:7]
    fasting_core = (plan.get("fasting_core") or [])[:7]

    grocery_data = dedup_grocery_items(plan.get("grocery") or [], context)
    groc_chunks = balanced_chunks(grocery_data, max_per_page=22)
    if not groc_chunks:
        groc_chunks = [[]]

    total_pages = 4 + len(core_days) + len(fasting_core) + 1 + len(groc_chunks) + 1

    # Page 1: Cover
    pages: list[str] = [_render_cover(plan, context, core_days, is_am)]

    # Page 2: Daily Targets (Dark Forest)
    t_kcal = _as_int(targets.get("target_kcal") or targets.get("daily_calories") or 2000)
    t_p = _as_int(targets.get("protein_g") or targets.get("protein") or 140)
    t_c = _as_int(targets.get("carbs_g") or targets.get("carbs") or 220)
    t_f = _as_int(targets.get("fat_g") or targets.get("fat") or 65)
    avg = [round(sum(x) / max(1, len(core_days))) for x in zip(*(_day_totals(d) for d in core_days))] if core_days else [t_kcal, t_p, t_c, t_f]
    u_g = "ግ" if is_am else "g"
    ledger = _table_html(
        [["የቀን መለኪያ" if is_am else "Daily Metric", "የታቀደው" if is_am else "Target", "የ7 ቀናት አማካይ" if is_am else "7-Day Avg"]]
        + [
            [lbl, f"{tv:,} {u}", f"{av:,} {u}"]
            for lbl, tv, av, u in zip(
                ["ኃይል" if is_am else "Energy", "ፕሮቲን" if is_am else "Protein", "ካርቦሃይድሬት" if is_am else "Carbs", "ስብ" if is_am else "Fat"],
                [t_kcal, t_p, t_c, t_f],
                avg,
                ["kcal", u_g, u_g, u_g],
            )
        ]
    )
    if pattern == "NONE":
        fast_summary = "ጾም የለም" if is_am else "No fasting"
    elif pattern == "WED_FRI":
        fast_summary = ("ረቡዕና ዓርብ (ዓሣ ይፈቀዳል)" if fish_fast else "ረቡዕና ዓርብ") if is_am else ("Wed & Fri (Fish OK)" if fish_fast else "Wed & Fri")
    else:
        fast_summary = ("ረቡዕ/ዓርብ + ወቅታዊ (ዓሣ ይፈቀዳል)" if fish_fast else "ረቡዕ/ዓርብ + ወቅታዊ ጾም") if is_am else ("Wed/Fri + Seasonal (Fish OK)" if fish_fast else "Wed/Fri + Seasonal")

    meal_split_txt = (
        f"{meals_per_day} ምግቦች በቀን" if is_am else f"{meals_per_day} meals per day"
    )
    if meals_per_day == 4:
        meal_split_txt = "3 ዋና ምግቦችና 1 መክሰስ" if is_am else "3 main meals + 1 snack"

    coach_body = (
        "በጾም ቀናት የተፈቀዱትን አማራጮች ብቻ ይጠቀሙ። ለነገ የሚያስፈልጉዎትን ምግቦች ዛሬ ማታ ይለዩ። በሳምንቱ መጨረሻ ውጤትዎን በመዝገቡ ገጽ ላይ ይመዝግቡ።"
        if is_am
        else "Prep key ingredients the night before so daily execution feels effortless. Daily totals flex slightly around your average; log weekly metrics on the progress sheet."
    )
    pages.append(
        _page_shell(
            2,
            total_pages,
            "Daily targets",
            f'<h1>{"የቀን ግቦች" if is_am else "Daily Targets"}</h1>'
            f'<div class="flex"><div style="font:94pt/1 Georgia;letter-spacing:-5pt">{t_kcal:,}</div>'
            f'<div>{"የታቀደው የቀን ኃይል" if is_am else "Planned daily energy"}<br><small>Kilocalories per day</small></div></div>'
            f'{ledger}'
            f'<div class="split strong"><h2>{"የሳምንቱ<br>አወቃቀር" if is_am else "Weekly<br>Structure"}</h2><div>'
            f'{_pair_html("የቀን ምግቦች" if is_am else "Meals / day", meal_split_txt)}'
            f'{_pair_html("የክብደት ልምምድ" if is_am else "Training", f"በሳምንት {train_days} ቀናት" if is_am else f"{train_days} days / week")}'
            f'{_pair_html("የጾም ቀናት" if is_am else "Fasting", fast_summary)}'
            f'{_pair_html("የውሃ ግብ" if is_am else "Water target", f"{water_ml:,} ሚ.ሊ" if is_am else f"{water_ml:,} ml")}</div></div>'
            f'<div class="split strong"><h3 class="red">{escape(c.get("coach_note", "ማሳሰቢያ"))}</h3><p>{coach_body}</p></div>',
            context,
        )
    )

    # Page 3: Kitchen Reference (Pot-to-Plate — strictly actual recipes from THIS client's plan)
    ing_names_am = {
        "A001": "የበሰለ የዶሮ ስጋ", "A002": "የተቀቀለ የዶሮ ስጋ", "A003": "የበሰለ የበሬ ስጋ",
        "A004": "የበሰለ የተፈጨ ስጋ", "A007": "የቲላፒያ ዓሣ", "A008": "የቱና ዓሣ",
        "A011": "እንቁላል", "A014": "እርጎ", "A018": "አይብ",
        "C003": "ነጭ ሩዝ", "C004": "ቡናማ ሩዝ", "C005": "ፓስታ", "C007": "አጃ",
        "C010": "የተቀቀለ ድንች", "C011": "ስኳር ድንች",
        "P001": "ምስር", "P002": "ሽምብራ", "P006": "ክክ", "P007": "ፉል / ባቄላ",
        "P009": "የሶያ ስጋ", "P010": "ቶፉ", "P012": "የሽሮ ዱቄት",
        "V001": "ሽንኩርት", "V002": "ቲማቲም", "V003": "ነጭ ሽንኩርት", "V005": "የበሰለ ጎመን",
        "V006": "ጥቅል ጎመን", "V007": "ካሮት", "V009": "ቃሪያ", "V010": "ብሮኮሊ",
        "V012": "ኪያር", "V020": "አቮካዶ",
        "T001": "የወይራ ዘይት", "T002": "የሱፍ ዘይት",
        "M001": "የቲማቲም ድልህ", "M002": "የሎሚ ጭማቂ", "M003": "በርበሬ",
    }
    recipe_counts: dict[str, int] = {}
    for d_src in list(core_days) + list(fasting_core):
        for m_src in d_src.get("meals") or []:
            for it_src in m_src.get("items") or []:
                rid = str(it_src.get("recipe_id") or "").strip()
                if rid and rid in recipes_map:
                    recipe_counts[rid] = recipe_counts.get(rid, 0) + 1
    # Prefer true batch-cooked stews/dishes appearing most often in this client's actual plan
    preferred_pot_order = [
        "R001", "R002", "R003", "R005", "R004", "R009", "R014", "R015",
        "R013", "R023", "R020", "R016", "R017", "R018", "R019", "R024",
        "R010", "R011", "R021", "R026", "R027",
    ]
    def _pot_rank(rid: str) -> tuple[int, int, str]:
        return (-recipe_counts.get(rid, 0), preferred_pot_order.index(rid) if rid in preferred_pot_order else 99, rid)
    picked_recipes = sorted(recipe_counts.keys(), key=_pot_rank)[:4]
    rec_html = ""
    for key in picked_recipes:
        r = recipes_map.get(key)
        if not r:
            continue
        r_ings = [i for i in (ds.get("recipe_ingredients") or []) if i.get("Recipe ID") == key]
        if is_am:
            line = " &nbsp;·&nbsp; ".join(
                f"{ing_names_am.get(i['Food ID'], local_food_name(i['Food ID'], i['Food ID'], 'AM'))} {i['Weight g']} ግ"
                for i in r_ings
            )
            r_name = r.get("Local Name") or r.get("Recipe Name") or key
        else:
            line = " &nbsp;·&nbsp; ".join(
                f"{local_food_name(i['Food ID'], i['Food ID'], 'EN')} {i['Weight g']} g"
                for i in r_ings
            )
            r_name = r.get("Recipe Name") or r.get("Local Name") or key
        rec_html += f'<div class="rule split"><div><h3>{escape(r_name)}</h3><b class="red">{int(r.get("Yield g") or 0):,} {u_g}</b></div><p>{line}</p></div>'

    pages.append(
        _page_shell(
            3,
            total_pages,
            "Kitchen reference",
            f'<div class="lead"><div><small>Kitchen &nbsp; / &nbsp; {len(picked_recipes):02d} recipes</small><h1>{"ከድስት<br>እስከ ሳህን" if is_am else "From Pot<br>to Plate"}</h1></div>{_shot_html(1)}</div>'
            f'<div class="split strong"><h3>{"አዘገጃጀት" if is_am else "Batch Method"}</h3>'
            f'<p>{"ንጥረ ምግቦቹን በግራም ይመዝኑ። ከምግቡ ስም በታች ያለው ቁጥር የሙሉ ድስቱ የበሰለ ምግብ ክብደት ነው። የድስቱን ክብደት አያካትትም።" if is_am else "Weigh ingredients before cooking. The highlighted yield below each recipe is the total cooked batch weight (excluding the pot)."}</p></div>'
            f'{rec_html}'
            f'<div class="strong"><h2 class="red">{_SCALE_AM if is_am else _SCALE_EN}{"።" if is_am else "."}</h2>'
            f'<p>{"ባዶ ሳህኑን ሚዛኑ ላይ አስቀምጠው ዜሮ ያድርጉ። በዕለቱ ሰንጠረዥ ላይ የተጻፈውን ግራም እስኪያገኙ ድረስ ምግቡን ይጨምሩ።" if is_am else "Place your empty bowl on a digital scale, hit tare/zero, and scoop exactly the cooked grams listed on your daily menu."}</p></div>',
            context,
            style="kitchen",
            show_header=False,
        )
    )

    # Page 4: Rotation Calendar
    rot = plan.get("rotation") or []
    headers_row = ["ሳምንት" if is_am else "Wk"] + [day_label(d.get("day_name") or "Monday", context.normalized_language) for d in core_days]
    cal_rows_html = ["<tr>" + "".join(f"<th>{escape(h)}</th>" for h in headers_row) + "</tr>"]
    if rot:
        for j in range(0, len(rot), 7):
            cells = [f"<td>{j // 7 + 1}</td>"] + ["<td></td>"] * len(core_days)
            for item in rot[j : j + 7]:
                idx = int(item.get("core_day_index") or 0)
                if 0 <= idx < len(core_days):
                    is_f = bool(item.get("fasting"))
                    cls = ' class="fast-col"' if is_f else ""
                    cells[idx + 1] = f'<td{cls}><a href="#p{idx + 5}"><b>{int(item.get("day_number") or 1):02d}</b></a></td>'
            cal_rows_html.append("<tr>" + "".join(cells) + "</tr>")
    else:
        for wk in range(max(1, duration // 7)):
            cells = [f"<td>{wk + 1}</td>"]
            for idx, d in enumerate(core_days):
                is_f = bool(d.get("fasting"))
                cls = ' class="fast-col"' if is_f else ""
                day_num = wk * 7 + idx + 1
                cells.append(f'<td{cls}><a href="#p{idx + 5}"><b>{day_num:02d}</b></a></td>')
            cal_rows_html.append("<tr>" + "".join(cells) + "</tr>")

    if duration == 7:
        steps = (
            [
                "የቀን ሰንጠረዡን ይከተሉ። የመነሻ ክብደትዎንና የወገብ ልኬትዎን ይጻፉ።",
                "አንድ ምግብ ቤት ካልተገኘ ከካርዱ ስር ያለውን ምትክ (Swap) ይጠቀሙ።",
                "በቀን 7 ጠዋት መዝገቡን ሞልተው ለአሰልጣኙ ያጋሩ።",
            ]
            if is_am
            else [
                "Follow the daily table and record your starting morning weight and waist.",
                "Use listed swaps whenever an ingredient is unavailable at home.",
                "On Day 7 morning, complete your progress log and share it with Coach Hilawe.",
            ]
        )
        step_label = "ደረጃ" if is_am else "Step"
    else:
        steps = (
            [
                "የቀን ሰንጠረዡን ይከተሉ። የመነሻ ክብደትዎን ይጻፉ።",
                "ከተዘረዘሩት አማራጮች አንዱን ይሞክሩ። የተተካውን ምግብ ያስቀሩ።",
                "ወደ መጀመሪያው ሰንጠረዥ ይመለሱ። ጉልበትዎንና ረሃብዎን ይመዝግቡ።",
                "የተመቹዎትን አማራጮች ይጠቀሙ። የሳምንታቱን መዝገብ ለአሰልጣኙ ያጋሩ።",
            ]
            if is_am
            else [
                "Follow the daily table and record your starting morning weight.",
                "Try listed swaps whenever an item is unavailable at home.",
                "Return to your routine and track energy, hunger, and sleep.",
                "Lock in your favorites and share your progress log with Coach Hilawe.",
            ]
        )
        step_label = "ሳምንት" if is_am else "Week"
    pages.append(
        _page_shell(
            4,
            total_pages,
            f"{duration}-day schedule" if duration != 30 else "Monthly rotation",
            f'<h1>{"የ" + str(duration) + " ቀናት መርሐ ግብር" if is_am else f"{duration}-Day Schedule"}</h1>'
            f'<p>{"ቁጥሮቹ የዕቅዱን ቀናት ያሳያሉ። ለእያንዳንዱ ዕለት ከገጽ 5 ጀምሮ ያለውን ምግብ ይከተሉ። ገጹን ለመክፈት ቁጥሩን ይጫኑ።" if is_am else "Tap any day number to jump directly to its daily meal menu starting on Page 5."}</p>'
            f'<table>{"".join(cal_rows_html)}</table>'
            f'<div class="red">{fast_summary}</div>'
            + "".join(f'<div class="split rule"><h3>{step_label} {j}</h3><p>{s}</p></div>' for j, s in enumerate(steps, 1))
            + (
                f'<div class="strong split"><h3>{"ቀን 29 እና 30" if is_am else "Days 29 & 30"}</h3><p>{"የሰኞንና የማክሰኞን ምግብ ይድገሙ። ለቀጣዩ ወር የሚሻሻሉትን ነጥቦች ከአሰልጣኙ ጋር ይወስኑ።" if is_am else "Repeat Days 1 and 2, then review your monthly log with Coach Hilawe."}</p></div>'
                if duration == 30
                else ""
            ),
            context,
            style="rot",
        )
    )

    # Pages 5–11 (+ optional fasting core): Daily Menus
    cur_p = 5
    slot_order = {"Breakfast": 0, "Lunch": 1, "Snack": 2, "Dinner": 3, "Snack 2": 4}
    for j, d in enumerate(core_days):
        fast = bool(d.get("fasting"))
        k, p, cb, f = _day_totals(d)
        raw_dname = str(d.get("day_name") or "Monday")
        d_lbl = day_label(raw_dname, context.normalized_language)
        if fast:
            if fish_fast:
                sub_lbl = "የጾም ቀን &nbsp; · &nbsp; ዓሣ ይፈቀዳል" if is_am else "Fasting Day &nbsp; · &nbsp; Fish Allowed"
            else:
                sub_lbl = "የጾም ቀን &nbsp; · &nbsp; የዕፅዋት ምግብ ብቻ" if is_am else "Fasting Day &nbsp; · &nbsp; Plant Only"
        else:
            sub_lbl = "የዕለቱ ምግቦች" if is_am else "Daily Menu"
        sorted_meals = sorted(d.get("meals") or [], key=lambda m: slot_order.get(str(m.get("slot") or ""), 9))
        lead_cls = "lead rev" if (j % 2 == 1) else "lead"
        note_txt = (_DAILY_NOTES_AM if is_am else _DAILY_NOTES_EN)[j % 7]
        pages.append(
            _page_shell(
                cur_p,
                total_pages,
                f"Day {j + 1:02d} / {raw_dname}",
                f'<div class="{lead_cls}"><div><small>DAY &nbsp; {j + 1:02d} &nbsp; / &nbsp; {escape(raw_dname)}</small>'
                f'<h1>{escape(d_lbl)}</h1><div class="flex"><b>{sub_lbl}</b>{_weave_svg()}</div></div>'
                f'{_shot_html([4, 0, 6, 1, 3, 5, 2][j % 7])}</div>'
                f'<div class="grid rule">'
                + "".join(
                    f'<div><div class="serif">{v:,}</div>{n}</div>'
                    for v, n in zip(
                        (k, p, cb, f),
                        [
                            "ኃይል · kcal" if is_am else "Energy · kcal",
                            f"ፕሮቲን · P ({u_g})" if is_am else "Protein · P (g)",
                            f"ካርቦሃይድሬት · C ({u_g})" if is_am else "Carbs · C (g)",
                            f"ስብ · F ({u_g})" if is_am else "Fat · F (g)",
                        ],
                    )
                )
                + "</div>"
                + "".join(_render_meal_block(m, is_am, foods_map, recipes_map) for m in sorted_meals)
                + f'<div class="strong flex note"><b>{"ውሃ" if is_am else "Water"} &nbsp; {water_ml:,} {"ሚ.ሊ" if is_am else "ml"}</b><span>{escape(note_txt)}</span></div>',
                context,
                style="menu fast" if fast else "menu",
                show_header=False,
            )
        )
        cur_p += 1

    # Optional seasonal fasting core pages
    for j, d in enumerate(fasting_core):
        k, p, cb, f = _day_totals(d)
        raw_dname = str(d.get("day_name") or "Monday")
        d_lbl = day_label(raw_dname, context.normalized_language)
        sorted_meals = sorted(d.get("meals") or [], key=lambda m: slot_order.get(str(m.get("slot") or ""), 9))
        lead_cls = "lead rev" if (j % 2 == 1) else "lead"
        pages.append(
            _page_shell(
                cur_p,
                total_pages,
                f"Fasting {j + 1:02d} / {raw_dname}",
                f'<div class="{lead_cls}"><div><small>SEASONAL FASTING &nbsp; / &nbsp; DAY {j + 1:02d}</small>'
                f'<h1>{escape(d_lbl)}</h1><div class="flex"><b>{"ወቅታዊ የጾም ቀን" if is_am else "Seasonal Fasting Menu"}</b></div></div>'
                f'{_shot_html([4, 0, 6, 1, 3, 5, 2][j % 7])}</div>'
                f'<div class="grid rule">'
                + "".join(
                    f'<div><div class="serif">{v:,}</div>{n}</div>'
                    for v, n in zip(
                        (k, p, cb, f),
                        [
                            "ኃይል · kcal" if is_am else "Energy · kcal",
                            f"ፕሮቲን · P ({u_g})" if is_am else "Protein · P (g)",
                            f"ካርቦሃይድሬት · C ({u_g})" if is_am else "Carbs · C (g)",
                            f"ስብ · F ({u_g})" if is_am else "Fat · F (g)",
                        ],
                    )
                )
                + "</div>"
                + "".join(_render_meal_block(m, is_am, foods_map, recipes_map) for m in sorted_meals)
                + f'<div class="strong flex note"><b>{"ውሃ" if is_am else "Water"} &nbsp; {water_ml:,} {"ሚ.ሊ" if is_am else "ml"}</b><span>{escape((_DAILY_NOTES_AM if is_am else _DAILY_NOTES_EN)[j % 7])}</span></div>',
                context,
                style="menu fast",
                show_header=False,
            )
        )
        cur_p += 1

    # Progress Logbook
    num_weeks = max(1, min(4, duration // 7))
    log_cols = [f"{'ሳምንት' if is_am else 'Week'} {n}" for n in range(1, num_weeks + 1)]
    log_metrics = (
        ["ቀን", "ክብደት (ኪ.ግ)", "የወገብ ዙሪያ (ሴ.ሜ)", "የልምምድ ቀናት", "ዕቅዱን የተከተሉበት ቀናት", "ጉልበት (1–10)", "ረሃብ (1–10)", "የእንቅልፍ ጥራት (1–10)"]
        if is_am
        else ["Date", "Weight (kg)", "Waist (cm)", "Workouts Completed", "Days On Plan", "Energy (1–10)", "Hunger (1–10)", "Sleep Quality (1–10)"]
    )
    log_rows = [["መለኪያ" if is_am else "Metric"] + log_cols] + [[m] + [""] * num_weeks for m in log_metrics]
    pages.append(
        _page_shell(
            cur_p,
            total_pages,
            "Progress log",
            f'<h1>{"የ" + str(num_weeks) + " ሳምንታት መዝገብ" if is_am else f"{num_weeks}-Week Progress Log"}</h1>'
            f'<p>{"በየሳምንቱ በተመሳሳይ ቀን ጠዋት ከቁርስ በፊት ይመዘኑ። ለእያንዳንዱ ደረጃ ከ1 እስከ 10 ነጥብ ይስጡ።" if is_am else "Weigh in on the same morning each week before breakfast. Rate subjective metrics from 1 (low) to 10 (high)."}</p>'
            f'{_table_html(log_rows, "log")}'
            f'<div>{"በዚህ ሳምንት የከበደኝ" if is_am else "Notes / Challenges This Week"}<div style="height:12mm;border-bottom:1px solid"></div></div>'
            f'<div class="split strong"><h3 class="red">{"አሰልጣኙን መቼ<br>ላነጋግር?" if is_am else "When to<br>Message Coach?"}</h3>'
            f'<p>{"ዕቅዱን እየተከተሉ ለሁለት ተከታታይ ሳምንታት ምንም ለውጥ ካላዩ መዝገቡን ለአሰልጣኙ ይላኩ።" if is_am else "If your weight and waist trend stay flat for 2 consecutive weeks while following portions closely, send this sheet to Coach Hilawe before adjusting."}</p></div>',
            context,
            style="logpage",
        )
    )
    cur_p += 1

    # Market List Pages
    has_soy = any(str(r.get("food_id") or "") in ("P009", "P010") for r in grocery_data)
    for j, chunk in enumerate(groc_chunks):
        rows = [["", "ምግብ" if is_am else "Item", "ምድብ" if is_am else "Category", f"የታቀደ ({u_g})" if is_am else "Planned (g)", "የሚገዛ" if is_am else "Market Buy"]]
        for i in chunk:
            fid = str(i.get("food_id") or "")
            name = str(i.get("_resolved_name") or "").split(" (")[0]
            cat = str(i.get("_resolved_category") or local_category_name(str(i.get("category") or ""), context.normalized_language))
            p_g = float(i.get("_planned_grams") or 0.0)
            raw_qty = str(i.get("purchase_quantity_am") or i.get("purchase_quantity") or "") if is_am else str(i.get("purchase_quantity_en") or i.get("purchase_quantity") or "")
            if fid == "A011":
                cnt = max(1, int(round(p_g / 50.0)))
                planned_str = f"{cnt} ፍሬ" if is_am else f"{cnt} eggs"
                buy = local_purchase_quantity(raw_qty, context.normalized_language) or ("1 ካርቶን (10–12 ፍሬ)" if is_am else "1 carton (10–12 eggs)")
            else:
                planned_str = f"{round(p_g):,}"
                buy = local_purchase_quantity(raw_qty, context.normalized_language)
            buy = buy.replace("1.0", "1").replace("~ ", "")
            rows.append(['<i class="box"></i>', escape(name), escape(cat), planned_str, escape(buy)])

        all_days_fasting = bool(core_days) and all(bool(d.get("fasting")) for d in core_days)
        if j == 0:
            if all_days_fasting:
                storage_txt = (
                    "ዓሣን፣ ቶፉን እና የተዘጋጁ ምግቦችን በተዘጋ ዕቃ ከሌሎች ምግቦች ለይተው በፍሪጅ (4°C ወይም ከዚያ በታች) ያስቀምጡ።"
                    if is_am
                    else "Store fish, tofu, and prepared dishes sealed away from raw items in the refrigerator (4°C or below)."
                )
            else:
                storage_txt = (
                    "ጥሬ ስጋና ዓሣን በተዘጋ ዕቃ ከበሰለ ምግብ ለይተው በፍሪጅ ያስቀምጡ። አይብና ወተትን በቀዝቃዛ ቦታ ያቆዩ።"
                    if is_am
                    else "Store raw meat and fish sealed away from cooked food in the refrigerator. Keep milk and ayib chilled."
                )
        else:
            extra_soy = " የደረቀ የሶያ ስጋን በደረቅ ቦታ፣ ቶፉን በፍሪጅ ያስቀምጡ።" if (has_soy and is_am) else (" Keep dried soy in dry storage and fresh tofu chilled." if has_soy else "")
            storage_txt = (
                "የታጠበና የተከተፈ አትክልትና ፍራፍሬ በንጹህ የተከደነ ዕቃ በፍሪጅ ያስቀምጡ። ቅመሞችን በደረቅ ቦታ ያኑሩ።" + extra_soy
                if is_am
                else "Keep fresh washed produce in clean sealed containers and store spices/grains in a cool, dry place." + extra_soy
            )

        shop_cls = "shop first" if j == 0 else "shop"
        pages.append(
            _page_shell(
                cur_p,
                total_pages,
                f"Market list / {'II' if j else 'I'}",
                f'<div class="lead"><div><small>Market list &nbsp; / &nbsp; {j + 1:02d} of {len(groc_chunks):02d}</small>'
                f'<h1>{"የሳምንቱ ግብይት" if is_am else "Weekly Market List"}</h1></div>{_shot_html(2 if j else 0)}</div>'
                f'<p class="note">{"ለ7 ቀናት የሚበቃ መጠን። ምትክ ከመረጡ የሚገዙትን መጠን ያስተካክሉ።" if is_am else "Quantities cover 7 full days. Adjust amounts if you swap ingredients."}</p>'
                f'{_table_html(rows)}'
                f'<div class="strong split note"><h3 class="red">{"4°C ወይም ከዚያ በታች" if is_am else "4°C or Below"}</h3><p>{storage_txt}</p></div>',
                context,
                style=shop_cls,
                show_header=False,
            )
        )
        cur_p += 1

    # Closing Field Notes Page
    low_ml = max(2000, water_ml - 700)
    pages.append(
        _page_shell(
            cur_p,
            total_pages,
            "Field notes",
            f'<div class="lead"><div><small>Field notes &nbsp; / &nbsp; Hydration</small>'
            f'<h1>{"ውሃና የቤት<br>መለኪያዎች" if is_am else "Hydration &<br>Kitchen Measures"}</h1></div>{_shot_html(7)}</div>'
            f'<div><div class="serif" style="font-size:39pt">{low_ml:,} – {water_ml:,} <i style="font-size:22pt">ml</i></div>'
            f'<p>{"የቀን የውሃ መጠን። ውሃውን ቀኑን ሙሉ ከፋፍለው ይጠጡ።" if is_am else "Daily hydration target range. Spread intake consistently across the day."}</p></div>'
            f'<div class="strong split"><h3>{"የቤት መለኪያዎች" if is_am else "Home Measures"}</h3><div>'
            f'{_pair_html("1 መዳፍ" if is_am else "1 Palm", "በግምት 100 ግ የበሰለ ስጋ" if is_am else "~100 g cooked protein")}'
            f'{_pair_html("1 ሲኒ" if is_am else "1 Cup", "240 ሚ.ሊ" if is_am else "240 ml / ~80 g dry oats")}'
            f'{_pair_html("1 መካከለኛ የተጠቀለለ እንጀራ" if is_am else "1 Rolled Injera", "120 ግ" if is_am else "120 g")}'
            f'<p class="note">{"የቤት መለኪያዎች ለግምት ይረዳሉ። ትክክለኛውን ድርሻ በሚዛን ያረጋግጡ።" if is_am else "Household guides are for quick estimates; verify key portions with a kitchen scale."}</p></div></div>'
            f'<div class="strong split"><h3 class="red">{"ከአሰልጣኝዎ" if is_am else "From Coach"}</h3><div>'
            f'<h2>{"አንድ ቀን ዕቅድዎን ቢያልፉ፣ ከቀጣዩ ምግብ ይጀምሩ።" if is_am else "If you miss one meal, just start fresh at the next."}</h2><br>'
            f'<p>{"በሳምንቱ መጨረሻ ምን እንደቀለለዎትና ምን እንደከበደዎት ይጻፉ። የሚቀጥለውን እርምጃ አብረን እንመርጣለን።" if is_am else "Consistency over perfection drives every transformation. Note what felt easy and what felt hard each week so we can tune your next phase."}</p>'
            f'<br><i class="serif red" style="font-style:italic">Hilawe Semma</i><br><small>Coach &nbsp; / &nbsp; Hilawe Semma</small></div></div>'
            f'<div class="rule note"><b>{"የኃላፊነት ገደብ" if is_am else "Medical & Liability Notice"}</b>'
            f'<p>{_NOTICE_AM if is_am else _NOTICE_EN}</p></div>',
            context,
            style="closing",
            show_header=False,
        )
    )

    title_tag = escape(f"Hilawe Semma | {context.client_name} | {duration} Days")
    lang_attr = "am" if is_am else "en"
    return (
        f'<!doctype html><html lang="{lang_attr}"><head><meta charset="utf-8">'
        f"<title>{title_tag}</title><style>{_get_embedded_fonts_css()}{_build_codex_css()}</style></head>"
        f"<body>{''.join(pages)}</body></html>"
    )


def _add_interactive_pdf_fields(pdf_path: Path, core_days: list[dict[str, Any]], is_am: bool, duration_days: int) -> None:
    """Optionally attach clickable TOC bookmarks & fillable form fields using PyMuPDF."""
    try:
        import pymupdf as pdf  # type: ignore
    except ImportError:
        return

    try:
        with pdf.open(pdf_path) as doc:
            toc = [
                [1, "የምግብ ዕቅድ" if is_am else "Meal Plan", 1],
                [1, "የቀን ግቦች" if is_am else "Daily Targets", 2],
                [1, "ከድስት እስከ ሳህን" if is_am else "Kitchen Reference", 3],
                [1, f"የ{duration_days} ቀናት መርሐ ግብር" if is_am else f"{duration_days}-Day Schedule", 4],
            ]
            for i, d in enumerate(core_days):
                toc.append([2, day_label(str(d.get("day_name") or "Monday"), "AM" if is_am else "EN"), 5 + i])
            doc.set_toc([row for row in toc if row[2] <= len(doc)])

            # Add interactive checkboxes on Market List pages
            box_idx = 0
            for page in doc:
                for item in page.get_drawings():
                    r = item["rect"]
                    if item["type"] == "s" and 8 <= r.width <= 10.5 and 8 <= r.height <= 10.5 and r.x0 < 48:
                        box_idx += 1
                        widget = pdf.Widget()
                        widget.field_type = pdf.PDF_WIDGET_TYPE_CHECKBOX
                        widget.field_name = f"market_{box_idx:02d}"
                        widget.rect = r + (-2, -2, 2, 2)
                        page.add_widget(widget)

            tmp_out = pdf_path.with_name(f"{pdf_path.stem}_fields_{uuid.uuid4().hex[:5]}.pdf")
            tmp_out.write_bytes(doc.tobytes(garbage=4, deflate=True))
        shutil.move(str(tmp_out), str(pdf_path))
    except Exception as exc:
        logger.debug("Optional PyMuPDF interactive fields skipped: %s", exc)


def render_html_pdf(
    plan: dict[str, Any],
    context: DocumentContext,
    output_pdf_path: str | Path,
    *,
    is_client_delivery: bool = False,
    keep_html: bool = True,
) -> Path:
    """Render the Codex Editorial Meal Plan PDF via headless Chromium."""
    pdf_path = Path(output_pdf_path)
    pdf_path.parent.mkdir(parents=True, exist_ok=True)

    browser = find_chromium_executable()
    if not browser:
        raise RuntimeError("No Chromium-based browser (Chrome or Edge) found on the system.")

    html_content = render_html_document(plan, context, is_client_delivery=is_client_delivery)
    html_path = pdf_path.with_suffix(".html") if keep_html else Path(tempfile.mktemp(suffix=".html"))
    html_path.write_text(html_content, encoding="utf-8")

    target_tmp_pdf = pdf_path.with_name(f"{pdf_path.stem}_render_{uuid.uuid4().hex[:6]}.pdf")

    profile_dir = Path(tempfile.mkdtemp(prefix="hilawe_chrome_"))
    cmd = [
        browser,
        "--headless=new",
        f"--user-data-dir={profile_dir}",
        "--disable-gpu",
        "--disable-gpu-sandbox",
        "--no-sandbox",
        "--no-zygote",
        "--disable-dev-shm-usage",
        "--disable-software-rasterizer",
        "--disable-extensions",
        "--disable-background-networking",
        "--disable-component-update",
        "--disable-default-apps",
        "--disable-sync",
        "--disable-crash-reporter",
        "--metrics-recording-only",
        "--mute-audio",
        "--no-first-run",
        "--hide-scrollbars",
        "--disable-features=Translate,BackForwardCache,AcceptCHFrame,MediaRouter,OptimizationHints",
        "--run-all-compositor-stages-before-draw",
        "--font-render-hinting=none",
        "--disable-threaded-animation",
        "--no-pdf-header-footer",
        f"--print-to-pdf={target_tmp_pdf.resolve()}",
        html_path.resolve().as_uri(),
    ]

    import signal
    try:
        with _RENDER_SEMAPHORE:
            popen_kwargs: dict[str, Any] = {
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True
            proc = subprocess.Popen(cmd, **popen_kwargs)
            try:
                out_s, err_s = proc.communicate(timeout=210)
            except subprocess.TimeoutExpired as exc:
                if os.name != "nt":
                    try:
                        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                    except Exception:
                        proc.kill()
                else:
                    proc.kill()
                proc.communicate()
                raise RuntimeError(f"Headless Chromium PDF print timed out after 210s") from exc
            if proc.returncode != 0 or not target_tmp_pdf.exists() or target_tmp_pdf.stat().st_size == 0:
                err_msg = err_s or out_s or f"Chromium exited with code {proc.returncode}"
                raise RuntimeError(f"Headless Chromium PDF print failed: {err_msg}")
    finally:
        shutil.rmtree(profile_dir, ignore_errors=True)

    core_days = (plan.get("core_week") or plan.get("days") or [])[:7]
    duration = int((plan.get("product") or {}).get("duration_days") or 30)
    _add_interactive_pdf_fields(target_tmp_pdf, core_days, context.normalized_language == "AM", duration)

    try:
        shutil.move(str(target_tmp_pdf), str(pdf_path))
    except (PermissionError, OSError):
        saved = False
        for cand in [
            pdf_path.with_name(f"{pdf_path.stem}_LATEST.pdf"),
            pdf_path.with_name(f"{pdf_path.stem}_NEW.pdf"),
        ]:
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
    profile = plan.get("profile_summary") or plan.get("nutrition_profile") or {}
    meta = plan.get("client_profile") or {}
    answers = plan.get("answers") or {}
    raw_name = client_name or answers.get("full_name") or profile.get("client_name") or meta.get("full_name") or "Client"
    c_name = sanitize_display_text(raw_name)
    lang = language or answers.get("language") or plan.get("language") or "AM"
    hydration_target = float(profile.get("water_target_l") or profile.get("hydration_target_l") or 3.0)

    context = DocumentContext(
        plan_public_id=plan.get("plan_id") or "MP-000001",
        client_name=c_name,
        client_profile=answers or meta or profile,
        language=lang,
        version_number=1,
        status="APPROVED",
        hydration_target_l=hydration_target,
    )
    return render_html_pdf(plan, context, output_pdf_path, is_client_delivery=True)
