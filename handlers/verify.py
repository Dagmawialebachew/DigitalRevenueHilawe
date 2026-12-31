# verify.py — Veritas V2
# Goal: robust Ethiopian payment receipt verification without breaking existing imports.
#
# Public compatibility kept:
#   - router
#   - PaymentStates
#   - get_verifier_menu()
#   - extract_local_data(img_stream)
#   - verify_external(reference, provider, max_attempts=...)
#   - is_hilawe_receiver(raw, bank_data)
#   - format_audit_report(...)
#
# Architecture:
# 1. OCR.space extracts provider/reference/secondary clues.
# 2. Veritas /verify is the primary authority.
# 3. Dedicated provider endpoint is used only as a controlled fallback.
# 4. Provider/API outages are "manual review", NOT fraud.
# 5. Veritas provider responses are normalized to one internal shape.
# 6. Existing callers can still read success/data/amount/receiver/date.

from __future__ import annotations

import asyncio
import base64
import html
import io
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any

import httpx
from PIL import Image, ImageEnhance
from aiogram import Router, types, F, Bot
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from config import settings

try:
    from pypdf import PdfReader as _PdfReader
except Exception:
    _PdfReader = None

try:
    import cv2 as _cv2
    import numpy as _np
except Exception:
    _cv2 = None
    _np = None


# ─────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────
# CONSTANTS
# ─────────────────────────────────────────────

VERIFY_API_KEY = settings.VERIFY_API_KEY
VERIFY_PRIMARY_BASE_URL = getattr(
    settings,
    "VERIFY_API_BASE_URL",
    os.getenv("VERIFY_API_BASE_URL", "https://verifyapi.leulzenebe.pro"),
).rstrip("/")
VERIFY_FALLBACK_BASE_URL = getattr(
    settings,
    "VERIFY_FALLBACK_BASE_URL",
    os.getenv("VERIFY_FALLBACK_BASE_URL", "https://veritas.et/api"),
).rstrip("/")

VERIFY_URL = f"{VERIFY_PRIMARY_BASE_URL}/verify"
VERIFY_FALLBACK_URL = f"{VERIFY_FALLBACK_BASE_URL}/verify"

DEDICATED_ENDPOINTS = {
    "CBE": f"{VERIFY_PRIMARY_BASE_URL}/verify-cbe",
    "Telebirr": f"{VERIFY_PRIMARY_BASE_URL}/verify-telebirr",
    "Dashen": f"{VERIFY_PRIMARY_BASE_URL}/verify-dashen",
    "Abyssinia": f"{VERIFY_PRIMARY_BASE_URL}/verify-abyssinia",
    "CBE Birr": f"{VERIFY_PRIMARY_BASE_URL}/verify-cbebirr",
    "M-Pesa": f"{VERIFY_PRIMARY_BASE_URL}/verify-mpesa",
}

DEDICATED_FALLBACK_ENDPOINTS = {
    "CBE": f"{VERIFY_FALLBACK_BASE_URL}/verify-cbe",
    "Telebirr": f"{VERIFY_FALLBACK_BASE_URL}/verify-telebirr",
    "Dashen": f"{VERIFY_FALLBACK_BASE_URL}/verify-dashen",
    "Abyssinia": f"{VERIFY_FALLBACK_BASE_URL}/verify-abyssinia",
    "CBE Birr": f"{VERIFY_FALLBACK_BASE_URL}/verify-cbebirr",
    "M-Pesa": f"{VERIFY_FALLBACK_BASE_URL}/verify-mpesa",
}

# Existing CBE receiver account suffix.
CBE_SUFFIX = str(getattr(settings, "CBE_SUFFIX", "02216947")).strip()

# Bank of Abyssinia requires a 5-digit suffix.
# Prefer an env/config value. Screenshot fallback retained only for compatibility.
ABYSSINIA_SUFFIX = str(
    getattr(settings, "ABYSSINIA_SUFFIX", "99555")
).strip()[-5:]

# Optional, only needed for CBE Birr verification.
CBEBIRR_PHONE_NUMBER = str(
    getattr(settings, "CBEBIRR_PHONE_NUMBER", "")
).strip()

OCR_SPACE_API_KEY = str(
    getattr(settings, "OCR_SPACE_API_KEY", "helloworld")
).strip() or "helloworld"
OCR_SPACE_URL = "https://api.ocr.space/parse/image"

GEMINI_API_KEY = str(
    getattr(settings, "GEMINI_API_KEY", "")
    or os.getenv("GEMINI_API_KEY", "")
    or os.getenv("gemini_api_key", "")
    or os.getenv("GCP_API_KEY", "")
).strip()
GEMINI_VISION_MODELS = (
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
)

CBE_DIRECT_URL = "https://apps.cbe.com.et:100/"

router = Router(name="verify")


# ─────────────────────────────────────────────
# PERSISTENT HTTP CLIENTS
# ─────────────────────────────────────────────

_verify_client: httpx.AsyncClient | None = None
_ocr_client: httpx.AsyncClient | None = None
_gemini_client: httpx.AsyncClient | None = None
_cbe_direct_client: httpx.AsyncClient | None = None


def get_gemini_client() -> httpx.AsyncClient:
    """Persistent Gemini Vision fallback client."""
    global _gemini_client

    if _gemini_client is None or _gemini_client.is_closed:
        _gemini_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=7.0,
                read=14.0,
                write=8.0,
                pool=3.0,
            ),
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ),
        )

    return _gemini_client


def get_cbe_direct_client() -> httpx.AsyncClient:
    """Persistent direct CBE PDF client (official free receipt check)."""
    global _cbe_direct_client

    if _cbe_direct_client is None or _cbe_direct_client.is_closed:
        _cbe_direct_client = httpx.AsyncClient(
            verify=False,
            timeout=httpx.Timeout(
                connect=4.0,
                read=10.0,
                write=4.0,
                pool=2.0,
            ),
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ),
            follow_redirects=True,
        )

    return _cbe_direct_client


def get_verify_client() -> httpx.AsyncClient:
    """Persistent Veritas client."""
    global _verify_client

    if _verify_client is None or _verify_client.is_closed:
        _verify_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=4.0,
                read=12.0,
                write=5.0,
                pool=2.0,
            ),
            limits=httpx.Limits(
                max_connections=50,
                max_keepalive_connections=20,
            ),
            headers={
                "x-api-key": VERIFY_API_KEY,
                "Content-Type": "application/json",
            },
            follow_redirects=False,
        )

    return _verify_client


def get_ocr_client() -> httpx.AsyncClient:
    """Persistent OCR.space client."""
    global _ocr_client

    if _ocr_client is None or _ocr_client.is_closed:
        _ocr_client = httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=5.0,
                read=25.0,
                write=10.0,
                pool=5.0,
            ),
            limits=httpx.Limits(
                max_connections=20,
                max_keepalive_connections=10,
            ),
        )

    return _ocr_client


# ─────────────────────────────────────────────
# FSM STATES
# ─────────────────────────────────────────────

class PaymentStates(StatesGroup):
    waiting_for_screenshot = State()


# ─────────────────────────────────────────────
# IMAGE PREPROCESSING
# ─────────────────────────────────────────────

def _preprocess_for_ocr(img_stream: io.BytesIO) -> bytes:
    """
    Prepare screenshots for OCR.space.

    - Downscale very large images.
    - Upscale small screenshots.
    - Mild contrast enhancement.
    - High quality JPEG output.
    """
    img_stream.seek(0)
    img = Image.open(img_stream).convert("RGB")
    w, h = img.size

    max_width = 1280
    min_width = 700

    if w > max_width:
        ratio = max_width / w
        img = img.resize(
            (int(w * ratio), int(h * ratio)),
            Image.Resampling.LANCZOS,
        )
    elif w < min_width:
        ratio = min_width / w
        img = img.resize(
            (int(w * ratio), int(h * ratio)),
            Image.Resampling.BICUBIC,
        )

    img = ImageEnhance.Contrast(img).enhance(1.25)

    out = io.BytesIO()
    img.save(
        out,
        format="JPEG",
        quality=94,
        optimize=True,
    )
    return out.getvalue()


# ─────────────────────────────────────────────
# OCR.SPACE
# ─────────────────────────────────────────────

async def _ocr_space_detailed(image_bytes: bytes) -> tuple[str, str]:
    """Send image to OCR.space and return (extracted_text, error_reason)."""
    payload = {
        "apikey": OCR_SPACE_API_KEY,
        "language": "eng",
        "isOverlayRequired": "false",
        "OCREngine": "2",
        "scale": "false",
    }

    files = {
        "file": (
            "receipt.jpg",
            image_bytes,
            "image/jpeg",
        )
    }

    try:
        client = get_ocr_client()
        resp = await client.post(
            OCR_SPACE_URL,
            data=payload,
            files=files,
        )

        if resp.status_code != 200:
            key_hint = " (demo key)" if OCR_SPACE_API_KEY == "helloworld" else ""
            logger.warning(
                "OCR.space HTTP %s%s: %s",
                resp.status_code,
                key_hint,
                resp.text[:500],
            )
            return "", f"OCR.space HTTP {resp.status_code}{key_hint}"

        data = resp.json()

        if data.get("IsErroredOnProcessing", False):
            err_msg = str(data.get("ErrorMessage") or "processing error")
            logger.warning(
                "OCR.space processing error: %s",
                err_msg,
            )
            return "", f"OCR.space: {err_msg[:90]}"

        parsed_results = data.get("ParsedResults") or []
        if not parsed_results:
            logger.warning("OCR.space returned no ParsedResults.")
            return "", "OCR.space returned empty results"

        text = str(parsed_results[0].get("ParsedText") or "")
        if not text.strip():
            return "", "OCR.space read blank text"
        return text, ""

    except httpx.ReadTimeout:
        logger.warning("OCR.space read timeout.")
        return "", "OCR.space timed out"

    except Exception as exc:
        logger.exception("OCR.space request failed.")
        return "", f"OCR.space error: {type(exc).__name__}"


