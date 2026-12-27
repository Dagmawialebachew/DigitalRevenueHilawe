import asyncio
import logging
import os
import sys
from pathlib import Path

from aiohttp import web
import aiohttp_cors

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand, BotCommandScopeDefault, BotCommandScopeChat
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

from config import settings
from database.migrations.runner import apply_migrations
from app_context import bot, dp, db
from middlewares.language import LanguageMiddleware
from middlewares.throttling_middleware import ThrottlingMiddleware
from middlewares.error_handling_middleware import router as error_router

# Import your admin API route setup (aiohttp style)
from api.api import setup_admin_routes
from scheduler.scheduler import check_and_send_reminders, test_reminder_for_user
from scheduler.broadcast import router as broadcast_router
from scheduler.one_message_broadcast import router as one_message_broadcast_router
from testimonial.testimonial_questions import router as testimonial_router, testimonial_scheduler
from Survey.price_results import router as price_survey_router
from Survey.community_survey import router as community_survey_router
from community.daily_missions import router as missions_router, daily_mission_loop
from scheduler.product_feedback import router as product_feedback_router
from meal_plan.entry import router as meal_plan_entry_router
from meal_plan.health_review import router as meal_plan_health_review_router
from meal_plan.payment import router as meal_plan_payment_router
from meal_plan.review import router as meal_plan_review_router
from meal_plan.waiver import router as meal_plan_waiver_router
from meal_plan.followup import router as meal_plan_followup_router
from meal_plan.admin_reset import router as meal_plan_admin_reset_router
from meal_plan.pilot_broadcast import router as meal_plan_pilot_broadcast_router
from scheduler.meal_plan_recovery import router as meal_plan_recovery_router
from scheduler.meal_plan_precheckout_recovery import router as meal_plan_precheckout_recovery_router
from scheduler.ascension_broadcast import router as ascension_broadcast_router
from meal_plan.generation.worker import generation_worker_loop
from meal_plan.lifecycle import meal_plan_lifecycle_worker_loop
from meal_plan.runtime import generation_worker_enabled, lifecycle_worker_enabled
from meal_plan.api import setup_meal_plan_routes
from community.club_renewal import club_expiry_loop


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)


def _env_true(name: str, default: bool = True) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


async def run_meal_plan_migrations() -> None:
    """Apply versioned meal-plan migrations before any future meal routes run.

    Phase 1 migrations are additive-only and do not modify legacy workout,
    product, payment, or user tables. Set MEAL_PLAN_RUN_MIGRATIONS=false as
    an emergency deployment escape hatch.
    """
    if not _env_true("MEAL_PLAN_RUN_MIGRATIONS", True):
        logging.warning("Meal-plan DB migrations disabled by environment")
        return

    migration_dir = Path(__file__).resolve().parent / "database" / "migrations"
    applied = await apply_migrations(settings.DATABASE_URL, migration_dir)
    if applied:
        logging.info("Applied meal-plan DB migrations: %s", ", ".join(applied))
    else:
        logging.info("Meal-plan DB migrations already current")

# --- Dispatcher middlewares and routers ---
dp.message.middleware(ThrottlingMiddleware(message_interval=0.8))
dp.callback_query.middleware(ThrottlingMiddleware(message_interval=0.5))

# Language middleware expects a db instance; app_context.db is used at runtime
dp.message.middleware(LanguageMiddleware(db))
dp.callback_query.middleware(LanguageMiddleware(db))

# Include other routers (handlers)
from handlers import all_routers
from community import all_comm_routers
from handlers.reminder_worker import reminder_worker  # This imports the FUNCTION
from scheduler.pending_payment_reminder import pending_payment_reminder_loop

