Обсудили на консилиуме. Я бы сохранил существующую концепцию UoW в `simple_tickets`, но разделил **управление транзакцией и состав доступных репозиториев**.

Это позволит сохранить независимость модулей и при необходимости выполнять операции нескольких модулей в одной транзакции.

При этом существующая реализация `transaction(join=True)` уже решает существенную часть задачи.

## 1. Предлагаемая архитектура

Предположим, у нас появились следующие модули.

```text
src/
├── core/
│   ├── uow/
│   ├── employees/
│   ├── clients/
│   └── rbac/
│
├── tickets/
│   ├── domain/
│   ├── application/
│   └── adapters/
│
├── visits/
│   ├── domain/
│   ├── application/
│   └── adapters/
│
└── ticket_visits/
    ├── application/
    └── adapters/
```

Особое внимание обрати на `ticket_visits`. Это отдельный модуль интеграции заявок и посещений.

```text
                 Core
                   │
          ┌────────┴────────┐
          │                 │
       Tickets            Visits
          │                 │
          └────────┬────────┘
                   │
             TicketVisits
```

Получаем следующие варианты установки.

| Установленные модули | Возможности |
|---|---|
| Core + Tickets | Существующая система заявок |
| Core + Visits | Самостоятельный график посещений |
| Core + Tickets + Visits | Обе независимые подсистемы |
| Core + Tickets + Visits + TicketVisits | Посещения со связанными заявками |

При такой организации доменный объект `Visit` вообще ничего не знает о существовании `Ticket`. И наоборот.

## 2. Что делать с существующим UnitOfWork

Сейчас у тебя примерно такая структура.

```python
class UnitOfWork(ContextManager[Self], ABC):

    admins: AdminRepository
    users: UserRepository
    clients: ClientRepository
    tickets: TicketRepository
    user_tickets: TicketUserRepository
    departments: DepartmentRepository

    # Управление транзакциями
    ...
```

Если продолжать добавлять сюда все новые репозитории, со временем получится следующее.

```python
class UnitOfWork:

    admins: AdminRepository
    clients: ClientRepository
    tickets: TicketRepository
    visits: VisitRepository
    schedules: ScheduleRepository
    knowledge: KnowledgeRepository
    sla: SLARepository
    ...
```

Для установки без заявок всё равно потребуются импорты репозиториев заявок.

Поэтому я предлагаю организовать небольшую иерархию UoW.

### Базовый контракт управления транзакциями

```python
class Transaction(ContextManager[Self], ABC):

    @abstractmethod
    def __enter__(self) -> Self:
        ...

    @abstractmethod
    def __exit__(
        self,
        exc_type,
        exc_value,
        traceback,
    ) -> bool:
        ...

    @abstractmethod
    def commit(self) -> None:
        ...

    @abstractmethod
    def rollback(self) -> None:
        ...

    @abstractmethod
    def is_active(self) -> bool:
        ...

    def transaction(
        self,
        *,
        join: bool = False,
    ) -> ContextManager[Self]:

        if not join:
            return self

        if not self.is_active():
            raise RuntimeError(
                "An active UnitOfWork is required"
            )

        return nullcontext(self)
```