async def _ocr_space(image_bytes: bytes) -> str:
    """Backward-compatible wrapper returning extracted text only."""
    text, _ = await _ocr_space_detailed(image_bytes)
    return text


async def _gemini_vision_extract(image_bytes: bytes) -> tuple[dict | None, str]:
    """
    Fallback receipt reader using Gemini Vision (Flash-Lite).
    Runs only when OCR.space fails, returns empty, or misses the Txn ID.
    Returns (parsed_dict_or_None, error_reason).
    """
    if not GEMINI_API_KEY:
        return None, "Gemini API key not configured"

    prompt = (
        "Extract receipt fields from this Ethiopian bank/payment screenshot. "
        "Return strict JSON only with keys: "
        "provider (one of CBE, Abyssinia, Telebirr, Dashen, CBE Birr, M-Pesa, Awash, Unknown), "
        "ref (exact transaction ID/reference like FT26..., DL..., CL..., carefully distinguish digit 0 vs letter O), "
        "amount (numeric string for the transferred amount before service fee, e.g. 399.00, or null), "
        "receiver (receiver name if visible, or null), "
        "raw_text (short plain text of key visible lines: bank name, payer, receiver, receiver account, amount, ref). "
        "IMPORTANT: If this is a Telebirr receipt transferring to a bank (says Telebirr or Ethio telecom or shows D/C 10-char Transaction Number), provider MUST be Telebirr. "
        "If it says Bank of Abyssinia or Within BOA, provider MUST be Abyssinia."
    )

    b64 = base64.b64encode(image_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0,
            "maxOutputTokens": 320,
            "responseMimeType": "application/json",
        },
    }

    client = get_gemini_client()
    last_err = "Gemini Vision failed"

    for model in GEMINI_VISION_MODELS:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        t0_vis = time.monotonic()
        try:
            resp = await client.post(
                url,
                params={"key": GEMINI_API_KEY},
                json=payload,
            )
            elapsed_vis_ms = int((time.monotonic() - t0_vis) * 1000)
            if resp.status_code in (404, 429, 500, 502, 503, 504):
                last_err = f"Gemini {model} HTTP {resp.status_code}"
                logger.warning("Gemini Vision fallback %s returned HTTP %s", model, resp.status_code)
                continue
            if resp.status_code != 200:
                last_err = f"Gemini {model} HTTP {resp.status_code}"
                logger.warning("Gemini Vision %s failed HTTP %s: %s", model, resp.status_code, resp.text[:250])
                return None, last_err

            body = resp.json()
            try:
                from services.ai_usage import extract_gemini_usage, schedule_ai_usage_log
                schedule_ai_usage_log(
                    feature="receipt_vision",
                    model=model,
                    usage=extract_gemini_usage(body),
                    latency_ms=elapsed_vis_ms,
                    status="ok",
                )
            except Exception:
                pass
            candidates = body.get("candidates") or []
            if not candidates:
                last_err = "Gemini Vision returned no candidates"
                continue

            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(str(p.get("text") or "") for p in parts).strip()
            if not text:
                last_err = "Gemini Vision returned empty text"
                continue

            # Strip markdown code fences if present
            if text.startswith("```"):
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()

            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                last_err = "Gemini Vision returned non-object JSON"
                continue

            logger.info(
                "Gemini Vision extracted receipt via %s: provider=%s ref=%s amt=%s",
                model,
                parsed.get("provider"),
                parsed.get("ref"),
                parsed.get("amount"),
            )
            return parsed, ""
        except httpx.ReadTimeout:
            last_err = f"Gemini {model} timed out"
            logger.warning("Gemini Vision %s timed out", model)
        except Exception as exc:
            last_err = f"Gemini {model}: {type(exc).__name__}"
            logger.warning("Gemini Vision %s error: %s", model, exc)

    return None, last_err


# ─────────────────────────────────────────────
# OCR TEXT HELPERS
# ─────────────────────────────────────────────

def _clean_for_matching(raw: str) -> str:
    return re.sub(
        r"[^A-Z0-9\n\s:\-_/().]",
        " ",
        (raw or "").upper(),
    )


def _detect_provider(up: str) -> str:
    """
    Detect provider conservatively.

    Detection order matters:
    Abyssinia must be checked before generic D-prefix Telebirr logic.
    """

    if any(
        key in up
        for key in (
            "BANK OF ABYSSINIA",
            "ABYSSINIA",
            "BOA",
        )
    ):
        return "Abyssinia"

    # Telebirr must be checked before CBE because Telebirr-to-Bank transfers
    # print "Commercial Bank of Ethiopia" in the recipient Bank Name row.
    if any(
        key in up
        for key in (
            "TELEBIRR",
            "ETHIO TELECOM",
            "TELE BIRR",
        )
    ):
        return "Telebirr"

    if any(
        key in up
        for key in (
            "COMMERCIAL BANK OF ETHIOPIA",
            "COMMERCIAL BANK",
            "CBE MOBILE",
            "CBE ",
            "CBE\n",
            "BRECIEPT",
        )
    ):
        return "CBE"

    # CBE SMS references commonly begin with FT2...
    if re.search(r"\bFT[A-Z0-9]{8,14}\b", up):
        return "CBE"

    if any(
        key in up
        for key in (
            "DASHEN",
            "AMOLE",
        )
    ):
        return "Dashen"

    if any(
        key in up
        for key in (
            "CBE BIRR",
            "CBEBIRR",
        )
    ):
        return "CBE Birr"

    if any(
        key in up
        for key in (
            "M-PESA",
            "MPESA",
            "M PESA",
        )
    ):
        return "M-Pesa"

    if "AWASH" in up:
        return "Awash"

    return "Unknown"


# ─────────────────────────────────────────────
# REFERENCE EXTRACTION
# ─────────────────────────────────────────────

def _extract_cbe(up: str) -> str | None:
    patterns = (
        r"\b(FT[A-Z0-9]{8,14})\b",
        r"F\s*T\s*([A-Z0-9]{8,14})",
        r"(?:TRANSACTION\s*ID|TRANSACTION\s*REFERENCE|REFERENCE\s*ID)"
        r"[:\s#-]+(FT[A-Z0-9]{8,14})",
    )

    for pattern in patterns:
        match = re.search(pattern, up)
        if not match:
            continue

        value = match.group(1)
        if pattern.startswith("F\\s"):
            value = "FT" + value

        return value.replace(" ", "").strip().upper()

    return None


def _extract_abyssinia(up: str) -> str | None:
    patterns = (
        r"(?:TRANSACTION\s*(?:NUMBER|NO|ID|REFERENCE)|REFERENCE\s*(?:NUMBER|NO|ID))"
        r"[:\s#-]+([A-Z0-9]{8,18})",
        r"\b(FT[A-Z0-9]{8,14})\b",
        r"\b(DH[A-Z0-9]{8,16})\b",
    )

    for pattern in patterns:
        match = re.search(pattern, up)
        if match:
            return match.group(1).strip().upper()

    return None


def _extract_dashen(up: str) -> str | None:
    patterns = (
        r"(?:TRANSACTION\s*(?:ID|NO|NUMBER)|REFERENCE\s*(?:ID|NO|NUMBER))"
        r"[:\s#-]+([A-Z0-9]{10,20})",
        r"\b([0-9]{14,20})\b",
    )

    for pattern in patterns:
        match = re.search(pattern, up)
        if match:
            return match.group(1).strip().upper()

    return None


_JUNK_REF_WORDS = {
    "COMMERCIAL", "ETHIOPIA", "ETHIOTELECOM", "TELECOM", "CUSTOMER",
    "COMPLETED", "TRANSACTION", "TRANSFER", "PAYMENT", "RECEIPT",
    "REFERENCE", "ACCOUNT", "NUMBER", "INVOICE", "ABYSSINIA",
    "DASHENBANK", "AWASHBANK", "TELEBIRR", "INDIVIDUAL", "SUCCESSFUL",
    "SUCCESS", "BENEFICIARY", "CREDITED", "SETTLED", "DETAILS",
}


def _is_plausible_ref(val: str | None) -> bool:
    if not val:
        return False
    clean = re.sub(r"[^A-Z0-9]", "", str(val).upper())
    if len(clean) < 8 or clean in _JUNK_REF_WORDS:
        return False
    # Real Ethiopian bank/Telebirr transaction IDs always contain digits
    return any(ch.isdigit() for ch in clean)


