"""Real-time Gemini & AI usage logging + cost analytics service.

Records exact token counts from Gemini `usageMetadata` into `ai_usage_logs`
using published per-1M token rates so the Revenue Suite dashboard shows
honest, transparent API spend separately from hosting and service fees.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional

logger = logging.getLogger("AI_USAGE")

# Published baseline USD prices per 1,000,000 tokens (input, output, cached_input)
MODEL_PRICING_PER_1M: Dict[str, Dict[str, float]] = {
    "gemini-3.1-flash-lite": {"input": 0.10, "output": 0.40, "cached": 0.025, "label": "Gemini 3.1 Flash-Lite"},
    "gemini-3.5-flash-lite": {"input": 0.10, "output": 0.40, "cached": 0.025, "label": "Gemini 3.5 Flash-Lite"},
    "gemini-3.5-flash": {"input": 0.30, "output": 2.50, "cached": 0.075, "label": "Gemini 3.5 Flash"},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40, "cached": 0.025, "label": "Gemini 2.5 Flash-Lite"},
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50, "cached": 0.075, "label": "Gemini 2.5 Flash"},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00, "cached": 0.3125, "label": "Gemini 2.5 Pro"},
    "gemini-embedding-001": {"input": 0.15, "output": 0.00, "cached": 0.00, "label": "Gemini Embedding 001"},
}

DEFAULT_PRICING = {"input": 0.15, "output": 0.60, "cached": 0.0375, "label": "Gemini (Standard Fallback)"}

FEATURE_CATALOG: Dict[str, Dict[str, str]] = {
    "coach_chat": {
        "label": "Coach AI Chat",
        "description": "Live sales, gym coaching, and support replies to Telegram leads & members",
        "status": "live",
    },
    "rag_embed": {
        "label": "RAG Embeddings",
        "description": "Semantic vector lookups over workout PDFs, policies, and chat history",
        "status": "live",
    },
    "receipt_vision": {
        "label": "Receipt Vision OCR",
        "description": "Gemini Vision fallback when bank receipts fail standard OCR parsing",
        "status": "live",
    },
    "meal_plan": {
        "label": "Meal Plan AI",
        "description": "AI-assisted meal plan generation, coaching checks, and review runs",
        "status": "live",
    },
    "home_workout": {
        "label": "Home Workout AI",
        "description": "Personalized no-equipment home workout generator (not yet launched)",
        "status": "planned",
    },
}

DEFAULT_USD_TO_ETB = float(os.getenv("USD_TO_ETB_RATE", "192.0"))

_bg_pool = None
_bg_pool_lock = asyncio.Lock()


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Compute exact estimated API spend in USD using published per-1M token rates."""
    rates = MODEL_PRICING_PER_1M.get(model, DEFAULT_PRICING)
    billable_input = max(0, int(input_tokens) - max(0, int(cached_tokens)))
    cached_in = max(0, int(cached_tokens))
    out_tok = max(0, int(output_tokens))
    cost = (
        (billable_input / 1_000_000.0) * rates["input"]
        + (cached_in / 1_000_000.0) * rates.get("cached", rates["input"])
        + (out_tok / 1_000_000.0) * rates["output"]
    )
    return round(cost, 8)


