from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from meal_plan.generation.dataset import load_dataset


def safe_slug(value: str, fallback: str = "CLIENT") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", str(value).strip()).strip("-")
    return (cleaned or fallback)[:48]


def artifact_basename(plan_public_id: str, client_name: str, version_number: int) -> str:
    plan = safe_slug(plan_public_id, "PLAN")
    client = safe_slug(client_name, "CLIENT")
    return f"{plan}-{client}-V{int(version_number)}"


def client_artifact_filename(
    client_name: str,
    duration_days: int,
    version_number: int,
    ext: str = "pdf",
    unique_id: str | None = None,
) -> str:
    cleaned_name = re.sub(r"[^\w]+", "_", str(client_name).strip()).strip("_")
    safe_name = cleaned_name or "Client"
    clean_ext = ext.lstrip(".")
    if unique_id:
        uid_slug = re.sub(r"[^\w]+", "", str(unique_id))[:8]
        return f"{safe_name}_የምግብ_እቅድ_{int(duration_days)}_Days_V{int(version_number)}_{uid_slug}.{clean_ext}"
    return f"{safe_name}_የምግብ_እቅድ_{int(duration_days)}_Days_V{int(version_number)}.{clean_ext}"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def local_food_name(food_id: str, default_name: str, language: str) -> str:
    from meal_plan.glossary import get_food_name
    is_am = str(language).upper() == "AM"
    d_lower = str(default_name or "").lower()

    if food_id == "A011" and ("raw" in d_lower or "egg" in d_lower or "ፍሬ" in d_lower or "fresh" in d_lower or "carton" in d_lower):
        return "እንቁላል" if is_am else "Eggs"
    if food_id == "C010" and ("raw" in d_lower or "ጥሬ" in d_lower):
        return "ድንች (ጥሬ)" if is_am else "Potatoes (Raw)"
    if food_id in ("A001", "A002"):
        if "raw" in d_lower or "ጥሬ" in d_lower:
            return "የዶሮ ስጋ (ጥሬ)" if is_am else "Chicken breast (Raw)"
        return "የዶሮ ደረት ስጋ (የበሰለ)" if is_am else "Cooked chicken breast"
    if food_id == "A003":
        if "raw" in d_lower or "ጥሬ" in d_lower:
            return "የበሬ ስጋ (ጥሬ)" if is_am else "Lean beef (Raw)"
        return "የተፈጨ የበሬ ስጋ (የበሰለ)" if is_am else "Lean beef (Cooked)"
    if food_id == "A004":
        if "raw" in d_lower or "ጥሬ" in d_lower:
            return "የተፈጨ የበሬ ስጋ (ጥሬ)" if is_am else "Lean ground beef (Raw)"
        return "የተፈጨ የበሬ ስጋ (የበሰለ)" if is_am else "Lean ground beef (Cooked)"
    if food_id in ("A005", "A006", "A019", "A020") and ("raw" in d_lower or "ጥሬ" in d_lower or "cut" in d_lower):
        return "የቱርክ ደረት ስጋ (ጥሬ)" if is_am else "Turkey breast (Raw)"
    if food_id == "A007" and ("raw" in d_lower or "ጥሬ" in d_lower):
        return "የቲላፒያ ዓሣ (የተጠበሰ / የበሰለ)" if is_am else "Grilled tilapia (Cooked portion)"
    if food_id == "P007":
        return "ፉል / ባቄላ (የበሰለ)" if is_am else "Cooked ful / fava beans"
    if food_id == "A015":
        return "ወተት (ዝቅተኛ ቅባት)" if is_am else "Milk, low-fat"

    name = get_food_name(food_id, default_name, language)
    if " ዝ" in name or name.startswith(" ዝ"):
        name = name.replace(" ዝ", "ሙዝ")
    elif name == "ዝ":
        name = "ሙዝ"
    if "ፋል" in name:
        name = name.replace("የጾም ፋል", "የጾም ፉል").replace("ፋል", "ፉል")
    name = name.replace("Coach Hilawe ", "").replace("የአሰልጣኝ ህላዌ ", "").replace("አሰልጣኝ ህላዌ ", "").strip()
    if "dry" in d_lower or "ጥሬ" in d_lower:
        name = re.sub(r"\(?\s*cooked\s*\)?", "", name, flags=re.I)
        name = re.sub(r"\(\s*\)", "", name).strip(" ,")
        if not name.endswith("(ጥሬ)") and not name.endswith("(Dry)") and not name.endswith("(Raw)") and not name.lower().startswith("dry "):
            name = f"{name} (ጥሬ)" if is_am else f"{name} (Dry)"
    if name.lower().startswith("chickpeas"):
        name = "Chickpeas" + name[len("chickpeas"):]
    elif name.lower().startswith("lentils"):
        name = "Lentils" + name[len("lentils"):]
    return name


