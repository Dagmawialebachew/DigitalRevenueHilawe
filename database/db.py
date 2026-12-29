# db.py
import asyncio
import asyncpg
import json
import logging
import os
import re
from typing import Optional, Any, Dict, List
from asyncpg import Pool


def _encode_json(value: Any) -> str:
    """Support both existing pre-serialized writes and native Python values."""
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


async def _init_connection(conn) -> None:
    # asyncpg returns json/jsonb as strings by default. The application-level
    # repository contract uses Python dict/list values throughout.
    for type_name in ("json", "jsonb"):
        await conn.set_type_codec(
            type_name,
            schema="pg_catalog",
            encoder=_encode_json,
            decoder=json.loads,
            format="text",
        )

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    telegram_id BIGINT PRIMARY KEY,
    full_name TEXT,
    username TEXT,
    language VARCHAR(2) DEFAULT 'EN',
    gender VARCHAR(10),
    level VARCHAR(20),
    frequency INTEGER,
    onboarding_completed BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS products (
    id SERIAL PRIMARY KEY,
    title TEXT NOT NULL,
    language VARCHAR(2) NOT NULL,
    gender VARCHAR(10) NOT NULL,
    level VARCHAR(20) NOT NULL,
    frequency INTEGER NOT NULL,
    price DECIMAL(10, 2) NOT NULL,
    telegram_file_id TEXT NOT NULL,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
-- Product Sales payment only
CREATE TABLE IF NOT EXISTS payments (
    id SERIAL PRIMARY KEY,
    user_id BIGINT REFERENCES users(telegram_id),
    product_id INTEGER REFERENCES products(id),
    amount DECIMAL(10, 2),
    proof_file_id TEXT,
    status VARCHAR(20) DEFAULT 'pending', -- pending, approved, rejected
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Anti-Replay Shield: Ensure proof_file_id cannot be reused across active/approved transactions
CREATE UNIQUE INDEX IF NOT EXISTS idx_payments_proof_file_id_active
ON payments (proof_file_id)
WHERE proof_file_id IS NOT NULL AND proof_file_id != '' AND status IN ('approved', 'pending');

CREATE UNIQUE INDEX IF NOT EXISTS idx_club_payments_proof_file_id_active
ON club_payments (proof_file_id)
WHERE proof_file_id IS NOT NULL AND proof_file_id != '' AND status IN ('approved', 'pending');


-- Add per-user deal fields and broadcasts table
ALTER TABLE users
  ADD COLUMN IF NOT EXISTS deal_expires_at TIMESTAMP WITH TIME ZONE,
  ADD COLUMN IF NOT EXISTS deal_price DECIMAL(10,2);

CREATE TABLE IF NOT EXISTS broadcasts (
  id SERIAL PRIMARY KEY,
  name TEXT,
  target_filter TEXT,
  language VARCHAR(2),
  started_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
  expires_at TIMESTAMP WITH TIME ZONE,
  total_target INTEGER DEFAULT 0,
  sent_count INTEGER DEFAULT 0,
  failed_count INTEGER DEFAULT 0,
  admin_id BIGINT,
  cancelled BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Optional index for quick lookup of active deals
CREATE INDEX IF NOT EXISTS idx_users_deal_expires ON users (deal_expires_at) WHERE deal_expires_at IS NOT NULL;


-- Optimization Indexes
CREATE INDEX IF NOT EXISTS idx_products_filter ON products (language, gender, level, frequency) WHERE is_active = TRUE;
CREATE INDEX IF NOT EXISTS idx_users_tid ON users (telegram_id);
CREATE INDEX IF NOT EXISTS idx_payments_status ON payments (status);
ALTER TABLE users ADD COLUMN IF NOT EXISTS goal TEXT;
ALTER TABLE users ADD COLUMN IF NOT EXISTS obstacle TEXT;

ALTER TABLE payments 
ADD COLUMN IF NOT EXISTS approved_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE users ADD COLUMN IF NOT EXISTS last_pitch_at TIMESTAMP;
ALTER TABLE users ADD COLUMN IF NOT EXISTS reminded BOOLEAN DEFAULT FALSE;
ALTER TABLE users ADD COLUMN IF NOT EXISTS has_paid BOOLEAN DEFAULT FALSE;


-- Track the message we sent so we can edit it later
ALTER TABLE users ADD COLUMN IF NOT EXISTS last_broadcast_msg_id BIGINT;

-- Store the product ID directly on the user for faster background processing
ALTER TABLE users ADD COLUMN IF NOT EXISTS matched_product_id INTEGER REFERENCES products(id);


-- Backfill existing approved rows with created_at
UPDATE payments 
SET approved_at = created_at 
WHERE status = 'approved' AND approved_at IS NULL;

-- Testimonial new sql migrations
CREATE TABLE IF NOT EXISTS testimonial_questions (
    id SERIAL PRIMARY KEY,
    slug VARCHAR(50) UNIQUE NOT NULL, -- e.g., 'overall_satisfaction'
    question_en TEXT NOT NULL,
    question_am TEXT NOT NULL,
    input_type VARCHAR(20) DEFAULT 'rating', -- 'rating', 'emoji', 'text'
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);


CREATE TABLE IF NOT EXISTS user_testimonials (
    id SERIAL PRIMARY KEY,
    user_id BIGINT REFERENCES users(telegram_id) ON DELETE CASCADE,
    question_id INTEGER REFERENCES testimonial_questions(id),
    rating_value INTEGER, -- Store 1-5 stars or emoji index
    feedback_text TEXT,   -- Store the "Why" or "Transformation story"
    is_approved BOOLEAN DEFAULT FALSE, -- Admin toggle for API/Publicity
    status VARCHAR(20) DEFAULT 'pending', -- 'pending', 'approved', 'rejected'
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    
    -- Constraint: One answer per user per question
    CONSTRAINT unique_user_question UNIQUE (user_id, question_id)
);

CREATE TABLE IF NOT EXISTS testimonial_logs (
    question_id INTEGER,
    sent_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS price_survey_results (
    user_id BIGINT PRIMARY KEY,
    selected_price INT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS club_survey_results (
    user_id BIGINT PRIMARY KEY REFERENCES users(telegram_id),
    will_join BOOLEAN NOT NULL,
    reason_if_no TEXT,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);
ALTER TABLE club_survey_results ALTER COLUMN reason_if_no DROP NOT NULL;

-- Track every distribution made to Coach and Dagmawi
CREATE TABLE IF NOT EXISTS payout_history (
    id SERIAL PRIMARY KEY,
    gross_revenue DECIMAL(12, 2) NOT NULL,
    operational_deductions DECIMAL(12, 2) DEFAULT 0,
    net_profit DECIMAL(12, 2) NOT NULL,
    coach_share DECIMAL(12, 2) NOT NULL,
    dagmawi_share DECIMAL(12, 2) NOT NULL,
    tier_applied INTEGER DEFAULT 1,
    cumulative_profit_at_time DECIMAL(12, 2), -- To track the 500k milestone
    payout_date TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Simple table to store the last time a payout was "confirmed"
CREATE TABLE IF NOT EXISTS system_metadata (
    key TEXT PRIMARY KEY,
    value_timestamp TIMESTAMP WITH TIME ZONE,
    value_numeric DECIMAL(12, 2)
);

ALTER TABLE payout_history 
ADD COLUMN IF NOT EXISTS expense_note TEXT,
ADD COLUMN IF NOT EXISTS entry_type TEXT DEFAULT 'payout',
ADD COLUMN IF NOT EXISTS products_gross NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS club_gross NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS club_stage VARCHAR(50) DEFAULT 'initial_60_40',
ADD COLUMN IF NOT EXISTS club_cumulative_at_payout NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS meal_plan_gross NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS meal_plan_stage VARCHAR(50) DEFAULT 'initial_40_60',
ADD COLUMN IF NOT EXISTS meal_plan_cumulative_at_payout NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS infra_deductions NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS production_deductions NUMERIC DEFAULT 0,
ADD COLUMN IF NOT EXISTS settled_by_payout_id INTEGER,
ADD COLUMN IF NOT EXISTS tax_rate NUMERIC(6, 4) DEFAULT 0,
ADD COLUMN IF NOT EXISTS tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS tax_paid NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS products_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS club_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS meal_tax_withheld NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS coach_tax_share NUMERIC(12, 2) DEFAULT 0,
ADD COLUMN IF NOT EXISTS dagmawi_tax_share NUMERIC(12, 2) DEFAULT 0;


-- Table 1: Detailed ledger of club-specific billing transactions
ALTER TABLE payments
ADD COLUMN IF NOT EXISTS group_chat_id BIGINT,
ADD COLUMN IF NOT EXISTS group_msg_id BIGINT,
ADD COLUMN IF NOT EXISTS reminded_2h_at TIMESTAMPTZ;

CREATE TABLE IF NOT EXISTS club_payments (
    id SERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL,
    amount DECIMAL(10, 2) NOT NULL DEFAULT 299.00,
    proof_file_id TEXT NOT NULL,
    status VARCHAR(20) DEFAULT 'pending', -- pending, approved, rejected
    processed_by TEXT,
    processed_at TIMESTAMP WITH TIME ZONE,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);

-- Table 2: The absolute state engine determining current community authorization
CREATE TABLE IF NOT EXISTS club_subscriptions (
    user_id BIGINT PRIMARY KEY,
    is_active BOOLEAN DEFAULT FALSE,
    expires_at TIMESTAMP WITH TIME ZONE,
    auto_renew_reminded BOOLEAN DEFAULT FALSE,
    last_payment_id INTEGER REFERENCES club_payments(id) ON DELETE SET NULL,
    updated_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
);



CREATE TABLE IF NOT EXISTS club_checkins (
    id SERIAL PRIMARY KEY,
    user_id BIGINT NOT NULL REFERENCES users(telegram_id),
    checkin_date DATE NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT unique_daily_checkin UNIQUE (user_id, checkin_date)
);

CREATE INDEX IF NOT EXISTS idx_checkins_date ON club_checkins (checkin_date);
CREATE INDEX IF NOT EXISTS idx_checkins_user ON club_checkins (user_id);

-- Highly performant indexing for admin panels and background validation cron-jobs
CREATE INDEX IF NOT EXISTS idx_club_payments_status ON club_payments (status);
CREATE INDEX IF NOT EXISTS idx_club_subs_expiry ON club_subscriptions (expires_at) WHERE is_active = TRUE;
-- CREATE INDEX IF NOT EXISTS idx_club_survey_vote ON club_survey(vote, voted_yes);

-- New Club Renewal Updates

ALTER TABLE club_payments
ADD COLUMN IF NOT EXISTS payment_type VARCHAR(20) DEFAULT 'new';

ALTER TABLE club_payments
ADD COLUMN IF NOT EXISTS previous_expiry TIMESTAMP WITH TIME ZONE;

ALTER TABLE club_payments
ADD COLUMN IF NOT EXISTS resulting_expiry TIMESTAMP WITH TIME ZONE;

ALTER TABLE club_subscriptions
ADD COLUMN IF NOT EXISTS renewal_warning_sent_at TIMESTAMP WITH TIME ZONE;

ALTER TABLE club_subscriptions
ADD COLUMN IF NOT EXISTS expired_notice_sent_at TIMESTAMP WITH TIME ZONE;

CREATE INDEX IF NOT EXISTS idx_club_payments_type
ON club_payments(payment_type);

CREATE INDEX IF NOT EXISTS idx_club_subscriptions_renewal
ON club_subscriptions(is_active, expires_at);

ALTER TABLE users
ADD COLUMN IF NOT EXISTS claimed_new_year_2019 BOOLEAN DEFAULT FALSE;

"""

def _normalize_neon_dsn(dsn: str) -> str:
    """Normalize Neon PostgreSQL DSN for connection pooling resilience under traffic bursts."""
    if not dsn or "@" not in dsn:
        return dsn
    if os.getenv("DISABLE_NEON_AUTO_POOLER", "").lower() in ("1", "true"):
        return dsn
    match = re.search(r"@([^/:]+)(?::(\d+))?(/.*)", dsn)
    if match:
        host, port, rest = match.groups()
        if "neon.tech" in host and "-pooler" not in host:
            parts = host.split(".")
            if len(parts) > 1 and not parts[0].endswith("-pooler"):
                parts[0] = f"{parts[0]}-pooler"
                pooled_host = ".".join(parts)
                pooled_port = port or "6543"
                user_part = dsn[:match.start()]
                pooled_dsn = f"{user_part}@{pooled_host}:{pooled_port}{rest}"
                logging.info("Routing Neon PostgreSQL connection to connection pooler endpoint: %s:%s", pooled_host, pooled_port)
                return pooled_dsn
    return dsn


class Database:
    def __init__(self, dsn: str):
        self.dsn = _normalize_neon_dsn(dsn)
        self._pool: Optional[Pool] = None
        self._min_size = int(os.getenv("PG_POOL_MIN_SIZE", "2"))
        self._max_size = int(os.getenv("PG_POOL_MAX_SIZE", "20"))
        self._command_timeout = float(os.getenv("PG_COMMAND_TIMEOUT", "60.0"))

    async def connect(self):
        if not self._pool:
            attempts = 3
            for attempt in range(1, attempts + 1):
                try:
                    self._pool = await asyncpg.create_pool(
                        self.dsn,
                        min_size=self._min_size,
                        max_size=self._max_size,
                        command_timeout=self._command_timeout,
                        statement_cache_size=0,
                        max_inactive_connection_lifetime=300.0,
                        init=_init_connection,
                    )
                    logging.info(
                        "Connected to PostgreSQL (pool min=%d, max=%d, timeout=%.1fs)",
                        self._min_size,
                        self._max_size,
                        self._command_timeout,
                    )
                    break
                except Exception as exc:
                    if attempt == attempts:
                        logging.error("Failed to connect to PostgreSQL after %d attempts: %s", attempts, exc)
                        raise
                    logging.warning("PostgreSQL connection attempt %d/%d failed (%s), retrying in 2s...", attempt, attempts, exc)
                    await asyncio.sleep(2)

    async def setup(self):
        async with self._pool.acquire() as conn:
            await conn.execute(SCHEMA_SQL)
            
    async def fetch(self, query, *args):
        async with self._pool.acquire() as conn:
            return await conn.fetch(query, *args)

    async def fetchrow(self, query, *args):
        async with self._pool.acquire() as conn:
            return await conn.fetchrow(query, *args)

    async def execute(self, query, *args):
        async with self._pool.acquire() as conn:
            return await conn.execute(query, *args)

    async def fetchval(self, query, *args):
        async with self._pool.acquire() as conn:
            return await conn.fetchval(query, *args)

    async def get_user(self, telegram_id: int):
        return await self._pool.fetchrow("SELECT * FROM users WHERE telegram_id = $1", telegram_id)

    async def create_or_update_user(self, telegram_id, **kwargs):
        # Defensive bounds check: ensure VARCHAR(2) language column is never exceeded
        if "language" in kwargs and kwargs["language"]:
            kwargs["language"] = str(kwargs["language"])[:2].upper()

        keys = list(kwargs.keys())
        values = list(kwargs.values())
        
        update_stmt = ", ".join([f"{k} = EXCLUDED.{k}" for k in keys])
        columns = ", ".join(keys)
        placeholders = ", ".join([f"${i+2}" for i in range(len(keys))])
        
        query = f"""
            INSERT INTO users (telegram_id, {columns}) 
            VALUES ($1, {placeholders})
            ON CONFLICT (telegram_id) 
            DO UPDATE SET {update_stmt}
        """
        await self._pool.execute(query, telegram_id, *values)
    # --- PRODUCT LOGIC ---
    async def match_product(self, language: str, level: str, frequency: int):
        query = """
            SELECT * FROM products 
            WHERE language = $1 
            AND level = $2 
            AND frequency = $3
            AND is_active = TRUE
            LIMIT 1
        """
        return await self._pool.fetchrow(query, language, level, frequency)

    async def add_product(self, title: str, lang: str, gender: str, level: str, freq: int, price: float, file_id: str):
        query = """
            INSERT INTO products (title, language, gender, level, frequency, price, telegram_file_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        """
        await self._pool.execute(query, title, lang, gender, level, freq, price, file_id)

    # --- PAYMENT & ADMIN LOGIC ---
    async def check_duplicate_proof(self, proof_file_id: str) -> Optional[Dict]:
        """
        Anti-Replay / Anti-Fraud Shield:
        Checks both payments and club_payments to see if this proof_file_id has already
        been submitted for an approved or pending transaction.
        Returns the conflicting record info if found, or None.
        """
        if not proof_file_id:
            return None

        # Check product sales
        p_row = await self._pool.fetchrow("""
            SELECT id, user_id, amount, status, txn_id, group_chat_id, group_msg_id,
                   created_at, 'sales' as stream
            FROM payments
            WHERE proof_file_id = $1 AND status IN ('approved', 'pending')
            LIMIT 1
        """, proof_file_id)
        if p_row:
            return dict(p_row)

        # Check club payments
        c_row = await self._pool.fetchrow("""
            SELECT id, user_id, amount, status, txn_id, group_chat_id, group_msg_id,
                   created_at, 'club' as stream
            FROM club_payments
            WHERE proof_file_id = $1 AND status IN ('approved', 'pending')
            LIMIT 1
        """, proof_file_id)
        if c_row:
            return dict(c_row)

        return None

    async def check_duplicate_txn_id(self, txn_id: str, exclude_id: int | None = None, stream: str = "sales") -> Optional[Dict]:
        """
        Anti-Replay Shield: Checks if this bank transaction reference (e.g. FT...)
        was already recorded in any active/approved transaction.
        """
        if not txn_id or txn_id in ("Not Detected", "N/A", "SUCCESSFULLY", "Unknown"):
            return None

        # Check sales
        p_row = await self._pool.fetchrow("""
            SELECT id, user_id, amount, status, created_at, 'sales' as stream
            FROM payments
            WHERE txn_id = $1 AND status IN ('approved', 'pending')
              AND ($2::int IS NULL OR id != $2)
            LIMIT 1
        """, txn_id, exclude_id if stream == "sales" else None)
        if p_row:
            return dict(p_row)

        # Check club
        c_row = await self._pool.fetchrow("""
            SELECT id, user_id, amount, status, created_at, 'club' as stream
            FROM club_payments
            WHERE txn_id = $1 AND status IN ('approved', 'pending')
              AND ($2::int IS NULL OR id != $2)
            LIMIT 1
        """, txn_id, exclude_id if stream == "club" else None)
        if c_row:
            return dict(c_row)

        return None

    async def update_payment_txn_id(self, payment_id: int, txn_id: str, stream: str = "sales"):
        """Stores the detected bank reference code with the payment record."""
        if not txn_id or txn_id in ("Not Detected", "N/A", "Unknown"):
            return
        table = "payments" if stream == "sales" else "club_payments"
        await self._pool.execute(f"UPDATE {table} SET txn_id = $1 WHERE id = $2", txn_id, payment_id)

    async def create_payment(self, user_id: int, product_id: int, proof_id: str, amount: float):
        query = """
            INSERT INTO payments (user_id, product_id, proof_file_id, amount)
            VALUES ($1, $2, $3, $4) RETURNING id
        """
        return await self._pool.fetchval(query, user_id, product_id, proof_id, amount)

    async def get_admin_stats_bot(self) -> asyncpg.Record:
        """Fetches elite-level business intelligence including club subscription and meal plan revenue."""
        query = """
            SELECT 
                (SELECT count(*) FROM users) as users,
                ((SELECT count(*) FROM payments WHERE status = 'approved') +
                 (SELECT count(*) FROM club_payments WHERE status = 'approved') +
                 (SELECT count(*) FROM meal_payments WHERE status = 'APPROVED')) as sales,
                (SELECT COALESCE(sum(amount), 0) FROM payments WHERE status = 'approved') as revenue,
                (SELECT COALESCE(sum(amount), 0) FROM club_payments WHERE status = 'approved') as club_revenue,
                (SELECT COALESCE(sum(COALESCE(settlement_amount, expected_amount)), 0) FROM meal_payments WHERE status = 'APPROVED') as meal_revenue,
                (SELECT count(*) FROM payments WHERE status = 'pending') as products_pending,
                (SELECT count(*) FROM club_payments WHERE status = 'pending') as club_pending,
                (SELECT count(*) FROM meal_payments WHERE status IN ('PENDING', 'VERIFYING') AND proof_file_id IS NOT NULL AND TRIM(proof_file_id) <> '') as meal_pending,
                ((SELECT count(*) FROM payments WHERE status = 'pending') + 
                 (SELECT count(*) FROM club_payments WHERE status = 'pending') +
                 (SELECT count(*) FROM meal_payments WHERE status IN ('PENDING', 'VERIFYING') AND proof_file_id IS NOT NULL AND TRIM(proof_file_id) <> '')) as pending_count
        """
        return await self._pool.fetchrow(query)
    
    async def get_recent_payment_proofs(self, limit: int = 5) -> List[asyncpg.Record]:
        """Fetches the last N payments that have a proof_file_id for testing."""
        query = """
            SELECT p.id, p.proof_file_id, p.amount, u.full_name, pr.title
            FROM payments p
            JOIN users u ON p.user_id = u.telegram_id
            JOIN products pr ON p.product_id = pr.id
            WHERE p.proof_file_id IS NOT NULL
            ORDER BY p.created_at DESC
            LIMIT $1
        """
        return await self._pool.fetch(query, limit)

    async def approve_payment(self, payment_id: int) -> Optional[Dict]:
        """Approves payment and returns user_id + file_id for automated delivery."""
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                # Update status and set approved_at timestamp
                row = await conn.fetchrow("""
                    UPDATE payments 
                    SET status = 'approved',
                        approved_at = CURRENT_TIMESTAMP
                    WHERE id = $1 
                    RETURNING user_id, product_id
                """, payment_id)
                
                if not row:
                    return None
                
                # Atomically flag the user as a paying customer
                await conn.execute("""
                    UPDATE users
                    SET has_paid = TRUE
                    WHERE telegram_id = $1
                """, row['user_id'])
                
                # Get the PDF and User Language
                return await conn.fetchrow("""
                    SELECT
                    p.telegram_file_id,
                    u.language,
                    u.telegram_id AS user_id,
                    u.full_name,
                    u.gender
                FROM products p
                JOIN users u ON u.telegram_id = $1
                WHERE p.id = $2
                """, row['user_id'], row['product_id'])


    async def disconnect(self):
        if self._pool:
            await self._pool.close()
            
    
    async def get_user_language(self, telegram_id: int) -> str:
        """Return the user's language code (default 'EN')."""
        query = "SELECT language FROM users WHERE telegram_id = $1"
        row = await self._pool.fetchrow(query, telegram_id)
        if row and row["language"]:
            return row["language"]
        return "EN"
    
    async def get_ghost_users(self) -> List[asyncpg.Record]:
        query = """
            SELECT telegram_id AS user_id, language, level
            FROM users
            WHERE last_pitch_at < NOW() - INTERVAL '3 hours'
            AND last_pitch_at > NOW() - INTERVAL '6 hours'
            AND has_paid = FALSE
            AND reminded = FALSE
        """
        return await self._pool.fetch(query)
    
    async def get_club_financial_stats(self) -> Dict[str, float]:
        """
        Computes lifetime gross revenue and transaction counts
        for the Hilawe Transformation Club engine.
        """
        query = """
            SELECT 
                COUNT(*) FILTER (WHERE status = 'approved') as successful_billings,
                COALESCE(SUM(amount) FILTER (WHERE status = 'approved'), 0) as gross_club_profit
            FROM club_payments
        """
        row = await self._pool.fetchrow(query)
        profit = float(row["gross_club_profit"]) if row else 0.0
        return {
            "total_transactions": row["successful_billings"] if row else 0,
            "club_profit": profit,
            "lifetime_revenue": profit
        }

    
    async def get_pending_payments(self, limit: int = 5, offset: int = 0):
        query = """
            SELECT p.id, p.amount, p.created_at, u.username, u.full_name, pr.title 
            FROM payments p
            JOIN users u ON p.user_id = u.telegram_id
            JOIN products pr ON p.product_id = pr.id
            WHERE p.status = 'pending'
            ORDER BY p.created_at DESC
            LIMIT $1 OFFSET $2
        """
        return await self._pool.fetch(query, limit, offset)

    async def count_pending_payments(self):
        return await self._pool.fetchval("SELECT count(*) FROM payments WHERE status = 'pending'")
    
    
    
    async def fetch_unpaid_users(self) -> List[asyncpg.Record]:
        """
        Fetches all registered users who have never had an approved payment.
        No time/interval limits applied.
        """
        query = """
            SELECT telegram_id, language 
            FROM users u
            WHERE NOT EXISTS (
                SELECT 1 FROM payments pay 
                WHERE pay.user_id = u.telegram_id AND pay.status = 'approved'
            )
            AND NOT EXISTS (
                SELECT 1 FROM club_payments cpay 
                WHERE cpay.user_id = u.telegram_id AND cpay.status = 'approved'
            )
        """
        return await self._pool.fetch(query)
    
    
    async def get_all_products(self, limit: int = 10, offset: int = 0):
    # Change 'lang' to 'language' and 'telegram_file_id' if needed
        query = """
            SELECT id, title, price, is_active, language 
            FROM products 
            ORDER BY id DESC 
            LIMIT $1 OFFSET $2
        """
        return await self._pool.fetch(query, limit, offset)

    async def toggle_product_status(self, product_id: int):
        # Standard toggle logic
        return await self._pool.execute(
            "UPDATE products SET is_active = NOT is_active WHERE id = $1", 
            product_id
        )

    async def delete_product(self, product_id: int):
        return await self._pool.execute("DELETE FROM products WHERE id = $1", product_id)

    async def count_products(self):
        return await self._pool.fetchval("SELECT count(*) FROM products")
    async def get_recent_payments(self, limit: int = 10) -> List[Dict]:
        """
        Return the most recent payments (any status) with user and product info.
        """
        query = """
            SELECT p.id, p.amount, p.status, p.created_at,
                   u.full_name, u.username,
                   pr.title
            FROM payments p
            JOIN users u ON p.user_id = u.telegram_id
            JOIN products pr ON p.product_id = pr.id
            ORDER BY p.created_at DESC
            LIMIT $1
        """
        return await self._pool.fetch(query, limit)

    async def reject_payment(self, payment_id: int) -> bool:
        """
        Mark a payment as rejected and safely sync user has_paid status.
        """
        async with self._pool.acquire() as conn:
            async with conn.transaction():
                row = await conn.fetchrow(
                    "UPDATE payments SET status = 'rejected' WHERE id = $1 RETURNING user_id",
                    payment_id
                )
                if not row:
                    return False
                user_id = row['user_id']
                has_approved = await conn.fetchval(
                    "SELECT 1 FROM payments WHERE user_id = $1 AND status = 'approved' LIMIT 1",
                    user_id
                )
                if not has_approved:
                    await conn.execute("UPDATE users SET has_paid = FALSE WHERE telegram_id = $1", user_id)
                return True

    async def get_products(self, limit: int = 100, offset: int = 0) -> List[Dict]:
        """
        Return products list for admin view.
        """
        query = """
            SELECT id, title, price, is_active, language, gender, level, frequency, created_at
            FROM products
            ORDER BY created_at DESC
            LIMIT $1 OFFSET $2
        """
        return await self._pool.fetch(query, limit, offset)

    async def create_product(self, title: str, language: str, gender: str,
                             level: str, frequency: int, price: float, file_id: str) -> int:
        """
        Insert a new product and return its id.
        """
        query = """
            INSERT INTO products (title, language, gender, level, frequency, price, telegram_file_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING id
        """
        return await self._pool.fetchval(query, title, language, gender,
                                         level, frequency, price, file_id)
        
    
        # --- ANALYTICS HELPERS ---
    async def get_revenue_history(self, days: int = 7) -> List[asyncpg.Record]:
        """
        Aggregates daily revenue (split into products and club) and new user counts.
        Fixes UndefinedColumnError: uses product_id presence + club_payments table
        instead of the non-existent payment_type column.
        """
        query = """
            WITH date_series AS (
                SELECT generate_series(
                    CURRENT_DATE - ($1::int - 1) * INTERVAL '1 day',
                    CURRENT_DATE,
                    '1 day'::interval
                )::date AS day
            ),
            daily_product_revenue AS (
                SELECT
                    created_at::date AS day,
                    SUM(amount) AS rev_products
                FROM payments
                WHERE status = 'approved'
                AND product_id IS NOT NULL
                AND created_at >= CURRENT_DATE - ($1::int) * INTERVAL '1 day'
                GROUP BY 1
            ),
            daily_club_revenue AS (
                SELECT
                    created_at::date AS day,
                    SUM(amount) AS rev_club
                FROM club_payments
                WHERE status = 'approved'
                AND created_at >= CURRENT_DATE - ($1::int) * INTERVAL '1 day'
                GROUP BY 1
            ),
            daily_meal_revenue AS (
                SELECT
                    created_at::date AS day,
                    SUM(COALESCE(settlement_amount, expected_amount)) AS rev_meal
                FROM meal_payments
                WHERE status = 'APPROVED'
                AND created_at >= CURRENT_DATE - ($1::int) * INTERVAL '1 day'
                GROUP BY 1
            ),
            daily_users AS (
                SELECT
                    created_at::date AS day,
                    COUNT(telegram_id) AS user_count
                FROM users
                WHERE created_at >= CURRENT_DATE - ($1::int) * INTERVAL '1 day'
                GROUP BY 1
            )
            SELECT
                to_char(ds.day, 'MM/DD') AS date,
                COALESCE(p.rev_products, 0)::float AS revenue_products,
                COALESCE(c.rev_club, 0)::float    AS revenue_club,
                COALESCE(m.rev_meal, 0)::float    AS revenue_meal,
                COALESCE(u.user_count, 0)::int    AS new_users
            FROM date_series ds
            LEFT JOIN daily_product_revenue p ON ds.day = p.day
            LEFT JOIN daily_club_revenue    c ON ds.day = c.day
            LEFT JOIN daily_meal_revenue    m ON ds.day = m.day
            LEFT JOIN daily_users           u ON ds.day = u.day
            ORDER BY ds.day ASC;
        """
        return await self._pool.fetch(query, days)


    async def get_payment_distribution(self) -> asyncpg.Record:
        """
        Counts payments across products, club, and meal plans by status for the donut chart.
        """
        query = """
            SELECT 
                ((SELECT COUNT(*) FROM payments WHERE status = 'pending') +
                 (SELECT COUNT(*) FROM club_payments WHERE status = 'pending') +
                 (SELECT COUNT(*) FROM meal_payments WHERE status IN ('PENDING', 'VERIFYING') AND proof_file_id IS NOT NULL AND TRIM(proof_file_id) <> '')) as pending,
                ((SELECT COUNT(*) FROM payments WHERE status = 'approved') +
                 (SELECT COUNT(*) FROM club_payments WHERE status = 'approved') +
                 (SELECT COUNT(*) FROM meal_payments WHERE status = 'APPROVED')) as approved,
                ((SELECT COUNT(*) FROM payments WHERE status = 'rejected') +
                 (SELECT COUNT(*) FROM club_payments WHERE status = 'rejected') +
                 (SELECT COUNT(*) FROM meal_payments WHERE status = 'REJECTED')) as rejected
        """
        return await self._pool.fetchrow(query)

    # --- UPDATED KPI HELPER ---
    
    async def get_admin_stats(self) -> asyncpg.Record:
        query = """
            SELECT 
                -- TOTAL NODES
                (SELECT count(*) FROM users) as active_users,
                
                -- PENDING SYNC (Combined standard guides + club claims + meal plan claims)
                ((SELECT count(*) FROM payments WHERE status = 'pending') + 
                 (SELECT count(*) FROM club_payments WHERE status = 'pending') +
                 (SELECT count(*) FROM meal_payments WHERE status IN ('PENDING', 'VERIFYING') AND proof_file_id IS NOT NULL AND TRIM(proof_file_id) <> '')) as pending_payments,
                
                -- PRODUCT REVENUE
                (SELECT COALESCE(sum(amount), 0) FROM payments WHERE status = 'approved') as total_revenue,
                
                -- CLUB REVENUE / PROFIT LAYER
                (SELECT COALESCE(sum(amount), 0) FROM club_payments WHERE status = 'approved') as club_revenue,

                -- MEAL PLAN REVENUE
                (SELECT COALESCE(sum(COALESCE(settlement_amount, expected_amount)), 0) FROM meal_payments WHERE status = 'APPROVED') as meal_revenue,
                
                -- THE "PURITY" CONVERSION RATE (Users who bought a standard product / Total Users)
                (SELECT 
                    CASE 
                        WHEN (SELECT count(*) FROM users) = 0 THEN 0 
                        ELSE ROUND(
                            (COUNT(DISTINCT user_id)::numeric / 
                            (SELECT count(*) FROM users)::numeric) * 100, 1
                        )
                    END 
                FROM payments WHERE status = 'approved') as conversion_rate
        """
        return await self._pool.fetchrow(query)

    #New api for revenue targeting
    async def get_revenue_by_products(self) -> List[asyncpg.Record]:
        """
        Aggregates revenue and sales count per product, including language/gender/level/frequency.
        """
        query = """
            SELECT 
                pr.id as product_id,
                pr.title,
                pr.language,
                pr.gender,
                pr.level,
                pr.frequency,
                pr.price,
                COUNT(pay.id) FILTER (WHERE pay.status = 'approved') as sales_count,
                COALESCE(SUM(pay.amount) FILTER (WHERE pay.status = 'approved'), 0) as total_revenue
            FROM products pr
            LEFT JOIN payments pay ON pr.id = pay.product_id
            GROUP BY pr.id, pr.title, pr.language, pr.gender, pr.level, pr.frequency, pr.price
            ORDER BY total_revenue DESC
        """
        return await self._pool.fetch(query)

    async def get_users_by_language(self) -> asyncpg.Record:
            """Counts all registered users grouped by language."""
            query = """
                SELECT 
                    COUNT(*) FILTER (WHERE language = 'EN') as EN,
                    COUNT(*) FILTER (WHERE language = 'AM') as AM
                FROM users
            """
            return await self._pool.fetchrow(query)

    async def get_users_by_gender(self) -> asyncpg.Record:
            """Counts all registered users grouped by gender."""
            query = """
                SELECT 
                    COUNT(*) FILTER (WHERE gender = 'MALE') as MALE,
                    COUNT(*) FILTER (WHERE gender = 'FEMALE') as FEMALE
                FROM users
            """
            return await self._pool.fetchrow(query)

    async def get_users_by_level(self) -> asyncpg.Record:
            """Counts all registered users grouped by fitness level."""
            query = """
                SELECT 
                    COUNT(*) FILTER (WHERE level = 'BEGINNER') as BEGINNER,
                    COUNT(*) FILTER (WHERE level = 'INTERMEDIATE') as INTERMEDIATE,
                    COUNT(*) FILTER (WHERE level = 'ADVANCED') as ADVANCED,
                    COUNT(*) FILTER (WHERE level = 'GLUTE_FOCUSED') as GLUTE_FOCUSED
                FROM users
            """
            return await self._pool.fetchrow(query)
        
        
    async def get_node_intelligence_matrix(self) -> asyncpg.Record:
        query = """
            SELECT 
                -- Language (Case Insensitive)
                COUNT(*) FILTER (WHERE UPPER(language) = 'EN') as lang_en,
                COUNT(*) FILTER (WHERE UPPER(language) = 'AM') as lang_am,
                
                -- Gender (Case Insensitive)
                COUNT(*) FILTER (WHERE UPPER(gender) = 'MALE') as gen_male,
                COUNT(*) FILTER (WHERE UPPER(gender) = 'FEMALE') as gen_female,
                
                -- Level (Case Insensitive + Matches your specific VARCHAR values)
                COUNT(*) FILTER (WHERE UPPER(level) = 'BEGINNER') as lvl_beginner,
                COUNT(*) FILTER (WHERE UPPER(level) = 'INTERMEDIATE') as lvl_inter,
                COUNT(*) FILTER (WHERE UPPER(level) = 'ADVANCED') as lvl_adv,
                COUNT(*) FILTER (WHERE UPPER(level) = 'GLUTE_FOCUSED') as lvl_glute,
                
                -- Frequency (Integer Mapping)
                -- Mapping typical integer values to your UI labels
                COUNT(*) FILTER (WHERE frequency <= 3) as freq_2_3,
                COUNT(*) FILTER (WHERE frequency = 4) as freq_3_4,
                COUNT(*) FILTER (WHERE frequency = 5) as freq_4_5,
                COUNT(*) FILTER (WHERE frequency >= 6) as freq_everyday
            FROM users
        """
        return await self._pool.fetchrow(query)

    async def get_top_sellers(self, limit: int = 5):
        query = """
            SELECT 
                p.id as product_id, 
                p.title, 
                COUNT(pm.id) as sales_count,
                COALESCE(SUM(pm.amount), 0) as total_revenue
            FROM products p
            LEFT JOIN payments pm ON p.id = pm.product_id AND pm.status = 'approved'
            GROUP BY p.id, p.title
            ORDER BY total_revenue DESC
            LIMIT $1;
        """
        return await self._pool.fetch(query, limit)


    async def get_payment_kpis(self) -> asyncpg.Record:
        """
        Returns KPI metrics for payments tab itemizing all 3 revenue channels.
        """
        query = """
            SELECT 
                (SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status = 'approved') as products_revenue,
                (SELECT COALESCE(SUM(amount), 0) FROM club_payments WHERE status = 'approved') as club_revenue,
                (SELECT COALESCE(SUM(COALESCE(settlement_amount, expected_amount)), 0) FROM meal_payments WHERE status = 'APPROVED') as meal_revenue,
                ((SELECT COALESCE(SUM(amount), 0) FROM payments WHERE status = 'approved') +
                 (SELECT COALESCE(SUM(amount), 0) FROM club_payments WHERE status = 'approved') +
                 (SELECT COALESCE(SUM(COALESCE(settlement_amount, expected_amount)), 0) FROM meal_payments WHERE status = 'APPROVED')) as total_revenue,
                ((SELECT count(*) FROM payments WHERE status = 'pending') + 
                 (SELECT count(*) FROM club_payments WHERE status = 'pending') +
                 (SELECT count(*) FROM meal_payments WHERE status IN ('PENDING', 'VERIFYING') AND proof_file_id IS NOT NULL AND TRIM(proof_file_id) <> '')) as pending_count,
                COALESCE((SELECT AVG(EXTRACT(EPOCH FROM (approved_at - created_at)) / 60) FROM payments WHERE approved_at IS NOT NULL), 0) as avg_approval_time_minutes,
                CASE 
                    WHEN (SELECT count(*) FROM payments) = 0 THEN 0
                    ELSE ROUND(((SELECT count(*) FROM payments WHERE status = 'rejected')::numeric / (SELECT count(*) FROM payments)::numeric), 3)
                END as rejection_rate
            FROM payments
            LIMIT 1
        """
        return await self._pool.fetchrow(query)
    
    
    async def create_product(self, data: Dict[str, Any]) -> int:
        query = """
            INSERT INTO products (title, language, gender, level, frequency, price, telegram_file_id)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
            RETURNING id
        """
        return await self._pool.fetchval(
            query, data['title'], data['language'], data['gender'], 
            data['level'], data['frequency'], data['price'], data['telegram_file_id']
        )

    async def update_product(self, prod_id: int, data: Dict[str, Any]):
        # Dynamically build update query based on provided fields
        keys = data.keys()
        set_clause = ", ".join([f"{k} = ${i+2}" for i, k in enumerate(keys)])
        values = [data[k] for k in keys]
        query = f"UPDATE products SET {set_clause} WHERE id = $1"
        await self._pool.execute(query, prod_id, *values)

    async def soft_delete_product(self, prod_id: int):
        query = "UPDATE products SET is_active = FALSE WHERE id = $1"
        await self._pool.execute(query, prod_id)
        
    
    # Use this for your main product fetch
    async def get_active_products_with_revenue(self):
        query = """
            SELECT 
                p.id as product_id, p.title, p.price, p.language, p.gender, p.frequency, p.telegram_file_id,
                COUNT(o.id) as sales_count,
                COALESCE(SUM(o.amount), 0) as total_revenue
            FROM products p
            LEFT JOIN orders o ON p.id = o.product_id AND o.status = 'COMPLETED'
            WHERE p.is_active = TRUE
            GROUP BY p.id
            ORDER BY total_revenue DESC
        """
        return await self._pool.fetch(query)
    from typing import List, Dict, Any
    from datetime import datetime, timedelta
    
    async def set_deal_for_targets(self, filter_sql: str, expires_at: datetime, price: float) -> int:
        """
        Set deal_expires_at and deal_price for users matching filter_sql.
        filter_sql should be a WHERE clause fragment like "has_paid = FALSE".
        Returns number of rows updated.
        """
        query = f"""
        UPDATE users
        SET deal_expires_at = $1, deal_price = $2
        WHERE {filter_sql}
        """
        result = await self._pool.execute(query, expires_at, price)
        # asyncpg returns a string like "UPDATE <n>"
        try:
            return int(result.split()[-1])
        except Exception:
            return 0

    async def fetch_broadcast_targets(self, filter_sql: str) -> List[Dict[str, Any]]:
        q = f"SELECT telegram_id, language FROM users WHERE {filter_sql}"
        rows = await self._pool.fetch(q)
        return [dict(r) for r in rows]

    async def create_broadcast(self, name: str, target_filter: str, language: str, expires_at: datetime, total_target: int, admin_id: int):
        return await self._pool.fetchrow(
            "INSERT INTO broadcasts (name, target_filter, language, expires_at, total_target, admin_id) VALUES ($1,$2,$3,$4,$5,$6) RETURNING id",
            name, target_filter, language, expires_at, total_target, admin_id
        )

    async def update_broadcast_stats(self, broadcast_id: int, sent: int, failed: int):
        await self._pool.execute("UPDATE broadcasts SET sent_count = $1, failed_count = $2 WHERE id = $3", sent, failed, broadcast_id)

    async def record_new_year_claim(self, telegram_id: int, full_name: str = "", username: str = ""):
        """Record that a user has claimed the 2019 New Year free transformation guide."""
        if not self._pool:
            return
        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO users (telegram_id, full_name, username, claimed_new_year_2019)
                VALUES ($1, $2, $3, TRUE)
                ON CONFLICT (telegram_id) DO UPDATE
                SET claimed_new_year_2019 = TRUE,
                    full_name = CASE WHEN users.full_name IS NULL OR users.full_name = '' THEN EXCLUDED.full_name ELSE users.full_name END,
                    username = CASE WHEN users.username IS NULL OR users.username = '' THEN EXCLUDED.username ELSE users.username END
                """,
                int(telegram_id),
                full_name or "",
                username or "",
            )