def _decode_qr_from_bytes(image_bytes: bytes) -> str:
    """
    Decode QR payload directly from receipt image bytes using OpenCV.
    Memory-capped for 512 MB hosts: downscales large screenshots first and
    caps any crop upscale so buffers stay small (~10-15 MB peak).
    """
    if _cv2 is None or _np is None or not image_bytes:
        return ""

    arr = img = crop = gray = up = th = None
    try:
        arr = _np.frombuffer(image_bytes, dtype=_np.uint8)
        img = _cv2.imdecode(arr, _cv2.IMREAD_COLOR)
        del arr
        arr = None
        if img is None:
            return ""

        # Cap full-image width first to avoid huge buffers on phone screenshots
        h, w = img.shape[:2]
        if w > 1100:
            scale_down = 1100.0 / w
            img = _cv2.resize(
                img,
                (1100, max(1, int(h * scale_down))),
                interpolation=_cv2.INTER_AREA,
            )

        det = _cv2.QRCodeDetector()
        data, _, _ = det.detectAndDecode(img)
        if data and data.strip():
            return data.strip()

        h, _ = img.shape[:2]
        crop = img[int(h * 0.45):, :]
        gray = _cv2.cvtColor(crop, _cv2.COLOR_BGR2GRAY)
        del crop, img
        crop = img = None

        data, _, _ = det.detectAndDecode(gray)
        if data and data.strip():
            return data.strip()

        ch, cw = gray.shape[:2]
        max_dim = max(ch, cw)
        if max_dim < 1500 and max_dim > 0:
            # Single bounded upscale (at most 1.5x, never above 1500px)
            safe_scale = min(1.5, 1500.0 / max_dim)
            if safe_scale > 1.05:
                up = _cv2.resize(gray, None, fx=safe_scale, fy=safe_scale, interpolation=_cv2.INTER_CUBIC)
                data, _, _ = det.detectAndDecode(up)
                if data and data.strip():
                    return data.strip()
                _, th = _cv2.threshold(up, 0, 255, _cv2.THRESH_BINARY + _cv2.THRESH_OTSU)
                del up
                up = None
                data, _, _ = det.detectAndDecode(th)
                if data and data.strip():
                    return data.strip()
    except Exception as exc:
        logger.debug("QR decode failed: %s", exc)
    finally:
        del arr, img, crop, gray, up, th
    return ""


def _extract_cbe_qr_id(qr_url: str) -> str:
    m = re.search(r"mbreciept\.cbe\.com\.et/(v2-[A-Za-z0-9_-]+)", str(qr_url or ""), flags=re.I)
    return m.group(1) if m else ""


def _extract_telebirr_qr_ref(qr_url: str) -> str:
    m = re.search(r"transactioninfo\.ethiotelecom\.et/receipt/([A-Z0-9]{8,16})", str(qr_url or ""), flags=re.I)
    return m.group(1).upper() if m else ""


def _extract_awash_url(text: str) -> str:
    m = re.search(r"(https?://awashpay\.awashbank\.com:8225/[A-Za-z0-9_-]+)", str(text or ""), flags=re.I)
    return m.group(1) if m else ""


def _extract_telebirr(up: str, raw: str) -> str | None:
    # Prefer Telebirr-specific labels first.
    labels = (
        "TRANSACTION NUMBER",
        "TRANSACTION NO",
        "TRANSACTION ID",
        "INVOICE NO",
        "INVOICE NUMBER",
        "REF NO",
        "REFERENCE NO",
    )

    for label in labels:
        match = re.search(
            rf"{label}[:\s#-]+([A-Z0-9]{{8,16}})",
            up,
        )
        if match and _is_plausible_ref(match.group(1)):
            return match.group(1).strip().upper()

    # Amharic label.
    match = re.search(
        r"የግብይት\s*ቁጥር[:\s]+([A-Z0-9a-z]{8,16})",
        raw or "",
        re.UNICODE,
    )
    if match and _is_plausible_ref(match.group(1)):
        return match.group(1).strip().upper()

    # Telebirr C/D-prefix fallback (Telebirr-to-Telebirr starts with D..., Transfer-to-Bank starts with C...).
    match = re.search(r"\b([CD][A-Z0-9]{9})\b", up)
    if match:
        return match.group(1).strip().upper()

    return None


def _extract_generic_reference(up: str) -> str | None:
    patterns = (
        r"(?:TRANSACTION\s*(?:ID|NO|NUMBER)|REFERENCE\s*(?:ID|NO|NUMBER)|REF\s*NO)"
        r"[:\s#-]+([A-Z0-9]{8,20})",
        r"\b(FT[A-Z0-9]{8,14})\b",
        r"\b(DH[A-Z0-9]{8,16})\b",
    )

    for pattern in patterns:
        match = re.search(pattern, up)
        if match:
            return match.group(1).strip().upper()

    return None


def _extract_account_suffix(
    raw: str,
    provider: str,
) -> str | None:
    """
    Extract secondary account suffix when visible.

    Abyssinia uses 5 digits.
    CBE uses configured receiver suffix for compatibility.
    """
    if provider == "Abyssinia":
        match = re.search(
            r"(?:BANK\s*ACCOUNT\s*NUMBER|ACCOUNT\s*NUMBER|ACCOUNT\s*NO)"
            r"[:\s#-]+([0-9]{5,20})",
            raw.upper(),
        )
        if match:
            return match.group(1)[-5:]

        return ABYSSINIA_SUFFIX or None

    if provider == "CBE":
        return CBE_SUFFIX or None

    return None


def _extract_phone_number(raw: str) -> str | None:
    compact = re.sub(r"[\s\-()]", "", raw or "")

    match = re.search(r"\b(2519\d{8})\b", compact)
    if match:
        return match.group(1)

    match = re.search(r"\b(09\d{8})\b", compact)
    if match:
        return "251" + match.group(1)[1:]

    return CBEBIRR_PHONE_NUMBER or None


def _extract_amount_fallback(raw: str) -> str | None:
    """
    OCR-only fallback for display.

    Prefer amounts explicitly tied to ETB/Birr rather than the largest number,
    which could be an account number.
    """
    text = raw or ""

    patterns = (
        r"\bETB\s*([0-9][0-9,]*(?:\.\d{1,2})?)",
        r"\b([0-9][0-9,]*(?:\.\d{1,2})?)\s*ETB\b",
        r"\bAMOUNT(?:\s+DEBITED)?[:\s]+(?:ETB\s*)?([0-9][0-9,]*(?:\.\d{1,2})?)",
        r"\bTOTAL\s+AMOUNT\s+DEBITED[:\s]+(?:ETB\s*)?([0-9][0-9,]*(?:\.\d{1,2})?)",
    )

    candidates: list[str] = []

    for pattern in patterns:
        candidates.extend(
            re.findall(
                pattern,
                text,
                flags=re.IGNORECASE,
            )
        )

    if not candidates:
        return None

    def to_float(value: str) -> float:
        try:
            return float(value.replace(",", ""))
        except Exception:
            return -1.0

    # The largest ETB-tagged amount is usually the total debit.
    best = max(candidates, key=to_float)
    return best


# ─────────────────────────────────────────────
# PUBLIC OCR HOOK
# ─────────────────────────────────────────────

async def extract_local_data(
    img_stream: io.BytesIO,
) -> dict:
    """
    preprocess -> OCR.space -> provider/ref/secondary extraction.
    Automatically falls back to Gemini Vision if OCR.space fails,
    returns empty text, or misses a valid transaction reference.

    Original keys preserved:
      provider
      ref
      amount_fallback
      raw_text

    Additional keys:
      suffix
      phone_number
      ocr_source  ('ocr_space' | 'gemini_vision' | 'none')
      ocr_error   (short plain-English reason when OCR failed)
    """
    loop = asyncio.get_running_loop()

    # Read raw bytes once so QR decoding sees full sharp pixels before JPEG recompression
    img_stream.seek(0)
    raw_input_bytes = img_stream.read()
    img_stream.seek(0)

    # Decode QR code & preprocess OCR in parallel threads
    qr_task = loop.run_in_executor(None, _decode_qr_from_bytes, raw_input_bytes)
    img_task = loop.run_in_executor(None, _preprocess_for_ocr, img_stream)
    qr_url, image_bytes = await asyncio.gather(qr_task, img_task)

    raw, ocr_err = await _ocr_space_detailed(image_bytes)
    ocr_source = "ocr_space" if raw.strip() else "none"
    up = _clean_for_matching(raw)

    provider = _detect_provider(up)
    ref: str | None = None

    if provider == "CBE":
        ref = _extract_cbe(up)

    elif provider == "Abyssinia":
        ref = _extract_abyssinia(up)

    elif provider == "Dashen":
        ref = _extract_dashen(up)

    elif provider == "Telebirr":
        ref = _extract_telebirr(up, raw)

    elif provider in ("CBE Birr", "M-Pesa"):
        ref = _extract_generic_reference(up)

    else:
        ref = _extract_generic_reference(up)
        if ref and ref.startswith("FT"):
            provider = "CBE"

    if ref and not _is_plausible_ref(ref):
        ref = None

    # Enrich provider/ref immediately from QR payload (works even when OCR fails!)
    if qr_url:
        if _extract_cbe_qr_id(qr_url):
            if provider == "Unknown":
                provider = "CBE"
        elif _extract_telebirr_qr_ref(qr_url):
            provider = "Telebirr"
            if not ref:
                ref = _extract_telebirr_qr_ref(qr_url)
                ocr_source = "qr_code"
                ocr_err = ""
        elif _extract_awash_url(qr_url):
            provider = "Awash"

    # Also capture Awash receipt URL directly from OCR text if printed
    if not qr_url:
        awash_from_ocr = _extract_awash_url(raw)
        if awash_from_ocr:
            qr_url = awash_from_ocr
            if provider == "Unknown":
                provider = "Awash"

    amount_fallback = _extract_amount_fallback(raw)

    # Automatic Gemini Vision fallback when OCR.space fails or misses the Txn ID
    # (Skip Gemini call if we already decoded a live CBE v2 QR URL — instant 0.2s verification!)
    gemini_err = ""
    has_cbe_qr = bool(_extract_cbe_qr_id(qr_url))
    if (not ref or len(str(ref).strip()) < 8) and not has_cbe_qr:
        if not ocr_err:
            ocr_err = "OCR.space didn't find a Txn ID"
        g_data, gemini_err = await _gemini_vision_extract(image_bytes)
        if isinstance(g_data, dict):
            g_ref_raw = str(g_data.get("ref") or "").strip().upper()
            g_ref = re.sub(r"[^A-Z0-9]", "", g_ref_raw)
            g_prov = str(g_data.get("provider") or "").strip()
            g_raw = str(g_data.get("raw_text") or "").strip()
            g_recv = str(g_data.get("receiver") or "").strip()
            g_amt = g_data.get("amount")

            allowed_providers = {
                "CBE", "Abyssinia", "Telebirr", "Dashen",
                "CBE Birr", "M-Pesa", "Awash", "Unknown",
            }
            if g_ref and len(g_ref) >= 8:
                ref = g_ref
                ocr_source = "gemini_vision"
                ocr_err = ""
                if g_prov in allowed_providers and g_prov != "Unknown":
                    provider = g_prov
                elif provider == "Unknown" and g_raw:
                    provider = _detect_provider(_clean_for_matching(g_raw))
                    if provider == "Unknown" and ref.startswith("FT"):
                        provider = "CBE"
                # Merge Gemini text so receiver/suffix helpers still have full context
                extra_bits = [bit for bit in (g_raw, f"Receiver: {g_recv}" if g_recv else "") if bit]
                if extra_bits:
                    raw = (raw + "\n" + "\n".join(extra_bits)).strip() if raw else "\n".join(extra_bits)
                if g_amt not in (None, "", "null"):
                    m_amt = re.search(r"[0-9][0-9,]*(?:\.\d{1,2})?", str(g_amt))
                    if m_amt:
                        amount_fallback = m_amt.group(0)
            elif g_raw and not raw.strip():
                raw = g_raw
                ocr_source = "gemini_vision"
                if g_prov in allowed_providers and g_prov != "Unknown":
                    provider = g_prov

    if (not ref or len(str(ref).strip()) < 8) and not has_cbe_qr:
        parts = [p for p in (ocr_err, gemini_err) if p]
        final_ocr_err = " · ".join(parts) if parts else "No Txn ID visible in image"
    else:
        final_ocr_err = ""

    suffix = _extract_account_suffix(raw, provider)
    phone_number = _extract_phone_number(raw)

    return {
        "provider": provider,
        "ref": ref,
        "amount_fallback": amount_fallback,
        "raw_text": raw,
        "suffix": suffix,
        "phone_number": phone_number,
        "ocr_source": "qr_code" if (has_cbe_qr and ocr_source == "none") else ocr_source,
        "ocr_error": final_ocr_err,
        "qr_url": qr_url,
    }


