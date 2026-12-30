import asyncio
import contextlib
from time import perf_counter

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommandScopeChat, ErrorEvent

from bus_bot.adapters.atlas import AtlasApiClient
from bus_bot.adapters.clock import SystemClock
from bus_bot.adapters.db.factory import build_database
from bus_bot.adapters.db.migrations import MigrationReport, run_migrations
from bus_bot.adapters.providers.routeby import RouteByRideProvider
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.config.settings import Settings
from bus_bot.domain.models import AutoBookOrder, Ride, SystemStateKey, TrackedRide, User
from bus_bot.drivers.telegram.middleware import (
    BannedUserMiddleware,
    ContextMiddleware,
    UserMessageCleanupMiddleware,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.ports.atlas import AtlasClient
from bus_bot.ports.database import Database
from bus_bot.ports.security import TokenCipher
from bus_bot.use_cases.access import ListAccessHistoryUseCase, RequestAccessUseCase, ResolveAccessRequestUseCase
from bus_bot.use_cases.announcements import SendAnnouncementUseCase
from bus_bot.use_cases.atlas_auth import (
    GetAtlasIdTokenUseCase,
    RequestAtlasCodeUseCase,
    VerifyAtlasCodeUseCase,
)
from bus_bot.use_cases.auto_book import (
    AutoBookTestResult,
    AutoBookTicketUseCase,
    CancelAutoBookOrderUseCase,
    GetAutoBookOrderByIdUseCase,
    GetAutoBookOrderUseCase,
    GetAutoBookOverviewUseCase,
    ListSavedPassengersUseCase,
    SetPassengerProfileUseCase,
    SetTrackAutoBookUseCase,
    describe_auto_book_error,
)
from bus_bot.use_cases.database_view import GetDatabaseViewUseCase
from bus_bot.use_cases.departure_reminders import (
    DepartureReminderJobUseCase,
    MarkDepartureReminderSentUseCase,
)
from bus_bot.use_cases.feedback import SubmitFeedbackUseCase
from bus_bot.use_cases.invites import GenerateInviteCodesUseCase, ListInviteCodesUseCase, RegisterUserUseCase
from bus_bot.use_cases.logs import ReadLogsUseCase
from bus_bot.use_cases.notifications import (
    AddNotifyDateUseCase,
    CheckNotifyDateUseCase,
    GetNotifySubscriptionUseCase,
    ListNotifyDatesUseCase,
    MarkNotifyNotifiedUseCase,
    NotifyUsersJobUseCase,
    RemoveNotifyDateUseCase,
)
from bus_bot.use_cases.orders import (
    CancelAtlasOrderUseCase,
    CancelAtlasTicketUseCase,
    CountAtlasTicketsUseCase,
    GetAtlasOrderRideUseCase,
    GetAtlasOrderUseCase,
    GetAtlasRefundQuoteUseCase,
    ListAtlasOrdersUseCase,
)
from bus_bot.use_cases.search import (
    AddFavoriteUseCase,
    CleanSearchHistoryUseCase,
    GetFavoriteUseCase,
    IsFavoriteUseCase,
    ListFavoritesUseCase,
    RecentSearchesUseCase,
    RemoveFavoriteUseCase,
    SearchRidesUseCase,
)
from bus_bot.use_cases.system import (
    GetSystemStatusUseCase,
    InitializeSystemUseCase,
    UpdateSystemStateUseCase,
)
from bus_bot.use_cases.tracking import (
    AddTrackedRideUseCase,
    CheckTrackedRideUseCase,
    ListTrackedRidesUseCase,
    MarkTrackBookedUseCase,
    MarkTrackFoundUseCase,
    PrepareTrackSelectionUseCase,
    ReactivateTrackedRideUseCase,
    RemoveTrackedRideUseCase,
    ScheduleTrackRetryUseCase,
    TestTrackUseCase,
    TrackRidesJobUseCase,
)
from bus_bot.use_cases.users import (
    ApproveUserUseCase,
    BanUserUseCase,
    DenyUserUseCase,
    GetAdminUserSummaryUseCase,
    GetStatisticsUseCase,
    GetUserOverviewUseCase,
    GetUserUseCase,
    IsUserActiveUseCase,
    ListAdminUsersUseCase,
    ListUsersUseCase,
    SetAutoBookSettingsUseCase,
    SetReminderHoursUseCase,
    SetUserLimitsUseCase,
    StartUserUseCase,
    UnbanUserUseCase,
)

logger = structlog.get_logger(__name__)


class Container:
    def __init__(
        self,
        settings: Settings,
        *,
        clock: SystemClock,
        db: Database,
        provider: RouteByRideProvider,
        notifier: AiogramNotifier,
        catalog: MessageCatalog,
        bot: Bot,
        dispatcher: Dispatcher,
        atlas_client: AtlasClient | None = None,
        token_cipher: TokenCipher | None = None,
    ) -> None:
        self.settings = settings
        self.clock = clock
        self.db = db
        self.provider = provider
        self.notifier = notifier
        self.catalog = catalog
        self.bot = bot
        self.dispatcher = dispatcher
        self.atlas_client: AtlasClient = atlas_client or AtlasApiClient(
            settings.atlas_base_url,
            settings.atlas_firebase_api_key,
            settings.atlas_app_version,
            timeout=settings.request_timeout_seconds,
        )
        self._atlas_cipher: TokenCipher = token_cipher or FernetTokenCipher(settings.atlas_token_key.get_secret_value())
        self.shutdown_event = asyncio.Event()
        self.restart_event = asyncio.Event()

        self.start_user = StartUserUseCase(
            db,
            clock,
            admin_chat_id=settings.admin_chat_id,
            default_timezone=settings.timezone,
        )
        self.get_user = GetUserUseCase(db)
        self.is_user_active = IsUserActiveUseCase(db, admin_chat_id=settings.admin_chat_id)
        self.list_users = ListUsersUseCase(db)
        self.list_admin_users = ListAdminUsersUseCase(db)
        self.get_admin_user = GetAdminUserSummaryUseCase(db)
        self.ban_user = BanUserUseCase(db, clock, admin_chat_id=settings.admin_chat_id)
        self.unban_user = UnbanUserUseCase(db, clock)
        self.approve_user = ApproveUserUseCase(db, clock)
        self.deny_user = DenyUserUseCase(db, clock, admin_chat_id=settings.admin_chat_id)
        self.set_user_limits = SetUserLimitsUseCase(db, clock)
        self.set_autobook_settings = SetAutoBookSettingsUseCase(db, clock)
        self.set_reminder_hours = SetReminderHoursUseCase(db, clock)
        self.request_access = RequestAccessUseCase(db, clock, notifier)
        self.resolve_access = ResolveAccessRequestUseCase(db, clock)
        self.list_access_history = ListAccessHistoryUseCase(db)
        self.statistics = GetStatisticsUseCase(db)
        self.user_overview = GetUserOverviewUseCase(db)
        self.register_user = RegisterUserUseCase(
            db,
            clock,
            admin_chat_id=settings.admin_chat_id,
            default_timezone=settings.timezone,
        )
        self.generate_invite_codes = GenerateInviteCodesUseCase(db, clock)
        self.list_invite_codes = ListInviteCodesUseCase(db)
        self.add_notify = AddNotifyDateUseCase(db, clock)
        self.remove_notify = RemoveNotifyDateUseCase(db, clock)
        self.get_notify = GetNotifySubscriptionUseCase(db)
        self.list_notify = ListNotifyDatesUseCase(db)
        self.check_notify = CheckNotifyDateUseCase(
            provider,
            check_from=settings.notify_check_from,
            check_to=settings.notify_check_to,
        )
        self.notify_job = NotifyUsersJobUseCase(db, clock)
        self.mark_notify_notified = MarkNotifyNotifiedUseCase(db, clock)
        self.departure_reminder_job = DepartureReminderJobUseCase(db, clock)
        self.mark_departure_reminder_sent = MarkDepartureReminderSentUseCase(db, clock)
        self.prepare_track = PrepareTrackSelectionUseCase(db, clock)
        self.add_track = AddTrackedRideUseCase(db, clock)
        self.remove_track = RemoveTrackedRideUseCase(db, clock)
        self.list_tracks = ListTrackedRidesUseCase(db)
        self.check_track = CheckTrackedRideUseCase(db, provider)
        self.test_track = TestTrackUseCase(db, clock, provider)
        self.track_job = TrackRidesJobUseCase(db, clock, provider)
        self.mark_track_found = MarkTrackFoundUseCase(db, clock)
        self.mark_track_booked = MarkTrackBookedUseCase(db, clock)
        self.reactivate_track = ReactivateTrackedRideUseCase(db, clock)
        self.schedule_track_retry = ScheduleTrackRetryUseCase(db, clock)
        self.request_atlas_code = RequestAtlasCodeUseCase(self.atlas_client)
        self.verify_atlas_code = VerifyAtlasCodeUseCase(db, clock, self.atlas_client, self._atlas_cipher)
        self.get_atlas_id_token = GetAtlasIdTokenUseCase(db, clock, self.atlas_client, self._atlas_cipher)
        self.autobook_overview = GetAutoBookOverviewUseCase(db)
        self.get_auto_book_order = GetAutoBookOrderUseCase(db)
        self.get_auto_book_order_by_id = GetAutoBookOrderByIdUseCase(db)
        self.list_saved_passengers = ListSavedPassengersUseCase(
            db,
            clock,
            self.atlas_client,
            self.get_atlas_id_token,
        )
        self.set_passenger_profile = SetPassengerProfileUseCase(db, clock)
        self.set_track_auto_book = SetTrackAutoBookUseCase(db, clock)
        self.auto_book_ticket = AutoBookTicketUseCase(
            db,
            clock,
            self.atlas_client,
            self.get_atlas_id_token,
            order_ready_timeout=settings.autobook_order_ready_timeout_seconds,
            order_ready_poll_interval=settings.autobook_order_ready_poll_interval_seconds,
        )
        self.cancel_auto_book_order = CancelAutoBookOrderUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.list_atlas_orders = ListAtlasOrdersUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.count_atlas_tickets = CountAtlasTicketsUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.get_atlas_order = GetAtlasOrderUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.get_atlas_order_ride = GetAtlasOrderRideUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.get_atlas_refund_quote = GetAtlasRefundQuoteUseCase(
            db,
            clock,
            self.atlas_client,
            self.get_atlas_id_token,
        )
        self.cancel_atlas_order = CancelAtlasOrderUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.cancel_atlas_ticket = CancelAtlasTicketUseCase(db, clock, self.atlas_client, self.get_atlas_id_token)
        self.search_rides = SearchRidesUseCase(db, clock, provider)
        self.clean_search_history = CleanSearchHistoryUseCase(db, clock)
        self.recent_searches = RecentSearchesUseCase(db)
        self.add_favorite = AddFavoriteUseCase(db, clock)
        self.remove_favorite = RemoveFavoriteUseCase(db)
        self.list_favorites = ListFavoritesUseCase(db)
        self.get_favorite = GetFavoriteUseCase(db)
        self.is_favorite = IsFavoriteUseCase(db)
        self.system_status = GetSystemStatusUseCase(db, clock)
        self.update_system_state = UpdateSystemStateUseCase(db, clock)
        self.initialize_system = InitializeSystemUseCase(db, clock)
        self.submit_feedback = SubmitFeedbackUseCase(db, clock, notifier)
        self.send_announcement = SendAnnouncementUseCase(db, clock, notifier)
        self.database_view = GetDatabaseViewUseCase(db)
        self.read_logs = ReadLogsUseCase(settings.resolved_log_file)

    async def startup(self) -> MigrationReport | None:
        report: MigrationReport | None = None
        if self.settings.auto_migrate and self.settings.db_backend == "sqlite":
            report = await run_migrations(self.settings.database_path, self.settings.timezone)
            logger.info(
                "database.migrated",
                applied=report.applied,
                users=report.imported_users,
                tracks=report.imported_tracks,
                notify=report.imported_notify,
            )
        await self.db.connect()
        await self.initialize_system()
        with contextlib.suppress(TelegramAPIError):
            await self.bot.delete_my_commands(
                scope=BotCommandScopeChat(chat_id=self.settings.admin_chat_id),
            )
        return report

    async def shutdown(self) -> None:
        await self.atlas_client.close()
        await self.provider.close()
        await self.db.close()
        await self.bot.session.close()
        logger.info("bot.stopped")

    async def run_track_job(self) -> None:
        started = perf_counter()
        await self.update_system_state(SystemStateKey.REMINDER_TRACK_TIME, self.clock.now())
        try:
            outcome = await self.track_job()
            sent = 0
            booked = 0
            failed = 0
            auto_book_disabled = 0
            for notification in outcome.notifications:
                auto_book = notification.track.auto_book and notification.user.auto_book_enabled
                delivery = await self.notifier.send_seats_available(
                    notification.user,
                    notification.track,
                    notification.ticket_url,
                    auto_book=auto_book,
                    retry=auto_book and notification.retry,
                )
                if auto_book:
                    try:
                        await self._auto_book_with_progress(
                            notification.track,
                            notification.user,
                            notification.ride,
                        )
                    except Exception as error:
                        logger.warning(
                            "autobook.failed",
                            user_id=notification.user.user_id,
                            track_id=notification.track.id,
                            error=type(error).__name__,
                        )
                        failed += 1
                        await self.schedule_track_retry(notification.track.id)
                        if delivery.ok:
                            sent += 1
                        continue
                    await self.mark_track_booked(notification.track.id)
                    booked += 1
                    continue
                if delivery.ok:
                    await self.mark_track_found(
                        notification.track.id,
                        notification.free_seats,
                        notification.price,
                    )
                    sent += 1
            for disabled in outcome.auto_book_disabled:
                delivery = await self.notifier.send_auto_book_disabled_before_departure(
                    disabled.user,
                    disabled.track,
                )
                if delivery.ok:
                    auto_book_disabled += 1
                else:
                    logger.warning(
                        "track.autobook_cutoff_notify_failed",
                        user_id=disabled.user.user_id,
                        track_id=disabled.track.id,
                    )
            duration = round(perf_counter() - started, 2)
            logger.info(
                "job.track_completed",
                checked=outcome.checked,
                expired=outcome.expired,
                sent=sent,
                booked=booked,
                autobook_failed=failed,
                autobook_disabled=auto_book_disabled,
                duration_ms=int(duration * 1000),
            )
            if duration > 55:
                logger.warning("job.track_slow", duration_ms=int(duration * 1000))
        finally:
            duration = round(perf_counter() - started, 2)
            await self.update_system_state(
                SystemStateKey.REMINDER_TRACK_EXECUTION_TIME,
                duration,
            )

    async def run_autobook_test(
        self,
        user: User,
        track: TrackedRide,
        ride: Ride,
    ) -> AutoBookTestResult:
        ticket_url = self.provider.build_ticket_url(
            track.city_from,
            track.city_to,
            track.travel_date,
        )
        delivery = await self.notifier.send_seats_available(
            user,
            track,
            ticket_url,
            auto_book=True,
        )
        try:
            order = await self._auto_book_with_progress(track, user, ride)
        except Exception as error:
            message = describe_auto_book_error(error)
            logger.warning(
                "autobook.test_failed",
                user_id=user.user_id,
                track_id=track.id,
                error=type(error).__name__,
            )
            if delivery.ok:
                await self.mark_track_found(track.id, ride.free_seats, ride.price)
            return AutoBookTestResult(ok=False, error=message)
        await self.mark_track_booked(track.id)
        logger.info(
            "autobook.test_booked",
            user_id=user.user_id,
            track_id=track.id,
            order_id=order.atlas_order_id,
        )
        return AutoBookTestResult(ok=True, order=order)

    async def _auto_book_with_progress(
        self,
        track: TrackedRide,
        user: User,
        ride: Ride,
    ) -> AutoBookOrder:
        message_id: int | None = None
        try:
            progress = await self.notifier.send_auto_book_progress(user, track, 0)
        except Exception as error:
            logger.warning(
                "autobook.progress_failed",
                user_id=user.user_id,
                track_id=track.id,
                error=type(error).__name__,
            )
        else:
            if progress.ok:
                message_id = progress.message_id
        progress_task: asyncio.Task[None] | None = None
        if message_id is not None:
            progress_task = asyncio.create_task(self._auto_book_progress_loop(user, track, message_id))
        try:
            try:
                order = await self.auto_book_ticket(track, user, ride)
            except Exception as error:
                await self._stop_progress(progress_task)
                progress_task = None
                await self.notifier.send_auto_book_failure(
                    user,
                    track,
                    describe_auto_book_error(error),
                    message_id=message_id,
                )
                raise
            await self._stop_progress(progress_task)
            progress_task = None
            order_url = f"{self.settings.atlas_base_url.rstrip('/')}/order/{order.atlas_order_id}"
            await self.notifier.send_auto_book_success(
                user,
                order,
                order_url,
                message_id=message_id,
            )
            return order
        finally:
            if progress_task is not None:
                await self._stop_progress(progress_task)

    async def _auto_book_progress_loop(
        self,
        user: User,
        track: TrackedRide,
        message_id: int,
    ) -> None:
        started = perf_counter()
        interval = max(self.settings.autobook_progress_interval_seconds, 0.05)
        while True:
            await asyncio.sleep(interval)
            try:
                result = await self.notifier.update_auto_book_progress(
                    user,
                    message_id,
                    track,
                    int(perf_counter() - started),
                )
            except Exception as error:
                logger.warning(
                    "autobook.progress_failed",
                    user_id=user.user_id,
                    track_id=track.id,
                    error=type(error).__name__,
                )
                return
            if not result.ok:
                return

    @staticmethod
    async def _stop_progress(task: asyncio.Task[None] | None) -> None:
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    async def run_notify_job(self) -> None:
        started = perf_counter()
        outcome = await self.notify_job()
        sent = 0
        for candidate in outcome.candidates:
            delivery = await self.notifier.send_notify_available(
                candidate.user,
                candidate.subscription.travel_date,
            )
            if delivery.ok:
                await self.mark_notify_notified(candidate.subscription.id)
                sent += 1
        logger.info(
            "job.notify_completed",
            candidates=len(outcome.candidates),
            sent=sent,
            expired=outcome.expired,
            duration_ms=int((perf_counter() - started) * 1000),
        )

    async def run_departure_reminder_job(self) -> None:
        started = perf_counter()
        outcome = await self.departure_reminder_job()
        sent = 0
        for candidate in outcome.candidates:
            order_url = f"{self.settings.atlas_base_url.rstrip('/')}/order/{candidate.order.atlas_order_id}"
            delivery = await self.notifier.send_departure_reminder(
                candidate.user,
                candidate.order,
                order_url,
            )
            if delivery.ok:
                await self.mark_departure_reminder_sent(candidate.order.id)
                sent += 1
        logger.info(
            "job.departure_reminders_completed",
            candidates=len(outcome.candidates),
            sent=sent,
            duration_ms=int((perf_counter() - started) * 1000),
        )

    async def handle_job_failure(self, job: str, error: BaseException) -> None:
        await self.update_system_state(SystemStateKey.EXCEPTION_TIME, self.clock.now())
        logger.exception("job.failed", job=job, error=type(error).__name__)
        await self.notifier.send_admin_message(f"#error job={job} {type(error).__name__}: {error}")

    async def notify_admin_of_error(self, error: BaseException) -> None:
        logger.exception("bot.error", error=type(error).__name__)
        await self.notifier.send_admin_message(f"#error {type(error).__name__}: {error}")


async def build_container(settings: Settings) -> Container:
    clock = SystemClock(settings.tz)
    db = build_database(settings)
    provider = RouteByRideProvider(
        settings.routeby_base_url,
        settings.fallback_urls,
        timeout=settings.request_timeout_seconds,
    )
    catalog = MessageCatalog()
    bot = Bot(
        token=settings.bot_token.get_secret_value(),
        default=DefaultBotProperties(parse_mode=None),
    )
    notifier = AiogramNotifier(
        bot,
        catalog,
        admin_chat_id=settings.admin_chat_id,
        logger=structlog.get_logger("bus_bot.notifier"),
    )
    dispatcher = Dispatcher(storage=MemoryStorage())
    container = Container(
        settings,
        clock=clock,
        db=db,
        provider=provider,
        notifier=notifier,
        catalog=catalog,
        bot=bot,
        dispatcher=dispatcher,
    )
    dispatcher["container"] = container
    dispatcher.update.outer_middleware(ContextMiddleware())
    dispatcher.message.outer_middleware(BannedUserMiddleware())
    dispatcher.message.outer_middleware(UserMessageCleanupMiddleware())
    dispatcher.callback_query.outer_middleware(BannedUserMiddleware())

    @dispatcher.errors()
    async def on_error(event: ErrorEvent, container: Container) -> bool:
        logger.exception(
            "update.failed",
            update_id=event.update.update_id,
            error=type(event.exception).__name__,
        )
        await container.notify_admin_of_error(event.exception)
        return True

    from bus_bot.drivers.telegram.router import build_root_router

    dispatcher.include_router(build_root_router())
    return container
