# ApplicationServiceFactory и подключение модулей при запуске FastAPI

**Предложение для ветки `future_structure`.** Состав установки определяет `create_app()`. В самом запросе FastAPI создаёт UoW, а фабрика нужного модуля получает этот экземпляр и собирает прикладной сервис. В результате можно оставить привычный вызов `asf.ticket_service()` и устанавливать график посещений отдельно от заявок.

Это продолжение [обсуждения модульного бэкенда](architecture.md) и [примера создания посещения с несколькими заявками в одной транзакции](last-answer.md). За основу взят [снимок `e5281e97`](https://github.com/tegasae/simple_tickets/commit/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff). Показанные ниже пакеты, фабрики и настройки пока существуют только в примерах. Фрагменты иллюстрируют связи между компонентами. Часть импортов и существующие методы опущены.

## 1. Структура проекта и точка сборки

Сейчас [`ApplicationServiceFactory`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/application/factory.py#L3-L48) импортирует сервисы заявок и справочников в одном файле. [`create_app()`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/main.py#L20-L54) импортирует и подключает все маршруты. Если убрать только вызов `include_router()`, Python всё равно попытается загрузить код отсутствующего модуля.

Предлагаемая структура разделяет пакеты по предметным областям.

```text
src/
├── core/
│   ├── domain/
│   ├── application/
│   │   ├── services/
│   │   └── factory.py
│   ├── adapters/
│   ├── web/
│   └── module.py
├── tickets/
│   ├── domain/
│   ├── application/
│   │   ├── services/
│   │   └── factory.py
│   ├── adapters/
│   ├── web/
│   └── module.py
├── visits/
│   ├── domain/
│   ├── application/
│   │   ├── services/
│   │   └── factory.py
│   ├── adapters/
│   ├── web/
│   └── module.py
├── ticket_visits/
│   ├── application/
│   │   ├── services/
│   │   └── factory.py
│   ├── adapters/
│   ├── web/
│   └── module.py
├── bootstrap/
│   ├── module.py
│   ├── modules.py
│   └── uow.py
└── web/
    ├── config.py
    ├── dependencies/
    └── main.py
```

Каталог `bootstrap` служит точкой сборки приложения (Composition Root). Здесь выбирают реализации и проверяют совместимость модулей. Прикладным сервисам не приходится читать настройки организации. Каждый из них получает уже подготовленные зависимости.

## 2. Конфигурация установки

У организаций раздельные установки и базы. Поэтому достаточно выбрать модули при запуске каждой установки. Ядро `core` подключается всегда. Для обратной совместимости предлагается по умолчанию включать заявки.

Добавление к [существующей модели `Settings`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/config.py#L11-L40) выглядит так.

```python
from typing import Literal
from pydantic_settings import BaseSettings


ModuleName = Literal["tickets", "visits", "ticket_visits"]


class Settings(BaseSettings):
    # Существующие настройки сохраняются.

    ENABLED_MODULES: frozenset[ModuleName] = frozenset({"tickets"})
```

Значение переменной окружения задаётся массивом JSON. Ниже перечислены альтернативные варианты.

| Установка | Значение `ENABLED_MODULES` |
|---|---|
| Заявки и выезды по заявкам | `["tickets","visits","ticket_visits"]` |
| Только заявки | `["tickets"]` |
| Только график посещений | `["visits"]` |
| Оба модуля без связывания объектов | `["tickets","visits"]` |
| Только ядро | `[]` |

`Literal` позволяет обнаружить опечатку при чтении настроек. Сочетание `["tickets","sla","knowledge"]` станет допустимым после появления этих модулей и расширения списка имён. Конфигурация установки не выдаёт сотруднику права на операции. Их по-прежнему проверяют прикладные сервисы.

## 3. Как разделить ApplicationServiceFactory

Существующие методы распределяются между ядром и заявками. В самостоятельных пакетах посещений и интеграции появляются собственные фабрики. Наследование между фабриками пока мало что даёт, поскольку общая логика ограничивается сохранением ссылки на UoW.

### Ядро

`src/core/application/factory.py`

```python
class ApplicationServiceFactory:
    def __init__(self, uow: CoreUnitOfWork):
        self.uow = uow

    def admin_service(self) -> AdminApplicationService:
        return AdminApplicationService(self.uow)

    def user_service(self) -> UserApplicationService:
        return UserApplicationService(self.uow)

    def client_service(self) -> ClientApplicationService:
        return ClientApplicationService(self.uow)

    def department_service(self) -> DepartmentApplicationService:
        return DepartmentApplicationService(self.uow)

    def admin_role_service(self) -> AdminRoleApplicationService:
        return AdminRoleApplicationService(self.uow)

    def user_role_service(self) -> UserRoleApplicationService:
        return UserRoleApplicationService(self.uow)
```

Здесь сохранены текущие сигнатуры конструкторов для наглядности. В разделе 11 разобраны зависимости этих сервисов от заявок. До их выделения автономная установка ядра не готова.

### Заявки

`src/tickets/application/factory.py`

```python
class TicketServiceFactory:
    def __init__(self, uow: TicketUnitOfWork):
        self.uow = uow

    def ticket_service(self) -> TicketApplicationService:
        return TicketApplicationService(self.uow)

    def ticket_report_service(self) -> TicketReportService:
        return TicketReportService(self.uow)

    def ticket_user_service(self) -> TicketUserApplicationService:
        return TicketUserApplicationService(self.uow)
```

### Посещения

`src/visits/application/factory.py`

```python
class VisitServiceFactory:
    def __init__(self, uow: VisitUnitOfWork):
        self.uow = uow

    def visit_service(self) -> VisitApplicationService:
        return VisitApplicationService(
            uow=self.uow,
            access=VisitAccess(self.uow),
        )
```

### Связь заявок и посещений

`src/ticket_visits/application/factory.py`

```python
class TicketVisitServiceFactory:
    def __init__(self, uow: TicketVisitUnitOfWork):
        self.uow = uow

    def ticket_visit_service(self) -> TicketVisitApplicationService:
        return TicketVisitApplicationService(
            uow=self.uow,
            visit_access=VisitAccess(self.uow),
            ticket_access=TicketLinkAccess(self.uow),
        )
```

В последнем примере сервис интеграции и обе проверки доступа получают один и тот же `self.uow`. Создание посещения и сохранение связей координирует прикладной сервис интеграции. Фабрика не начинает и не завершает транзакцию.

## 4. Контракт подключаемого модуля

`src/bootstrap/module.py`

```python
from abc import ABC, abstractmethod

from fastapi import FastAPI


class ApplicationModule(ABC):
    name: str
    requires: frozenset[str] = frozenset()

    @abstractmethod
    def register(self, app: FastAPI) -> None:
        ...
```

`name` соответствует имени в конфигурации. В `requires` модуль объявляет обязательные зависимости. Метод `register()` подключает маршруты к конкретному экземпляру приложения.

### Заявки

`src/tickets/module.py`

```python
from fastapi import FastAPI

from src.bootstrap.module import ApplicationModule
from src.tickets.web.routers.admin.tickets import router as admin_tickets_router
from src.tickets.web.routers.user.tickets import router as user_tickets_router
from src.tickets.web.routers.admin.reports import router as reports_router


class TicketModule(ApplicationModule):
    name = "tickets"

    def register(self, app: FastAPI) -> None:
        app.include_router(admin_tickets_router)
        app.include_router(user_tickets_router)
        app.include_router(reports_router)
```

### Посещения

`src/visits/module.py`

```python
class VisitModule(ApplicationModule):
    name = "visits"

    def register(self, app: FastAPI) -> None:
        app.include_router(visits_router)
```

### Интеграция

`src/ticket_visits/module.py`

```python
class TicketVisitModule(ApplicationModule):
    name = "ticket_visits"
    requires = frozenset({"tickets", "visits"})

    def register(self, app: FastAPI) -> None:
        app.include_router(ticket_visits_router)
```

В последних двух примерах каждый пакет импортирует свой маршрутизатор внутри собственного `module.py`. Самостоятельный модуль `visits` не импортирует `tickets`.

## 5. Загрузка модулей и проверка конфигурации

`src/bootstrap/modules.py`

На первом этапе список пакетов достаточно короткий для явных импортов. У загрузчика есть фиксированный порядок. Порядок строк в настройках на него не влияет.

```python
def load_modules(enabled: frozenset[str]) -> list[ApplicationModule]:
    modules: list[ApplicationModule] = []

    if "tickets" in enabled:
        from src.tickets.module import TicketModule

        modules.append(TicketModule())

    if "visits" in enabled:
        from src.visits.module import VisitModule

        modules.append(VisitModule())

    if "ticket_visits" in enabled:
        from src.ticket_visits.module import TicketVisitModule

        modules.append(TicketVisitModule())

    for module in modules:
        missing = module.requires - enabled
        if missing:
            raise RuntimeError(
                f"Module '{module.name}' requires modules: {sorted(missing)}"
            )

    return modules
```

Импорт в ветке `if` позволяет запустить установку только с посещениями при физическом отсутствии пакета заявок. Это работает, если общие зависимости, в том числе файлы `__init__.py`, тоже свободны от безусловных импортов заявок.

При `ENABLED_MODULES=["visits","ticket_visits"]` ожидается отказ при запуске.

```text
RuntimeError: Module 'ticket_visits' requires modules: ['tickets']
```

**Тонкость порядка импортов.** В этом эскизе проверка выполняется после импорта описателей модулей. Если пакет интеграции сразу импортирует отсутствующий код заявок, раньше возникнет `ModuleNotFoundError`. Чтобы гарантировать понятную диагностику, можно оставить в описателе только метаданные, а импорт `ticket_visits_router` перенести внутрь `register()`. В таком случае маршруты загружаются после проверки `requires`. Пакет, который явно включён в конфигурации, но отсутствует в поставке, также должен останавливать запуск.

## 6. Выбор реализации Unit of Work

`src/bootstrap/uow.py`

Для двух независимых подсистем и их интеграции удобно начать с явного выбора класса. Функция получает проверенную конфигурацию после `load_modules()`.

```python
def select_uow(enabled: frozenset[str]) -> type[CoreUnitOfWork]:
    if "ticket_visits" in enabled:
        from src.bootstrap.linked_uow import SQLiteLinkedUnitOfWork

        return SQLiteLinkedUnitOfWork

    if {"tickets", "visits"} <= enabled:
        from src.bootstrap.combined_uow import SQLiteCombinedUnitOfWork

        return SQLiteCombinedUnitOfWork

    if "tickets" in enabled:
        from src.tickets.adapters.uow import SQLiteTicketUnitOfWork

        return SQLiteTicketUnitOfWork

    if "visits" in enabled:
        from src.visits.adapters.uow import SQLiteVisitUnitOfWork

        return SQLiteVisitUnitOfWork

    return SQLiteCoreUnitOfWork
```

На старте выбирается **класс**. Экземпляр получит соединение при обработке запроса.

В [предыдущем примере](last-answer.md) `TicketVisitUnitOfWork` для создания посещения содержит узкий `TicketReader`. Если одновременно подключены обычные маршруты заявок, им нужны полноценные репозитории внутренних и пользовательских заявок. Состав UoW для всей установки должен удовлетворять обоим контрактам.

```python
# src/bootstrap/combined_uow.py
class SQLiteCombinedUnitOfWork(
    SQLiteTicketUnitOfWork,
    SQLiteVisitUnitOfWork,
):
    pass
```

```python
# src/bootstrap/linked_uow.py
class SQLiteLinkedUnitOfWork(
    SQLiteTicketUnitOfWork,
    SQLiteTicketVisitUnitOfWork,
):
    pass
```

Это пример кооперативного множественного наследования. Конструкторы должны принимать совместимые аргументы и передавать то же соединение через `super().__init__(connection)`. Общий предок должен инициализировать состояние транзакции один раз. Все варианты должны поддерживать также общие операции входа, ролей, refresh-сессий и идемпотентности.

При сборке нужно проверять, что выбранный класс реализует контракт каждого включённого модуля. Аннотация `type[CoreUnitOfWork]` сама по себе этого не гарантирует. При номинальных ABC принадлежность к контрактам можно проверять через `issubclass`. Наличие репозиториев, общность соединения и корректность порядка инициализации проверяются отдельно на экземплярах.

## 7. Сборка FastAPI

`src/web/main.py`

```python
from fastapi import FastAPI

from src.web.config import Settings
from src.bootstrap.modules import load_modules
from src.bootstrap.uow import select_uow
from src.core.module import CoreModule


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    app = FastAPI(title=settings.APP_NAME)
    app.state.settings = settings

    modules = load_modules(settings.ENABLED_MODULES)
    app.state.uow_class = select_uow(settings.ENABLED_MODULES)

    CoreModule().register(app)

    for module in modules:
        module.register(app)

    register_exception_handlers(app)

    @app.get("/health")
    def health_check():
        return {"status": "ok"}

    return app


app = create_app()
```

В примере `register_exception_handlers(app)` обозначает вынесенную в функцию [действующую регистрацию обработчиков исключений](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/main.py#L54-L95). Передача `settings` позволяет при проверках собрать несколько вариантов приложения без изменения глобальной конфигурации.

`src/core/module.py`

```python
class CoreModule(ApplicationModule):
    name = "core"

    def register(self, app: FastAPI) -> None:
        app.include_router(auth_router)
        app.include_router(admin_clients_router)
        app.include_router(admin_admins_router)
        app.include_router(admin_users_router)
        app.include_router(admin_departments_router)
        app.include_router(admin_roles_router)
```

В этой схеме состав необязательных модулей меняется в настройках и в `bootstrap`. Общая точка входа продолжает регистрировать ядро, выбранные модули, обработчики ошибок и `/health`. Подготовка и миграция таблиц в этот пример не входят.

## 8. Один UoW в пределах HTTP-запроса

Сейчас [`get_uow()`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/dependencies/services.py#L22-L38) создаёт соединение, отдаёт `SQLiteUnitOfWork(conn)` и закрывает соединение в блоке `finally`. В предлагаемой версии меняется способ выбора реализации.

```python
import sqlite3
from collections.abc import Generator

from fastapi import Depends, Request


def get_uow(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Generator[CoreUnitOfWork, None, None]:
    conn = Connection.create_connection(
        url=settings.DATABASE_URL,
        engine=sqlite3,
        check_same_thread=False,
    )

    try:
        uow_class = request.app.state.uow_class
        yield uow_class(conn)
    finally:
        conn.close()
```

Зависимости для фабрик размещаются в соответствующих пакетах. Ниже они собраны вместе только для сравнения. Общие `get_settings` и `get_uow` должны импортироваться из нейтрального модуля. Сейчас [файл зависимостей](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/dependencies/services.py#L5-L44) импортирует сервис пользовательских заявок на уровне файла.

```python
# Ядро
def get_application_service_factory(
    uow: CoreUnitOfWork = Depends(get_uow),
) -> ApplicationServiceFactory:
    return ApplicationServiceFactory(uow)


# Заявки
def get_ticket_service_factory(
    uow: TicketUnitOfWork = Depends(get_uow),
) -> TicketServiceFactory:
    return TicketServiceFactory(uow)


# Посещения
def get_visit_service_factory(
    uow: VisitUnitOfWork = Depends(get_uow),
) -> VisitServiceFactory:
    return VisitServiceFactory(uow)


# Интеграция
def get_ticket_visit_service_factory(
    uow: TicketVisitUnitOfWork = Depends(get_uow),
) -> TicketVisitServiceFactory:
    return TicketVisitServiceFactory(uow)
```

FastAPI обычно повторно использует результат одной и той же зависимости в пределах запроса. Во всех путях нужно передавать одну функцию `get_uow` с одинаковой областью кеширования. Создание нового экземпляра внутри фабрики, другая функция-обёртка, самостоятельно открывающая соединение, или отключение кеша могут нарушить это свойство.

[Проверка текущего сотрудника](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/dependencies/auth.py#L119-L139) тоже получает UoW. Важно, чтобы авторизация и прикладная команда использовали согласованные зависимости. Жизненный цикл соединения и границы транзакций различаются. В частности, [`create_response`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/idempotency.py#L128-L170) с ключом открывает транзакцию и передаёт операции `join_transaction=True`. Сервис должен [присоединиться к активному UoW](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/domain/uow/unit_of_work.py#L83-L89) через тот же экземпляр. После фиксации отдельная служебная транзакция обслуживает сроки хранения результатов.

## 9. Изменения в маршрутах

В [`get_all_tickets`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/web/routers/admin/tickets.py#L142-L167) сейчас используется общая зависимость. После разделения меняются импорт, тип фабрики и источник зависимости.

```diff
-    asf=Depends(get_application_service_factory),
+    asf: TicketServiceFactory = Depends(get_ticket_service_factory),
```

Пример маршрута после разделения, с сохранением проверки сотрудника на уровне существующего маршрутизатора.

```python
@router.get("/", response_model=list[TicketResponse])
def get_all_tickets(
    asf: TicketServiceFactory = Depends(get_ticket_service_factory),
    actor_admin_id: int = Depends(get_employee_id_from_request),
) -> list[TicketResponse]:
    dto = TicketDTO(actor_admin_id=actor_admin_id)
    response_dtos = asf.ticket_service().get_all(ticket_dto=dto)
    return TicketResponse.from_dtos(response_dtos)
```

Сохраняются вызовы `asf.ticket_service()`, `asf.ticket_report_service()` и `asf.ticket_user_service()`. При переносе необходимо оставить прежние префиксы маршрутов, зависимости авторизации, модели ответов и статусы. Само получение `actor_admin_id` из состояния запроса предполагает, что зависимость проверки входа уже выполнилась.

## 10. Два жизненных цикла

### При запуске приложения

```text
Settings.ENABLED_MODULES
          │
      create_app()
          │
          ├── load_modules() → проверка зависимостей
          ├── select_uow()   → app.state.uow_class
          ├── CoreModule.register(app)
          ├── module.register(app) для каждого включённого модуля
          └── обработчики ошибок и /health
```

### При запросе на создание посещения с заявками

```text
HTTP-запрос
    └── get_uow() → Connection → один экземпляр SQLiteLinkedUnitOfWork
                                      │
                                      ├── проверка сотрудника
                                      └── TicketVisitServiceFactory
                                              └── TicketVisitApplicationService
                                                      ├── проверка доступа
                                                      ├── чтение заявок
                                                      ├── запись посещения
                                                      └── запись всех связей
Завершение зависимости get_uow() → закрытие соединения
```

| Объект | Время жизни |
|---|---|
| `Settings` и выбранный класс UoW | Экземпляр приложения |
| Объекты `ApplicationModule` в этом примере | Время регистрации приложения |
| Соединение и экземпляр UoW | Обработка запроса, которому они нужны |
| Фабрика сервиса | Запрос, в котором FastAPI разрешает зависимость |
| Прикладной сервис | Создаётся при вызове метода фабрики |
| Бизнес-транзакция | Одна прикладная команда |

**В `app.state` хранится класс UoW.** Если положить туда общий экземпляр с открытым соединением, параллельные запросы станут разделять состояние транзакции.

## 11. Зависимости ядра от заявок

Перенос маршрутов и фабрик решает только часть задачи. В текущем коде операции справочников непосредственно обращаются к репозиториям заявок.

| Сервис | Что нужно сохранить при подключённом модуле заявок |
|---|---|
| [`ClientApplicationService.disable`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/application/services/client_service.py#L151-L229) | Чтение открытых заявок клиента, обработка связанных карточек, сохранение изменений, отключение пользователей и отзыв их refresh-сессий в общей транзакции |
| [`UserApplicationService.disable`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/application/services/user_service.py#L462-L524) | Обработка связанных заявок при отключении пользователя с учётом роли владельца и контактного лица |
| [`AdminApplicationService._has_current_executor_tickets`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/application/services/admin_service.py#L682-L699) | Проверка текущих назначений сотрудника перед разрешением операции |
| [`DepartmentApplicationService.disable_department`](https://github.com/tegasae/simple_tickets/blob/e5281e9799bd5ef996b53f7dfb79d7de5c0d50ff/src/application/services/department_service.py#L131-L191) | Проверка заявок отдела при отключении |

Например, операция отключения клиента сейчас выполняет такой запрос через UoW.

```python
open_tickets = self.uow.tickets.get_open(
    client_id=client.client_id,
)
```

В установке без заявок у базового UoW такого репозитория нет. Один из вариантов разделения — дать ядру контракт синхронного обработчика.

```python
class ClientDisableHandler(ABC):
    @abstractmethod
    def handle(
        self,
        *,
        client: Client,
        actor_employee_id: int,
    ) -> None:
        ...
```

Реализация для заявок размещается внутри `tickets`.

```python
class TicketClientDisableHandler(ClientDisableHandler):
    def __init__(self, uow: TicketUnitOfWork):
        self.uow = uow

    def handle(
        self,
        *,
        client: Client,
        actor_employee_id: int,
    ) -> None:
        # Здесь потребуется перенести действующую обработку
        # и синхронизацию заявок клиента.
        ...
```

Внутри транзакции отключения клиента сервис вызывает подключённые обработчики.

```python
for handler in self.disable_handlers:
    handler.handle(
        client=client,
        actor_employee_id=actor.employee_id,
    )
```

При старте приложения регистрируются способы создания обработчиков. При сборке `client_service()` для запроса фабрика передаёт им текущий UoW и передаёт экземпляры в сервис клиента. Это предлагаемое расширение конструктора из раздела 3. Обработчик не открывает новую транзакцию и не вызывает `commit()`. Исключение должно привести к откату всей команды.

Если модуль заявок установлен, его обязательные проверки и каскад нельзя молча пропускать при ошибке регистрации. Для операций, где требуется запретить действие до изменения данных, целесообразно отдельно выделить предварительную проверку. Действующий доменный сервис отключения клиента уже учитывает пользователей и заявки вместе. При разделении нужно сохранить порядок правил и исключить двойное применение каскада.

В будущем модуль посещений сможет добавить свой обработчик, если владелец решит, что отключение клиента отменяет запланированные визиты. Это пока открытый вопрос. Обязательные изменения связанных данных предлагается выполнять синхронно внутри общей транзакции. Отложенное уведомление после фиксации подходит для действий, отказ которых не должен отменять основную операцию.

## 12. Когда пересмотреть выбор UoW

У `select_uow()` есть ограничение. Для десяти полностью независимых переключателей теоретически возможны 1024 сочетания. Зависимости между модулями сокращают их число, однако отдельный класс под каждую комбинацию быстро усложнит поддержку.

Вариант для дальнейшего обсуждения — собирать репозитории из регистраций модулей. В этом фрагменте `RepositoryRegistry` обозначает предлагаемый реестр контрактов и реализаций.

```python
class TicketModule(ApplicationModule):
    name = "tickets"

    def register(self, app: FastAPI) -> None:
        app.include_router(admin_tickets_router)
        app.include_router(user_tickets_router)
        app.include_router(reports_router)

    def register_repositories(self, registry: RepositoryRegistry) -> None:
        registry.register(TicketRepository, TicketRepositorySQLite)
        registry.register(TicketUserRepository, TicketUserRepositorySQLite)
```

При таком подходе на старте регистрируются классы или функции построения. Экземпляры репозиториев создаются позже, с соединением текущего запроса. Для реализации потребуется расширить контракт модуля и вызвать регистрацию из точки сборки.

Главный открытый вопрос — как сохранить статическую типизацию в PyCharm и привычную форму вызова.

```python
self.uow.tickets.get(ticket_id)
```

Один из вариантов — оставить явно типизированные интерфейсы UoW для прикладных сервисов, а реестр использовать только при построении адаптеров. До появления реальной потребности в большом количестве сочетаний проще проверять несколько явных вариантов установки.

## Рекомендация и проверка при будущей реализации

| Предложение | Зачем |
|---|---|
| Модульный монолит с отдельной фабрикой на модуль | Можно менять состав установки, сохраняя привычные вызовы сервисов |
| Явная регистрация через `ApplicationModule` и настройки | Состав приложения виден при запуске. Сканирование пакетов и сторонний DI-контейнер пока не требуются |
| Общий механизм транзакций и одно соединение для составной команды | Посещение, ссылки на заявки и результат создания фиксируются вместе |
| Подключаемые проверки и обработчики справочников | Позволяют сохранить действующие правила при переносе необязательных модулей |
| Композиция репозиториев | Возможное продолжение, когда число вариантов UoW станет неудобным |

Следующие проверки — **критерии для будущей разработки**. Приведённые фрагменты фабрик и загрузчика ещё не запускались как готовое приложение.

1. Собрать приложение с каждым набором из раздела 2. Сверить доступные маршруты в OpenAPI, включая отчёты, аутентификацию и `/health`.
2. Запустить график посещений в окружении, где физически нет пакета `tickets`. Проверить вход, создание посещения и операции справочников.
3. Убедиться, что неизвестное имя, отсутствующий включённый пакет и недостающая зависимость приводят к понятной ошибке при запуске.
4. Проверить общий UoW для зависимостей одного запроса и разные экземпляры для двух параллельных запросов. Проверить закрытие соединения и при исключении.
5. Создать посещение с тремя заявками. Вызвать ошибку при записи второй связи с ключом и без ключа. Через отдельное соединение проверить отсутствие посещения, связей и резерва ключа. Повторить успешную команду с тем же ключом и убедиться в отсутствии дублей.
6. Повторить сценарии отключения клиента и пользователя, перевода назначенного сотрудника, отключения отдела. Искусственная ошибка обязательного обработчика должна откатить изменения всех участников команды.
7. Сравнить публичные контракты маршрутов заявок до и после разделения фабрик, включая права, параметры, ответы и коды ошибок.

[К оглавлению](README.md) · [Архитектура и границы модулей](architecture.md) · [Пример общей транзакции UoW](last-answer.md)