# ─────────────────────────────────────────────
# VERITAS RESPONSE NORMALIZATION
# ─────────────────────────────────────────────

def _walk_objects(value: Any):
    """Yield nested dictionaries recursively."""
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_objects(child)

    elif isinstance(value, list):
        for child in value:
            yield from _walk_objects(child)


def _deep_find(
    payload: Any,
    keys: tuple[str, ...],
) -> Any:
    wanted = {key.lower() for key in keys}

    for obj in _walk_objects(payload):
        for key, value in obj.items():
            if str(key).lower() in wanted and value not in (
                None,
                "",
                [],
                {},
            ):
                return value

    return None


def _to_amount(value: Any) -> float:
    if value is None:
        return 0.0

    if isinstance(value, (int, float)):
        return float(value)

    text = str(value)
    match = re.search(
        r"-?[0-9][0-9,]*(?:\.\d+)?",
        text,
    )

    if not match:
        return 0.0

    try:
        return float(
            match.group(0).replace(",", "")
        )
    except Exception:
        return 0.0


def _raw_success(raw: dict) -> bool:
    value = raw.get("success")

    if value is True:
        return True

    if isinstance(value, str):
        return value.strip().lower() in {
            "true",
            "success",
            "verified",
            "valid",
        }

    status = _deep_find(
        raw,
        (
            "status",
            "verificationStatus",
            "verification_status",
        ),
    )

    if isinstance(status, str):
        return status.strip().lower() in {
            "success",
            "verified",
            "valid",
            "completed",
        }

    return False


def _extract_error_message(
    raw: Any,
    fallback: str = "",
) -> str:
    if isinstance(raw, dict):
        value = _deep_find(
            raw,
            (
                "error",
                "message",
                "detail",
                "reason",
                "errorMessage",
                "error_message",
            ),
        )
        if value:
            return str(value)

    return fallback


def _normalize_veritas_response(
    raw: dict,
    provider: str,
    reference: str,
) -> dict:
    """
    Normalize provider-specific Veritas response envelopes.

    Backward compatibility:
    - success stays available.
    - normalized fields exist top-level.
    - same normalized fields are mirrored under data.
    - original API body is retained as raw_response.
    """

    success = _raw_success(raw)

    payer = _deep_find(
        raw,
        (
            "payer",
            "payerName",
            "payer_name",
            "sender",
            "senderName",
            "sender_name",
            "debitedPartyName",
            "debited_party_name",
            "fromAccountName",
            "from_account_name",
            "customerName",
        ),
    )

    receiver = _deep_find(
        raw,
        (
            "receiver",
            "receiverName",
            "receiver_name",
            "creditedPartyName",
            "credited_party_name",
            "beneficiary",
            "beneficiaryName",
            "beneficiary_name",
            "toAccountName",
            "to_account_name",
            "merchantName",
            "merchant_name",
        ),
    )

    amount = _deep_find(
        raw,
        (
            "amount",
            "transactionAmount",
            "transaction_amount",
            "paidAmount",
            "paid_amount",
            "totalAmount",
            "total_amount",
        ),
    )

    date = _deep_find(
        raw,
        (
            "date",
            "transactionDate",
            "transaction_date",
            "transactionTime",
            "transaction_time",
            "timestamp",
            "createdAt",
            "created_at",
        ),
    )

    api_reference = _deep_find(
        raw,
        (
            "reference",
            "referenceId",
            "reference_id",
            "transactionId",
            "transaction_id",
            "transactionNumber",
            "transaction_number",
            "receiptNumber",
            "receipt_number",
        ),
    )

    normalized = {
        "success": success,
        "verification_state": (
            "verified" if success else "rejected"
        ),
        "provider": provider,
        "reference": str(
            api_reference or reference
        ).strip(),
        "payer": str(payer or "Unknown").strip(),
        "receiver": str(receiver or "N/A").strip(),
        "amount": _to_amount(amount),
        "date": str(date).strip() if date else None,
        "error": (
            None
            if success
            else _extract_error_message(raw)
        ),
        "raw_response": raw,
    }

    # Old code may expect bank_data["data"]["amount"].
    normalized["data"] = {
        "provider": normalized["provider"],
        "reference": normalized["reference"],
        "payer": normalized["payer"],
        "receiver": normalized["receiver"],
        "amount": normalized["amount"],
        "date": normalized["date"],
    }

    return normalized


# ─────────────────────────────────────────────
# ERROR CLASSIFICATION
# ─────────────────────────────────────────────

_TEMPORARY_ERROR_MARKERS = (
    "timeout",
    "timed out",
    "temporarily",
    "temporary",
    "unavailable",
    "upstream",
    "provider error",
    "provider failure",
    "service unavailable",
    "connection",
    "network",
    "try again",
    "failed to fetch",
    "gateway",
    "rate limit",
    "too many requests",
    "public verification limit reached",
    "create a workspace",
    "puppeteer",
    "chrome",
    "could not find chrome",
)

_CONCLUSIVE_REJECT_MARKERS = (
    "not found",
    "invalid reference",
    "invalid transaction",
    "transaction does not exist",
    "reference does not exist",
    "receipt does not exist",
    "no transaction",
    "unknown reference",
)


def _looks_temporary(message: str) -> bool:
    lower = (message or "").lower()
    return any(
        marker in lower
        for marker in _TEMPORARY_ERROR_MARKERS
    )


def _looks_conclusive_reject(message: str) -> bool:
    lower = (message or "").lower()
    return any(
        marker in lower
        for marker in _CONCLUSIVE_REJECT_MARKERS
    )


def _manual_review_response(
    *,
    provider: str,
    reference: str,
    error: str,
    http_status: int | None = None,
    raw_response: Any = None,
) -> dict:
    result = {
        "success": False,
        "verification_state": "unavailable",
        "provider": provider,
        "reference": reference,
        "payer": "Unknown",
        "receiver": "N/A",
        "amount": 0.0,
        "date": None,
        "error": error,
        "http_status": http_status,
        "raw_response": raw_response,
    }

    result["data"] = {
        "provider": provider,
        "reference": reference,
        "payer": "Unknown",
        "receiver": "N/A",
        "amount": 0.0,
        "date": None,
    }

    return result


# ─────────────────────────────────────────────
# VERITAS PAYLOADS
# ─────────────────────────────────────────────

def _build_universal_payload(
    reference: str,
    provider: str,
) -> dict:
    clean_ref = reference.strip()
    payload: dict[str, str] = {
        "reference": clean_ref,
    }

    if provider == "Abyssinia" and ABYSSINIA_SUFFIX:
        payload["suffix"] = ABYSSINIA_SUFFIX
    elif (provider == "CBE" or clean_ref.startswith("FT")) and CBE_SUFFIX:
        payload["suffix"] = CBE_SUFFIX
    elif provider == "CBE Birr" and CBEBIRR_PHONE_NUMBER:
        payload["phoneNumber"] = CBEBIRR_PHONE_NUMBER

    return payload


