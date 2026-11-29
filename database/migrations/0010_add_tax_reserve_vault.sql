-- Migration 0010: Add Income Tax Reserve Vault columns to payout_history
-- Tracks per-stream 15% tax holds on payouts and actual tax remittances ('tax_payment')
-- without altering historical pre-November payouts (which default to 0).

ALTER TABLE payout_history
ADD COLUMN IF NOT EXISTS tax_rate NUMERIC(6, 4) DEFAULT 0,
ADD COLUMN IF NOT EXISTS tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS tax_paid NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS products_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS club_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS meal_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS coach_tax_share NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS dagmawi_tax_share NUMERIC(12, 2) DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_payout_history_tax_entries
    ON payout_history (entry_type, payout_date DESC);
