import asyncio
import contextlib

import structlog
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommandScopeChat, ErrorEvent

from bus_bot.adapters.atlas import AtlasApiClient
from bus_bot.adapters.clock import SystemClock
from bus_bot.adapters.db.factory import build_database
from bus_bot.adapters.providers.routeby import RouteByRideProvider
from bus_bot.adapters.security import FernetTokenCipher
from bus_bot.adapters.telegram.notifier import AiogramNotifier
from bus_bot.config.settings import Settings
from bus_bot.domain.models import Ride, TrackedRide, User
from bus_bot.drivers.telegram.middleware import (
    BannedUserMiddleware,
    ContextMiddleware,
    UserMessageCleanupMiddleware,
)
from bus_bot.drivers.telegram.texts import MessageCatalog
from bus_bot.ports.atlas import AtlasClient
from bus_bot.ports.database import Database, MigrationReport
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
from bus_bot.workflows import (
    AutoBookTestWorkflow,
    AutoBookWorkflow,
    DepartureReminderJobWorkflow,
    JobFailureHandler,
    NotifyJobWorkflow,
    TrackJobWorkflow,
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

        self.auto_book_workflow = AutoBookWorkflow(
            self.auto_book_ticket,
            notifier,
            atlas_base_url=settings.atlas_base_url,
            progress_interval_seconds=settings.autobook_progress_interval_seconds,
        )
        self.track_workflow = TrackJobWorkflow(
            update_system_state=self.update_system_state,
            clock=clock,
            track_job=self.track_job,
            notifier=notifier,
            auto_book_workflow=self.auto_book_workflow,
            schedule_track_retry=self.schedule_track_retry,
            mark_track_found=self.mark_track_found,
            mark_track_booked=self.mark_track_booked,
        )
        self.autobook_test_workflow = AutoBookTestWorkflow(
            provider=provider,
            notifier=notifier,
            auto_book_workflow=self.auto_book_workflow,
            mark_track_found=self.mark_track_found,
            mark_track_booked=self.mark_track_booked,
        )
        self.notify_workflow = NotifyJobWorkflow(
            notify_job=self.notify_job,
            notifier=notifier,
            mark_notify_notified=self.mark_notify_notified,
        )
        self.departure_reminder_workflow = DepartureReminderJobWorkflow(
            departure_reminder_job=self.departure_reminder_job,
            notifier=notifier,
            mark_departure_reminder_sent=self.mark_departure_reminder_sent,
            atlas_base_url=settings.atlas_base_url,
        )
        self.job_failures = JobFailureHandler(
            update_system_state=self.update_system_state,
            clock=clock,
            notifier=notifier,
        )

    async def startup(self) -> MigrationReport | None:
        report = await self.db.prepare()
        if report is not None:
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
        await self.track_workflow()

    async def run_autobook_test(
        self,
        user: User,
        track: TrackedRide,
        ride: Ride,
    ) -> AutoBookTestResult:
        return await self.autobook_test_workflow(user, track, ride)

    async def run_notify_job(self) -> None:
        await self.notify_workflow()

    async def run_departure_reminder_job(self) -> None:
        await self.departure_reminder_workflow()

    async def handle_job_failure(self, job: str, error: BaseException) -> None:
        await self.job_failures.handle_job_failure(job, error)

    async def notify_admin_of_error(self, error: BaseException) -> None:
        await self.job_failures.notify_admin_of_error(error)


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