def _build_dedicated_payload(
    reference: str,
    provider: str,
) -> dict | None:
    reference = reference.strip()

    if provider == "CBE":
        payload = {"reference": reference}
        if CBE_SUFFIX:
            payload["accountSuffix"] = CBE_SUFFIX
        return payload

    if provider == "Telebirr":
        return {"reference": reference}

    if provider == "Dashen":
        return {"reference": reference}

    if provider == "Abyssinia":
        if not ABYSSINIA_SUFFIX:
            return None
        return {
            "reference": reference,
            "suffix": ABYSSINIA_SUFFIX,
        }

    if provider == "CBE Birr":
        if not CBEBIRR_PHONE_NUMBER:
            return None
        return {
            "receiptNumber": reference,
            "phoneNumber": CBEBIRR_PHONE_NUMBER,
        }

    if provider == "M-Pesa":
        return {"reference": reference}

    return None


# ─────────────────────────────────────────────
# VERITAS HTTP CALL
# ─────────────────────────────────────────────

async def _call_veritas(
    url: str,
    payload: dict,
    fallback_url: str | None = None,
) -> tuple[int | None, dict | None, str | None]:
    """
    Return (status_code, json_body, transport_error) with automatic multi-endpoint failover.
    """
    client = get_verify_client()

    urls_to_try = [url]
    if fallback_url and fallback_url != url:
        urls_to_try.append(fallback_url)

    last_status, last_body, last_err = None, None, None

    for target_url in urls_to_try:
        try:
            resp = await client.post(
                target_url,
                json=payload,
            )
            try:
                body = resp.json()
            except Exception:
                body = None

            logger.info(
                "Veritas response url=%s status=%s body=%s",
                target_url,
                resp.status_code,
                (body if body is not None else resp.text[:500]),
            )

            # If rate limit (429), gateway/server error (5xx), or scraper crash (422 Puppeteer/Chrome), try fallback endpoint
            is_scraper_crash = resp.status_code == 422 and any(
                w in (resp.text or "").lower() for w in ("puppeteer", "chrome", "could not find", "scraper", "timeout")
            )
            is_retryable_failure = resp.status_code in (429, 500, 502, 503, 504) or is_scraper_crash

            if is_retryable_failure and target_url != urls_to_try[-1]:
                logger.warning(
                    "Veritas endpoint %s returned %s, failing over to backup %s",
                    target_url,
                    resp.status_code,
                    urls_to_try[-1],
                )
                continue

            return resp.status_code, body, None

        except (httpx.ReadTimeout, httpx.ConnectTimeout, httpx.NetworkError) as exc:
            last_err = f"Network error: {exc}"
            if target_url != urls_to_try[-1]:
                logger.warning(
                    "Veritas endpoint %s network error (%s), trying fallback %s",
                    target_url,
                    exc,
                    urls_to_try[-1],
                )
                continue
            return None, None, last_err

        except Exception as exc:
            logger.exception("Unexpected Veritas request error.")
            return None, None, f"{type(exc).__name__}: {exc}"

    return last_status, last_body, last_err


# ─────────────────────────────────────────────
# FREE DIRECT CBE PDF VERIFICATION (0 VERITAS CREDITS)
# ─────────────────────────────────────────────

def _parse_cbe_pdf_bytes(pdf_bytes: bytes, fallback_ref: str) -> dict | None:
    """Parse an official CBE VAT receipt PDF into the normalized verification dict."""
    if _PdfReader is None or not pdf_bytes.startswith(b"%PDF"):
        return None

    try:
        reader = _PdfReader(io.BytesIO(pdf_bytes))
        if not reader.pages:
            return None
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
    except Exception as exc:
        logger.warning("Failed to parse CBE direct PDF for %s: %s", fallback_ref, exc)
        return None

    if not text.strip():
        return None

    def _grab(pattern: str) -> str:
        m = re.search(pattern, text, flags=re.IGNORECASE)
        return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""

    payer = _grab(r"\bPayer\s+([^\n]+)")
    receiver = _grab(r"\bReceiver\s+([^\n]+)")
    ref_val = (
        _grab(r"Reference No\.\s*\(VAT Invoice No\)\s+([A-Z0-9]{8,18})")
        or _grab(r"VAT Receipt No:\s*([A-Z0-9]{8,18})")
        or fallback_ref
    ).upper()
    amt_raw = _grab(r"Transferred Amount\s+([0-9][0-9,]*(?:\.\d{1,2})?)\s*ETB")
    date_raw = _grab(r"Payment Date\s*&\s*Time\s+([^\n]+)")
    reason_raw = _grab(r"Reason\s*/\s*Type of service\s+([^\n]+)")

    amount = _to_amount(amt_raw)
    if amount <= 0 or not receiver:
        return None

    iso_date: str | None = date_raw or None
    if date_raw:
        for fmt in ("%m/%d/%Y, %I:%M:%S %p", "%d/%m/%Y, %I:%M:%S %p", "%m/%d/%Y, %H:%M:%S"):
            try:
                dt = datetime.strptime(date_raw.strip(), fmt)
                iso_date = dt.replace(tzinfo=timezone.utc).isoformat()
                break
            except Exception:
                continue

    return {
        "success": True,
        "verification_state": "verified",
        "source": "cbe_direct",
        "provider": "CBE",
        "reference": ref_val,
        "payer": payer or "Verified Payer",
        "receiver": receiver,
        "amount": amount,
        "date": iso_date,
        "reason": reason_raw,
        "error": None,
        "raw_response": {
            "source": "cbe_direct",
            "payer": payer,
            "receiver": receiver,
            "amount": amount,
            "date": date_raw,
            "reference": ref_val,
            "reason": reason_raw,
        },
        "data": {
            "provider": "CBE",
            "reference": ref_val,
            "payer": payer or "Verified Payer",
            "receiver": receiver,
            "amount": amount,
            "date": iso_date,
        },
    }


async def _verify_cbe_direct(reference: str) -> dict | None:
    """
    Free official CBE PDF check before Veritas for FT... references.
    Handles classic OCR 'O' vs '0' swaps safely (only on verified PDF hits).
    Returns normalized dict on verified hit, or None to fall through to Veritas.
    """
    if not CBE_SUFFIX or _PdfReader is None:
        return None

    clean_ref = reference.strip().upper()
    if not clean_ref.startswith("FT"):
        return None

    candidates = [clean_ref]
    # Classic OCR typo: letter 'O' instead of digit '0' after FT26 prefix
    if len(clean_ref) > 4 and "O" in clean_ref[4:]:
        alt_ref = clean_ref[:4] + clean_ref[4:].replace("O", "0")
        if alt_ref not in candidates:
            candidates.append(alt_ref)

    client = get_cbe_direct_client()
    loop = asyncio.get_running_loop()

    for cand in candidates:
        url = f"{CBE_DIRECT_URL}?id={cand}{CBE_SUFFIX}"
        try:
            resp = await client.get(url)
            ctype = (resp.headers.get("content-type") or "").lower()
            if resp.status_code == 200 and ("pdf" in ctype or resp.content[:4] == b"%PDF"):
                parsed = await loop.run_in_executor(None, _parse_cbe_pdf_bytes, resp.content, cand)
                if parsed and parsed.get("success"):
                    logger.info(
                        "Direct CBE PDF verified ref=%s (input=%s) amt=%.2f receiver=%s (0 Veritas credits)",
                        parsed["reference"],
                        clean_ref,
                        parsed["amount"],
                        parsed["receiver"],
                    )
                    return parsed
        except Exception as exc:
            logger.debug("Direct CBE PDF lookup failed for %s: %s", cand, exc)

    return None


async def _verify_cbe_qr_v2(qr_url: str) -> dict | None:
    """
    Free official CBE v2 QR JSON check (mbreciept.cbe.com.et/api/receipt/v2-...).
    Fast (~0.2s), no browser needed, works even when apps.cbe.com.et:100 returns 502.
    """
    qr_id = _extract_cbe_qr_id(qr_url)
    if not qr_id:
        return None

    client = get_cbe_direct_client()
    api_url = f"https://mbreciept.cbe.com.et/api/receipt/{qr_id}"
    try:
        resp = await client.get(api_url, headers={"User-Agent": "Mozilla/5.0"})
        if resp.status_code != 200:
            return None
        body = resp.json()
        pay = body.get("payment") if isinstance(body, dict) else None
        if not isinstance(pay, dict):
            return None

        status = str(pay.get("status") or "").strip().upper()
        if status not in ("COMPLETED", "SUCCESS", "SUCCESSFUL"):
            return None

        payer = str(pay.get("payer") or (body.get("customer") or {}).get("name") or "Verified Payer").strip()
        receiver = str(pay.get("receiver") or "").strip()
        ref_val = str(pay.get("referenceNo") or "").strip().upper()
        amount = _to_amount(pay.get("amount"))
        date_raw = str(pay.get("dateTime") or "").strip()
        reason_raw = str(pay.get("reason") or "").strip()

        if amount <= 0 or not receiver or not ref_val:
            return None

        iso_date: str | None = date_raw or None
        if date_raw:
            for fmt in ("%b %d, %Y, %I:%M %p", "%B %d, %Y, %I:%M %p", "%m/%d/%Y, %I:%M:%S %p"):
                try:
                    dt = datetime.strptime(date_raw, fmt)
                    iso_date = dt.replace(tzinfo=timezone.utc).isoformat()
                    break
                except Exception:
                    continue

        logger.info(
            "Direct CBE v2 QR verified ref=%s amt=%.2f receiver=%s (0 Veritas credits)",
            ref_val,
            amount,
            receiver,
        )
        return {
            "success": True,
            "verification_state": "verified",
            "source": "cbe_qr_v2",
            "provider": "CBE",
            "reference": ref_val,
            "payer": payer,
            "receiver": receiver,
            "amount": amount,
            "date": iso_date,
            "reason": reason_raw,
            "error": None,
            "raw_response": {"source": "cbe_qr_v2", "qr_id": qr_id, "payment": pay},
            "data": {
                "provider": "CBE",
                "reference": ref_val,
                "payer": payer,
                "receiver": receiver,
                "amount": amount,
                "date": iso_date,
            },
        }
    except Exception as exc:
        logger.debug("Direct CBE v2 QR lookup failed for %s: %s", qr_id, exc)
        return None


