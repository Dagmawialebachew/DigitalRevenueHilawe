from __future__ import annotations

import math
import re
from typing import Any


def n(value: Any) -> float:
    try: return float(value or 0)
    except (TypeError, ValueError): return 0.0


def quarter_text(value: float) -> str:
    rounded = max(0.25, round(float(value) * 4) / 4)
    whole = int(math.floor(rounded + 1e-8))
    frac = round((rounded - whole) * 4)
    if frac == 0:
        return str(whole)
    dec = {1: ".25", 2: ".5", 3: ".75"}.get(frac, "")
    if whole:
        return f"{whole}{dec}"
    return f"0{dec}"


def _fraction_num(text: str) -> float:
    if "/" in text:
        a,b=text.split("/",1)
        try:return float(a)/float(b)
        except (ValueError,ZeroDivisionError):return 0
    try:return float(text)
    except ValueError:return 0


MEASURE_DICT_AM: dict[str, str] = {
    "large bowl": "ትልቅ ጎድጓዳ ሳህን",
    "medium bowl": "መካከለኛ ጎድጓዳ ሳህን",
    "bowl": "ጎድጓዳ ሳህን",
    "large glass": "ትልቅ ብርጭቆ",
    "glass": "ብርጭቆ",
    "large cup": "ትልቅ ሲኒ",
    "cup cooked": "ሲኒ የበሰለ",
    "cups rehydrated": "ሲኒ የበሰለ/የረጠበ",
    "cup dry": "ሲኒ ጥሬ",
    "cup flour": "ሲኒ ዱቄት",
    "cup powder": "ሲኒ ዱቄት",
    "cup pieces": "ሲኒ የተከተፈ",
    "cups pieces": "ሲኒ የተከተፈ",
    "cups shredded": "ሲኒ የተፈጨ/የተከተፈ",
    "cups": "ሲኒ",
    "cup": "ሲኒ",
    "level tablespoons": "የተስተካከለ የሾርባ ማንኪያ",
    "level tablespoon": "የተስተካከለ የሾርባ ማንኪያ",
    "tablespoons": "የሾርባ ማንኪያ",
    "tablespoon": "የሾርባ ማንኪያ",
    "level teaspoon": "የተስተካከለ የሻይ ማንኪያ",
    "teaspoon": "የሻይ ማንኪያ",
    "just under 1 teaspoon": "ከ1 የሻይ ማንኪያ በትንሹ ያነሰ",
    "large slice": "ትልቅ ቁራጭ",
    "medium slice": "መካከለኛ ቁራጭ",
    "slice": "ቁራጭ",
    "slices": "ቁራጭ",
    "medium rolled piece": "መካከለኛ የተጠቀለለ እንጀራ",
    "large piece": "ትልቅ ቁራጭ",
    "medium piece": "መካከለኛ ቁራጭ",
    "piece": "ቁራጭ",
    "pieces": "ቁራጭ",
    "large fillet": "ትልቅ ቁራጭ (ፊሌ)",
    "medium fillet": "መካከለኛ ቁራጭ (ፊሌ)",
    "fillet": "ቁራጭ (ፊሌ)",
    "large thigh portion": "ትልቅ የጭን ስጋ ቁራጭ",
    "large eggs": "ትላልቅ እንቁላል",
    "large egg whites": "ትላልቅ የእንቁላል ነጭ ክፍል",
    "small drained can": "አነስተኛ የታሸገ (የተጣራ) ቆርቆሮ",
    "small can": "አነስተኛ ቆርቆሮ",
    "can": "ቆርቆሮ",
    "scoop": "ጭልፋ (ስኩፕ)",
    "small handful": "አነስተኛ ጭብጥ / እፍኝ",
    "thin cakes": "ቀጭን የሩዝ ኬክ (ክራከር)",
    "standard block": "መደበኛ የቶፉ ቁራጭ",
    "large carrot": "ትልቅ ካሮት",
    "large clove": "ትልቅ የነጭ ሽንኩርት ፍንካች",
    "large orange": "ትልቅ ብርቱካን",
    "large peach": "ትልቅ ኮክ",
    "large pepper": "ትልቅ ቃሪያ",
    "large tomato": "ትልቅ ቲማቲም",
    "large banana": "ትልቅ ሙዝ",
    "small banana": "ትንሽ ሙዝ",
    "dates": "ቴምር",
    "medium apple": "መካከለኛ ፖም (አፕል)",
    "medium banana": "መካከለኛ ሙዝ",
    "medium orange": "መካከለኛ ብርቱካን",
    "large orange": "ትልቅ ብርቱካን",
    "tbsp": "የሾርባ ማንኪያ",
    "medium bottle": "መካከለኛ ጠርሙስ",
    "medium cob": "መካከለኛ የበቆሎ ዛላ",
    "medium onion": "መካከለኛ ቀይ ሽንኩርት",
    "medium pear": "መካከለኛ ፒር (አንኮይ)",
    "medium wrap": "መካከለኛ ጥቅል ቶርቲላ",
    "medium cucumber": "መካከለኛ ኪያር",
    "large avocado": "ትልቅ አቮካዶ",
    "medium avocado": "መካከለኛ አቮካዶ",
    "small avocado": "ትንሽ አቮካዶ",
    "avocado": "አቮካዶ",
    "medium guavas": "መካከለኛ ዘይቱን",
    "medium potatoes": "መካከለኛ ድንች",
    "large dates": "ትላልቅ ቴምር",
    "palm-and-a-half": "የእጅ መዳፍ",
    "palms": "የእጅ መዳፍ",
    "palm": "የእጅ መዳፍ",
    "palm portion": "የእጅ መዳፍ የሚያህል",
    "palm size": "የእጅ መዳፍ የሚያህል",
    "medium ladle": "መካከለኛ ጭልፋ",
    "ladle": "ጭልፋ",
    "small bowl": "አነስተኛ ሳህን",
    "medium bowl": "መካከለኛ ሳህን",
    "medium tuber": "መካከለኛ ፍሬ",
    "standard portion": "መካከለኛ ጭልፋ",
    "medium serving": "መካከለኛ ጭልፋ",
    "egg whites": "የተቀቀለ የእንቁላል ነጭ",
    "egg white": "የተቀቀለ የእንቁላል ነጭ",
    "medium injera": "መካከለኛ እንጀራ",
    "injera": "እንጀራ",
    "1/3 medium injera": "ሲሶ (1/3) መካከለኛ እንጀራ",
    "1/3-1/2 block": "ግማሽ የቶፉ ቁራጭ",
    "1/3--1/2 block": "ግማሽ የቶፉ ቁራጭ",
    "block": "የቶፉ ቁራጭ",
}