def local_recipe_name(recipe_id: str, default_name: str, language: str) -> str:
    from meal_plan.glossary import get_recipe_name
    name = get_recipe_name(recipe_id, default_name, language)
    if "ፋል" in name:
        name = name.replace("የጾም ፋል", "የጾም ፉል").replace("ፋል", "ፉል")
    if recipe_id == "R015" and "ዓሣ" not in name:
        name = f"{name} ዓሣ"
    name = name.replace("Coach Hilawe ", "").replace("የአሰልጣኝ ህላዌ ", "").replace("አሰልጣኝ ህላዌ ", "").strip()
    return name


def local_template_name(template_id: str, default_name: str, language: str) -> str:
    if template_id == "MN-B04":
        return "Boiled eggs, bread and orange" if str(language).upper().startswith("EN") else "የተቀቀለ እንቁላል ከዳቦ እና ብርቱካን ጋር"
    from meal_plan.glossary import get_template_name
    name = get_template_name(template_id, default_name, language)
    if "ፋል" in name:
        name = name.replace("የጾም ፋል", "የጾም ፉል").replace("ፋል", "ፉል")
    name = name.replace("Coach Hilawe ", "").replace("የአሰልጣኝ ህላዌ ", "").replace("አሰልጣኝ ህላዌ ", "").strip()
    d_lower = str(default_name or "").lower()
    if "soy" not in d_lower and "አኩሪ" not in d_lower and ("milk" in d_lower or "ወተት" in d_lower):
        if "የአኩሪ አተር ወተት" in name:
            name = name.replace("የአኩሪ አተር ወተት", "ወተት")
        if "soy milk" in name.lower():
            name = re.sub(r"soy milk", "milk", name, flags=re.I)
    return name


def local_category_name(category: str, language: str) -> str:
    from meal_plan.glossary import get_category_name
    cat = get_category_name(category, language)
    if str(language).upper() == "AM":
        eng_fallback_am = {
            "fish & seafood": "ዓሣ እና የባህር ምግቦች",
            "eggs": "እንቁላል",
            "dairy products": "የወተት ተዋጽኦዎች",
            "dairy protein": "የወተት ፕሮቲን",
            "meat & poultry": "ስጋ እና የዶሮ ውጤቶች",
            "legumes & plant protein": "ጥራጥሬዎች እና የዕፅዋት ፕሮቲን",
            "grains & starches": "እህሎች እና ካርቦሃይድሬት",
            "root vegetables & tubers": "ስራስር እና ድንች",
            "vegetables": "አትክልቶች",
            "fresh fruits": "ትኩስ ፍራፍሬዎች",
            "dried fruits": "የደረቁ ፍራፍሬዎች",
            "healthy fat fruits": "ጤናማ ቅባት ያላቸው ፍራፍሬዎች",
            "nuts & nut butters": "ለውዝ እና የለውዝ ቅቤ",
            "plant-based milk": "የዕፅዋት ወተት",
            "plant protein & soy": "የጾም ውጤቶች",
            "plant protein & say": "የጾም ውጤቶች",
            "added fat & oils": "ዘይት እና ቅባቶች",
            "aromatics & seasonings": "ቅመማ ቅመሞች እና ማጣፈጫዎች",
            "condiments & sauces": "ማባያዎች እና መረቆች",
        }
        clean = cat.strip().lower()
        if clean in eng_fallback_am:
            return eng_fallback_am[clean]
    else:
        cat = re.sub(r"plant[- ]*based\s*[- ]*milk", "Plant-based milk", cat, flags=re.I)
        cat = re.sub(r"plantbased\s*-\s*milk", "Plant-based milk", cat, flags=re.I)
        cat = re.sub(r"plant\s+protein\s+&\s+say", "Plant protein & soy", cat, flags=re.I)
        cat = re.sub(r"\bplant protein & say\b", "Plant protein & soy", cat, flags=re.I)
    return cat


