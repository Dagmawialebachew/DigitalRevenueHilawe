import asyncio
import logging
import socket

from aiohttp import ClientConnectorError, TCPConnector
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramNetworkError
from config import settings
from database.db import Database

logger = logging.getLogger(__name__)


class ResilientAiohttpSession(AiohttpSession):
    """Telegram HTTP session that forces IPv4 and retries transient connect drops."""

    def __init__(self, *args, max_retries: int = 3, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._max_retries = max_retries
        if self._connector_type is TCPConnector:
            self._connector_init["family"] = socket.AF_INET

    async def make_request(self, bot, method, timeout=None):
        delays = (0.3, 0.8, 1.5)
        for attempt in range(self._max_retries):
            try:
                return await super().make_request(bot, method, timeout=timeout)
            except TelegramNetworkError as exc:
                orig = getattr(exc, "original", None)
                if not isinstance(orig, ClientConnectorError) or attempt == self._max_retries - 1:
                    raise
                delay = delays[min(attempt, len(delays) - 1)]
                logger.warning(
                    "Telegram connect error on %s (attempt %s/%s): %s; retrying in %.1fs",
                    method.__api_method__,
                    attempt + 1,
                    self._max_retries,
                    exc,
                    delay,
                )
                await asyncio.sleep(delay)


bot = Bot(
    token=settings.BOT_TOKEN,
    session=ResilientAiohttpSession(),
    default=DefaultBotProperties(parse_mode=ParseMode.MARKDOWN),
)
dp = Dispatcher()
db = Database(dsn=settings.DATABASE_URL)