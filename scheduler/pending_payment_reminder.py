"""Hourly background check for pending payments sitting over 2 hours."""

from __future__ import annotations

import asyncio
import logging
import random

from aiogram import Bot
from database.db import Database

logger = logging.getLogger("PENDING_PAYMENT_REMINDER")

CHECK_INTERVAL_SECONDS = 3600  # Check once every 1 hour (zero CPU burn)

REMINDER_MESSAGES = [
    "⏳ <b>2 hours passed</b> — this payment is still pending. Please approve or reject so we don't leave the user waiting.",
    "👀 <b>Quick nudge:</b> it's been 2+ hours on this receipt. Can someone check and log it?",
    "🕒 <b>Sitting for 2 hours now</b> — please review this one when you get a sec.",
    "⚡️ <b>Friendly check-in:</b> 2 hours since this screenshot came in. Approve or reject to keep the queue clean.",
    "📌 <b>Still open after 2 hours</b> — give this a quick look so it doesn't slip through.",
]


async def pending_payment_reminder_loop(bot: Bot, db: Database) -> None:
    """Checks once per hour for pending payments > 2h old and replies to their group card."""
    pool_idx = 0
    deck = list(REMINDER_MESSAGES)
    random.shuffle(deck)

    # Initial delay so startup finishes cleanly
    await asyncio.sleep(60)

    while True:
        try:
            rows = await db._pool.fetch("""
                SELECT id, group_chat_id, group_msg_id
                FROM payments
                WHERE status = 'pending'
                  AND group_chat_id IS NOT NULL
                  AND group_msg_id IS NOT NULL
                  AND reminded_2h_at IS NULL
                  AND created_at <= NOW() - INTERVAL '2 hours'
                ORDER BY created_at ASC
                LIMIT 25
            """)

            for row in rows:
                msg = deck[pool_idx % len(deck)]
                pool_idx += 1
                if pool_idx % len(deck) == 0:
                    random.shuffle(deck)

                try:
                    await bot.send_message(
                        chat_id=row["group_chat_id"],
                        text=msg,
                        reply_to_message_id=row["group_msg_id"],
                        parse_mode="HTML",
                    )
                    await db._pool.execute(
                        "UPDATE payments SET reminded_2h_at = NOW() WHERE id = $1",
                        row["id"],
                    )
                except Exception as send_err:
                    logger.warning("Failed 2h reminder for payment #%s: %s", row["id"], send_err)
                    await db._pool.execute(
                        "UPDATE payments SET reminded_2h_at = NOW() WHERE id = $1",
                        row["id"],
                    )
                await asyncio.sleep(0.2)

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Pending payment reminder loop error: %s", exc)

        await asyncio.sleep(CHECK_INTERVAL_SECONDS)
