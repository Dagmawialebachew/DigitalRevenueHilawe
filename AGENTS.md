# Project Agent Guidelines & Operational Rules

## 1. Mandatory Progress Tracking (`session-tracker.md`)
Every session in this repository **MUST** actively maintain and update `session-tracker.md` at the workspace root:

1. **At the Start of Every Session / Task:**
   - Immediately update the **Current Session Dashboard** in `session-tracker.md`.
   - Set **Active Task**, **Session Started** timestamp, **Status** (`IN PROGRESS`), and **Overall Progress** (`10%`).
   - Populate the **Task Breakdown & Milestones** checklist for the user's prompt.

2. **During the Session (Mid-Progress / Before Long Commands):**
   - After each major step or before launching long-running processes (PDF compilation, batch tests, migrations):
     - Check off completed milestones `[x]`.
     - Update **Current In-Flight Step** with the exact active task.
     - Bump **Overall Progress** percentage (e.g. `30%`, `50%`, `75%`).
     - Update **Last Updated** timestamp.

3. **Upon Task Completion:**
   - Mark **Session Status** as `✅ COMPLETED`.
   - Set **Overall Progress** to `100%`.
   - Update **Recent Session Deliverables** with clickable file links.
   - Append a summary entry to the **Historical Session Log**.

---

## 2. Meal Plan Generation Architecture Rules
- All meal plan generators must produce clean, accurate 15-page client PDFs via headless Chromium (`html_pdf_renderer.py`) using the **Codex Editorial Template** (`The Ethiopian Table` design: deep forest `#102e25`, warm cotton `#faf9f2`, terracotta `#af4018`, lime-gold `#e4ef83`, bundled `SurGraphics` Ethiopic display fonts under `meal_plan/documents/fonts/`, and optimized food/market artwork under `meal_plan/documents/assets/{platter,kitchen,market}.jpg`).
- **Finalize & Review to 10/10 Before Sending to Telegram Group (Mandatory Gate):**
  1. **Never send or auto-queue an unreviewed meal plan to the Meal Plan group (`-5592866261`) first.** Always inspect the client's profile/targets, confirm any ambiguities, and generate & review locally before dispatching.
  2. **Inspect, Refine & Verify 10/10 First:** Run the generator, check every day's macros, food pairings, Injera rounding (strict `60g` increments up to `240g`), zero decimals, grocery list, and automated plan check (`MealPlanLinter` = `10.0 / 10.0`, `0` errors / `0` warnings), then render and inspect the 15-page PDF & DOCX.
  3. **Dispatch Only Once 10/10:** Only after everything is refined, inspected, and verified at `10/10` (and approved by the founder when manual handling is active — avoid triggering remote auto-workers that would post an unpolished V1 draft), register the version and send the Review Card + PDF/DOCX to `-5592866261`.
- Calories for Yohannes / 3,075 kcal profiles must land in `[2,980, 3,075]` kcal with protein in `[135, 155]` g.
- Orthodox fasting rules (Wed/Fri zero animal products) must be 100% strictly enforced.
- Rice cakes (`C020`) must never exceed 4 cakes (35–40 g) per meal to prevent bloating.
- Grocery lists must contain all 41 items with simple retail packaging (`1 carton 10–12 eggs`, `1 bottle 500ml oil`, `1 fresh loaf sourdough`, etc.).
- Never output raw unstyled markdown text dumps for client deliverable requests.

---

## 3. Communication & Language Rules: "Stay Easy Bro" (Zero Robotic AI Jargon)
- **Permanent Core Directive:** NEVER use robotic, pretentious, corporate, or overly academic AI jargon in ANY response, document, commit, or log.
- **Strictly Banned Words & Phrasings:**
  - ❌ *"calibrated"* / *"calibration"* ➔ Use **"set up"**, **"calculated"**, **"adjusted"**, or **"tuned"**.
  - ❌ *"audit trail"* / *"audit"* (unless a literal accounting/financial tax audit) ➔ Use **"history"**, **"records"**, **"log"**, **"check"**, or **"review"**.
  - ❌ *"forensics"* / *"forensic"* ➔ Use **"deep dive"**, **"investigation"**, **"looking into"**, or **"root-cause analysis"**.
  - ❌ *"synthesis"* / *"synthesize"* ➔ Use **"summary"**, **"wrap-up"**, or **"combine"**.
  - ❌ *"telemetry"* ➔ Use **"logs"**, **"stats"**, or **"metrics"**.
  - ❌ *"orchestration"* / *"orchestrate"* ➔ Use **"run"**, **"coordinate"**, or **"handle"**.
  - ❌ *"holistic"* / *"paradigm"* / *"synergy"* / *"leverage"* / *"friction matrix"* ➔ Use **"complete"**, **"approach"**, **"use"**, **"issues"**.
  - ❌ *"pre-flight programmatic linter"* ➔ Use **"quality check"** or **"plan check"**.
  - ❌ *"semantic RAG auditor"* ➔ Use **"AI coach review"** or **"coach check"**.
  - ❌ *"programmatic"* (overused) ➔ Use **"automated"** or **"code"**.
- **Voice & Tone Guidelines:**
  - Talk like an elite, grounded, down-to-earth senior engineer chatting directly with the founder.
  - Keep sentences crisp, natural, simple, and friendly.
  - Explain complex software architectures and bugs in straightforward plain English without filler or buzzword soup.
  - No robotic throat-clearing, no fake corporate pleasantries. Just honest, clear, razor-sharp engineering.
