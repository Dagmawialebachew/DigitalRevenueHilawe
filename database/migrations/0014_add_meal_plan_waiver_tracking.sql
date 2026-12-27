-- Migration 0014: Track Meal Plan Waiver & Acknowledgment acceptance on intakes & orders

ALTER TABLE meal_intakes
    ADD COLUMN IF NOT EXISTS waiver_accepted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS waiver_version TEXT,
    ADD COLUMN IF NOT EXISTS waiver_language TEXT;

ALTER TABLE meal_orders
    ADD COLUMN IF NOT EXISTS waiver_accepted_at TIMESTAMPTZ,
    ADD COLUMN IF NOT EXISTS waiver_version TEXT,
    ADD COLUMN IF NOT EXISTS waiver_language TEXT;