def _translate_measure_phrase_am(phrase: str) -> str:
    cleaned = phrase.strip().lower()
    if cleaned in MEASURE_DICT_AM:
        return MEASURE_DICT_AM[cleaned]
    for k in sorted(MEASURE_DICT_AM.keys(), key=len, reverse=True):
        if k in cleaned:
            return MEASURE_DICT_AM[k]
    return cleaned


def quarter_text_am(value: float) -> str:
    rounded = max(0.25, round(float(value) * 4) / 4)
    whole = int(math.floor(rounded + 1e-8))
    frac = round((rounded - whole) * 4)
    if frac == 0:
        return str(whole) if whole else "1"
    if whole == 0:
        return {1: "ሩብ", 2: "ግማሽ", 3: "ሶስት አራተኛ"}.get(frac, "ግማሽ")
    return {1: f"{whole} ከሩብ", 2: f"{whole} ከግማሽ", 3: f"{whole} ከሶስት አራተኛ"}.get(frac, str(whole))


_GLYPH_VALS = {"¼": 0.25, "½": 0.5, "¾": 0.75}


def _parse_portion_string(text: str) -> tuple[float, str]:
    clean = re.sub(r"^(about|approx\.?|በግምት)\s*", "", text, flags=re.I).strip()
    clean = re.sub(r"^(about|approx\.?|በግምት)\s*", "", clean, flags=re.I).strip()
    if "palm-and-a-half" in clean.lower():
        return 1.5, "palm"
    m_dec = re.match(r"^(\d+\.\d+)\s*(.+)$", clean)
    if m_dec:
        return float(m_dec.group(1)), m_dec.group(2).strip()
    m_frac_only = re.match(r"^(\d+/\d+)\s*(.+)$", clean)
    if m_frac_only:
        a, b = m_frac_only.group(1).split("/", 1)
        try:
            val = float(a) / float(b)
        except (ValueError, ZeroDivisionError):
            val = 1.0
        unit = re.sub(r"^/\d+\s*", "", m_frac_only.group(2).strip())
        return val, unit
    m = re.match(r"^(\d+)?\s*([¼½¾]|\d+/\d+)?\s*(.+)$", clean)
    if m:
        whole = float(m.group(1)) if m.group(1) else 0.0
        frac_str = m.group(2)
        frac = 0.0
        if frac_str:
            if frac_str in _GLYPH_VALS:
                frac = _GLYPH_VALS[frac_str]
            elif "/" in frac_str:
                a, b = frac_str.split("/", 1)
                try:
                    frac = float(a) / float(b)
                except (ValueError, ZeroDivisionError):
                    frac = 0.0
        val = whole + frac if (whole or frac) else 1.0
        unit = re.sub(r"^/\d+\s*", "", m.group(3).strip())
        return val, unit
    return 1.0, clean