def sanitize_display_text(text: str) -> str:
    res = str(text or "")
    # Clean serving numbers like 1.21 or 1.73 standard serving
    res = re.sub(r'\babout\s+1\.[12]\d*\s+standard\s+serving\b', 'about 1.25 standard serving', res, flags=re.I)
    res = re.sub(r'\babout\s+1\.[678]\d*\s+standard\s+serving\b', 'about 1.75 standard serving', res, flags=re.I)
    res = re.sub(r'\babout\s+1\.[345]\d*\s+standard\s+serving\b', 'about 1.5 standard serving', res, flags=re.I)
    # Strict boundary fraction replacements: NEVER match integers like 125, 250, etc.
    res = re.sub(r'(?<!\d)1\s*¼(?!\d)', '1.25', res)
    res = re.sub(r'(?<!\d)1\s*½(?!\d)', '1.5', res)
    res = re.sub(r'(?<!\d)1\s*¾(?!\d)', '1.75', res)
    res = re.sub(r'(?<!\d)2\s*½(?!\d)', '2.5', res)
    res = re.sub(r'(?<!\d)3\s*½(?!\d)', '3.5', res)
    res = re.sub(r'(?<!\d)¼(?!\d)', '0.25', res)
    res = re.sub(r'(?<!\d)½(?!\d)', '0.5', res)
    res = re.sub(r'(?<!\d)¾(?!\d)', '0.75', res)
    res = re.sub(r'(?<!\d)⅓(?!\d)', '0.33', res)
    res = re.sub(r'(?<!\d)⅔(?!\d)', '0.67', res)
    res = re.sub(r'(?<!\d)1\s+1/4(?!\d)', '1.25', res)
    res = re.sub(r'(?<!\d)1\s+1/2(?!\d)', '1.5', res)
    res = re.sub(r'(?<!\d)1\s+3/4(?!\d)', '1.75', res)
    res = re.sub(r'(?<!\d)114/2(?!\d)', '0.5', res)
    res = re.sub(r'(?<!\d)4/2(?!\d)', '2', res)
    res = re.sub(r'\b14\.5\s+cups?\b', '1.5 cups', res, flags=re.I)
    # Fix /2 large avocado string glitch
    res = re.sub(r'/2\s+large\s+avocado', 'large avocado', res, flags=re.I)
    res = res.replace("Yoharmes", "Yohannes")
    # Fix typographical/ligature anomalies
    res = re.sub(r'\bDimer\b', 'Dinner', res)
    res = re.sub(r'\bdimer\b', 'dinner', res)
    res = re.sub(r'\bgig\s*ke?al\b', '919 kcal', res, flags=re.I)
    res = re.sub(r'\babout\s+[1I]\s+approx\.?\s*', 'about ', res, flags=re.I)
    res = re.sub(r'\babout\s+approx\.?\s*', 'about ', res, flags=re.I)
    # Category and fallback text sanitization
    res = re.sub(r'\bPlantbased\s*-\s*milk\b', 'Plant-based milk', res, flags=re.I)
    res = re.sub(r'\bPlant protein & say\b', 'Plant protein & soy', res, flags=re.I)
    res = re.sub(r'\b\d+\s*goats\b', 'about 1 cup dry', res, flags=re.I)
    return res


def local_purchase_quantity(quantity: str, language: str) -> str:
    raw = str(quantity or "").strip()
    if str(language).upper() != "AM":
        res = raw.replace("ኪ.ግ", "kg").replace("ግ", "g")
        res = re.sub(r"~(?=\S)", "~ ", res)
        return sanitize_display_text(res)
    res = re.sub(r"\bkg\s+dry\b", "ኪ.ግ ጥሬ", raw, flags=re.I)
    res = re.sub(r"\bg\s+dry\b", "ግ ጥሬ", res, flags=re.I)
    res = re.sub(r"\bkg\b", "ኪ.ግ", res, flags=re.I)
    res = re.sub(r"\bg\b", "ግ", res, flags=re.I)
    res = re.sub(r"~(?=\S)", "~ ", res)
    return res


def local_portion(multiplier: float, familiar: str, language: str) -> str:
    from meal_plan.generation.formatting import familiar_portion
    return familiar_portion(multiplier, familiar, language)



def rounded(value: Any, digits: int = 0) -> str:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "-"
    if digits == 0:
        return f"{number:,.0f}"
    return f"{number:,.{digits}f}"