async def _verify_telebirr_direct(reference: str, qr_url: str = "") -> dict | None:
    """
    Free official Ethio Telecom Telebirr receipt page check (0 Veritas credits).
    Verifies completed bank-transfer receipts directly from transactioninfo.ethiotelecom.et.
    """
    clean_ref = (_extract_telebirr_qr_ref(qr_url) or reference or "").strip().upper()
    if not clean_ref or len(clean_ref) < 8 or not clean_ref[0] in ("C", "D"):
        return None

    client = get_cbe_direct_client()
    url = f"https://transactioninfo.ethiotelecom.et/receipt/{clean_ref}"
    try:
        resp = await client.get(url, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
        if resp.status_code != 200 or len(resp.text) < 500:
            return None

        txt = re.sub(r"<style[^>]*>.*?</style>", " ", resp.text, flags=re.S | re.I)
        txt = re.sub(r"<script[^>]*>.*?</script>", " ", txt, flags=re.S | re.I)
        txt = re.sub(r"<[^>]+>", " | ", txt)
        txt = re.sub(r"\s+", " ", txt)

        if "completed" not in txt.lower():
            return None

        def _tgrab(pattern: str) -> str:
            m = re.search(pattern, txt, flags=re.I)
            return re.sub(r"\s+", " ", m.group(1)).strip(" |") if m else ""

        payer = _tgrab(r"Payer Name(?:\s*\|\s*)+([^|]+)")
        bank_acc = _tgrab(r"Bank account number(?:\s*\|\s*)+([^|]+)")
        credited = _tgrab(r"Credited Party name(?:\s*\|\s*)+([^|]+)")
        amt_raw = _tgrab(r"Settled Amount(?:\s*\|\s*)+[A-Z0-9]+(?:\s*\|\s*)+[^|]+(?:\s*\|\s*)+([0-9][0-9,]*(?:\.\d{1,2})?\s*Birr)")
        if not amt_raw:
            m_amt = re.search(r"([0-9][0-9,]*(?:\.\d{1,2})?)\s*Birr", txt, flags=re.I)
            amt_raw = m_amt.group(1) if m_amt else ""
        date_raw = _tgrab(r"(\d{2}-\d{2}-\d{4}\s+\d{2}:\d{2}:\d{2})")

        amount = _to_amount(amt_raw)
        if amount <= 0:
            return None

        # Use bank account field (e.g. "1000102216947 Mr Hilawe Semma Melesse") when present
        receiver = bank_acc or credited
        if not receiver:
            return None

        # Normalize Hilawe spelling variants ("Hilawe Semma" / account 1000102216947)
        if CBE_SUFFIX and CBE_SUFFIX in receiver:
            if "hilawe" not in receiver.lower():
                receiver = f"{receiver} (Hilawe Sema Melese)"

        iso_date: str | None = date_raw or None
        if date_raw:
            try:
                dt = datetime.strptime(date_raw, "%d-%m-%Y %H:%M:%S")
                iso_date = dt.replace(tzinfo=timezone.utc).isoformat()
            except Exception:
                pass

        logger.info(
            "Direct Telebirr receipt verified ref=%s amt=%.2f receiver=%s (0 Veritas credits)",
            clean_ref,
            amount,
            receiver,
        )
        return {
            "success": True,
            "verification_state": "verified",
            "source": "telebirr_direct",
            "provider": "Telebirr",
            "reference": clean_ref,
            "payer": payer or "Verified Payer",
            "receiver": receiver,
            "amount": amount,
            "date": iso_date,
            "error": None,
            "raw_response": {"source": "telebirr_direct", "payer": payer, "receiver": receiver, "amount": amount, "date": date_raw},
            "data": {
                "provider": "Telebirr",
                "reference": clean_ref,
                "payer": payer or "Verified Payer",
                "receiver": receiver,
                "amount": amount,
                "date": iso_date,
            },
        }
    except Exception as exc:
        logger.debug("Direct Telebirr lookup failed for %s: %s", clean_ref, exc)
        return None


async def _verify_awash_direct(qr_url: str) -> dict | None:
    """Free official Awash Bank receipt URL verification (0 Veritas credits)."""
    awash_url = _extract_awash_url(qr_url)
    if not awash_url:
        return None

    client = get_cbe_direct_client()
    try:
        resp = await client.get(awash_url, headers={"User-Agent": "Mozilla/5.0"}, follow_redirects=True)
        if resp.status_code != 200 or "transaction successful" not in resp.text.lower():
            return None

        txt = re.sub(r"<style[^>]*>.*?</style>", " ", resp.text, flags=re.S | re.I)
        txt = re.sub(r"<script[^>]*>.*?</script>", " ", txt, flags=re.S | re.I)
        txt = re.sub(r"<[^>]+>", " ", txt)
        txt = re.sub(r"\s+", " ", txt).strip()

        def _agrab(pattern: str) -> str:
            m = re.search(pattern, txt, flags=re.I)
            return m.group(1).strip() if m else ""

        payer = _agrab(r"Sender Name\s*:\s*([A-Za-z0-9\s.'/-]+?)\s*Sender Account")
        receiver = _agrab(r"Beneficiary name\s*:\s*([A-Za-z0-9\s.'/-]+?)\s*Beneficiary Account")
        amt_raw = _agrab(r"Amount\s*:\s*([0-9][0-9,]*(?:\.\d{1,2})?)\s*ETB")
        ref_val = _agrab(r"Transaction ID\s*:\s*([A-Z0-9]+)").upper()
        date_raw = _agrab(r"Transaction Time\s*:\s*([0-9:\-\sAPM]+?)\s*Transaction Type")

        amount = _to_amount(amt_raw)
        if amount <= 0 or not receiver or not ref_val:
            return None

        logger.info(
            "Direct Awash receipt verified ref=%s amt=%.2f receiver=%s (0 Veritas credits)",
            ref_val,
            amount,
            receiver,
        )
        return {
            "success": True,
            "verification_state": "verified",
            "source": "awash_direct",
            "provider": "Awash",
            "reference": ref_val,
            "payer": payer or "Verified Payer",
            "receiver": receiver,
            "amount": amount,
            "date": date_raw or None,
            "error": None,
            "raw_response": {"source": "awash_direct", "payer": payer, "receiver": receiver, "amount": amount, "date": date_raw, "reference": ref_val},
            "data": {
                "provider": "Awash",
                "reference": ref_val,
                "payer": payer or "Verified Payer",
                "receiver": receiver,
                "amount": amount,
                "date": date_raw or None,
            },
        }
    except Exception as exc:
        logger.debug("Direct Awash lookup failed for %s: %s", awash_url, exc)
        return None


# ─────────────────────────────────────────────
# PUBLIC VERIFICATION HOOK
# ─────────────────────────────────────────────

async def verify_external(
    reference: str,
    provider: str,
    max_attempts: int = 2,
    qr_url: str = "",
) -> dict:
    """
    Verify one payment reference.

    Order:
    1. Free direct bank QR / receipt checks (0 Veritas credits):
       - CBE v2 QR JSON (mbreciept.cbe.com.et/api/receipt/v2-...)
       - CBE Direct PDF (apps.cbe.com.et:100/?id={ref}{CBE_SUFFIX})
       - Telebirr official receipt page (transactioninfo.ethiotelecom.et/receipt/{ref})
       - Awash official receipt page (awashpay.awashbank.com:8225/...)
    2. Veritas universal /verify.
    3. Single controlled dedicated Veritas endpoint fallback.
    4. API/provider outages return verification_state='unavailable'.
    """

    reference = str(reference or "").strip().upper()
    provider = str(provider or "Unknown").strip()
    qr_url = str(qr_url or "").strip()

    # ── 1a. Free Direct CBE v2 QR Check (works even when apps.cbe.com.et:100 is 502!) ──
    if qr_url and _extract_cbe_qr_id(qr_url):
        cbe_qr = await _verify_cbe_qr_v2(qr_url)
        if cbe_qr and cbe_qr.get("success"):
            return cbe_qr

    # ── 1b. Free Direct Awash Official Receipt Check ──
    if qr_url and _extract_awash_url(qr_url):
        awash_res = await _verify_awash_direct(qr_url)
        if awash_res and awash_res.get("success"):
            return awash_res

    # ── 1c. Free Direct Telebirr Official Receipt Check ──
    if provider == "Telebirr" or _extract_telebirr_qr_ref(qr_url):
        tb_res = await _verify_telebirr_direct(reference, qr_url=qr_url)
        if tb_res and tb_res.get("success"):
            return tb_res

    if not reference:
        return _manual_review_response(
            provider=provider,
            reference="",
            error="No payment reference was extracted.",
        )

    # ── 1d. Free Direct CBE PDF Check ────────
    if reference.startswith("FT") and provider in ("CBE", "Unknown", ""):
        cbe_direct = await _verify_cbe_direct(reference)
        if cbe_direct and cbe_direct.get("success"):
            return cbe_direct

    universal_payload = _build_universal_payload(
        reference,
        provider,
    )

    attempts = max(
        1,
        min(int(max_attempts or 1), 2),
    )

    last_status: int | None = None
    last_body: dict | None = None
    last_error = ""

    # ── Universal first ──────────────────────
    for attempt in range(1, attempts + 1):
        logger.info(
            "Veritas universal attempt %s/%s "
            "provider=%s ref=%s",
            attempt,
            attempts,
            provider,
            reference,
        )

        status, body, transport_error = await _call_veritas(
            VERIFY_URL,
            universal_payload,
            fallback_url=VERIFY_FALLBACK_URL,
        )

        last_status = status
        last_body = body

        if transport_error:
            last_error = transport_error

            if attempt < attempts:
                await asyncio.sleep(0.8)
                continue

            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=transport_error,
                raw_response=body,
            )

        # Auth / billing / permission failures are NEVER receipt fraud.
        if status in (401, 402, 403):
            error = _extract_error_message(
                body,
                fallback=(
                    f"Veritas rejected the API request "
                    f"(HTTP {status})."
                ),
            )

            logger.error(
                "Veritas configuration/plan failure "
                "HTTP %s: %s",
                status,
                error,
            )

            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=error,
                http_status=status,
                raw_response=body,
            )

        # Retry only rate-limit and server failures.
        if status == 429 or (
            status is not None
            and 500 <= status <= 599
        ):
            error = _extract_error_message(
                body,
                fallback=f"Veritas HTTP {status}",
            )
            last_error = error

            if attempt < attempts:
                await asyncio.sleep(0.8)
                continue

            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=error,
                http_status=status,
                raw_response=body,
            )

        if status != 200:
            error = _extract_error_message(
                body,
                fallback=(
                    f"Unexpected Veritas HTTP {status}."
                ),
            )

            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=error,
                http_status=status,
                raw_response=body,
            )

        if not isinstance(body, dict):
            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=(
                    "Veritas returned an invalid JSON body."
                ),
                http_status=status,
                raw_response=body,
            )

        normalized = _normalize_veritas_response(
            body,
            provider,
            reference,
        )

        if normalized["success"]:
            logger.info(
                "Veritas verified ref=%s provider=%s",
                reference,
                provider,
            )
            return normalized

        error = normalized.get("error") or ""
        last_error = error

        # Provider can fail with HTTP 200. Treat temporary provider
        # failures as unavailable/manual review.
        if _looks_temporary(error):
            normalized["verification_state"] = "unavailable"
            return normalized

        # Explicit not-found / invalid-reference can be considered
        # a conclusive rejection.
        if _looks_conclusive_reject(error):
            normalized["verification_state"] = "rejected"
            return normalized

        # Otherwise: do not spam retries. Try one dedicated route
        # when provider is known and supported.
        break

    # ── Single dedicated fallback ─────────────
    dedicated_url = DEDICATED_ENDPOINTS.get(provider)
    dedicated_payload = _build_dedicated_payload(
        reference,
        provider,
    )

    if dedicated_url and dedicated_payload:
        logger.info(
            "Veritas dedicated fallback "
            "provider=%s ref=%s url=%s",
            provider,
            reference,
            dedicated_url,
        )

        dedicated_fallback_url = DEDICATED_FALLBACK_ENDPOINTS.get(provider)
        status, body, transport_error = await _call_veritas(
            dedicated_url,
            dedicated_payload,
            fallback_url=dedicated_fallback_url,
        )

        if transport_error:
            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=transport_error,
                raw_response=body,
            )

        if status in (401, 402, 403):
            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=_extract_error_message(
                    body,
                    fallback=(
                        f"Veritas API access failure "
                        f"(HTTP {status})."
                    ),
                ),
                http_status=status,
                raw_response=body,
            )

        if status == 429 or (
            status is not None
            and 500 <= status <= 599
        ):
            return _manual_review_response(
                provider=provider,
                reference=reference,
                error=_extract_error_message(
                    body,
                    fallback=(
                        f"Veritas provider unavailable "
                        f"(HTTP {status})."
                    ),
                ),
                http_status=status,
                raw_response=body,
            )

        if status == 200 and isinstance(body, dict):
            normalized = _normalize_veritas_response(
                body,
                provider,
                reference,
            )

            error = normalized.get("error") or ""

            if normalized["success"]:
                return normalized

            if _looks_conclusive_reject(error):
                normalized["verification_state"] = "rejected"
            else:
                # Unknown provider-side failure is safer as manual review.
                normalized["verification_state"] = "unavailable"

            return normalized

        return _manual_review_response(
            provider=provider,
            reference=reference,
            error=_extract_error_message(
                body,
                fallback=(
                    f"Dedicated provider verification "
                    f"failed with HTTP {status}."
                ),
            ),
            http_status=status,
            raw_response=body,
        )

    # Unknown provider / no dedicated payload.
    return _manual_review_response(
        provider=provider,
        reference=reference,
        error=(
            last_error
            or "Verification was inconclusive. Manual review required."
        ),
        http_status=last_status,
        raw_response=last_body,
    )