def familiar_portion(multiplier: float, familiar_measure: str | None, language: str = "EN") -> str:
    raw = str(familiar_measure or "medium ladle").strip()
    is_am = str(language).upper() == "AM"
    if is_am:
        # Pre-process known quirky strings and ranges directly
        if re.search(r"250\s*ml", raw, flags=re.I) or "250ml" in raw.lower() or "ብርጭቆ" in raw:
            return "በግምት 1 ትልቅ ብርጭቆ"
        if re.search(r"\bml\b", raw, flags=re.I):
            return "በግምት 1 ትልቅ ብርጭቆ"
        if re.search(r"1\s*/\s*3\s*-+\s*1\s*/\s*2\s*block", raw, flags=re.I):
            return "በግምት ግማሽ የቶፉ ቁራጭ"
        if re.search(r"1\s*/\s*3\s*medium\s*injera", raw, flags=re.I):
            return "በግምት ሲሶ (1/3) መካከለኛ እንጀራ"
        if any(k in raw.lower() for k in ("rehydrated", "የተዘፈቀ", "soy chunks", "soya")):
            return "በግምት 1 ከግማሽ ሲኒ የተዘፈቀ"
        if "1/3" in raw or "ሲሶ" in raw:
            return "በግምት ሲሶ / 1/3 መካከለኛ ጭልፋ"
        if "ደረቅ አጃ" in raw:
            return "በግምት ግማሽ ሲኒ ጥሬ"

        # Extract inner measure if raw has nested parentheses like 200 ግ (በግምት 1 መካከለኛ ጭልፋ)
        m_nested = re.search(r"\((?:በግምት\s*)?([^()]+)\)", raw)
        if m_nested:
            raw = m_nested.group(1).strip()
        raw = re.sub(r"^\d+\s*ግ\s*[-—–]?\s*", "", raw).strip()
        if raw.startswith("በግምት "):
            raw = raw[len("በግምት "):].strip()
    else:
        raw = re.sub(r"^(about|approx\.?)\s*", "", raw, flags=re.I).strip()

    base_qty, unit = _parse_portion_string(raw)
    total_qty = max(0.25, round(base_qty * multiplier * 4) / 4)

    # Standardize rehydrated soy chunks volume (30g dry ≈ 1.0 cup rehydrated)
    if "rehydrated" in raw.lower() or "rehydrated" in unit.lower() or "የተዘፈቀ" in raw:
        if is_am:
            return "በግምት 1 ከግማሽ ሲኒ የተዘፈቀ"
        cups = max(0.25, round(total_qty * 2) / 2)
        u_str = "cup rehydrated" if cups <= 1.0 else "cups rehydrated"
        return f"about {quarter_text(cups)} {u_str}"

    if is_am:
        trans_unit = _translate_measure_phrase_am(unit)
        qty_text = quarter_text_am(total_qty)
        if trans_unit.startswith(qty_text):
            trans_unit = trans_unit[len(qty_text):].strip()
        res = f"በግምት {qty_text} {trans_unit}".strip()
        # Clean up any duplicated phrases like '1 ከግማሽ 1 ከግማሽ'
        res = re.sub(r"\b(1 ከግማሽ|ግማሽ|ሩብ|ሲሶ)\s+\1\b", r"\1", res)
        res = re.sub(r"\bበግምት\s+በግምት\b", "በግምት", res)
        if " ዝ" in res:
            res = res.replace(" ዝ", " ሙዝ")
        return res
    if total_qty == 1.0 and re.match(r"^\d+\s+", unit):
        return f"about {unit}"
    return f"about {quarter_text(total_qty)} {unit}"


def grams_text(grams: float, language: str = "EN") -> str:
    val = f"{round(grams):,}"
    if str(language).upper() == "AM":
        return f"{val} ግ"
    return f"{val} g"