def extract_gemini_usage(response_json: Optional[Dict[str, Any]]) -> Dict[str, int]:
    """Extract input, output, cached, and total token counts from Gemini response JSON."""
    if not isinstance(response_json, dict):
        return {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    meta = response_json.get("usageMetadata") or {}
    in_tok = int(meta.get("promptTokenCount") or 0)
    out_tok = int(meta.get("candidatesTokenCount") or 0) + int(meta.get("thoughtsTokenCount") or 0)
    cached_tok = int(meta.get("cachedContentTokenCount") or 0)
    total_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
    return {
        "input_tokens": max(0, in_tok),
        "output_tokens": max(0, out_tok),
        "cached_tokens": max(0, cached_tok),
        "total_tokens": max(0, total_tok),
    }


def extract_genai_sdk_usage(response: Any) -> Dict[str, int]:
    """Extract token counts from a google-genai SDK response object."""
    meta = getattr(response, "usage_metadata", None)
    if meta is None:
        return {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "total_tokens": 0}
    in_tok = int(getattr(meta, "prompt_token_count", None) or 0)
    out_tok = int(getattr(meta, "candidates_token_count", None) or 0) + int(
        getattr(meta, "thoughts_token_count", None) or 0
    )
    cached_tok = int(getattr(meta, "cached_content_token_count", None) or 0)
    total_tok = int(getattr(meta, "total_token_count", None) or (in_tok + out_tok))
    return {
        "input_tokens": max(0, in_tok),
        "output_tokens": max(0, out_tok),
        "cached_tokens": max(0, cached_tok),
        "total_tokens": max(0, total_tok),
    }


def _estimate_text_tokens(text: str) -> int:
    """Lightweight fallback token estimate when an endpoint (e.g. embedContent) omits usageMetadata."""
    if not text:
        return 0
    return max(1, int(round(len(text) / 3.5)))


async def _get_bg_pool():
    global _bg_pool
    if _bg_pool is not None:
        return _bg_pool
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        try:
            from config import settings
            dsn = getattr(settings, "DATABASE_URL", None)
        except Exception:
            dsn = None
    if not dsn:
        return None
    async with _bg_pool_lock:
        if _bg_pool is not None:
            return _bg_pool
        try:
            import asyncpg
            _bg_pool = await asyncpg.create_pool(dsn, min_size=1, max_size=2, command_timeout=5)
            return _bg_pool
        except Exception as exc:
            logger.debug("AI usage pool init skipped: %s", exc)
            return None


async def log_ai_usage(
    *,
    feature: str,
    model: str,
    usage: Optional[Dict[str, int]] = None,
    input_tokens: Optional[int] = None,
    output_tokens: Optional[int] = None,
    cached_tokens: int = 0,
    fallback_text: str = "",
    user_id: Optional[int] = None,
    latency_ms: Optional[int] = None,
    status: str = "ok",
    meta: Optional[Dict[str, Any]] = None,
    db=None,
) -> None:
    """Best-effort async insert into `ai_usage_logs`. Never raises into user flows."""
    try:
        u = usage or {}
        in_tok = int(input_tokens if input_tokens is not None else u.get("input_tokens") or 0)
        out_tok = int(output_tokens if output_tokens is not None else u.get("output_tokens") or 0)
        c_tok = int(cached_tokens or u.get("cached_tokens") or 0)
        if in_tok == 0 and out_tok == 0 and fallback_text:
            in_tok = _estimate_text_tokens(fallback_text)
        total_tok = int(u.get("total_tokens") or (in_tok + out_tok))
        if total_tok == 0:
            total_tok = in_tok + out_tok
        cost_usd = estimate_cost_usd(model, in_tok, out_tok, c_tok)
        meta_json = json.dumps(meta or {}, ensure_ascii=False, default=str)

        pool_or_db = db
        if pool_or_db is not None and hasattr(pool_or_db, "execute"):
            await pool_or_db.execute(
                """
                INSERT INTO ai_usage_logs (
                    feature, model, user_id, input_tokens, output_tokens,
                    cached_tokens, total_tokens, estimated_usd, latency_ms, status, meta
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)
                """,
                feature,
                model,
                int(user_id) if user_id else None,
                in_tok,
                out_tok,
                c_tok,
                total_tok,
                Decimal(str(cost_usd)),
                int(latency_ms) if latency_ms is not None else None,
                status,
                meta_json,
            )
            return

        pool = await _get_bg_pool()
        if pool is None:
            return
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    feature, model, user_id, input_tokens, output_tokens,
                    cached_tokens, total_tokens, estimated_usd, latency_ms, status, meta
                )
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11::jsonb)
                """,
                feature,
                model,
                int(user_id) if user_id else None,
                in_tok,
                out_tok,
                c_tok,
                total_tok,
                Decimal(str(cost_usd)),
                int(latency_ms) if latency_ms is not None else None,
                status,
                meta_json,
            )
    except Exception as exc:
        logger.debug("log_ai_usage skipped: %s", exc)


def schedule_ai_usage_log(**kwargs: Any) -> None:
    """Fire-and-forget wrapper so user flows never wait on usage logging.

    Works both inside an async event loop and from sync/CLI call sites.
    """
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(log_ai_usage(**kwargs))
    except RuntimeError:
        import threading

        def _run_sync() -> None:
            async def _insert_once() -> None:
                dsn = os.getenv("DATABASE_URL")
                if not dsn:
                    try:
                        from config import settings
                        dsn = getattr(settings, "DATABASE_URL", None)
                    except Exception:
                        dsn = None
                if not dsn:
                    return
                import asyncpg
                conn = await asyncpg.connect(dsn, timeout=5)
                try:
                    await log_ai_usage(db=conn, **kwargs)
                finally:
                    await conn.close()

            try:
                asyncio.run(_insert_once())
            except Exception as exc:
                logger.debug("sync log_ai_usage skipped: %s", exc)

        threading.Thread(target=_run_sync, daemon=True).start()


def get_pricing_config(fx_rate: float = DEFAULT_USD_TO_ETB) -> Dict[str, Any]:
    return {
        "usd_to_etb": round(float(fx_rate or DEFAULT_USD_TO_ETB), 2),
        "models": MODEL_PRICING_PER_1M,
        "features": FEATURE_CATALOG,
        "default_infra_items": [
            {"id": "render", "label": "Render Hosting (Bot + Worker)", "monthly_usd": 7.0, "kind": "infra", "note": "Web/worker dyno hosting"},
            {"id": "neon", "label": "Neon PostgreSQL", "monthly_usd": 0.0, "kind": "infra", "note": "Free/launch tier — adjust to match live invoice"},
            {"id": "vercel", "label": "Vercel Mini Apps", "monthly_usd": 0.0, "kind": "infra", "note": "Frontend hosting"},
            {"id": "receipt_apis", "label": "Receipt Check APIs (OCR / Veritas)", "monthly_usd": 0.0, "kind": "infra", "note": "Direct bank checks are free; adjust if buying credits"},
            {"id": "ops_fee", "label": "Platform & AI Ops Fee (Agreed)", "monthly_usd": 0.0, "kind": "service_fee", "note": "Optional agreed retainer — clearly separate from raw API tokens"},
        ],
    }


async def get_ai_usage_summary(db, *, days: int = 30, fx_rate: float = DEFAULT_USD_TO_ETB) -> Dict[str, Any]:
    """Aggregate real token spend, calls, latency, feature splits, and daily trend series."""
    safe_days = max(1, min(365, int(days or 30)))
    fx = float(fx_rate if fx_rate and fx_rate > 0 else DEFAULT_USD_TO_ETB)

    since_dt = datetime.now(timezone.utc) - timedelta(days=safe_days)

    try:
        totals_row = await db.fetchrow(
            """
            SELECT
                COUNT(*)::INT AS calls,
                COUNT(*) FILTER (WHERE status = 'ok')::INT AS ok_calls,
                COALESCE(SUM(input_tokens), 0)::BIGINT AS input_tokens,
                COALESCE(SUM(output_tokens), 0)::BIGINT AS output_tokens,
                COALESCE(SUM(cached_tokens), 0)::BIGINT AS cached_tokens,
                COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                COALESCE(SUM(estimated_usd), 0)::FLOAT AS estimated_usd,
                COALESCE(AVG(latency_ms), 0)::FLOAT AS avg_latency_ms,
                MIN(created_at) AS first_logged_at,
                MAX(created_at) AS last_logged_at
            FROM ai_usage_logs
            WHERE created_at >= $1
            """,
            since_dt,
        )

        by_feature_rows = await db.fetch(
            """
            SELECT
                feature,
                COUNT(*)::INT AS calls,
                COALESCE(SUM(input_tokens), 0)::BIGINT AS input_tokens,
                COALESCE(SUM(output_tokens), 0)::BIGINT AS output_tokens,
                COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                COALESCE(SUM(estimated_usd), 0)::FLOAT AS estimated_usd,
                COALESCE(AVG(latency_ms), 0)::FLOAT AS avg_latency_ms
            FROM ai_usage_logs
            WHERE created_at >= $1
            GROUP BY feature
            ORDER BY total_tokens DESC
            """,
            since_dt,
        )

        by_model_rows = await db.fetch(
            """
            SELECT
                model,
                COUNT(*)::INT AS calls,
                COALESCE(SUM(total_tokens), 0)::BIGINT AS total_tokens,
                COALESCE(SUM(estimated_usd), 0)::FLOAT AS estimated_usd,
                COALESCE(AVG(latency_ms), 0)::FLOAT AS avg_latency_ms
            FROM ai_usage_logs
            WHERE created_at >= $1
            GROUP BY model
            ORDER BY total_tokens DESC
            """,
            since_dt,
        )

        trend_rows = await db.fetch(
            """
            SELECT
                (created_at AT TIME ZONE 'Africa/Addis_Ababa')::DATE AS day,
                feature,
                COALESCE(SUM(total_tokens), 0)::BIGINT AS tokens,
                COALESCE(SUM(estimated_usd), 0)::FLOAT AS usd,
                COUNT(*)::INT AS calls
            FROM ai_usage_logs
            WHERE created_at >= $1
            GROUP BY 1, 2
            ORDER BY 1 ASC
            """,
            since_dt,
        )
        table_ready = True
    except Exception as exc:
        logger.warning("get_ai_usage_summary fallback (table missing?): %s", exc)
        totals_row = None
        by_feature_rows, by_model_rows, trend_rows = [], [], []
        table_ready = False

    calls = int(totals_row["calls"]) if totals_row else 0
    ok_calls = int(totals_row["ok_calls"]) if totals_row else 0
    in_tok = int(totals_row["input_tokens"]) if totals_row else 0
    out_tok = int(totals_row["output_tokens"]) if totals_row else 0
    cached_tok = int(totals_row["cached_tokens"]) if totals_row else 0
    total_tok = int(totals_row["total_tokens"]) if totals_row else 0
    est_usd = float(totals_row["estimated_usd"]) if totals_row else 0.0
    avg_latency = round(float(totals_row["avg_latency_ms"])) if totals_row else 0

    feat_map: Dict[str, Dict[str, Any]] = {}
    for key, meta in FEATURE_CATALOG.items():
        feat_map[key] = {
            "feature": key,
            "label": meta["label"],
            "description": meta["description"],
            "status": meta["status"],
            "calls": 0,
            "input_tokens": 0,
            "output_tokens": 0,
            "total_tokens": 0,
            "estimated_usd": 0.0,
            "estimated_etb": 0.0,
            "avg_latency_ms": 0,
        }
    for r in by_feature_rows or []:
        f_key = str(r["feature"])
        usd_val = float(r["estimated_usd"] or 0.0)
        entry = feat_map.setdefault(
            f_key,
            {
                "feature": f_key,
                "label": f_key.replace("_", " ").title(),
                "description": "",
                "status": "live",
                "calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "total_tokens": 0,
                "estimated_usd": 0.0,
                "estimated_etb": 0.0,
                "avg_latency_ms": 0,
            },
        )
        entry.update({
            "calls": int(r["calls"] or 0),
            "input_tokens": int(r["input_tokens"] or 0),
            "output_tokens": int(r["output_tokens"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "estimated_usd": round(usd_val, 6),
            "estimated_etb": round(usd_val * fx, 2),
            "avg_latency_ms": round(float(r["avg_latency_ms"] or 0)),
        })

    # Zero-filled daily trend series (up to 90 days for chart readability)
    chart_days = min(safe_days, 90)
    today_eat = (datetime.now(timezone.utc) + timedelta(hours=3)).date()
    trend_by_day: Dict[str, Dict[str, Any]] = {}
    for offset in range(chart_days - 1, -1, -1):
        d_str = (today_eat - timedelta(days=offset)).isoformat()
        trend_by_day[d_str] = {
            "date": d_str,
            "coach_chat": 0,
            "rag_embed": 0,
            "receipt_vision": 0,
            "meal_plan": 0,
            "total_tokens": 0,
            "usd": 0.0,
            "calls": 0,
        }
    for r in trend_rows or []:
        d_key = r["day"].isoformat() if isinstance(r["day"], date) else str(r["day"])
        if d_key not in trend_by_day:
            continue
        f_key = str(r["feature"])
        tok = int(r["tokens"] or 0)
        if f_key in trend_by_day[d_key]:
            trend_by_day[d_key][f_key] += tok
        trend_by_day[d_key]["total_tokens"] += tok
        trend_by_day[d_key]["usd"] = round(trend_by_day[d_key]["usd"] + float(r["usd"] or 0.0), 6)
        trend_by_day[d_key]["calls"] += int(r["calls"] or 0)

    models_out: List[Dict[str, Any]] = []
    for r in by_model_rows or []:
        m_key = str(r["model"])
        m_usd = float(r["estimated_usd"] or 0.0)
        models_out.append({
            "model": m_key,
            "label": (MODEL_PRICING_PER_1M.get(m_key) or {}).get("label", m_key),
            "calls": int(r["calls"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "estimated_usd": round(m_usd, 6),
            "estimated_etb": round(m_usd * fx, 2),
            "avg_latency_ms": round(float(r["avg_latency_ms"] or 0)),
        })

    cost_per_100 = round((est_usd / calls) * 100.0, 5) if calls > 0 else 0.0
    success_rate = round((ok_calls / calls) * 100.0, 1) if calls > 0 else 100.0

    return {
        "table_ready": table_ready,
        "days": safe_days,
        "usd_to_etb": round(fx, 2),
        "totals": {
            "calls": calls,
            "ok_calls": ok_calls,
            "success_rate": success_rate,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "cached_tokens": cached_tok,
            "total_tokens": total_tok,
            "estimated_usd": round(est_usd, 6),
            "estimated_etb": round(est_usd * fx, 2),
            "avg_latency_ms": avg_latency,
            "cost_per_100_calls_usd": cost_per_100,
            "first_logged_at": totals_row["first_logged_at"].isoformat() if (totals_row and totals_row["first_logged_at"]) else None,
            "last_logged_at": totals_row["last_logged_at"].isoformat() if (totals_row and totals_row["last_logged_at"]) else None,
        },
        "by_feature": list(feat_map.values()),
        "by_model": models_out,
        "trend": list(trend_by_day.values()),
        "pricing": get_pricing_config(fx),
    }


async def get_ai_usage_logs(
    db,
    *,
    limit: int = 50,
    feature: Optional[str] = None,
    fx_rate: float = DEFAULT_USD_TO_ETB,
) -> Dict[str, Any]:
    safe_limit = max(1, min(200, int(limit or 50)))
    fx = float(fx_rate if fx_rate and fx_rate > 0 else DEFAULT_USD_TO_ETB)
    try:
        if feature and feature != "all":
            rows = await db.fetch(
                """
                SELECT id, feature, model, user_id, input_tokens, output_tokens,
                       cached_tokens, total_tokens, estimated_usd, latency_ms, status, meta, created_at
                FROM ai_usage_logs
                WHERE feature = $1
                ORDER BY created_at DESC
                LIMIT $2
                """,
                feature,
                safe_limit,
            )
        else:
            rows = await db.fetch(
                """
                SELECT id, feature, model, user_id, input_tokens, output_tokens,
                       cached_tokens, total_tokens, estimated_usd, latency_ms, status, meta, created_at
                FROM ai_usage_logs
                ORDER BY created_at DESC
                LIMIT $1
                """,
                safe_limit,
            )
    except Exception as exc:
        logger.warning("get_ai_usage_logs fallback: %s", exc)
        return {"logs": [], "table_ready": False}

    logs = []
    for r in rows or []:
        usd = float(r["estimated_usd"] or 0.0)
        logs.append({
            "id": int(r["id"]),
            "feature": str(r["feature"]),
            "feature_label": (FEATURE_CATALOG.get(str(r["feature"])) or {}).get("label", str(r["feature"])),
            "model": str(r["model"]),
            "user_id": int(r["user_id"]) if r["user_id"] is not None else None,
            "input_tokens": int(r["input_tokens"] or 0),
            "output_tokens": int(r["output_tokens"] or 0),
            "cached_tokens": int(r["cached_tokens"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "estimated_usd": round(usd, 6),
            "estimated_etb": round(usd * fx, 4),
            "latency_ms": int(r["latency_ms"]) if r["latency_ms"] is not None else None,
            "status": str(r["status"]),
            "created_at": r["created_at"].isoformat() if r["created_at"] else None,
        })
    return {"logs": logs, "table_ready": True}