dp.include_router(testimonial_router)
dp.include_router(price_survey_router)
dp.include_router(community_survey_router)
dp.include_router(broadcast_router)
dp.include_router(missions_router)
dp.include_router(one_message_broadcast_router)
dp.include_router(product_feedback_router)
dp.include_router(meal_plan_entry_router)
dp.include_router(meal_plan_health_review_router)
dp.include_router(meal_plan_payment_router)
dp.include_router(meal_plan_review_router)
dp.include_router(meal_plan_waiver_router)
dp.include_router(meal_plan_followup_router)
dp.include_router(meal_plan_admin_reset_router)
dp.include_router(meal_plan_pilot_broadcast_router)
dp.include_router(meal_plan_recovery_router)
dp.include_router(meal_plan_precheckout_recovery_router)
dp.include_router(ascension_broadcast_router)


for c in all_comm_routers:
    dp.include_router(c)    

for r in all_routers:
    dp.include_router(r)


# Error handling router should be included last so it can override
dp.include_router(error_router)

# --- Bot commands helper ---
async def set_commands(bot: Bot, admin_ids: list[int], lang: str = "EN"):
    user_commands_en = [
        BotCommand(command="start", description="🚀 Start Transformation"),
        BotCommand(command="help", description="❓ Get Assistance"),
    ]
    admin_commands_en = user_commands_en + [
        BotCommand(command="admin", description="🔐 Admin Panel"),
        BotCommand(command="reset", description="🧹 Reset My Meal Plan Data (Test Fresh)"),
    ]

    user_commands_am = [
        BotCommand(command="start", description="🚀 ለውጥን ጀምር"),
        BotCommand(command="help", description="❓ እርዳታ ያግኙ"),
    ]
    admin_commands_am = user_commands_am + [
        BotCommand(command="admin", description="🔐 የአስተዳደር ፓነል"),
        BotCommand(command="reset", description="🧹 የምግብ ፕላን ዳታዬን አጥፋ (እንደ አዲስ ለመሞከር)"),
    ]

    try:
        if lang == "AM":
            await bot.set_my_commands(user_commands_am, scope=BotCommandScopeDefault())
            for admin_id in admin_ids:
                await bot.set_my_commands(admin_commands_am, scope=BotCommandScopeChat(chat_id=admin_id))
        else:
            await bot.set_my_commands(user_commands_en, scope=BotCommandScopeDefault())
            for admin_id in admin_ids:
                await bot.set_my_commands(admin_commands_en, scope=BotCommandScopeChat(chat_id=admin_id))
    except Exception as e:
        logging.exception("Failed to set bot commands: %s", e)

# --- Startup / Shutdown lifecycle ---
async def on_startup(bot: Bot):
    logging.info("🚀 Initializing Coach Hilawe Engine...")
    await db.connect()
    await db.setup()  # legacy schema remains unchanged
    await run_meal_plan_migrations()
    await set_commands(bot, settings.ADMIN_IDS)


    # Set webhook if provided
    if os.getenv("WEBHOOK_BASE_URL"):
        webhook_url = f"{settings.WEBHOOK_BASE_URL}/webhook"
        try:
            await bot.set_webhook(webhook_url, drop_pending_updates=True)
            logging.info("Webhook set to: %s", webhook_url)
        except Exception:
            logging.exception("Failed to set webhook")
            
async def scheduler_loop(bot: Bot, db):
    """
    This is the engine. It runs, calls your logic, 
    then sleeps for 3 hours.
    """
    while True:
        logging.info("⏰ Scheduler waking up: Checking for ghost users...")
        try:
            await check_and_send_reminders(bot, db)
        except Exception as e:
            logging.error(f"Error in scheduler loop: {e}")
        
        # 3 hours = 10800 seconds
        logging.info("💤 Scheduler sleeping for 3 hours.")
        await asyncio.sleep(10800)

async def on_shutdown(bot: Bot):
    logging.info("🛑 Shutting down engine...")
    try:
        await db.disconnect()
    except Exception:
        logging.exception("Error disconnecting DB")
    try:
        await bot.session.close()
    except Exception:
        logging.exception("Error closing bot session")

