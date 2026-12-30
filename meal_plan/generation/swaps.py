from __future__ import annotations

import math
from typing import Any

from meal_plan.generation.dataset import HilaweDataset
from meal_plan.generation.safety import food_is_safe
from meal_plan.glossary import get_food_name


def build_exchange_options(
    food_id: str,
    dataset: HilaweDataset,
    answers: dict[str, Any],
    *,
    fasting: bool,
    base_grams: float = 100.0,
    meal_food_ids: set[str] | list[str] | None = None,
    limit: int = 3,
    source_slot: str = "",
) -> list[dict[str, Any]]:
    food = dataset.food_by_id.get(food_id)
    if not food:
        return []
    group = str(food.get("Exchange Group") or "").strip()
    if not group:
        return []
    # Swap Attachment Guard:
    # Swaps must ONLY attach to primary carb anchors (food_id.startswith("C") or tubers)
    # or primary protein anchors (food_id.startswith("A") or legumes P001-P008).
    # NEVER attach a meal swap to low-calorie vegetable garnishes (cucumber V012, lettuce V013, onions V001).
    if food_id.startswith("V") or food_id in ("V012", "V013", "V001", "V002", "V003", "V004", "V005", "V006", "V007", "V008", "V009", "V010", "V011"):
        return []

    cat = str(food.get("Category") or "").lower()

    if food_id.startswith("C") or any(k in cat for k in ("grain", "starch", "tuber", "bread", "cereal")):
        swap_type = "carb"
    elif food_id.startswith(("A", "P")) or any(k in cat for k in ("protein", "meat", "poultry", "dairy", "egg", "legume", "fish")):
        swap_type = "protein"
    elif food_id.startswith("T") or any(k in cat for k in ("fat", "oil", "nut", "seed")):
        swap_type = "fat"
    else:
        return []

    is_save_budget = str(answers.get("grocery_budget") or "").upper() in ("SAVE", "VALUE")
    is_international = (
        str(answers.get("region") or "").upper() in ("EUROPE", "NORTH_AMERICA", "INTERNATIONAL", "DIASPORA")
        or str(answers.get("cuisine_style") or "").upper() == "INTERNATIONAL"
    )

    base_carbs_per_g = float(food.get("Carbs / 100 g") or 0) / 100.0
    base_prot_per_g = float(food.get("Protein / 100 g") or 0) / 100.0
    base_kcal_per_g = float(food.get("kcal / 100 g") or 0) / 100.0

    target_carbs_g = base_grams * base_carbs_per_g
    target_prot_g = base_grams * base_prot_per_g
    target_kcal = base_grams * base_kcal_per_g

    forbidden: set[str] = set(meal_food_ids or [])
    forbidden.add(food_id)

    def _calc_swap_grams_and_familiar(cand_id: str, cand_obj: dict[str, Any]) -> tuple[float, str, str]:
        c_cat = str(cand_obj.get("Category") or "").lower()
        if swap_type == "carb":
            c_carbs_per_g = float(cand_obj.get("Carbs / 100 g") or 0) / 100.0
            if c_carbs_per_g >= 0.05:
                sg = round((target_carbs_g / c_carbs_per_g) / 10.0) * 10.0
            else:
                sg = float(cand_obj.get("Standard Portion g") or 100.0)
            if cand_id in ("C005", "C006") and food_id == "C010":
                # Ethiopian FCT calorie match: 100g boiled potato (~78 kcal) -> ~64g cooked pasta (~122 kcal/100g)
                sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
            elif cand_id in ("C005", "C006"):
                sg = min(250.0, max(30.0, sg))
            elif cand_id in ("C003", "C004"):
                sg = min(250.0, max(30.0, sg))
            elif cand_id == "C020":
                sg = min(40.0, max(10.0, sg))
            elif cand_id == "C007" and food_id == "C008":
                # EFCT calorie match: 100g whole-wheat bread <-> 50g dry oats (2:1 bread:oats)
                sg = float(max(15.0, round(base_grams / 2.0)))
            elif cand_id == "C007":
                sg = min(80.0, max(25.0, sg))
            elif cand_id == "C008" and food_id == "C007":
                # EFCT calorie match: 50g dry oats <-> 100g whole-wheat bread, 60g <-> 120g
                sg = float(min(140.0, max(40.0, round(base_grams * 2.0))))
            elif cand_id in ("C008", "C009"):
                sg = min(120.0, max(30.0, sg))
            elif cand_id in ("C010", "C011"):
                if cand_id == "C011" and food_id == "C001":
                    # Ethiopian FCT white-teff injera to boiled white-fleshed sweet potato:
                    # 60g injera ≈ 70g, 120g ≈ 140g, 180g ≈ 210g, 240g ≈ 280g
                    sg = float(max(70.0, round((base_grams / 60.0) * 70.0)))
                elif cand_id == "C011" and food_id == "C007":
                    # EFCT dry oats (374 kcal/100g) to boiled white sweet potato (129 kcal/100g): 60g -> 174g
                    sg = float(max(50.0, round(base_grams * (374.0 / 129.0))))
                elif cand_id == "C011" and food_id == "C004":
                    # EFCT cooked brown rice to boiled white-fleshed sweet potato:
                    # 140g -> 155g, 180g -> 200g, 200g -> 222g, 95g -> 105g
                    sg = float(max(50.0, round(base_grams * (143.0 / 129.0))))
                elif cand_id == "C011" and food_id == "C003":
                    # Ethiopian FCT cooked white rice to boiled white-fleshed sweet potato:
                    # 110g rice ≈ 100g, 220g rice ≈ 200g
                    sg = float(max(50.0, round(base_grams * (100.0 / 110.0))))
                else:
                    sg = min(300.0, max(50.0, sg))
            else:
                sg = max(30.0, sg)
        elif swap_type == "protein":
            c_prot_per_g = float(cand_obj.get("Protein / 100 g") or 0) / 100.0
            if food_id == "P013" and cand_id == "P002":
                # 35g roasted chickpeas (kolo) -> ~80g cooked & drained chickpeas by energy
                sg = float(max(40.0, round((base_grams * (80.0 / 35.0)) / 5.0) * 5.0))
            elif c_prot_per_g >= 0.05:
                sg = round((target_prot_g / c_prot_per_g) / 10.0) * 10.0
            else:
                sg = float(cand_obj.get("Standard Portion g") or 100.0)
            if cand_id == "A011":
                # Whole eggs: discrete 50g steps
                sg = max(50.0, round(sg / 50.0) * 50.0)
            elif cand_id in ("A001", "A002", "A003", "A004"):
                sg = min(180.0, max(50.0, sg))
            else:
                sg = max(30.0, sg)
        else:
            # Fat swap: match calories tightly rather than blindly using Standard Portion g!
            if cand_id == "T003" and food_id == "T004":
                # Roasted peanuts (585 kcal/100g) <-> peanut butter (588 kcal/100g): ~1.05x
                sg = float(max(10.0, round(base_grams * (21.0 / 20.0))))
            elif cand_id == "T007" and food_id in ("T001", "T002", "T003"):
                # Whole sesame seeds (573 kcal/100g): 10g oil or 15g peanuts -> 15g sesame
                sg = float(max(10.0, round((target_kcal / 5.73) / 5.0) * 5.0))
            elif cand_id == "T004" and food_id == "T003":
                sg = float(max(10.0, round(base_grams)))
            else:
                sg = float(cand_obj.get("Standard Portion g") or 30.0)

        # Dynamic familiar portion without redundant 'approx.' / 'በግምት'
        if cand_id == "C001":
            sg = max(60.0, round(sg / 60.0) * 60.0)
            rolls = sg / 120.0
            if rolls <= 0.5:
                fam_am, fam_en = "ግማሽ መካከለኛ የተጠቀለለ እንጀራ", "½ medium rolled piece"
            elif rolls <= 1.0:
                fam_am, fam_en = "1 መካከለኛ የተጠቀለለ እንጀራ", "1 medium rolled piece"
            elif rolls <= 1.5:
                fam_am, fam_en = "1 ከግማሽ መካከለኛ የተጠቀለለ እንጀራ", "1 ½ medium rolled piece"
            elif rolls <= 2.0:
                fam_am, fam_en = "2 መካከለኛ የተጠቀለለ እንጀራ", "2 medium rolled pieces"
            elif abs(rolls - 2.5) < 0.01:
                fam_am, fam_en = "2 ከግማሽ መካከለኛ የተጠቀለለ እንጀራ", "2 ½ medium rolled pieces"
            else:
                fam_am, fam_en = f"{rolls:g} መካከለኛ የተጠቀለለ እንጀራ", f"{rolls:g} medium rolled pieces"
        elif cand_id == "A011":
            cnt = max(1, int(round(sg / 50.0)))
            fam_am, fam_en = f"{cnt} ፍሬ", f"{cnt} whole eggs"
        elif cand_id == "A001":
            fam_am, fam_en = f"{round(sg)} ግ የበሰለ የዶሮ ስጋ", f"{round(sg)} g cooked chicken breast"
        elif cand_id == "C008":
            slices = round((sg / 40.0) * 2) / 2
            fam_am, fam_en = f"{slices:g} መካከለኛ ስላይስ ዳቦ", f"{slices:g} slices whole-wheat bread"
        elif cand_id == "C007":
            if sg >= 90:
                fam_am, fam_en = "በግምት 1 ከሩብ ሲኒ አጃ (ጥሬ)", "about 1 ¼ cups oats (dry)"
            elif sg >= 72:
                fam_am, fam_en = "1 ሲኒ አጃ (ጥሬ)", "1 cup oats (dry)"
            elif sg >= 52:
                fam_am, fam_en = "ሶስት አራተኛ ሲኒ አጃ (ጥሬ)", "¾ cup oats (dry)"
            elif sg >= 35:
                fam_am, fam_en = "ግማሽ ሲኒ አጃ (ጥሬ)", "½ cup oats (dry)"
            else:
                fam_am, fam_en = "ሩብ ሲኒ አጃ (ጥሬ)", "¼ cup oats (dry)"
        elif cand_id == "C020":
            cakes = max(1, round(sg / 10.0))
            fam_am, fam_en = f"{cakes} የሩዝ ኬክ", f"{cakes} rice cakes"
        elif cand_id == "C010":
            if sg >= 260:
                fam_am, fam_en = "በግምት 2 ከግማሽ መካከለኛ ድንች", "about 2 ½ medium potatoes"
            elif sg >= 190:
                fam_am, fam_en = "በግምት 2 መካከለኛ ድንች", "about 2 medium potatoes"
            elif sg >= 130:
                fam_am, fam_en = "በግምት 1 መካከለኛ ድንች", "about 1 medium potato"
            else:
                fam_am, fam_en = "በግምት ግማሽ መካከለኛ ድንች", "about ½ medium potato"
        elif cand_id == "C011":
            if sg >= 310:
                fam_am, fam_en = "2 መካከለኛ ስኳር ድንች", "2 medium sweet potatoes"
            elif sg >= 230:
                fam_am, fam_en = "1 ከግማሽ መካከለኛ ስኳር ድንች", "1 ½ medium sweet potatoes"
            elif sg >= 150:
                fam_am, fam_en = "1 መካከለኛ ስኳር ድንች", "1 medium sweet potato"
            else:
                fam_am, fam_en = "ግማሽ መካከለኛ ስኳር ድንች", "½ medium sweet potato"
        elif cand_id == "C018":
            fam_am, fam_en = "1 መካከለኛ የስንዴ ቂጣ", "1 medium flatbread"
        elif cand_id in ("C003", "C004"):
            cups = round((sg / 150.0) * 2) / 2
            fam_am, fam_en = f"{cups:g} ሲኒ የበሰለ ሩዝ", f"{cups:g} cups cooked rice"
        elif cand_id in ("C005", "C006"):
            cups = round((sg / 140.0) * 2) / 2
            fam_am, fam_en = f"{cups:g} ሲኒ የበሰለ ፓስታ", f"{cups:g} cups cooked pasta"
        elif cand_id == "A008":
            fam_am, fam_en = "ግማሽ ጣሳ", "½ can"
        elif cand_id in ("A001", "A002", "A007", "A003", "A004", "A005", "A006", "A019", "A020"):
            fam_am, fam_en = "በግምት 1 የእጅ መዳፍ", "about 1 palm portion"
        elif cand_id == "T007":  # Sesame seeds
            if sg >= 15:
                fam_am, fam_en = "በግምት 2 የሾርባ ማንኪያ", "about 2 tbsp"
            else:
                fam_am, fam_en = "በግምት 1 የሾርባ ማንኪያ", "about 1 tbsp"
        elif cand_id in ("T001", "T002"):  # Olive / Sunflower Oil
            if sg <= 7:
                fam_am, fam_en = "በግምት 1 የሻይ ማንኪያ", "about 1 tsp"
            elif sg <= 12:
                fam_am, fam_en = "በግምት 2 የሻይ ማንኪያ", "about 2 tsp"
            else:
                fam_am, fam_en = "በግምት 1 የሾርባ ማንኪያ", "about 1 tbsp"
        elif cand_id == "V020":  # Avocado
            if sg >= 80:
                fam_am, fam_en = "በግምት ግማሽ አቮካዶ", "about ½ avocado"
            elif sg >= 40:
                fam_am, fam_en = "በግምት ሩብ አቮካዶ", "about ¼ avocado"
            else:
                fam_am, fam_en = "1–2 ስስ ቁራጭ", "1–2 thin slices"
        elif cand_id == "A018":
            fam_am, fam_en = f"{round(sg)} ግ", f"{round(sg)} g"
        else:
            fam_am, fam_en = f"{round(sg)} ግ", f"{round(sg)} g"

        return sg, fam_am, fam_en

    rows: list[dict[str, Any]] = []
    seen_fids: set[str] = set()

    for x in dataset.active_exchanges:
        if str(x.get("Exchange Group") or "") != group:
            continue
        fid = str(x.get("Food ID") or "")
        if not fid:
            continue

        # Sanitize Ethiopian-only staple foods for international profiles
        if is_international:
            if fid in ("C017", "C018"):  # Kocho -> Whole-wheat bread
                fid = "C008"
            elif fid in ("C013", "C014", "C015"):  # Cooked barley / Kinche -> Oats (dry)
                fid = "C007"
            elif fid == "C001":  # Injera -> Boiled potato
                fid = "C010"

        if fid in forbidden or fid in seen_fids:
            continue
        # Enforce budget guardrails (no imported cottage cheese A016, olive oil T001, Greek yogurt A013 for Save budget)
        if is_save_budget and fid in {"A013", "A016", "T001", "A009"}:
            continue

        candidate = dataset.food_by_id.get(fid)
        if not candidate:
            continue
        c_cat = str(candidate.get("Category") or "").lower()

        # Strict like-for-like macro guardrails:
        # Never swap protein for peanuts (T003) or oils (T001, T002)
        if swap_type == "protein":
            if fid.startswith("T") or any(k in c_cat for k in ("nut", "seed", "fat", "oil")):
                continue
        elif swap_type == "carb":
            if not fid.startswith("C") and not any(k in c_cat for k in ("grain", "starch", "tuber", "bread")):
                continue

        # Context-aware slot filtering:
        slot_lower = str(source_slot or "").strip().lower()
        if "snack" in slot_lower:
            # In snack slots: NEVER offer hot-meal starches (pasta, rice, injera, potatoes, kocho) as snack swaps!
            if fid in ("C005", "C006", "C003", "C004", "C001", "C010", "C011", "C013", "C014", "C015", "C017", "C018"):
                continue
            # Also forbid meat / fish in snack slots
            if fid in ("A001", "A002", "A003", "A004", "A005", "A006", "A007", "A019", "A020"):
                continue
        elif "breakfast" in slot_lower:
            # In breakfast slots: do not offer pasta, rice, or cooked barley
            if fid in ("C005", "C006", "C003", "C004", "C013", "C014", "C015"):
                continue

        base_name = str(food.get("Food Name") or "").lower()
        cand_name = str(candidate.get("Food Name") or "").lower()

        # Redundant swap guard: Never swap a food for a variation of itself!
        if "pasta" in base_name and "pasta" in cand_name:
            continue
        if "rice" in base_name and "rice" in cand_name:
            continue
        if "injera" in base_name and "injera" in cand_name:
            continue

        # Fruit snack sanity:
        has_fruit = any(str(mid).startswith("F") for mid in (meal_food_ids or []))
        if has_fruit or food_id in ("T004", "T003"):
            # Never offer raw liquid oils (T001 Olive oil, T002 Canola/Veg oil) as a fruit dip or peanut butter swap
            if fid in ("T001", "T002", "T005", "T006"):
                continue
            # Never offer raw tofu with fruit
            if "tofu" in cand_name or fid in ("P005", "P006", "P010"):
                continue

        safe, _ = food_is_safe(candidate, answers, fasting=fasting)
        if not safe:
            continue

        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fid, candidate)

        # Sanitize huge egg white volumes or international egg whites:
        # Replace Boiled egg white (A012) (> 120g) with Cooked chicken breast (80g) or Whole eggs (100g — 2 eggs)
        if fid == "A012" and (sg > 120.0 or is_international):
            if "A001" not in forbidden and "A001" not in seen_fids:
                fid = "A001"
                candidate = dataset.food_by_id.get("A001")
                if not candidate:
                    continue
                c_cat = str(candidate.get("Category") or "").lower()
                sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fid, candidate)
            elif food_id != "A011" and "A011" not in forbidden and "A011" not in seen_fids:
                fid = "A011"
                candidate = dataset.food_by_id.get("A011")
                if not candidate:
                    continue
                c_cat = str(candidate.get("Category") or "").lower()
                sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fid, candidate)
            else:
                continue

        cand_macros = {
            "kcal": float(candidate.get("kcal / 100 g") or 0) * (sg / 100.0),
            "protein": float(candidate.get("Protein / 100 g") or 0) * (sg / 100.0),
            "carbs": float(candidate.get("Carbs / 100 g") or 0) * (sg / 100.0),
            "fat": float(candidate.get("Fat / 100 g") or 0) * (sg / 100.0),
            "fibre": float(candidate.get("Fibre / 100 g") or 0) * (sg / 100.0),
        }

        # Protein-parity guard: when swapping a higher-protein anchor (e.g. 100g whole-wheat bread = 13g P),
        # skip substitutes that silently drop meal protein by more than 6g.
        if swap_type == "carb" and target_prot_g >= 10.0 and (target_prot_g - cand_macros["protein"]) > 6.0:
            continue

        f_name_en = get_food_name(fid, str(candidate.get("Food Name") or x.get("Food") or ""), language="EN")
        f_name_am = get_food_name(fid, str(candidate.get("Food Name") or x.get("Food") or ""), language="AM")
        seen_fids.add(fid)

        rows.append({
            "food_id": fid,
            "food_name": f_name_en,
            "food_name_am": f_name_am,
            "category": c_cat,
            "grams": sg,
            "exchange_weight_g": sg,
            "familiar": fam_en,
            "familiar_am": fam_am,
            "familiar_guidance": fam_am,
            "coach_note": x.get("Coach Note") or "Like-for-like nutritional swap",
            "exchange_group": group,
            "swap_type": swap_type,
            "macros": cand_macros,
        })

    # Direct curated fallbacks for core foods when exchange table has gaps:
    # 1. Swapping Ayib (A018) -> must be lean protein: Boiled whole eggs (A011), Tuna (A008), or Chicken (A001)
    if food_id == "A018":
        fallbacks = ("A011", "A008", "A001") if is_international else ("A011", "A008", "A012")
        for fallback_fid in fallbacks:
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                if is_save_budget and fallback_fid == "A008":
                    continue
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Lean protein alternative",
                            "exchange_group": group,
                            "swap_type": "protein",
                            "macros": cand_macros,
                        })

    # 2. Swapping Boiled Whole Eggs (A011) -> must be lean protein: Chicken (A001) or Tuna (A008), NEVER self-swap!
    elif food_id == "A011":
        fallbacks = ("A001", "A008") if is_international else ("A018", "A008", "A012")
        for fallback_fid in fallbacks:
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                if is_save_budget and fallback_fid == "A008":
                    continue
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Lean protein alternative",
                            "exchange_group": group,
                            "swap_type": "protein",
                            "macros": cand_macros,
                        })

    # 3. Swapping Injera (C001) -> Sweet potato (C011), Cooked rice (C003), Cooked pasta (C005)
    elif food_id == "C001":
        fallbacks = ("C010", "C003", "C005") if is_international else ("C011", "C003", "C005")
        for fallback_fid in fallbacks:
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Iso-carb grain/tuber alternative",
                            "exchange_group": group,
                            "swap_type": "carb",
                            "macros": cand_macros,
                        })

    # 3b. Swapping Rice (C003 / C004) -> Sweet potato (C011), Cooked pasta (C005), Boiled potato (C010)
    elif food_id in ("C003", "C004"):
        fallbacks = ("C011", "C005", "C010")
        for fallback_fid in fallbacks:
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        if fallback_fid == "C011":
                            if food_id == "C004":
                                sg = float(max(50.0, round(base_grams * 1.11)))
                            else:
                                sg = float(max(50.0, round(base_grams * (100.0 / 110.0))))
                            if sg >= 210.0:
                                fam_am, fam_en = "1 ከግማሽ መካከለኛ ነጭ ስኳር ድንች", "1 ½ medium white sweet potatoes"
                            elif sg >= 130.0:
                                fam_am, fam_en = "1 መካከለኛ ነጭ ስኳር ድንች", "1 medium white sweet potato"
                            else:
                                fam_am, fam_en = "1 ትንሽ ነጭ ስኳር ድንች", "1 small white sweet potato"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Iso-carb tuber/starch alternative",
                            "exchange_group": group,
                            "swap_type": "carb",
                            "macros": cand_macros,
                        })

    # 4. Swapping Boiled Potato (C010) -> Cooked pasta (C005), Cooked rice (C003), Whole-wheat bread (C008)
    elif food_id == "C010":
        fallbacks = ("C005", "C003", "C008") if is_international else ("C005", "C001", "C003")
        for fallback_fid in fallbacks:
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Iso-carb starch alternative",
                            "exchange_group": group,
                            "swap_type": "carb",
                            "macros": cand_macros,
                        })

    # 5. Swapping Pasta (C005 / C006) -> Cooked Brown Rice (C003), Boiled Potato (C010), Sweet Potato (C011)
    elif food_id in ("C005", "C006"):
        for fallback_fid in ("C003", "C010", "C011"):
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg, fam_am, fam_en = _calc_swap_grams_and_familiar(fallback_fid, cand)
                        if fallback_fid in ("C005", "C006"):
                            sg = float(max(30.0, round(base_grams * (64.0 / 100.0))))
                            cups = round((sg / 140.0) * 4) / 4
                            fam_am, fam_en = f"~{cups:g} ሲኒ የበሰለ ፓስታ", f"~{cups:g} cup cooked pasta"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": str(cand.get("Category") or "").lower(),
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Cooked brown rice or boiled potato alternative",
                            "exchange_group": group,
                            "swap_type": "carb",
                            "macros": cand_macros,
                        })

    # 6. Swapping Peanut butter (T004) -> Roasted peanuts (T003)
    elif food_id == "T004":
        for fallback_fid in ("T003",):
            if fallback_fid not in forbidden and fallback_fid not in seen_fids:
                cand = dataset.food_by_id.get(fallback_fid)
                if cand:
                    safe, _ = food_is_safe(cand, answers, fasting=fasting)
                    if safe:
                        sg = float(max(10.0, round(base_grams * (21.0 / 20.0))))
                        fam_am, fam_en = f"በግምት {round(sg)} ግ የተቆላ ለውዝ", f"approx. {round(sg)}g roasted peanuts"
                        cand_macros = {
                            "kcal": float(cand.get("kcal / 100 g") or 0) * (sg / 100.0),
                            "protein": float(cand.get("Protein / 100 g") or 0) * (sg / 100.0),
                            "carbs": float(cand.get("Carbs / 100 g") or 0) * (sg / 100.0),
                            "fat": float(cand.get("Fat / 100 g") or 0) * (sg / 100.0),
                            "fibre": float(cand.get("Fibre / 100 g") or 0) * (sg / 100.0),
                        }
                        f_name_en = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="EN")
                        f_name_am = get_food_name(fallback_fid, str(cand.get("Food Name") or ""), language="AM")
                        seen_fids.add(fallback_fid)
                        rows.append({
                            "food_id": fallback_fid,
                            "food_name": f_name_en,
                            "food_name_am": f_name_am,
                            "category": "nuts",
                            "grams": sg,
                            "exchange_weight_g": sg,
                            "familiar": fam_en,
                            "familiar_am": fam_am,
                            "familiar_guidance": fam_am,
                            "coach_note": "Roasted peanuts alternative",
                            "exchange_group": group,
                            "swap_type": "fat",
                            "macros": cand_macros,
                        })

    # Curated preferred swap order for staple foods:
    preferred_order = {
        "C001": ["C010", "C003", "C005", "C011"] if is_international else ["C011", "C003", "C005", "C013", "C018"],
        "C008": ["C007", "C018", "C001", "C005", "C003"],
        "C003": ["C011", "C005", "C010"],
        "C004": ["C011", "C005", "C010"],
        "C010": ["C005", "C003", "C008", "C011"] if is_international else ["C005", "C011", "C001", "C003"],
        "C005": ["C003", "C010", "C011"],
        "C006": ["C003", "C010", "C011"],
        "T004": ["T003"],
        "A018": ["A011", "A008", "A001"] if is_international else ["A011", "A008", "A012"],
        "A011": ["A001", "A008"] if is_international else ["A018", "A008", "A012"],
        "A007": ["A001", "A002", "A003", "A011"],
        "A001": ["A007", "A002", "A003", "A011"],
        "A003": ["A001", "A007", "A002", "A011"],
    }.get(food_id, [])

    def _sort_key(r: dict[str, Any]):
        fid = r["food_id"]
        pref_idx = preferred_order.index(fid) if fid in preferred_order else 999
        return (pref_idx, abs(r["macros"]["kcal"] - target_kcal), fid)

    rows.sort(key=_sort_key)
    return rows[:limit]