# ─────────────────────────────────────────────
# RECEIVER VALIDATION
# ─────────────────────────────────────────────

def _normalize_name(value: str) -> str:
    return re.sub(
        r"[^A-Z]",
        "",
        (value or "").upper(),
    )


def is_hilawe_receiver(
    raw: str,
    bank_data: dict,
) -> bool:
    """
    API receiver is authoritative when present.
    OCR is a fallback when Veritas does not expose receiver name.
    """

    data = bank_data.get("data") or {}

    api_name = str(
        bank_data.get("receiver")
        or data.get("receiver")
        or data.get("creditedPartyName")
        or data.get("credited_party_name")
        or ""
    )

    normalized_api = _normalize_name(api_name)

    if normalized_api:
        return "HILAWE" in normalized_api

    # OCR fallback only.
    normalized_ocr = _normalize_name(raw or "")
    return "HILAWE" in normalized_ocr


# ─────────────────────────────────────────────
# TIME FORMATTER
# ─────────────────────────────────────────────

def _format_time_ago(
    date_str: str | None,
) -> str:
    if not date_str:
        return "(Time unknown)"

    try:
        cleaned = str(date_str).strip()

        # Common ISO representation.
        pay_dt = datetime.fromisoformat(
            cleaned.replace("Z", "+00:00")
        )

        if pay_dt.tzinfo is None:
            pay_dt = pay_dt.replace(
                tzinfo=timezone.utc
            )

        total_seconds = int(
            (
                datetime.now(timezone.utc)
                - pay_dt.astimezone(timezone.utc)
            ).total_seconds()
        )

        if total_seconds <= 0:
            return "(just now)"

        days, rem = divmod(
            total_seconds,
            86400,
        )
        hours, rem = divmod(
            rem,
            3600,
        )
        minutes, _ = divmod(
            rem,
            60,
        )

        if days > 0:
            return f"({days}d {hours}h ago)"

        if hours > 0:
            return f"({hours}h {minutes}m ago)"

        return f"({minutes}m ago)"

    except Exception:
        return "(Time unknown)"


# ─────────────────────────────────────────────
# REPORT FORMATTER
# ─────────────────────────────────────────────

def format_audit_report(
    local: dict,
    bank_data: dict,
    elapsed: float,
    is_real: bool,
    is_hilawe: bool,
) -> str:
    payer = (
        bank_data.get("payer")
        or (bank_data.get("data") or {}).get("payer")
        or "Unknown"
    )

    receiver = (
        bank_data.get("receiver")
        or (bank_data.get("data") or {}).get("receiver")
        or "N/A"
    )

    amount = _to_amount(
        bank_data.get("amount")
        or (bank_data.get("data") or {}).get("amount")
    )

    date = (
        bank_data.get("date")
        or (bank_data.get("data") or {}).get("date")
    )

    time_display = _format_time_ago(date)
    state = bank_data.get(
        "verification_state",
        "verified" if is_real else "rejected",
    )

    provider = html.escape(
        str(local.get("provider") or "Unknown")
    )
    reference = html.escape(
        str(local.get("ref") or "N/A")
    )
    payer_safe = html.escape(str(payer))
    receiver_safe = html.escape(str(receiver))

    if is_real and is_hilawe:
        return (
            "✅ <b>TRANSACTION VERIFIED</b>\n"
            "────────────────────\n"
            f"👤 <b>Payer:</b> <code>{payer_safe}</code>\n"
            f"💰 <b>Amount:</b> {amount:,.2f} ETB\n"
            f"🏦 <b>Bank:</b> {provider} {time_display}\n"
            f"🆔 <b>Ref ID:</b> <code>{reference}</code>\n"
            f"🎯 <b>Receiver:</b> {receiver_safe}\n\n"
            "🟢 <b>Outcome:</b> Approved.\n"
            f"⏱️ <b>Audit duration:</b> {elapsed:.2f}s"
        )

    if state == "unavailable":
        error = html.escape(
            str(
                bank_data.get("error")
                or "Provider verification unavailable."
            )
        )

        return (
            "⚠️ <b>VERIFICATION INCONCLUSIVE</b>\n"
            "────────────────────\n"
            f"🏦 <b>Provider:</b> {provider}\n"
            f"🆔 <b>Ref ID:</b> <code>{reference}</code>\n"
            f"💰 <b>Amount:</b> {amount:,.2f} ETB\n"
            f"ℹ️ <b>Reason:</b> {error}\n\n"
            "🟡 <b>Outcome:</b> Manual review required.\n"
            "⚠️ <i>Do not label this payment as fraud solely "
            "because the verifier/provider is unavailable.</i>\n"
            f"⏱️ <b>Audit duration:</b> {elapsed:.2f}s"
        )

    if is_real and not is_hilawe:
        fail_reason = "Receiver name mismatch"
    else:
        fail_reason = (
            bank_data.get("error")
            or "Invalid / transaction not found"
        )

    return (
        "🚨 <b>TRANSACTION REJECTED</b>\n"
        "────────────────────\n"
        f"❌ <b>Result:</b> {html.escape(str(fail_reason))}\n"
        f"👤 <b>Payer:</b> {payer_safe} {time_display}\n"
        f"💰 <b>Amount:</b> {amount:,.2f} ETB\n"
        f"🆔 <b>Ref ID:</b> <code>{reference}</code>\n\n"
        "⚠️ <b>Protocol:</b> Do not release products automatically.\n"
        f"⏱️ <b>Audit duration:</b> {elapsed:.2f}s"
    )


