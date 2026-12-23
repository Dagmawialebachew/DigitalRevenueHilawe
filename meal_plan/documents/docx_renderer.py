from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_SECTION
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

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
from .theme import BORDER, GRAPHITE, INK, IVORY, ORANGE, ORANGE_SOFT, PAPER


FONT_NAME = "Noto Sans Ethiopic"
FALLBACK_FONT = "Ebrima"


def _rgb(hex_value: str) -> RGBColor:
    value = hex_value.lstrip("#")
    return RGBColor.from_string(value.upper())


def _shade_cell(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = tc_pr.find(qn("w:shd"))
    if shd is None:
        shd = OxmlElement("w:shd")
        tc_pr.append(shd)
    shd.set(qn("w:fill"), fill.lstrip("#"))


def _set_cell_border(cell, *, color: str = BORDER, size: str = "6") -> None:
    tc = cell._tc
    tc_pr = tc.get_or_add_tcPr()
    tc_borders = tc_pr.first_child_found_in("w:tcBorders")
    if tc_borders is None:
        tc_borders = OxmlElement("w:tcBorders")
        tc_pr.append(tc_borders)
    for edge in ("top", "left", "bottom", "right"):
        tag = "w:" + edge
        element = tc_borders.find(qn(tag))
        if element is None:
            element = OxmlElement(tag)
            tc_borders.append(element)
        element.set(qn("w:val"), "single")
        element.set(qn("w:sz"), size)
        element.set(qn("w:color"), color.lstrip("#"))


def _set_run_font(run, *, size: float | None = None, bold: bool | None = None, color: str | None = None) -> None:
    run.font.name = FONT_NAME
    run._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
    run._element.rPr.rFonts.set(qn("w:cs"), FONT_NAME)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.bold = bold
    if color:
        run.font.color.rgb = _rgb(color)


def _style_document(doc: Document) -> None:
    styles = doc.styles
    normal = styles["Normal"]
    normal.font.name = FONT_NAME
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
    normal._element.rPr.rFonts.set(qn("w:cs"), FONT_NAME)
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = _rgb(INK)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.08

    for style_name, size, color in [
        ("Title", 27, INK),
        ("Heading 1", 18, INK),
        ("Heading 2", 13, INK),
        ("Heading 3", 10.5, ORANGE),
    ]:
        style = styles[style_name]
        style.font.name = FONT_NAME
        style._element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
        style._element.rPr.rFonts.set(qn("w:cs"), FONT_NAME)
        style.font.size = Pt(size)
        style.font.bold = True
        style.font.color.rgb = _rgb(color)

    for section in doc.sections:
        section.top_margin = Cm(1.5)
        section.bottom_margin = Cm(1.45)
        section.left_margin = Cm(1.6)
        section.right_margin = Cm(1.6)


def _orange_kicker(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(1)
    r = p.add_run(text)
    _set_run_font(r, size=9, bold=True, color=ORANGE)


def _section_title(doc: Document, title: str, kicker: str = "") -> None:
    if kicker:
        _orange_kicker(doc, kicker)
    p = doc.add_paragraph(style="Heading 1")
    r = p.add_run(title)
    _set_run_font(r, size=18, bold=True, color=INK)


def _metric_table(doc: Document, metrics: list[tuple[str, str]], cols: int = 3) -> None:
    rows = (len(metrics) + cols - 1) // cols
    table = doc.add_table(rows=rows, cols=cols)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    for col in table.columns:
        col.width = Cm(5.2)

    for idx, (label, val) in enumerate(metrics):
        r, c = divmod(idx, cols)
        cell = table.cell(r, c)
        _shade_cell(cell, PAPER)
        _set_cell_border(cell)
        cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
        p = cell.paragraphs[0]
        p.paragraph_format.space_after = Pt(1)
        r1 = p.add_run(val)
        _set_run_font(r1, size=14, bold=True, color=INK)
        p2 = cell.add_paragraph()
        p2.paragraph_format.space_after = Pt(0)
        r2 = p2.add_run(label)
        _set_run_font(r2, size=7.5, color=GRAPHITE)

    for idx in range(len(metrics), rows * cols):
        r, c = divmod(idx, cols)
        _shade_cell(table.cell(r, c), IVORY)
        _set_cell_border(table.cell(r, c), color=IVORY)


def _meal_card(doc: Document, meal: dict[str, Any], language: str) -> None:
    table = doc.add_table(rows=1, cols=1)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = True
    cell = table.cell(0, 0)
    _shade_cell(cell, PAPER)
    _set_cell_border(cell)
    cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER

    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(2)
    slot = slot_label(str(meal.get("slot") or "Meal"), language)
    r = p.add_run(slot.upper())
    _set_run_font(r, size=8.5, bold=True, color=ORANGE)

    is_am = str(language).upper() == "AM"
    meal_title = str(meal.get("meal_name") or "Meal")
    template_id = str(meal.get("template_id") or "")
    if is_am:
        if template_id:
            meal_title = local_template_name(template_id, meal_title, language)
        elif meal.get("recipe_ids"):
            meal_title = local_recipe_name(meal["recipe_ids"][0], meal_title, language)
        else:
            items = meal.get("items") or []
            if items:
                meal_title = local_food_name(str(items[0].get("food_id") or ""), meal_title, language)

    meal_fids = {str(it.get("food_id") or "") for it in (meal.get("items") or [])}
    if "A015" in meal_fids and "P014" not in meal_fids:
        if "የአኩሪ አተር ወተት" in meal_title:
            meal_title = meal_title.replace("የአኩሪ አተር ወተት", "ወተት")
        if "soy milk" in meal_title.lower():
            import re
            meal_title = re.sub(r"soy milk", "milk", meal_title, flags=re.I)
    if "A015" in meal_fids and "A014" not in meal_fids:
        if "እርጎ" in meal_title or template_id in ("MN-B02", "MF-B02", "MF-B07", "R025") or "yogurt" in meal_title.lower():
            meal_title = "አጃ (ኦትስ) ከወተት፣ ሙዝ እና ለውዝ ጋር" if is_am else "Oatmeal with milk, banana and peanuts"

    p2 = cell.add_paragraph()
    p2.paragraph_format.space_after = Pt(1)
    r2 = p2.add_run(meal_title)
    _set_run_font(r2, size=12, bold=True, color=INK)

    macros = meal.get("macros") or {}
    p3 = cell.add_paragraph()
    p3.paragraph_format.space_after = Pt(5)
    if is_am:
        macro_text = (
            f"{rounded(macros.get('kcal'))} ካሎሪ   |   "
            f"ፕሮቲን {rounded(macros.get('protein'))} ግ   "
            f"ካርቦሃይድሬት {rounded(macros.get('carbs'))} ግ   "
            f"ቅባት {rounded(macros.get('fat'))} ግ"
        )
    else:
        macro_text = (
            f"{rounded(macros.get('kcal'))} kcal   |   "
            f"P {rounded(macros.get('protein'))} g   "
            f"C {rounded(macros.get('carbs'))} g   "
            f"F {rounded(macros.get('fat'))} g"
        )
    r3 = p3.add_run(macro_text)
    _set_run_font(r3, size=8.5, color=GRAPHITE)

    g_lbl = "ግ" if is_am else "g"
    for item in meal.get("items") or []:
        fid = str(item.get("food_id") or "")
        if item.get("recipe_id"):
            food_name = local_recipe_name(item["recipe_id"], str(item.get("recipe_name") or item.get("food_name") or "Recipe"), language)
        else:
            food_name = local_food_name(fid, str(item.get("food_name") or "Food"), language)
            if fid in ("T001", "T002"):
                m_title_lower = meal_title.lower()
                has_cooked = any(w in m_title_lower for w in ("wot", "tibs", "firfir", "stew", "alicha", "shiro", "misir", "ወጥ", "ጥብስ", "ፍርፍር", "አልጫ", "እንቁላል", "የበሬ", "የዶሮ", "ስጋ", "ዓሣ", "የተጠበሰ", "tilapia", "fish"))
                if has_cooked:
                    food_name = ("የሱፍ ዘይት (ለማብሰያ)" if fid == "T002" else "የወይራ ዘይት (ለማብሰያ)") if is_am else ("Sunflower oil (for cooking)" if fid == "T002" else "Olive oil (for cooking)")
        if item.get("recipe_id") == "R026":
            grams = "450"
        else:
            grams = rounded(item.get("grams"), 0)
        familiar_raw = str(item.get("familiar") or "").strip()
        line = cell.add_paragraph(style=None)
        line.paragraph_format.left_indent = Cm(0.15)
        line.paragraph_format.space_after = Pt(1)
        bullet = line.add_run("• ")
        _set_run_font(bullet, size=9, bold=True, color=ORANGE)
        name_run = line.add_run(food_name)
        _set_run_font(name_run, size=9, bold=True, color=INK)
        detail = f"  {grams} {g_lbl}"
        if "tuna pasta" in food_name.lower() or item.get("recipe_id") == "R027":
            familiar = (
                "150g drained tuna + 200g cooked whole-wheat pasta + 25g tomato + 20g cucumber + 5g olive oil"
                if not is_am
                else "150ግ የተጣራ ቱና + 200ግ የበሰለ የሙሉ ስንዴ ፓስታ + 25ግ ቲማቲም + 20ግ ኪያር + 5ግ የወይራ ዘይት"
            )
            detail += f"  ·  {familiar}"
        elif "avocado toast" in food_name.lower() or item.get("recipe_id") == "R028":
            familiar = "2 whole eggs + 2 slices bread + 0.5 avocado" if not is_am else "2 እንቁላል + 2 ስላይስ ዳቦ + ግማሽ አቮካዶ"
            detail += f"  ·  {familiar}"
        elif "chicken rice bowl" in food_name.lower() or item.get("recipe_id") == "R026":
            familiar = "150g cooked chicken breast + 300g cooked rice" if not is_am else "150ግ የበሰለ የዶሮ ስጋ + 300ግ የበሰለ ሩዝ"
            detail += f"  ·  {familiar}"
        elif "lentil rice bowl" in food_name.lower() or item.get("recipe_id") == "R011":
            familiar = "250g cooked lentils + 350g cooked brown rice" if not is_am else "250ግ የበሰለ ምስር + 350ግ የበሰለ ቡናማ ሩዝ"
            detail += f"  ·  {familiar}"
        elif "yogurt oat bowl" in food_name.lower() or item.get("recipe_id") == "R025":
            familiar = "1 large bowl yogurt with oats & fruit" if not is_am else "1 ትልቅ ሰሃን እርጎ በአጃና ፍራፍሬ"
            detail += f"  ·  {familiar}"
        elif str(item.get("food_id") or "") == "A018":
            detail += f"  ·  {'በሚዛን ይመዝኑ' if is_am else 'weigh on kitchen scale'}"
        elif (
            str(item.get("recipe_id") or "") in ("R001", "R002", "R003", "R004", "R005", "R006", "R007", "R008", "R014", "R016", "R017", "R020", "R023")
            or "ladle" in familiar_raw.lower()
            or "ጭልፋ" in familiar_raw
            or "weigh after cooking" in familiar_raw.lower()
        ):
            detail += f"  ·  {'ከበሰለ በኋላ በሚዛን ይመዝኑ።' if is_am else 'weigh cooked portion on kitchen scale'}"
        elif familiar_raw:
            if is_am:
                from meal_plan.generation.formatting import familiar_portion
                familiar = familiar_portion(1.0, familiar_raw, language="AM")
            else:
                familiar = familiar_raw
            detail += f"  ·  {familiar}"
        detail_run = line.add_run(detail)
        _set_run_font(detail_run, size=8.4, color=GRAPHITE)

    exchanges = meal.get("exchange_options") or []
    if exchanges:
        first = exchanges[0]
        options = first.get("options") or []
        if options:
            opt = options[0]
            p4 = cell.add_paragraph()
            p4.paragraph_format.space_before = Pt(3)
            p4.paragraph_format.space_after = Pt(1)
            c = copy_for(language)
            rr = p4.add_run(c["swap"] + ": ")
            _set_run_font(rr, size=8.3, bold=True, color=ORANGE)
            if opt.get("recipe_id"):
                swap_name = local_recipe_name(opt["recipe_id"], str(opt.get("recipe_name") or opt.get("food_name") or ""), language)
            else:
                swap_name = local_food_name(str(opt.get("food_id") or ""), str(opt.get("food_name") or ""), language)
            rr2 = p4.add_run(f"{swap_name} - {rounded(opt.get('exchange_weight_g'))} {g_lbl}")
            _set_run_font(rr2, size=8.3, color=GRAPHITE)

    doc.add_paragraph().paragraph_format.space_after = Pt(1)


def _cover(doc: Document, plan: dict[str, Any], context: DocumentContext) -> None:
    c = copy_for(context.normalized_language)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    p.paragraph_format.space_before = Pt(20)
    r = p.add_run(c.get("coach_brand", "HILAWE"))
    _set_run_font(r, size=11, bold=True, color=ORANGE)

    p2 = doc.add_paragraph()
    p2.paragraph_format.space_before = Pt(38)
    p2.paragraph_format.space_after = Pt(2)
    cover_title = "የምግብ እቅድ" if context.normalized_language == "AM" else c["personalized"]
    r2 = p2.add_run(cover_title)
    _set_run_font(r2, size=27, bold=True, color=INK)

    duration = int((plan.get("product") or {}).get("duration_days") or 7)
    p3 = doc.add_paragraph()
    p3.paragraph_format.space_after = Pt(24)
    cover_sub = f"{duration} {c.get('day_unit', 'DAY')}  ·  {c['personalized']}  ·  {c['nutrition_system']}" if context.normalized_language == "AM" else f"{duration} {c.get('day_unit', 'DAY')}  ·  {c['nutrition_system']}"
    r3 = p3.add_run(cover_sub)
    _set_run_font(r3, size=10, bold=True, color=GRAPHITE)

    line_table = doc.add_table(rows=1, cols=2)
    line_table.autofit = False
    line_table.columns[0].width = Cm(0.22)
    line_table.columns[1].width = Cm(15.5)
    _shade_cell(line_table.cell(0, 0), ORANGE)
    _shade_cell(line_table.cell(0, 1), ORANGE_SOFT)
    _set_cell_border(line_table.cell(0, 0), color=ORANGE)
    _set_cell_border(line_table.cell(0, 1), color=ORANGE_SOFT)

    doc.add_paragraph()
    p4 = doc.add_paragraph()
    rr = p4.add_run(c["prepared_for"] + "\n")
    _set_run_font(rr, size=9, color=GRAPHITE)
    rr2 = p4.add_run(context.client_name)
    _set_run_font(rr2, size=21, bold=True, color=INK)

    p5 = doc.add_paragraph()
    goal = profile_label((plan.get("profile_summary") or {}).get("goal") or "", context.normalized_language)
    rr3 = p5.add_run(goal)
    _set_run_font(rr3, size=11, bold=True, color=ORANGE)

    p6 = doc.add_paragraph()
    p6.paragraph_format.space_before = Pt(42)
    if context.client_name:
        rr4 = p6.add_run(f"{context.client_name}    ·    {'ይፋዊ የግል የአመጋገብ ፕላን' if context.normalized_language == 'AM' else 'Official Nutrition Plan'}")
    else:
        rr4 = p6.add_run(f"{c['plan_id']}: {context.plan_public_id}    ·    {c['version']}: V{context.version_number}")
    _set_run_font(rr4, size=8, color=GRAPHITE)

    if context.status != "APPROVED":
        p7 = doc.add_paragraph()
        rr5 = p7.add_run(c["draft_banner"])
        _set_run_font(rr5, size=8.5, bold=True, color=ORANGE)

    doc.add_page_break()


def _plan_glance(doc: Document, plan: dict[str, Any], context: DocumentContext) -> None:
    c = copy_for(context.normalized_language)
    _section_title(doc, c["plan_glance"], "01")
    targets = plan.get("nutrition_targets") or {}
    product = plan.get("product") or {}
    profile = plan.get("profile_summary") or {}
    client = context.client_profile or {}
    kg_lbl = c.get("kg_unit", "kg")
    kcal_lbl = c.get("macro_kcal", "kcal")
    g_lbl = c.get("g_unit", "g")
    cal_val = targets.get("target_kcal") or targets.get("daily_calories") or targets.get("calories") or (plan.get("nutrition_profile") or {}).get("daily_calories") or 1750
    prot_val = targets.get("protein_g") or targets.get("protein") or (plan.get("nutrition_profile") or {}).get("protein_g") or 139
    cur_w = float(client.get("current_weight_kg") or 0)
    tgt_w = float(client.get("target_weight_kg") or 0)
    tgt_label = ("የረጅም ጊዜ የክብደት ግብ" if context.normalized_language == "AM" else "Long-Term Weight Goal") if (cur_w > 0 and 0 < tgt_w < cur_w) else c["target_weight"]
    metrics = [
        (c["current_weight"], f"{rounded(client.get('current_weight_kg'), 1)} {kg_lbl}" if client.get("current_weight_kg") else c["not_provided"]),
        (tgt_label, f"{rounded(client.get('target_weight_kg'), 1)} {kg_lbl}" if client.get("target_weight_kg") else c["not_provided"]),
        (c["daily_energy"], f"{rounded(cal_val)} {kcal_lbl}"),
        (c["protein"], f"{rounded(prot_val)} {g_lbl}"),
        (c["meals_day"], str(product.get("meals_per_day") or "-")),
        (c["food_style"], profile_label(profile.get("cuisine_style"), context.normalized_language)),
    ]
    _metric_table(doc, metrics)

    doc.add_paragraph()
    summary = [
        (c["goal"], profile_label(profile.get("goal"), context.normalized_language)),
        (c["training"], format_training_summary(profile.get("training_days_per_week"), profile.get("training_type"), context.normalized_language)),
        (c["budget"], profile_label(profile.get("grocery_budget"), context.normalized_language)),
        (c["diet"], profile_label(profile.get("dietary_pattern"), context.normalized_language)),
        (c["fasting"], profile_label(profile.get("orthodox_fasting"), context.normalized_language)),
    ]
    table = doc.add_table(rows=len(summary), cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, (label, value) in enumerate(summary):
        left, right = table.rows[i].cells
        _shade_cell(left, IVORY)
        _shade_cell(right, PAPER)
        _set_cell_border(left)
        _set_cell_border(right)
        p = left.paragraphs[0]
        r = p.add_run(label)
        _set_run_font(r, size=8.3, bold=True, color=GRAPHITE)
        p2 = right.paragraphs[0]
        r2 = p2.add_run(value)
        _set_run_font(r2, size=8.8, bold=True, color=INK)
    doc.add_page_break()


def _how_to_use(doc: Document, language: str) -> None:
    c = copy_for(language)
    _section_title(doc, c["how_to_use"], "02")
    for number, title_key, body_key in [
        ("01", "how_1_title", "how_1"),
        ("02", "how_2_title", "how_2"),
        ("03", "how_3_title", "how_3"),
    ]:
        table = doc.add_table(rows=1, cols=2)
        table.autofit = False
        table.columns[0].width = Cm(1.3)
        table.columns[1].width = Cm(14.5)
        a, b = table.rows[0].cells
        _shade_cell(a, ORANGE)
        _shade_cell(b, PAPER)
        _set_cell_border(a, color=ORANGE)
        _set_cell_border(b)
        pa = a.paragraphs[0]
        pa.alignment = WD_ALIGN_PARAGRAPH.CENTER
        ra = pa.add_run(number)
        _set_run_font(ra, size=10, bold=True, color="#FFFFFF")
        pb = b.paragraphs[0]
        rb = pb.add_run(c[title_key])
        _set_run_font(rb, size=10, bold=True, color=INK)
        pb2 = b.add_paragraph()
        rb2 = pb2.add_run(c[body_key])
        _set_run_font(rb2, size=8.7, color=GRAPHITE)
        doc.add_paragraph().paragraph_format.space_after = Pt(2)
    doc.add_page_break()


def _rotation(doc: Document, plan: dict[str, Any], language: str) -> None:
    c = copy_for(language)
    _section_title(doc, c["month_map"], "03")
    rotation = plan.get("rotation") or []
    weeks: dict[int, set[str]] = {}
    for row in rotation:
        weeks.setdefault(int(row.get("week") or 1), set()).add(str(row.get("mode") or "PRIMARY"))
    table = doc.add_table(rows=max(1, len(weeks)), cols=3)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    if not weeks:
        weeks = {1: {"PRIMARY"}}
    for i, (week, modes) in enumerate(sorted(weeks.items())):
        a, b, d = table.rows[i].cells
        mode = "SWAP" if "SWAP" in modes else "PRIMARY"
        values = (f"{c['week']} {week}", c["swap_rotation"] if mode == "SWAP" else c["primary"], "")
        for cell, value in zip((a, b, d), values):
            _shade_cell(cell, PAPER if cell is not a else ORANGE_SOFT)
            _set_cell_border(cell)
            p = cell.paragraphs[0]
            r = p.add_run(value)
            _set_run_font(r, size=9, bold=True if cell is not d else False, color=INK if cell is not a else ORANGE)
    doc.add_paragraph()
    p = doc.add_paragraph()
    r = p.add_run(c.get("core_rotation_note", "7 days = one personalized core week. 14/30-day products use the same reviewed core with the approved rotation and swaps shown above."))
    _set_run_font(r, size=8.8, color=GRAPHITE)
    fasting_dates = [str(row.get("date")) for row in rotation if row.get("core_source") == "FASTING"]
    if fasting_dates:
        p2 = doc.add_paragraph()
        label = "የወቅታዊ ጾም መዋቅር የሚጠቀሙ ቀናት: " if language == "AM" else "Dates using the seasonal fasting core: "
        _set_run_font(p2.add_run(label + ", ".join(fasting_dates)), size=8.5, bold=True, color=ORANGE)
    doc.add_page_break()


def _days(doc: Document, plan: dict[str, Any], language: str, is_client_delivery: bool = False) -> None:
    c = copy_for(language)
    rows = list(plan.get("core_week") or [])
    fasting_rows = list(plan.get("fasting_core_week") or [])
    day_prefix = c.get("day_prefix", "DAY")
    for day in rows:
        _orange_kicker(doc, f"{day_prefix} {int(day.get('day_index', 0)) + 1:02d}  ·  {day.get('date', '')}")
        p = doc.add_paragraph(style="Heading 1")
        r = p.add_run(day_label(str(day.get("day_name") or "Day"), language))
        _set_run_font(r, size=20, bold=True, color=INK)
        if day.get("fasting"):
            rr = p.add_run("   " + c["fasting_day"])
            _set_run_font(rr, size=8.5, bold=True, color=ORANGE)
        totals = day.get("totals") or {}
        p2 = doc.add_paragraph()
        if language == "AM":
            macro_text = (
                f"{rounded(totals.get('kcal'))} ካሎሪ   |   "
                f"ፕሮቲን {rounded(totals.get('protein'))} ግ   "
                f"ካርቦሃይድሬት {rounded(totals.get('carbs'))} ግ   "
                f"ቅባት {rounded(totals.get('fat'))} ግ"
            )
        else:
            macro_text = (
                f"{rounded(totals.get('kcal'))} kcal   |   "
                f"P {rounded(totals.get('protein'))} g   "
                f"C {rounded(totals.get('carbs'))} g   "
                f"F {rounded(totals.get('fat'))} g"
            )
        r2 = p2.add_run(macro_text)
        _set_run_font(r2, size=8.8, color=GRAPHITE)
        for meal in day.get("meals") or []:
            _meal_card(doc, meal, language)
        if not is_client_delivery:
            warnings = day.get("warnings") or []
            if warnings:
                p3 = doc.add_paragraph()
                localized = [local_warning(str(x), language) for x in warnings[:2]]
                rr = p3.add_run(c["warning"] + ": " + " | ".join(localized))
                _set_run_font(rr, size=7.8, color=ORANGE)
        doc.add_page_break()

    if fasting_rows:
        _section_title(doc, c["fasting_core"], "03F")
        note = doc.add_paragraph()
        _set_run_font(note.add_run(c["fasting_core_note"]), size=8.8, color=GRAPHITE)
        for day in fasting_rows:
            _orange_kicker(doc, f"{day_prefix} {int(day.get('day_index', 0)) + 1:02d}  ·  {day.get('date', '')}")
            p = doc.add_paragraph(style="Heading 1")
            _set_run_font(p.add_run(day_label(str(day.get("day_name") or "Day"), language)), size=20, bold=True, color=INK)
            _set_run_font(p.add_run("   " + c["fasting_day"]), size=8.5, bold=True, color=ORANGE)
            totals = day.get("totals") or {}
            p2 = doc.add_paragraph()
            if language == "AM":
                macro_text = (
                    f"{rounded(totals.get('kcal'))} ካሎሪ   |   "
                    f"ፕሮቲን {rounded(totals.get('protein'))} ግ   "
                    f"ካርቦሃይድሬት {rounded(totals.get('carbs'))} ግ   "
                    f"ቅባት {rounded(totals.get('fat'))} ግ"
                )
            else:
                macro_text = (
                    f"{rounded(totals.get('kcal'))} kcal   |   "
                    f"P {rounded(totals.get('protein'))} g   "
                    f"C {rounded(totals.get('carbs'))} g   "
                    f"F {rounded(totals.get('fat'))} g"
                )
            _set_run_font(p2.add_run(macro_text), size=8.8, color=GRAPHITE)
            for meal in day.get("meals") or []:
                _meal_card(doc, meal, language)
            doc.add_page_break()


def _grocery(doc: Document, plan: dict[str, Any], language: str) -> None:
    c = copy_for(language)
    _section_title(doc, c["grocery"], "04")
    p = doc.add_paragraph()
    r = p.add_run(c["grocery_intro"])
    _set_run_font(r, size=8.8, color=GRAPHITE)
    rows = plan.get("grocery") or []
    table = doc.add_table(rows=1, cols=4)
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    headers = [c.get("item", "Item"), c.get("category", "Category"), c["planned"], c["buy"]]
    g_lbl = c.get("g_unit", "g")
    for i, text in enumerate(headers):
        cell = table.rows[0].cells[i]
        _shade_cell(cell, ORANGE)
        p = cell.paragraphs[0]
        rr = p.add_run(text)
        _set_run_font(rr, size=8, bold=True, color="#FFFFFF")
    for row in rows:
        cells = table.add_row().cells
        fid = str(row.get("food_id") or "")
        buy_item_l = str(row.get("buy_item") or "").lower()
        if fid == "A012" or "egg white" in buy_item_l or "የእንቁላል ነጭ" in str(row.get("buy_item") or ""):
            pg = float(row.get("planned_grams") or 0)
            ew_cnt = max(1, math.ceil(pg / 33.0))
            p_val = f"{ew_cnt} የእንቁላል ነጭ ({round(pg)} ግ)" if language == "AM" else f"{ew_cnt} large egg whites ({round(pg)} g)"
            b_val = f"~{ew_cnt} ትልቅ እንቁላል (ነጩ ብቻ)" if language == "AM" else f"~{ew_cnt} large eggs (whites used)"
        elif fid == "A011" or ("egg" in buy_item_l and "white" not in buy_item_l):
            egg_cnt = max(1, int(round(float(row.get("planned_grams") or 0) / 50.0)))
            buy_cnt = max(egg_cnt, int(round(float(row.get("buy_weight_g") or 0) / 50.0)))
            p_val = str(row.get("planned_display") or (f"{egg_cnt} ፍሬ" if language == "AM" else f"{egg_cnt} eggs"))
            b_val = str(row.get("buy_display") or (f"{buy_cnt} ፍሬ" if language == "AM" else f"{buy_cnt} eggs"))
        elif fid == "A007":
            p_val = f"{rounded(row.get('planned_grams'))} {g_lbl} ({'የበሰለ' if language == 'AM' else 'cooked'})"
            b_val = local_purchase_quantity(str(row.get("purchase_quantity") or ""), language)
        else:
            p_val = f"{rounded(row.get('planned_grams'))} {g_lbl}"
            b_val = local_purchase_quantity(str(row.get("purchase_quantity") or ""), language)
        item_name = local_food_name(fid, str(row.get("buy_item") or ""), language)
        raw_qty = str(row.get("purchase_quantity") or "")
        if "dry" in raw_qty.lower() or "ጥሬ" in raw_qty:
            if "(Dry)" in item_name:
                item_name = item_name.replace("(Dry)", "(Cooked)")
            elif "(ጥሬ)" in item_name:
                item_name = item_name.replace("(ጥሬ)", "(የበሰለ)")

        cat_name = local_category_name(str(row.get("category") or ""), language)
        if "plant" in cat_name.lower() and "milk" in cat_name.lower():
            cat_name = "Plant-based milk" if language != "AM" else "የዕፅዋት ወተት"
        elif "soy" in cat_name.lower() or "say" in cat_name.lower():
            cat_name = "Plant protein & soy" if language != "AM" else "የጾም ውጤቶች"

        values = [
            item_name,
            cat_name,
            p_val,
            b_val,
        ]
        for i, (cell, value) in enumerate(zip(cells, values)):
            _shade_cell(cell, PAPER if len(table.rows) % 2 else IVORY)
            _set_cell_border(cell)
            p = cell.paragraphs[0]
            rr = p.add_run(value)
            _set_run_font(rr, size=7.6 if i == 0 else 7.2, bold=i == 0, color=INK if i == 0 else GRAPHITE)
    doc.add_page_break()
    fasting_rows = plan.get("fasting_grocery") or []
    if fasting_rows:
        _section_title(doc, c["fasting_grocery"], "04F")
        fasting_table = doc.add_table(rows=1, cols=3)
        fasting_table.style = "Table Grid"
        for i, text in enumerate((c.get("item", "Item"), c["planned"], c["buy"])):
            cell = fasting_table.rows[0].cells[i]
            _shade_cell(cell, ORANGE)
            _set_run_font(cell.paragraphs[0].add_run(text), size=8, bold=True, color="#FFFFFF")
        for row in fasting_rows:
            cells = fasting_table.add_row().cells
            values = (
                local_food_name(str(row.get("food_id") or ""), str(row.get("buy_item") or ""), language),
                f"{rounded(row.get('planned_grams'))} {g_lbl}",
                local_purchase_quantity(str(row.get("purchase_quantity") or ""), language),
            )
            for i, (cell, value) in enumerate(zip(cells, values)):
                _set_cell_border(cell)
                _set_run_font(cell.paragraphs[0].add_run(value), size=7.5, bold=i == 0, color=INK)
        doc.add_page_break()


def _guides(doc: Document, context: DocumentContext) -> None:
    c = copy_for(context.normalized_language)
    _section_title(doc, c["portion_hydration"], "05")
    p = doc.add_paragraph(style="Heading 2")
    r = p.add_run(c["hydration"])
    _set_run_font(r, size=13, bold=True, color=INK)
    if context.hydration_target_l:
        low_l = max(2.2, round(float(context.hydration_target_l) - 0.7, 1))
        p2 = doc.add_paragraph()
        rr = p2.add_run(f"{low_l:.1f}–{context.hydration_target_l:.1f} {c.get('l_day', 'L / day')}")
        _set_run_font(rr, size=22, bold=True, color=ORANGE)
    p3 = doc.add_paragraph()
    rr3 = p3.add_run(c["hydration_general"])
    _set_run_font(rr3, size=9, color=GRAPHITE)
    doc.add_paragraph()
    p4 = doc.add_paragraph(style="Heading 2")
    rr4 = p4.add_run(c["exact"] + " + " + c["familiar"])
    _set_run_font(rr4, size=13, bold=True, color=INK)
    p5 = doc.add_paragraph()
    rr5 = p5.add_run(c["portion_note"])
    _set_run_font(rr5, size=9, color=GRAPHITE)
    doc.add_paragraph()
    p6 = doc.add_paragraph(style="Heading 2")
    rr6 = p6.add_run(c["coach_note"])
    _set_run_font(rr6, size=13, bold=True, color=ORANGE)
    p7 = doc.add_paragraph()
    rr7 = p7.add_run(c["coach_text"])
    _set_run_font(rr7, size=10, color=INK)
    doc.add_page_break()



def _review(doc: Document, plan: dict[str, Any], context: DocumentContext) -> None:
    c = copy_for(context.normalized_language)
    _section_title(doc, c["review"], "06")
    p = doc.add_paragraph()
    r = p.add_run(c["review_required"])
    _set_run_font(r, size=10, bold=True, color=ORANGE)
    values = [
        (c["plan_id"], context.plan_public_id),
        (c["version"], f"V{context.version_number}"),
        (c["status"], context.status),
        (c["engine"], str(plan.get("engine_version") or "-")),
        (c["dataset"], str(plan.get("dataset_version") or "-")),
    ]
    if context.approved_by:
        values.append((c["approved_by"], context.approved_by))
    if context.approved_at:
        values.append((c["approved_at"], context.approved_at))
    table = doc.add_table(rows=len(values), cols=2)
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    for i, (label, value) in enumerate(values):
        a, b = table.rows[i].cells
        _shade_cell(a, ORANGE_SOFT)
        _shade_cell(b, PAPER)
        _set_cell_border(a)
        _set_cell_border(b)
        ra = a.paragraphs[0].add_run(label)
        _set_run_font(ra, size=8.2, bold=True, color=ORANGE)
        rb = b.paragraphs[0].add_run(value)
        _set_run_font(rb, size=8.2, color=INK)
    warnings = review_warning_lines(plan, language=context.normalized_language)
    if warnings:
        doc.add_paragraph()
        p2 = doc.add_paragraph()
        rr = p2.add_run(c["warning"])
        _set_run_font(rr, size=9, bold=True, color=ORANGE)
        for warning in warnings:
            p3 = doc.add_paragraph(style=None)
            rr3 = p3.add_run("• " + warning)
            _set_run_font(rr3, size=8.3, color=GRAPHITE)


def render_docx(
    plan: dict[str, Any],
    context: DocumentContext,
    output_path: str | Path,
    *,
    is_client_delivery: bool = False,
) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()
    _style_document(doc)
    # Ensure the first section uses compact A4-like margins; default is A4 under most LO/Word installs.
    _cover(doc, plan, context)
    _plan_glance(doc, plan, context)
    _how_to_use(doc, context.normalized_language)
    _rotation(doc, plan, context.normalized_language)
    _days(doc, plan, context.normalized_language, is_client_delivery=is_client_delivery)
    _grocery(doc, plan, context.normalized_language)
    _guides(doc, context)
    doc.save(path)
    return path