# --- App factory (aiohttp) ---
async def create_app() -> web.Application:
    app = web.Application()

    # Attach shared resources
    app["bot"] = bot
    app["db"] = db

    # Health check
    async def health_check(request):
        return web.json_response({"status": "ok"})
    app.router.add_get("/health", health_check)

    # Register Telegram webhook handler
    webhook_handler = SimpleRequestHandler(dispatcher=dp, bot=bot)
    webhook_handler.register(app, path="/webhook")


    # Register admin API routes (aiohttp style)
    setup_admin_routes(app)

    # Meal Plan Mini App bootstrap/auth routes. The endpoints themselves honor
    # MEAL_PLAN_ENABLED, so adding the routes does not expose the feature when off.
    setup_meal_plan_routes(app)

    # If you have other API groups (like asbeza), register them here:
    # from handlers.asbeza_api import setup_asbeza_routes
    # setup_asbeza_routes(app)

    # Static uploads (optional)
    UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "./uploads")
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    app["upload_dir"] = UPLOAD_DIR
    app.router.add_static("/uploads", UPLOAD_DIR, show_index=False)

    # Setup CORS with aiohttp_cors
    cors = aiohttp_cors.setup(app, defaults={
        # allow your production and local dev origins explicitly
        os.environ.get("FRONTEND_ORIGIN", "http://127.0.0.1:5500"): aiohttp_cors.ResourceOptions(
            allow_credentials=True,
            expose_headers="*",
            allow_headers="*",
            allow_methods="*"
        ),
        # wildcard fallback (use with caution in production)
        "*": aiohttp_cors.ResourceOptions(
            allow_credentials=True,
            expose_headers="*",
            allow_headers="*",
            allow_methods="*"
        ),
    })

    # Apply CORS to all routes
    for route in list(app.router.routes()):
        try:
            cors.add(route)
        except Exception:
            # some routes (like static) may not be CORS-wrappable; ignore
            pass

    # Integrate aiogram dispatcher with aiohttp app
    setup_application(app, dp, bot=bot)
    async def startup_wrapper(_):
        await on_startup(bot)               # DB connect + setup
        asyncio.create_task(scheduler_loop(bot, db))
        asyncio.create_task(daily_mission_loop(bot, db))
        if generation_worker_enabled():
            asyncio.create_task(generation_worker_loop(bot, db))
        if lifecycle_worker_enabled():
            asyncio.create_task(meal_plan_lifecycle_worker_loop(bot, db))
        asyncio.create_task(club_expiry_loop(bot, db))
        asyncio.create_task(pending_payment_reminder_loop(bot, db))
        # asyncio.create_task(reminder_worker(bot, db))
        # asyncio.create_task(testimonial_scheduler(bot, db, dp.storage))
       

    # Startup / cleanup hooks
    app.on_startup.append(startup_wrapper)
    app.on_cleanup.append(lambda _: asyncio.create_task(on_shutdown(bot)))
    return app

# --- Polling mode for local development ---
async def start_polling():
    await db.connect()
    await db.setup()
    await run_meal_plan_migrations()
    await set_commands(bot, settings.ADMIN_IDS)

    # If you have scheduled jobs, start them here (scheduler.start())
    # asyncio.create_task(scheduler_loop(bot, db))
    # in startup_wrapper after scheduler_loop creation
    # asyncio.create_task(reminder_worker(bot, db))
    # Inside your start-up logic:
    # asyncio.create_task(testimonial_scheduler(bot, db, dp.storage))

    await bot.delete_webhook(drop_pending_updates=True)
    if generation_worker_enabled():
        asyncio.create_task(generation_worker_loop(bot, db))
    if lifecycle_worker_enabled():
        asyncio.create_task(meal_plan_lifecycle_worker_loop(bot, db))
    try:
        await dp.start_polling(bot)
    finally:
        await on_shutdown(bot)

# --- Entrypoint ---
if __name__ == "__main__":
    if "--polling" in sys.argv:
        asyncio.run(start_polling())
    else:
        port = int(os.getenv("PORT", "8080"))
        logging.info("Starting webhook + API server on http://0.0.0.0:%s", port)
        web.run_app(create_app(), host="0.0.0.0", port=port)
