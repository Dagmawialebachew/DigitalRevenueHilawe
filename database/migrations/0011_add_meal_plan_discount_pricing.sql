-- Migration 0011: Store before-discount prices & apply ~27% Meal Plan Discount
-- Preserves original_amount and discount_pct right in meal_pricing so the UI
-- can display crossed-out pre-discount prices dynamically from PostgreSQL.

ALTER TABLE meal_pricing
    ADD COLUMN IF NOT EXISTS original_amount NUMERIC(12,2) CHECK (original_amount IS NULL OR original_amount >= 0);

ALTER TABLE meal_pricing
    ADD COLUMN IF NOT EXISTS discount_pct INTEGER NOT NULL DEFAULT 0 CHECK (discount_pct >= 0 AND discount_pct <= 95);

UPDATE meal_pricing
SET is_active = FALSE, effective_to = NOW()
WHERE is_active = TRUE;

INSERT INTO meal_pricing (region, duration_days, service_type, currency, amount, original_amount, discount_pct, label) VALUES
  -- Ethiopia (ETB) — ~27% OFF (14-Day at 3,499 ETB / 13% OFF)
  ('ETHIOPIA', 7, 'PLAN', 'ETB', 2200.00, 3000.00, 27, 'Ethiopia 7-Day Plan (27% Off)'),
  ('ETHIOPIA', 14, 'PLAN', 'ETB', 3499.00, 4000.00, 13, 'Ethiopia 14-Day Plan (13% Off)'),
  ('ETHIOPIA', 30, 'PLAN', 'ETB', 4750.00, 6500.00, 27, 'Ethiopia 30-Day Plan (27% Off)'),
  ('ETHIOPIA', 30, 'FOLLOW_UP', 'ETB', 5840.00, 8000.00, 27, 'Ethiopia 30-Day Follow-Up (27% Off)'),

  -- United States (USD) — ~27% OFF
  ('UNITED_STATES', 7, 'PLAN', 'USD', 14.00, 19.00, 27, 'United States 7-Day Plan (27% Off)'),
  ('UNITED_STATES', 14, 'PLAN', 'USD', 21.00, 29.00, 27, 'United States 14-Day Plan (27% Off)'),
  ('UNITED_STATES', 30, 'PLAN', 'USD', 36.00, 49.00, 27, 'United States 30-Day Plan (27% Off)'),
  ('UNITED_STATES', 30, 'FOLLOW_UP', 'USD', 58.00, 79.00, 27, 'United States 30-Day Follow-Up (27% Off)'),

  -- Europe (USD) — ~27% OFF
  ('EUROPE', 7, 'PLAN', 'USD', 14.00, 19.00, 27, 'Europe 7-Day Plan (27% Off)'),
  ('EUROPE', 14, 'PLAN', 'USD', 21.00, 29.00, 27, 'Europe 14-Day Plan (27% Off)'),
  ('EUROPE', 30, 'PLAN', 'USD', 36.00, 49.00, 27, 'Europe 30-Day Plan (27% Off)'),
  ('EUROPE', 30, 'FOLLOW_UP', 'USD', 58.00, 79.00, 27, 'Europe 30-Day Follow-Up (27% Off)'),

  -- UAE (USD) — ~27% OFF
  ('UAE', 7, 'PLAN', 'USD', 14.00, 19.00, 27, 'UAE 7-Day Plan (27% Off)'),
  ('UAE', 14, 'PLAN', 'USD', 21.00, 29.00, 27, 'UAE 14-Day Plan (27% Off)'),
  ('UAE', 30, 'PLAN', 'USD', 36.00, 49.00, 27, 'UAE 30-Day Plan (27% Off)'),
  ('UAE', 30, 'FOLLOW_UP', 'USD', 58.00, 79.00, 27, 'UAE 30-Day Follow-Up (27% Off)');