def build_manifest(plan: dict[str, Any], context: Any, artifacts: dict[str, Any]) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "plan_public_id": context.plan_public_id,
        "version_number": context.version_number,
        "language": context.normalized_language,
        "status": context.status,
        "engine_version": plan.get("engine_version"),
        "dataset_version": plan.get("dataset_version"),
        "settings_version": plan.get("settings_version"),
        "artifacts": artifacts,
    }


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def local_warning(warning_text: str, language: str = "EN") -> str:
    if str(language).upper() != "AM":
        return warning_text
    text = str(warning_text).strip()
    m_calib = re.match(r"^Recipe calibration required before final approval:\s*(.+)$", text, re.IGNORECASE)
    if m_calib:
        name = m_calib.group(1).strip()
        from meal_plan.glossary import get_recipe_name
        am_name = get_recipe_name("", name, "AM")
        return f"የምግብ አሰራር ምርመራ ያስፈልጋል፦ {am_name}"

    m_fiber = re.search(r"High daily fiber volume\s*\(([^)]+)\);\s*balance with lower-fiber starches recommended for GI tolerance\.?", text, re.IGNORECASE)
    if m_fiber:
        qty = m_fiber.group(1).replace("g", "ግ").replace("G", "ግ")
        return f"ከፍተኛ የቀን የፋይበር መጠን ({qty})፤ ለሆድ ምቾት ከዝቅተኛ ፋይበር ካርቦሃይድሬት ጋር ሚዛን እንዲጠበቅ ይመከራል።"

    return text


def review_warning_lines(plan: dict[str, Any], language: str = "EN") -> list[str]:
    review = plan.get("review") or {}
    candidates: list[str] = []
    for warning in review.get("practical_warnings") or []:
        text = str(warning).strip()
        if text:
            candidates.append(text)
    for recipe in review.get("uncalibrated_recipes") or []:
        if isinstance(recipe, dict):
            name = str(recipe.get("recipe_name") or recipe.get("name") or recipe.get("recipe_id") or "recipe").strip()
        else:
            name = str(recipe).strip()
        if name:
            candidates.append(f"Recipe calibration required before final approval: {name}")
    seen: set[str] = set()
    output: list[str] = []
    for text in candidates:
        loc = local_warning(text, language)
        normalized = " ".join(loc.split())
        if normalized.lower() in seen:
            continue
        seen.add(normalized.lower())
        output.append(normalized)
    return output


def find_coach_image_path(explicit_path: str | Path | None = None) -> Path | None:
    """Resolve path to Coach Hilawe's photo asset across miniapp or documents folders."""
    if explicit_path:
        p = Path(explicit_path).expanduser()
        if p.exists():
            return p
    candidates = [
        Path(__file__).resolve().parent / "coach-hilawe.webp",
        Path(__file__).resolve().parent.parent.parent / "meal_plan_miniapp" / "public" / "coach-hilawe.webp",
        Path("d:/The hobby 2/DigitalRevenueHilawe/meal_plan_miniapp/public/coach-hilawe.webp"),
    ]
    for c in candidates:
        if c.exists():
            return c
    return None