# ─────────────────────────────────────────────
# TEST ROUTER
# ─────────────────────────────────────────────

def get_verifier_menu():
    builder = InlineKeyboardBuilder()

    builder.row(
        types.InlineKeyboardButton(
            text="📸 Upload Screenshot",
            callback_data="test_upload",
        )
    )

    builder.row(
        types.InlineKeyboardButton(
            text="📋 Test Batch (DB)",
            callback_data="test_db_random",
        )
    )

    return builder.as_markup()


@router.callback_query(
    F.data == "test_upload"
)
async def start_upload_test(
    callback: types.CallbackQuery,
    state: FSMContext,
):
    await callback.message.answer(
        "📝 <b>Ready.</b> Send the receipt screenshot now.",
        parse_mode="HTML",
    )

    await state.set_state(
        PaymentStates.waiting_for_screenshot
    )

    await callback.answer()


@router.message(
    PaymentStates.waiting_for_screenshot,
    F.photo,
)
async def handle_screenshot_test(
    message: types.Message,
    state: FSMContext,
    bot: Bot,
):
    start_time = time.perf_counter()

    status_msg = await message.answer(
        "🔄 <b>Analyzing receipt...</b>",
        parse_mode="HTML",
    )

    # ── 1. Download highest-resolution Telegram photo ─────
    t0 = time.perf_counter()

    photo = message.photo[-1]

    file = await bot.get_file(
        photo.file_id
    )

    img_stream = io.BytesIO()

    await bot.download_file(
        file.file_path,
        destination=img_stream,
    )

    img_stream.seek(0)

    t_download = time.perf_counter() - t0

    # ── 2. OCR ────────────────────────────────────────────
    t1 = time.perf_counter()

    local = await extract_local_data(
        img_stream
    )

    t_ocr = time.perf_counter() - t1

    # ── 3. No ref = OCR/manual review, NOT fraud ─────────
    if (
        not local.get("ref")
        or len(str(local["ref"])) < 8
    ):
        raw_preview = html.escape(
            str(local.get("raw_text") or "")[:500]
        )

        await status_msg.edit_text(
            "⚠️ <b>VERIFICATION INCONCLUSIVE</b>\n"
            "────────────────────\n"
            "Could not extract a valid transaction ID.\n\n"
            f"🏦 <b>Detected provider:</b> "
            f"{html.escape(str(local.get('provider') or 'Unknown'))}\n\n"
            "<b>Raw OCR preview:</b>\n"
            f"<code>{raw_preview}</code>\n\n"
            "🟡 <b>Outcome:</b> Manual review required.\n"
            f"⏱️ <b>Elapsed:</b> "
            f"{time.perf_counter() - start_time:.2f}s",
            parse_mode="HTML",
        )

        await state.clear()
        return

    # ── 4. Verify ─────────────────────────────────────────
    await status_msg.edit_text(
        "📡 <b>Querying Veritas:</b> "
        f"<code>{html.escape(str(local['ref']))}</code>...\n"
        f"<i>Detected provider: "
        f"{html.escape(str(local['provider']))}</i>",
        parse_mode="HTML",
    )

    t2 = time.perf_counter()

    bank_data = await verify_external(
        local["ref"],
        local["provider"],
    )

    t_api = time.perf_counter() - t2
    is_real = bool(
        bank_data.get("success", False)
    )

    total = (
        time.perf_counter()
        - start_time
    )

    logger.info(
        "Verifier timings download=%.2fs OCR=%.2fs "
        "API=%.2fs total=%.2fs",
        t_download,
        t_ocr,
        t_api,
        total,
    )

    # ── 5. Report ─────────────────────────────────────────
    is_hilawe = is_hilawe_receiver(
        local.get("raw_text", ""),
        bank_data,
    )

    report = format_audit_report(
        local,
        bank_data,
        total,
        is_real,
        is_hilawe,
    )

    await status_msg.edit_text(
        report,
        parse_mode="HTML",
    )

    await state.clear()


# ─────────────────────────────────────────────
# DB BATCH TEST
# ─────────────────────────────────────────────

@router.callback_query(
    F.data == "test_db_random"
)
async def test_batch_from_db(
    callback: types.CallbackQuery,
    bot: Bot,
    db,
):
    status_msg = await callback.message.answer(
        "🔍 <b>Auditing recent payments...</b>",
        parse_mode="HTML",
    )

    recent = await db.get_recent_payment_proofs(
        5
    )

    if not recent:
        await callback.answer()
        return await status_msg.edit_text(
            "❌ No recent payments found."
        )

    async def process_one(rec):
        start_time = time.perf_counter()

        try:
            img_stream = io.BytesIO()

            file = await bot.get_file(
                rec["proof_file_id"]
            )

            await bot.download_file(
                file.file_path,
                destination=img_stream,
            )

            img_stream.seek(0)

            local = await extract_local_data(
                img_stream
            )

            bank_data: dict = {}

            if local.get("ref"):
                bank_data = await verify_external(
                    local["ref"],
                    local["provider"],
                )
            else:
                bank_data = _manual_review_response(
                    provider=local.get(
                        "provider",
                        "Unknown",
                    ),
                    reference="",
                    error=(
                        "OCR could not extract a "
                        "transaction reference."
                    ),
                )

            is_real = bool(
                bank_data.get("success", False)
            )

            is_hilawe = is_hilawe_receiver(
                local.get("raw_text", ""),
                bank_data,
            )

            api_amount = (
                bank_data.get("amount")
                or (bank_data.get("data") or {}).get("amount")
            )

            if api_amount:
                display_amount = (
                    f"{_to_amount(api_amount):,.2f}"
                )
            else:
                display_amount = (
                    local.get("amount_fallback")
                    or "?"
                )

            elapsed = (
                time.perf_counter()
                - start_time
            )

            state = bank_data.get(
                "verification_state",
                (
                    "verified"
                    if is_real
                    else "rejected"
                ),
            )

            provider_safe = html.escape(
                str(local.get("provider") or "Unknown")
            )
            ref_safe = html.escape(
                str(local.get("ref") or "N/A")
            )

            if is_real and is_hilawe:
                caption = (
                    "🤖 <b>API MATCH: SECURE & VALID ✅</b>\n"
                    "────────────────────\n"
                    f"🟢 <b>Audit #{rec['id']}</b> — "
                    "authentic ledger match.\n\n"
                    f"📊 <b>{provider_safe}</b> · "
                    f"🆔 <code>{ref_safe}</code> · "
                    f"💰 <b>{display_amount} ETB</b>\n"
                    f"⏱️ <b>Speed:</b> {elapsed:.2f}s"
                )

            elif state == "unavailable":
                error = html.escape(
                    str(
                        bank_data.get("error")
                        or "Provider verification unavailable."
                    )
                )

                caption = (
                    "⚠️ <b>VERIFICATION INCONCLUSIVE</b>\n"
                    "────────────────────\n"
                    f"🟡 <b>Audit #{rec['id']}</b> — "
                    "manual review required.\n\n"
                    f"📊 <b>{provider_safe}</b> · "
                    f"🆔 <code>{ref_safe}</code> · "
                    f"💰 <b>{display_amount} ETB</b>\n"
                    f"ℹ️ <b>Reason:</b> {error}\n"
                    f"⏱️ <b>Speed:</b> {elapsed:.2f}s"
                )

            else:
                reason = html.escape(
                    str(
                        bank_data.get("error")
                        or (
                            "Receiver mismatch"
                            if is_real and not is_hilawe
                            else "No verified bank match"
                        )
                    )
                )

                caption = (
                    "🤖 <b>API MATCH: REJECTED 🚨</b>\n"
                    "────────────────────\n"
                    f"🔴 <b>Audit #{rec['id']}</b> — "
                    f"{reason}.\n\n"
                    f"📊 <b>{provider_safe}</b> · "
                    f"🆔 <code>{ref_safe}</code> · "
                    f"💰 <b>{display_amount} ETB</b>\n"
                    f"⏱️ <b>Speed:</b> {elapsed:.2f}s"
                )

            await bot.send_photo(
                chat_id=callback.from_user.id,
                photo=rec["proof_file_id"],
                caption=caption,
                parse_mode="HTML",
            )

        except Exception as exc:
            logger.exception(
                "Batch verification failed for payment %s",
                rec.get("id"),
            )

            await callback.message.answer(
                f"⚠️ <b>Error on #{rec['id']}:</b> "
                f"<code>{html.escape(str(exc))}</code>",
                parse_mode="HTML",
            )

    await asyncio.gather(
        *[
            process_one(rec)
            for rec in recent
        ]
    )

    await status_msg.delete()
    await callback.answer()