-- Migration 0013: Track Payment Group message IDs for 2-hour pending reminders
-- (Uses 0013 because 0012 was previously used in Neon DB by restore_normal_meal_plan_pricing.)

ALTER TABLE payments
    ADD COLUMN IF NOT EXISTS group_chat_id BIGINT,
    ADD COLUMN IF NOT EXISTS group_msg_id BIGINT,
    ADD COLUMN IF NOT EXISTS reminded_2h_at TIMESTAMPTZ;

ALTER TABLE club_payments
    ADD COLUMN IF NOT EXISTS group_chat_id BIGINT,
    ADD COLUMN IF NOT EXISTS group_msg_id BIGINT,
    ADD COLUMN IF NOT EXISTS reminded_2h_at TIMESTAMPTZ;

ALTER TABLE meal_payments
    ADD COLUMN IF NOT EXISTS group_chat_id BIGINT,
    ADD COLUMN IF NOT EXISTS group_msg_id BIGINT,
    ADD COLUMN IF NOT EXISTS reminded_2h_at TIMESTAMPTZ;
