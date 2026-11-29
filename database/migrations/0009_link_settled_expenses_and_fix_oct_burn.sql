-- Migration 0009: Link settled expenses to their settlement payout and fix October burn timestamps
-- Fixes October expenses (#53 and #54, totaling 18,936 ETB) that were logged on
-- 2026-11-01 10:26/10:27 UTC after the backdated 2026-11-01 00:00:00 UTC cutoff of payout #56.

ALTER TABLE payout_history
ADD COLUMN IF NOT EXISTS settled_by_payout_id INTEGER REFERENCES payout_history(id) ON DELETE SET NULL;

CREATE INDEX IF NOT EXISTS idx_payout_history_unsettled_expenses
    ON payout_history (entry_type, payout_date)
    WHERE entry_type = 'expense_only' AND settled_by_payout_id IS NULL;

-- Move October's two already-settled expense rows (#53 and #54) into October
-- right before payout #56 (2026-11-01 00:00:00+00) so November burn starts at 0.
UPDATE payout_history
SET payout_date = '2026-10-31T23:58:00+00:00'::timestamptz
WHERE id = 53
  AND entry_type = 'expense_only'
  AND operational_deductions = 13750.00
  AND payout_date > '2026-11-01T00:00:00+00:00'::timestamptz;

UPDATE payout_history
SET payout_date = '2026-10-31T23:59:00+00:00'::timestamptz
WHERE id = 54
  AND entry_type = 'expense_only'
  AND operational_deductions = 5186.00
  AND payout_date > '2026-11-01T00:00:00+00:00'::timestamptz;

-- Backfill settled_by_payout_id for all historical expenses already covered by a payout.
UPDATE payout_history AS e
SET settled_by_payout_id = (
    SELECT p.id
    FROM payout_history AS p
    WHERE p.entry_type = 'payout'
      AND p.payout_date >= e.payout_date
    ORDER BY p.payout_date ASC, p.id ASC
    LIMIT 1
)
WHERE e.entry_type = 'expense_only'
  AND e.settled_by_payout_id IS NULL;