def format_swap_text(meal: Any, swap_item: dict[str, Any], is_am: bool = True) -> str:
    category = swap_item.get("category", "")
    fid = str(swap_item.get("food_id") or "")
    swap_name = swap_item.get("food_name_am" if is_am else "food_name", "")
    if not swap_name:
        swap_name = swap_item.get("food_name", "")

    # Budget guardrail: Replace imported cottage cheese (A016) with affordable boiled eggs (A011)
    if fid == "A016" or "cottage" in str(swap_name).lower() or "ኮቴጅ" in str(swap_name):
        swap_name = "የተቀቀለ እንቁላል" if is_am else "Boiled eggs"
        grams_val = 100
        familiar = "2 ፍሬ" if is_am else "2 large eggs"
    else:
        grams_val = swap_item.get("grams") or swap_item.get("exchange_weight_g") or 0
        if is_am and swap_item.get("familiar_am"):
            familiar = str(swap_item.get("familiar_am")).strip()
        elif not is_am and swap_item.get("familiar"):
            familiar = str(swap_item.get("familiar")).strip()
        else:
            familiar = str(swap_item.get("familiar_guidance") or swap_item.get("familiar") or "").strip()

    g_unit = "ግ" if is_am else "g"
    for_fid = str(swap_item.get("for_food_id") or "")
    if fid == "C011" and for_fid == "C001":
        # Ethiopian FCT white-teff injera to boiled white-fleshed sweet potato:
        # 60g injera ≈ 70g, 120g ≈ 140g
        inj_item = next((it for it in (meal.get("items") or []) if str(it.get("food_id") or "") == "C001"), None)
        inj_g = float((inj_item or {}).get("grams") or 120.0)
        grams_val = float(max(70.0, round((inj_g / 60.0) * 70.0)))
        if grams_val >= 280.0:
            familiar = "2 መካከለኛ ነጭ ስኳር ድንች" if is_am else "2 medium white sweet potatoes"
        elif grams_val >= 200.0:
            familiar = "1 ከግማሽ መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 ½ medium white sweet potatoes"
        elif grams_val >= 130.0:
            familiar = "1 መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 medium white sweet potato"
        else:
            familiar = "ግማሽ መካከለኛ ነጭ ስኳር ድንች" if is_am else "½ medium white sweet potato"
    elif fid == "C011" and for_fid == "C004":
        # EFCT cooked brown rice (143 kcal/100g) to boiled white sweet potato (129 kcal/100g):
        # 140g -> 155g, 180g -> 200g, 200g -> 222g, 95g -> 105g
        rice_item = next((it for it in (meal.get("items") or []) if str(it.get("food_id") or "") == "C004"), None)
        rice_g = float((rice_item or {}).get("grams") or 140.0)
        grams_val = float(max(50.0, round(rice_g * (143.0 / 129.0))))
        if grams_val >= 210.0:
            familiar = "1 ከግማሽ መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 ½ medium white sweet potatoes"
        elif grams_val >= 130.0:
            familiar = "1 መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 medium white sweet potato"
        else:
            familiar = "1 ትንሽ ነጭ ስኳር ድንች" if is_am else "1 small white sweet potato"
    elif fid == "C011" and for_fid == "C003":
        # Ethiopian FCT cooked white rice to boiled white-fleshed sweet potato:
        # 110g rice ≈ 100g, 220g rice ≈ 200g
        rice_item = next((it for it in (meal.get("items") or []) if str(it.get("food_id") or "") == "C003"), None)
        rice_g = float((rice_item or {}).get("grams") or 110.0)
        grams_val = float(max(50.0, round(rice_g * (100.0 / 110.0))))
        if grams_val >= 210.0:
            familiar = "1 ከግማሽ መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 ½ medium white sweet potatoes"
        elif grams_val >= 130.0:
            familiar = "1 መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 medium white sweet potato"
        else:
            familiar = "1 ትንሽ ነጭ ስኳር ድንች" if is_am else "1 small white sweet potato"
    elif fid == "C011" and for_fid == "C007":
        # EFCT dry oats (374 kcal/100g) to boiled white sweet potato (129 kcal/100g): 60g -> 174g
        oat_item = next((it for it in (meal.get("items") or []) if str(it.get("food_id") or "") == "C007"), None)
        oat_g = float((oat_item or {}).get("grams") or 50.0)
        grams_val = float(max(50.0, round(oat_g * (374.0 / 129.0))))
        familiar = "1 መካከለኛ ነጭ ስኳር ድንች" if is_am else "1 medium white sweet potato"
    elif fid == "P002" and for_fid == "P013":
        # Label preparation state explicitly: cooked & drained chickpeas
        swap_name = "የበሰለና የተንጠፈጠፈ ሽምብራ" if is_am else "cooked, drained chickpeas"
    elif for_fid == "A018" and fid == "A011":
        # Match EPHI plain ayib protein (16.2 g / 100 g) using 2 whole eggs (100 g = 12.6 g P)
        # plus cooked egg whites (0.124 g P / g): 100 g -> ~25 g P, 130 g -> ~29 g P, 160 g -> ~32 g P
        import math
        ayib_item = next((it for it in (meal.get("items") or []) if str(it.get("food_id") or "") == "A018"), None)
        ayib_g = float((ayib_item or {}).get("grams") or 140.0)
        ayib_p = ayib_g * 0.162
        ew_g = max(80, int(math.ceil(max(0.0, ayib_p - 12.6) / 0.124 / 10.0) * 10))
        swap_p = int(round(12.6 + ew_g * 0.124))
        prefix = "🔄 የአይብ ተቀያሪ፦ " if is_am else "🔄 Ayib Swap: "
        if is_am:
            return f"{prefix}የተቀቀለ 2 እንቁላል (100 ግ) + {ew_g} ግ የእንቁላል ነጭ (~{swap_p} ግ ፕሮቲን)"
        return f"{prefix}2 whole eggs (100 g) + {ew_g} g cooked egg whites (~{swap_p} g protein)"

    swap_qty = f"{round(float(grams_val))} {g_unit}"

    if familiar:
        # Household measure overrides for clean client deliverables
        if fid in ("A001", "A002", "A007") and not any(w in familiar for w in ("መዳፍ", "እጅ", "palm", "ፍሬ", "ጣሳ")):
            familiar = "በግምት 1 የእጅ መዳፍ" if is_am else "about 1 palm portion"
        elif fid == "T007" and not any(w in familiar for w in ("ማንኪያ", "spoon", "tbsp")):
            familiar = "በግምት 2 የሾርባ ማንኪያ" if float(grams_val) >= 15 else "በግምት 1 የሾርባ ማንኪያ"
            if not is_am:
                familiar = "about 2 tbsp" if float(grams_val) >= 15 else "about 1 tbsp"

        if is_am and any('\u1200' <= ch <= '\u137f' for ch in familiar):
            fam_text = familiar
        else:
            from meal_plan.generation.formatting import familiar_portion
            clean_fam = re.sub(r"^(about|approx\.?|በግምት)\s*", "", familiar, flags=re.I).strip()
            fam_text = familiar_portion(1.0, clean_fam, language="AM" if is_am else "EN")
            fam_text = re.sub(r"\babout\s+[1I]\s+approx\.?\s*", "about ", fam_text, flags=re.I)
            fam_text = re.sub(r"\babout\s+approx\.?\s*", "about ", fam_text, flags=re.I)
        fam_clean = fam_text.strip()
        if fam_clean == swap_qty.strip():
            detail = f"{swap_name} ({swap_qty})"
        else:
            fam_clean = re.sub(rf"^{re.escape(swap_qty)}\s*[-—–]?\s*", "", fam_clean).strip()
            if fam_clean:
                detail = f"{swap_name} ({swap_qty} — {fam_clean})"
            else:
                detail = f"{swap_name} ({swap_qty})"
    else:
        detail = f"{swap_name} ({swap_qty})"

    # Clean double em-dashes
    detail = re.sub(r"—{2,}", " — ", detail)
    detail = re.sub(r"—\s*—", " — ", detail)
    detail = re.sub(r"--+", " — ", detail)
    detail = re.sub(r"\s+—\s+", " — ", detail)
    detail = sanitize_display_text(detail)

    for_fid = str(swap_item.get("for_food_id") or "")
    s_type = swap_item.get("swap_type") or ""
    cat_lower = str(category).lower()

    if for_fid == "C001":
        prefix = "🔄 የእንጀራ ተቀያሪ፦ " if is_am else "🔄 Injera Swap: "
    elif for_fid == "C010":
        prefix = "🔄 የድንች ተቀያሪ፦ " if is_am else "🔄 Potato Swap: "
    elif for_fid == "A018":
        prefix = "🔄 የአይብ ተቀያሪ፦ " if is_am else "🔄 Ayib Swap: "
    elif for_fid == "A011":
        prefix = "🔄 የእንቁላል ተቀያሪ፦ " if is_am else "🔄 Egg Swap: "
    elif s_type == "carb" or any(k in cat_lower for k in ("grain", "starch", "tuber")):
        prefix = "🔄 የእህል / የካርቦሃይድሬት ተቀያሪ፦ " if is_am else "🔄 Grain/Carb Swap: "
    elif s_type == "protein" or "protein" in cat_lower or "meat" in cat_lower or "egg" in cat_lower:
        prefix = "🔄 የፕሮቲን ተቀያሪ፦ " if is_am else "🔄 Protein Swap: "
    elif s_type == "fat" or "fat" in cat_lower or "oil" in cat_lower:
        prefix = "🔄 የቅባት ተቀያሪ፦ " if is_am else "🔄 Fat Swap: "
    else:
        prefix = "🔄 ተቀያሪ አማራጭ፦ " if is_am else "🔄 Alternative: "

    return f"{prefix}{detail}"