Практически всё это уже присутствует в твоём [UnitOfWork](https://github.com/tegasae/simple_tickets/blob/48702da51282659c3ac37b1fad9b197863c33611/src/domain/uow/unit_of_work.py#L50-L89).

### Общий UoW для основных сущностей

```python
class CoreUnitOfWork(Transaction):

    admins: AdminRepository
    clients: ClientRepository
    departments: DepartmentRepository

    roles_admin: RoleRepository[AdminPermission]
    creation_results: CreationResultRepository
```

### UoW модуля заявок

```python
class TicketUnitOfWork(CoreUnitOfWork):

    tickets: TicketRepository
    user_tickets: TicketUserRepository
```

### UoW модуля посещений

```python
class VisitUnitOfWork(CoreUnitOfWork):

    visits: VisitRepository
```

### UoW модуля интеграции

```python
class TicketVisitUnitOfWork(VisitUnitOfWork):

    ticket_reader: TicketReader
    ticket_visits: TicketVisitRepository
```

Обрати внимание, что для интеграции я предложил `TicketReader`. Для создания посещения нам достаточно проверить существование заявок и их принадлежность клиенту. Загружать полноценные агрегаты `Ticket` с комментариями и историей здесь может быть излишне.

В итоге получается следующая иерархия.

```text
                 Transaction
                      │
                CoreUnitOfWork
                      │
          ┌───────────┴────────────┐
          │                        │
   TicketUnitOfWork         VisitUnitOfWork
                                   │
                          TicketVisitUnitOfWork
```

Это пока предлагаемые контракты. В исходном коде их ещё нет.

## 3. Реализация SQLite

Здесь находится самое важное место.

Управление транзакцией, которое сейчас реализовано в `SQLiteUnitOfWork`, можно вынести в общий `SQLiteTransaction`.

```python
class SQLiteTransaction(Transaction):

    def __init__(self, connection: Connection):
        self.connection = connection

        self._active = False
        self._completed = False

    # Существующая реализация
    # __enter__
    # __exit__
    # commit
    # rollback
    # is_active
```

Общий SQLite UoW создаёт основные репозитории.

```python
class SQLiteCoreUnitOfWork(
    SQLiteTransaction,
    CoreUnitOfWork,
):

    def __init__(self, connection: Connection):
        super().__init__(connection)

        self.admins = AdminRepositorySQLite(
            conn=connection,
        )

        self.clients = ClientRepositorySQLite(
            conn=connection,
        )

        self.departments = DepartmentRepositorySQLite(
            conn=connection,
        )

        self.roles_admin = RoleRepositorySQLite(
            conn=connection,
            permission_cls=AdminPermission,
            is_admin=True,
        )

        self.creation_results = CreationResultRepositorySQLite(
            connection,
        )
```

Добавляем модуль посещений.

```python
class SQLiteVisitUnitOfWork(
    SQLiteCoreUnitOfWork,
    VisitUnitOfWork,
):

    def __init__(self, connection: Connection):
        super().__init__(connection)

        self.visits = VisitRepositorySQLite(
            conn=connection,
        )
```

И интеграцию с заявками.

```python
class SQLiteTicketVisitUnitOfWork(
    SQLiteVisitUnitOfWork,
    TicketVisitUnitOfWork,
):

    def __init__(self, connection: Connection):
        super().__init__(connection)

        self.ticket_reader = TicketReaderSQLite(
            conn=connection,
        )

        self.ticket_visits = TicketVisitRepositorySQLite(
            conn=connection,
        )
```

**Все репозитории получают один и тот же экземпляр `Connection`.**

```text
          SQLiteTicketVisitUnitOfWork
                       │
                  Connection
                       │
       ┌────────┬──────┴──────┬─────────┐
       │        │             │         │
    Visits   Tickets      TicketVisits  Clients
       │        │             │         │
       └────────┴──────┬──────┴─────────┘
                       │
                    SQLite
```

У нас один объект UoW, одно соединение с БД и одна бизнес-транзакция.

Наследование здесь позволяет постепенно дополнять состав репозиториев.

## 4. Как хранить связь посещений и заявок

Поскольку мы уже определили, что одно посещение может включать несколько заявок, а одна заявка может потребовать нескольких посещений, нужна связь многие ко многим.

Упрощённая схема для примера.

```sql
CREATE TABLE visits (
    visit_id INTEGER PRIMARY KEY,
    client_id INTEGER NOT NULL,
    planned_at TEXT NOT NULL,

    FOREIGN KEY (client_id)
        REFERENCES clients(client_id)
);
```

Таблица принадлежит модулю `visits`.

```sql
CREATE TABLE ticket_visits (
    visit_id INTEGER NOT NULL,
    ticket_id INTEGER NOT NULL,

    PRIMARY KEY (visit_id, ticket_id),

    FOREIGN KEY (visit_id)
        REFERENCES visits(visit_id),

    FOREIGN KEY (ticket_id)
        REFERENCES tickets(ticket_id)
);
```

Эта таблица принадлежит модулю интеграции `ticket_visits` и создаётся только при его установке.

```text
 visits             ticket_visits             tickets
┌──────────┐       ┌──────────────┐       ┌───────────┐
│ visit_id │ 1───N │ visit_id     │       │ ticket_id │
│ client_id│       │ ticket_id    │ N───1 │ client_id │
│planned_at│       └──────────────┘       │ ...       │
└──────────┘                              └───────────┘
```

## 5. Создание обычного посещения

Предлагаю выделить операцию создания посещения внутри уже открытой транзакции в отдельный прикладной класс. Это позволит переиспользовать её в обоих сценариях.

```python
class VisitWriter:

    def __init__(
        self,
        visits: VisitRepository,
    ):
        self.visits = visits

    def create(
        self,
        *,
        visit_dto: VisitDTO,
    ) -> Visit:

        visit = Visit.create(
            client_id=visit_dto.client_id,
            planned_at=visit_dto.planned_at,
            actor_employee_id=visit_dto.actor_admin_id,
        )

        return self.visits.save(visit)
```

Этот класс не управляет транзакцией. Он даже не имеет доступа к `commit()`.

Обычный прикладной сервис посещений мог бы выглядеть следующим образом.

```python
class VisitApplicationService:

    def __init__(
        self,
        uow: VisitUnitOfWork,
        access: VisitAccess,
    ):
        self.uow = uow
        self.access = access
        self.writer = VisitWriter(uow.visits)

    def create(
        self,
        *,
        visit_dto: VisitDTO,
        join_transaction: bool = False,
    ) -> VisitResponseDTO:

        with self.uow.transaction(join=join_transaction):

            self.access.require_create_access(visit_dto)

            visit = self.writer.create(
                visit_dto=visit_dto,
            )

            return VisitAssembler.to_dto(visit)
```

`VisitAccess` здесь условно объединяет проверку полномочий через существующий механизм `actor_helper` и проверку клиента.

Такой сервис может существовать в организации, где модуль заявок вообще не установлен.

## 6. Создание посещения с несколькими заявками

Теперь непосредственно твой вопрос.

Допустим, необходимо создать посещение клиента №15 и включить в него заявки №101, №102 и №103.

Введём отдельный DTO для этой операции.

```python
@dataclass(frozen=True)
class TicketVisitDTO:

    visit: VisitDTO

    ticket_ids: tuple[int, ...]
```

Контракт чтения заявок.

```python
class TicketReader(ABC):

    @abstractmethod
    def ids_for_client(
        self,
        *,
        client_id: int,
        ticket_ids: tuple[int, ...],
    ) -> set[int]:
        ...
```

Его SQLite-реализация может одним запросом получить идентификаторы подходящих заявок.

Контракт репозитория связей.

```python
class TicketVisitRepository(ABC):

    @abstractmethod
    def add(
        self,
        *,
        visit_id: int,
        ticket_id: int,
    ) -> None:
        ...
```

Реализации репозиториев я бы оставил в привычном для проекта стиле с `BaseRepository`, Gateway и Mapper.

### Прикладной сервис интеграции

```python
class TicketVisitApplicationService:

    def __init__(
        self,
        uow: TicketVisitUnitOfWork,
        visit_access: VisitAccess,
        ticket_access: TicketLinkAccess,
    ):
        self.uow = uow

        self.visit_access = visit_access
        self.ticket_access = ticket_access

        self.writer = VisitWriter(uow.visits)

    def create(
        self,
        *,
        dto: TicketVisitDTO,
        join_transaction: bool = False,
    ) -> VisitResponseDTO:

        with self.uow.transaction(join=join_transaction):

            self.visit_access.require_create_access(
                dto.visit,
            )

            self._validate_tickets(dto)

            visit = self.writer.create(
                visit_dto=dto.visit,
            )

            for ticket_id in dto.ticket_ids:

                self.uow.ticket_visits.add(
                    visit_id=visit.visit_id,
                    ticket_id=ticket_id,
                )

            return VisitAssembler.to_dto(visit)

    def _validate_tickets(
        self,
        dto: TicketVisitDTO,
    ) -> None:

        if not dto.ticket_ids:
            return

        if len(dto.ticket_ids) != len(set(dto.ticket_ids)):
            raise DomainOperationError(
                "Duplicate ticket identifiers"
            )

        self.ticket_access.require_link_access(
            actor_admin_id=dto.visit.actor_admin_id,
            ticket_ids=dto.ticket_ids,
        )

        found_ids = self.uow.ticket_reader.ids_for_client(
            client_id=dto.visit.client_id,
            ticket_ids=dto.ticket_ids,
        )

        if found_ids != set(dto.ticket_ids):
            raise DomainOperationError(
                "Some tickets do not exist or belong "
                "to another client"
            )
```

Здесь я для примера предполагаю, что все заявки посещения должны принадлежать одному клиенту. Конкретные права связывания и допустимые статусы заявок ещё потребуется определить.

Посмотри, насколько простой получается сама операция.

```python
with self.uow.transaction(join=join_transaction):

    self.visit_access.require_create_access(dto.visit)

    self._validate_tickets(dto)

    visit = self.writer.create(
        visit_dto=dto.visit,
    )

    for ticket_id in dto.ticket_ids:
        self.uow.ticket_visits.add(
            visit_id=visit.visit_id,
            ticket_id=ticket_id,
        )

    return VisitAssembler.to_dto(visit)
```

Ровно один вход в транзакцию. Внутри нет ни одного явного `commit()`.

## 7. Как будет выполняться операция

Вызов сервиса.

```python
dto = TicketVisitDTO(
    visit=VisitDTO(
        actor_admin_id=7,
        client_id=15,
        planned_at=datetime(
            2027, 1, 15, 10, 0,
            tzinfo=UTC,
        ),
    ),
    ticket_ids=(101, 102, 103),
)

result = service.create(dto=dto)
```

### Успешное выполнение

```text
BEGIN TRANSACTION
│
├── Проверка прав сотрудника
├── Проверка клиента
├── Проверка заявок 101, 102, 103
│
├── INSERT visits
│       visit_id = 50
│
├── INSERT ticket_visits (50, 101)
├── INSERT ticket_visits (50, 102)
├── INSERT ticket_visits (50, 103)
│
├── Формирование DTO
│
COMMIT
```

В базе появилось одно посещение и три связи.

### Ошибка при сохранении второй связи

```text
BEGIN TRANSACTION
│
├── Проверка прав сотрудника
├── Проверка клиента
├── Проверка заявок
│
├── INSERT visits
│       visit_id = 50
│
├── INSERT ticket_visits (50, 101)
│
├── INSERT ticket_visits (50, 102)
│       ОШИБКА
│
ROLLBACK
```

Результат после отката.

| Данные | Результат |
|---|---|
| Посещение №50 | Отсутствует |
| Связь с заявкой №101 | Отсутствует |
| Связь с заявкой №102 | Отсутствует |
| Связь с заявкой №103 | Отсутствует |
| Исходные заявки | Сохранены без изменений |

Никакой ручной компенсации, удаления уже созданного посещения или повторного вызова сервисов не требуется.

## 8. Что будет с Idempotency-Key

Здесь особенно интересно то, что твой существующий механизм `create_response` уже подходит для такой архитектуры.

Без ключа транзакцию открывает прикладной сервис.

```text
create_response
    └── operation.execute(join_transaction=False)
          └── TicketVisitApplicationService.create
                ├── BEGIN
                ├── Создание посещения
                ├── Создание связей
                └── COMMIT
```

С ключом транзакцию открывает `create_response`.

```text
create_response
    ├── BEGIN
    ├── Резервирование ключа
    │
    ├── operation.execute(join_transaction=True)
    │     └── TicketVisitApplicationService.create
    │           ├── Проверка прав
    │           ├── Создание посещения
    │           └── Создание связей
    │
    ├── Сохранение результата создания
    └── COMMIT
```

При ошибке откатятся посещение, все связи и резервирование ключа.

Для этого веб-слой и прикладной сервис должны получить **один и тот же экземпляр UoW**.

Существующая реализация [create_response](https://github.com/tegasae/simple_tickets/blob/48702da51282659c3ac37b1fad9b197863c33611/src/web/idempotency.py#L128-L170) после успешной бизнес-транзакции дополнительно открывает служебную транзакцию для обслуживания сроков хранения ключей. Это сохраняет атомарность создания.

## 9. Можно ли просто вызывать один прикладной сервис из другого?

На консилиуме рассматривали и более простой вариант.

```python
with self.uow:

    visit = self.visit_service.create(
        visit_dto=dto.visit,
        join_transaction=True,
    )

    for ticket_id in dto.ticket_ids:
        self.uow.ticket_visits.add(
            visit_id=visit.visit_id,
            ticket_id=ticket_id,
        )
```

Технически это совершенно рабочий вариант при общем экземпляре UoW и отсутствии преждевременного `commit()`.

| Критерий | Вызов сервиса | Отдельный VisitWriter |
|---|---|---|
| Количество классов | Меньше | Больше |
| Повторное использование логики | Да | Да |
| Необходимость передавать `join_transaction` между сервисами | Да | Нет |
| Риск преждевременного commit внутри вложенной операции | Есть | Исключён на уровне интерфейса Writer |
| Независимое тестирование операции сохранения | Сложнее | Проще |
| Необходимость формировать промежуточный DTO | Возможна | Нет |

Я предпочитаю вариант с `VisitWriter`, особенно с учётом твоих требований к явности операций и единственной ответственности методов.

Но вводить такие классы заранее для каждой операции существующего приложения я бы не стал. Они оправданы, когда появляется реальная необходимость переиспользования.

## 10. Что проверили практически

Я выполнил изолированный эксперимент с существующими классами проекта из снимка [`48702da5`](https://github.com/tegasae/simple_tickets/commit/48702da51282659c3ac37b1fad9b197863c33611).

Использовал настоящие `SQLiteUnitOfWork`, `BaseRepository`, `create_response` и существующую схему SQLite. В памяти добавил экспериментальные таблицы посещений и связей. Проверки прав заменил синтетическими, поскольку соответствующих разрешений ещё нет.

Результат проверял через второе соединение.

| Сценарий | Результат |
|---|---|
| Создание посещения с тремя заявками | ✅ Одно посещение, три связи |
| Ошибка при вставке второй связи | ✅ Полный откат |
| Та же ошибка с Idempotency-Key | ✅ Полный откат вместе с ключом |
| Повтор с тем же ключом после ошибки | ✅ Успешное создание |
| Повтор после успешного создания | ✅ Дублей нет |
| Заявка другого клиента | ✅ Отказ |
| Несуществующая заявка | ✅ Отказ |
| Повторяющийся ID заявки | ✅ Отказ |
| Второе посещение по тем же заявкам | ✅ Успешно |
| Посещение без заявок | ✅ Успешно |

Проверена именно транзакционная схема на прототипе. Предлагаемая иерархия классов целиком пока не реализована.

## Итоговая рекомендация консилиума

Я бы зафиксировал следующие архитектурные принципы.

1. Каждый модуль владеет своими доменными объектами и репозиториями.
2. Каждый модуль определяет необходимый ему контракт UoW.
3. Управление транзакциями реализуется в общем инфраструктурном слое.
4. Межмодульные операции располагаются в отдельном модуле интеграции.
5. Одна бизнес-команда использует один экземпляр UoW и одно соединение.
6. Решение о фиксации транзакции принимает её внешний владелец.
7. Репозитории и вложенные операции самостоятельно транзакцию не фиксируют.

Понадобится также разделить существующую фабрику сервисов и импорты зависимостей FastAPI, чтобы установка без модуля заявок действительно могла запускаться.

**Самое приятное здесь то, что существующую архитектуру `simple_tickets` можно развивать в этом направлении постепенно.** Уже реализованные UoW, репозитории, Gateway, Mapper, ABC и механизм идемпотентности хорошо укладываются в предлагаемую модель.

Исходники не изменял.
