"""
Service Manager — глобальный менеджер управления сервисами.

Позволяет запускать и останавливать сервисы из веб-админки:
- BotService (Admin Bot)
- ListenerBot (мониторинг каналов)
- Scheduler (планировщик задач)

ВАЖНО: Web Admin и БД не управляются через этот менеджер —
они запускаются/останавливаются отдельно.
"""

import asyncio
import logging
import time
from datetime import datetime, timezone
from typing import Optional, Dict, Any
from enum import Enum

logger = logging.getLogger(__name__)


class ServiceState(Enum):
    """Состояние сервиса."""
    STOPPED = "stopped"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"


class ServiceManager:
    """
    Глобальный менеджер сервисов.

    Предоставляет API для запуска/остановки сервисов из веб-админки.
    """

    _instance: Optional['ServiceManager'] = None
    _initialized: bool = False

    def __new__(cls) -> 'ServiceManager':
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        # Состояния сервисов - по умолчанию все остановлено
        self._states: Dict[str, ServiceState] = {
            "bot": ServiceState.STOPPED,
            "listener": ServiceState.STOPPED,
            "scheduler": ServiceState.STOPPED,
        }

        # AutoReindexService — запускается при первом старте любого сервиса
        self._auto_reindex_started = False

        # Время начала работы каждого сервиса (эпоха) — для расчёта uptime
        self._started_at: Dict[str, float] = {
            "bot": 0.0,
            "listener": 0.0,
            "scheduler": 0.0,
        }

        # Ссылки на сервисы (устанавливаются из main.py)
        self._bot_service = None
        self._listener = None
        self._scheduler = None

        # Задачи сервисов (для внутреннего использования)
        self._bot_task: Optional[asyncio.Task] = None
        self._listener_task: Optional[asyncio.Task] = None
        self._scheduler_task: Optional[asyncio.Task] = None

        # Флаги для отслеживания состояния задач
        self._bot_should_run = False
        self._listener_should_run = False
        self._scheduler_should_run = False

        # Блокировка для потокобезопасности
        self._lock = asyncio.Lock()

        # Watchdog задача — следит за падением сервисов
        self._watchdog_task: Optional[asyncio.Task] = None

        logger.info("✅ ServiceManager инициализирован")
        logger.info("📍 Сервисы остановлены - нажмите 'Старт' в консоли для запуска")

    def set_services(
        self,
        bot_service=None,
        listener=None,
        scheduler=None,
        bot_task=None,
        listener_task=None,
        scheduler_task=None
    ):
        """Установить ссылки на сервисы и их задачи (вызывается из main.py)."""
        self._bot_service = bot_service
        self._listener = listener
        self._scheduler = scheduler
        self._bot_task = bot_task
        self._listener_task = listener_task
        self._scheduler_task = scheduler_task

        logger.info("✅ Сервисы зарегистрированы в ServiceManager:")
        logger.info(f"   • bot_service: {type(bot_service).__name__}")
        logger.info(f"   • listener: {type(listener).__name__ if listener else None}")
        logger.info(f"   • scheduler: {type(scheduler).__name__ if scheduler else None}")
        logger.info(f"   • bot_task: {bot_task.get_name() if bot_task else None}")
        logger.info(f"   • listener_task: {listener_task.get_name() if listener_task else None}")
        logger.info(f"   • scheduler_task: {scheduler_task.get_name() if scheduler_task else None}")

    def get_state(self, service: str) -> ServiceState:
        """Получить состояние сервиса."""
        return self._states.get(service, ServiceState.STOPPED)

    def is_running(self, service: str) -> bool:
        """Проверить, запущен ли сервис (по флагу, без проверки реальности)."""
        return self._states.get(service) == ServiceState.RUNNING

    async def _watchdog_loop(self) -> None:
        """
        Watchdog — следит за задачами сервисов и фиксирует падения.

        Каждые 5 секунд проверяет: если задача сервиса завершена (crashed),
        сбрасывает состояние в STOPPED и сохраняет ошибку.
        """
        while True:
            try:
                await asyncio.sleep(5)

                for name, task_attr in [
                    ("bot", "_bot_task"),
                    ("listener", "_listener_task"),
                    ("scheduler", "_scheduler_task"),
                ]:
                    task = getattr(self, task_attr, None)
                    if task is None:
                        continue

                    state = self._states.get(name)
                    if state != ServiceState.RUNNING:
                        continue

                    # Задача завершена — сервис упал
                    if task.done():
                        # Извлекаем ошибку если есть
                        last_error = None
                        try:
                            exc = task.exception()
                            if exc is not None:
                                last_error = f"{type(exc).__name__}: {exc}"
                        except (asyncio.CancelledError, asyncio.InvalidStateError):
                            last_error = "Task cancelled"

                        if last_error is None:
                            last_error = "Task completed unexpectedly"

                        logger.warning(
                            f"💥 Watchdog: сервис {name} упал! {last_error}"
                        )
                        self._states[name] = ServiceState.STOPPED
                        self._started_at[name] = 0.0

                        # Сохраняем ошибку на сервис
                        svc = self._get_service(name)
                        if svc is not None:
                            svc._last_error = last_error

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"❌ Watchdog ошибка: {e}", exc_info=True)

    def _ensure_watchdog(self) -> None:
        """Запустить watchdog если ещё не запущен."""
        if self._watchdog_task is None or self._watchdog_task.done():
            self._watchdog_task = asyncio.create_task(
                self._watchdog_loop(),
                name="service_manager_watchdog",
            )
            logger.debug("👁️ Watchdog запущен")

    async def _ensure_auto_reindex(self) -> None:
        """Запустить AutoReindexService если ещё не запущен."""
        if self._auto_reindex_started:
            return
        try:
            from services.vector_search.auto_reindex import start_auto_reindex
            await start_auto_reindex()
            self._auto_reindex_started = True
            logger.info("🔄 AutoReindexService запущен (ServiceManager)")
        except Exception as e:
            logger.warning(f"⚠️ Не удалось запустить AutoReindexService: {e}")

    def _get_service(self, name: str):
        """Получить ссылку на сервис по имени."""
        if name == "bot":
            return self._bot_service
        elif name == "listener":
            return self._listener
        elif name == "scheduler":
            return self._scheduler

    def get_all_states(self) -> Dict[str, bool]:
        """
        Получить состояния всех сервисов (для обратной совместимости).

        ДЕПРЕКИРОВАН — используйте get_all_statuses()
        """
        statuses = self.get_all_statuses()
        return {name: s["state"] == "running" for name, s in statuses.items()}

    def get_all_statuses(self) -> Dict[str, Dict[str, Any]]:
        """
        Получить богатый статус всех сервисов с реальной проверкой жизненности.

        Каждый статус содержит:
        - state: running | stopped | starting | stopping | crashed
        - healthy: bool — сервис жив и работает
        - uptime_sec: int — секунд с момента старта
        - started_at: str | None — ISO-время старта
        - last_error: str | None — последняя критическая ошибка
        """
        result: Dict[str, Dict[str, Any]] = {}

        for name in ("bot", "listener", "scheduler"):
            svc = self._get_service(name)
            state = self._states.get(name, ServiceState.STOPPED).value

            # --- Реальная проверка жизненности ---------------------------
            if state == ServiceState.RUNNING.value:
                alive = getattr(svc, 'is_alive', None)
                if callable(alive) and not alive():
                    # Сервис «думал» что работает, но на деле мёртв
                    state = "crashed"

            # --- Uptime ---------------------------------------------------
            started = self._started_at.get(name, 0.0)
            uptime = int(time.time() - started) if started else 0
            started_iso = (
                datetime.fromtimestamp(started, tz=timezone.utc).isoformat()
                if started else None
            )

            # --- last_error -----------------------------------------------
            last_error = None
            if svc is not None:
                last_error = getattr(svc, '_last_error', None)

            # --- healthy --------------------------------------------------
            healthy = state == "running" and last_error is None

            result[name] = {
                "state": state,
                "healthy": healthy,
                "uptime_sec": uptime,
                "started_at": started_iso,
                "last_error": last_error,
            }

        return result

    async def start_service(self, service: str) -> Dict[str, Any]:
        """
        Запустить сервис.

        Returns:
            Dict с результатом: {"success": bool, "message": str}
        """
        async with self._lock:
            if service not in self._states:
                return {"success": False, "error": f"Неизвестный сервис: {service}"}

            if self.is_running(service):
                return {"success": True, "message": f"Сервис {service} уже запущен"}

            logger.info(f"🚀 Запуск сервиса: {service}")
            self._states[service] = ServiceState.STARTING

            # Запускаем watchdog при первом запуске любого сервиса
            self._ensure_watchdog()

            # Запускаем AutoReindexService при первом старте
            await self._ensure_auto_reindex()

            try:
                if service == "scheduler":
                    await self._start_scheduler()
                elif service == "bot":
                    await self._start_bot()
                elif service == "listener":
                    await self._start_listener()

                self._states[service] = ServiceState.RUNNING
                self._started_at[service] = time.time()
                logger.info(f"✅ Сервис {service} запущен")
                return {"success": True, "message": f"{service} запущен"}

            except Exception as e:
                self._states[service] = ServiceState.STOPPED
                svc = self._get_service(service)
                if svc is not None:
                    svc._last_error = str(e)
                logger.error(f"❌ Ошибка запуска {service}: {e}", exc_info=True)
                return {"success": False, "error": str(e)}

    async def stop_service(self, service: str) -> Dict[str, Any]:
        """
        Остановить сервис.

        Returns:
            Dict с результатом: {"success": bool, "message": str}
        """
        async with self._lock:
            if service not in self._states:
                return {"success": False, "error": f"Неизвестный сервис: {service}"}

            if not self.is_running(service):
                return {"success": True, "message": f"Сервис {service} уже остановлен"}

            logger.info(f"🛑 Остановка сервиса: {service}")
            self._states[service] = ServiceState.STOPPING

            try:
                if service == "scheduler":
                    await self._stop_scheduler()
                elif service == "bot":
                    await self._stop_bot()
                elif service == "listener":
                    await self._stop_listener()

                self._states[service] = ServiceState.STOPPED
                self._started_at[service] = 0.0
                logger.info(f"✅ Сервис {service} остановлен")
                return {"success": True, "message": f"{service} остановлен"}

            except Exception as e:
                self._states[service] = ServiceState.STOPPED
                logger.error(f"❌ Ошибка остановки {service}: {e}", exc_info=True)
                return {"success": False, "error": str(e)}

    async def restart_service(self, service: str) -> Dict[str, Any]:
        """Перезапустить сервис."""
        await self.stop_service(service)

        if service == "bot":
            # Для бота: ждём пока старый task полностью завершится (dp.start_polling
            # делает retry с sleep после CancelledError — задача может жить
            # дольше чем timeout). После этого даём Telegram время освободить
            # сессию getUpdates на сервере.
            if self._bot_task and not self._bot_task.done():
                logger.info("⏳ Ожидание полного завершения задачи бота...")
                try:
                    await asyncio.wait_for(self._bot_task, timeout=15.0)
                except asyncio.TimeoutError:
                    logger.warning("⚠️ Задача бота не завершилась за 15 сек, форсирую")
                except asyncio.CancelledError:
                    pass

            # Дополнительная пауза чтобы Telegram сервер отпустил сессию
            logger.info("⏳ Пауза перед запуском нового polling (Telegram session cleanup)...")
            await asyncio.sleep(5)

        if service == "listener":
            # Listener тоже использует Telegram (Telethon) — нужно дать время
            # на освобождение соединений и GC старых aiohttp сессий.
            if self._listener_task and not self._listener_task.done():
                logger.info("⏳ Ожидание полного завершения задачи Listener...")
                try:
                    await asyncio.wait_for(self._listener_task, timeout=10.0)
                except asyncio.TimeoutError:
                    logger.warning("⚠️ Задача Listener не завершилась за 10 сек, форсирую")
                except asyncio.CancelledError:
                    pass

            logger.info("⏳ Пауза перед запуском Listener (release MT connections)...")
            await asyncio.sleep(3)

        return await self.start_service(service)

    async def start_all(self) -> Dict[str, Any]:
        """Запустить все сервисы."""
        logger.info("🚀 Запуск всех сервисов...")
        results = []

        # Запускаем в порядке: scheduler -> bot -> listener
        for service in ["scheduler", "bot", "listener"]:
            result = await self.start_service(service)
            results.append(result)

        all_success = all(r.get("success", False) for r in results)
        return {
            "success": all_success,
            "results": dict(zip(["scheduler", "bot", "listener"], results))
        }

    async def stop_all(self) -> Dict[str, Any]:
        """Остановить все сервисы."""
        logger.info("🛑 Остановка всех сервисов...")

        # Останавливаем AutoReindexService
        if self._auto_reindex_started:
            try:
                from services.vector_search.auto_reindex import stop_auto_reindex
                await stop_auto_reindex()
                self._auto_reindex_started = False
                logger.info("🔄 AutoReindexService остановлен")
            except Exception as e:
                logger.warning(f"⚠️ Ошибка остановки AutoReindexService: {e}")

        # Останавливаем watchdog
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()
            try:
                await asyncio.wait_for(self._watchdog_task, timeout=2.0)
            except (asyncio.CancelledError, asyncio.TimeoutError):
                pass
            self._watchdog_task = None
        results = []

        # Останавливаем в обратном порядке: listener -> bot -> scheduler
        for service in ["listener", "bot", "scheduler"]:
            result = await self.stop_service(service)
            results.append(result)

        all_success = all(r.get("success", False) for r in results)
        return {
            "success": all_success,
            "results": dict(zip(["listener", "bot", "scheduler"], results))
        }

    # Внутренние методы запуска/остановки

    async def _start_scheduler(self):
        """Запустить Scheduler."""
        if self._scheduler is None:
            raise RuntimeError("Scheduler не создан")

        self._scheduler_should_run = True

        # Создаём новую задачу для запуска scheduler
        async def run_scheduler():
            try:
                await self._scheduler.start()
                await self._scheduler.wait()
            except asyncio.CancelledError:
                logger.info("🛑 Scheduler задача отменена")
            except Exception as e:
                logger.error(f"❌ Scheduler ошибка: {e}", exc_info=True)

        self._scheduler_task = asyncio.create_task(
            run_scheduler(),
            name="scheduler_manager"
        )
        logger.info("🕐 Scheduler запущен")

    async def _stop_scheduler(self):
        """Остановить Scheduler."""
        self._scheduler_should_run = False

        if self._scheduler:
            await self._scheduler.stop()
            logger.info("🛑 Scheduler остановлен")

    async def _start_bot(self):
        """Запустить BotService."""
        if self._bot_service is None:
            raise RuntimeError("BotService не инициализирован")

        # 1. Если бот не инициализирован — инициализируем (lazy, с подключением к Telegram)
        if self._bot_service.bot is None:
            logger.info("🔄 Инициализация бота (первый запуск / после рестарта)...")
            await self._bot_service.initialize()
            logger.info("✅ Бот инициализирован")

        # 2. Регистрируем BotService в глобальной ссылке (для get_bot_instance_async)
        from services.bot.bot import set_bot_service_ref, set_bot_ready_event

        set_bot_service_ref(self._bot_service)
        logger.info("✅ BotService зарегистрирован (глобальная ссылка)")

        # 3. Регистрируем Bot и NotificationService в DI контейнере
        # _global_container — глобальная переменная из main.py; достаем через sys.modules
        # чтобы избежать циклического импорта
        import sys
        main_mod = sys.modules.get('main')
        _global_container = getattr(main_mod, '_global_container', None) if main_mod else None

        if _global_container and self._bot_service.bot:
            _global_container.register_instance_by_name('Bot', self._bot_service.bot)
            logger.info("✅ Bot зарегистрирован в DI контейнере")

        if _global_container and self._bot_service._notification_service:
            _global_container.register_instance_by_name(
                'NotificationService', self._bot_service._notification_service
            )
            logger.info("✅ NotificationService зарегистрирован в DI контейнере")

        # 4. Сигнализируем о готовности
        _bot_ready = asyncio.Event()
        set_bot_ready_event(_bot_ready)
        _bot_ready.set()
        logger.info("🚩 Бот готов, событие _bot_ready установлено")

        self._bot_should_run = True

        # 5. Запускаем polling в новой задаче
        async def run_bot():
            try:
                await self._bot_service.run_polling()
            except asyncio.CancelledError:
                logger.info("🛑 Bot задача отменена")
            except Exception as e:
                logger.error(f"❌ Bot ошибка: {e}", exc_info=True)

        self._bot_task = asyncio.create_task(
            run_bot(),
            name="bot_manager"
        )
        logger.info("🤖 Bot запущен")

    async def _stop_bot(self):
        """Остановить BotService."""
        self._bot_should_run = False

        logger.info("🛑 Остановка BotService...")

        # 0. Сигнализируем Dispatcher'у остановить polling (GRACEFUL shutdown).
        #    dp.stop_polling() устанавливает _stop_signal → asyncio.wait()
        #    завершается → pending polling tasks отменяются → finally блок
        #    закрывает сессии. Это КРИТИЧНО для избежания TelegramConflictError.
        try:
            from services.bot.bot import dp
            if dp._running_lock.locked():
                logger.info("   Сигнал остановки polling (dp.stop_polling)...")
                await dp.stop_polling()
                logger.info("   ✅ Polling остановлен через dp.stop_polling()")

                # Очищаем workflow_data dispatcher'а — он удерживает ссылки
                # на старые сессии, которые при рестарте попадают в GC
                # с предупреждением "Unclosed client session".
                if hasattr(dp, 'workflow_data'):
                    dp.workflow_data.clear()
        except RuntimeError:
            # Polling не запущен (ещё не старттовал или уже остановлен)
            logger.debug("   Polling не запущен, dp.stop_polling() пропущен")
        except Exception as e:
            logger.warning(f"⚠️ Ошибка dp.stop_polling(): {e}")

        # 1. Отменяем задачу — если dp.stop_polling() не сработал
        if self._bot_task and not self._bot_task.done():
            logger.info("   Отмена задачи бота...")
            self._bot_task.cancel()
            try:
                await asyncio.wait_for(self._bot_task, timeout=5.0)
                logger.info("   ✅ Задача отменена")
            except asyncio.CancelledError:
                logger.info("   ✅ Задача отменена (CancelledError)")
            except asyncio.TimeoutError:
                logger.warning("   ⚠️ Задача не ответила за 5 сек")

        # 2. Вызываем shutdown() для закрытия сессии бота и освобождения соединений
        if self._bot_service:
            try:
                logger.info("   Вызов bot_service.shutdown()...")
                await self._bot_service.shutdown()
                logger.info("   ✅ shutdown() завершён")
            except Exception as e:
                logger.warning(f"⚠️ Ошибка при shutdown(): {e}")

        # 3. Дополнительное принудительное закрытие на всякий случай
        if self._bot_service:
            try:
                await self._bot_service.force_close()
                logger.info("   ✅ force_close() завершён")
            except Exception as e:
                logger.warning(f"⚠️ Ошибка при force_close(): {e}")

        # 4. Принудительная сборка мусора — чтобы старые сессии и коннекторы
        #    были освобождены до нового initialize() (иначе GC жалуется
        #    "Unclosed client session" асинхронно).
        import gc
        gc.collect()

        logger.info("🛑 Bot остановлен")

    async def _start_listener(self):
        """Запустить ListenerBot."""
        if self._listener is None:
            raise RuntimeError("ListenerBot не инициализирован")

        self._listener_should_run = True

        # Запускаем в новой задаче
        async def run_listener():
            try:
                await self._listener.start()
                # Listener работает пока не отменят
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                logger.info("🛑 Listener задача отменена")
            except Exception as e:
                logger.error(f"❌ Listener ошибка: {e}", exc_info=True)
            finally:
                if self._listener:
                    await self._listener.stop()

        try:
            self._listener_task = asyncio.create_task(
                run_listener(),
                name="listener_manager"
            )
            logger.info("👂 Listener запущен")
        except Exception as e:
            logger.error(f"❌ Ошибка запуска Listener: {e}")
            raise

    async def _stop_listener(self):
        """Остановить ListenerBot."""
        self._listener_should_run = False

        if self._listener:
            try:
                # Отменяем задачу — внутри finally run_listener()
                # автоматически вызовет self._listener.stop()
                if self._listener_task and not self._listener_task.done():
                    self._listener_task.cancel()
                    try:
                        await asyncio.wait_for(self._listener_task, timeout=5.0)
                        logger.info("   ✅ Listener задача завершена")
                    except asyncio.CancelledError:
                        logger.info("   ✅ Listener задача отменена")
                    except asyncio.TimeoutError:
                        logger.warning("   ⚠️ Listener задача не завершилась за 5 сек")
                        # Дополнительный stop на случай если finally не сработал
                        try:
                            await self._listener.stop()
                        except Exception:
                            pass

                logger.info("🛑 Listener остановлен")
            except Exception as e:
                logger.error(f"❌ Ошибка остановки Listener: {e}")


# Глобальный экземпляр
def get_service_manager() -> ServiceManager:
    """Получить экземпляр ServiceManager."""
    return ServiceManager()
