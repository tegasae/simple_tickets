# Схема состояний заявки

[К описанию жизненного цикла](../08_TICKET_LIFECYCLE.md)

Обзор показывает основные маршруты и возвраты. Полная таблица переходов и условий находится в [руководстве](../08_TICKET_LIFECYCLE.md). Действия User относятся к отдельному серверному контуру без кабинета в текущем frontend v3. При отключении клиента или связанного сотрудника клиента система переводит относящиеся к ним открытые заявки в конечное «Приостановлено», кроме заявок в состоянии «В работе». Отдельной кнопки перехода заявки в это состояние нет. Повторное включение клиента не восстанавливает прежние состояния заявок автоматически.

```mermaid
stateDiagram-v2
    state "Создана" as Created
    state "Создана по запросу клиента" as CreatedRequest
    state "Создана из заявки клиента" as CreatedUser
    state "Принято" as Accepted
    state "Отложено" as Deferred
    state "Назначено" as Assigned
    state "В работе" as AtWork
    state "Работа приостановлена" as Paused
    state "Ожидает проверки" as Review
    state "Отклонено" as Rejected
    state "Приостановлено" as Suspended
    state "Подтверждено пользователем" as Confirmed
    state "Выполнено" as Executed
    state "Отменено" as Cancelled
    state "Отменено пользователем" as CancelledUser
    [*] --> Created: создание
    [*] --> CreatedRequest: запрос клиента
    [*] --> CreatedUser: заявка клиента
    Created --> Accepted: принять
    CreatedRequest --> Accepted: принять
    CreatedUser --> Accepted: принять
    Created --> Rejected: отклонить
    CreatedRequest --> Rejected: отклонить
    CreatedUser --> Rejected: отклонить
    Accepted --> Deferred: отложить
    Deferred --> Accepted: принять
    Accepted --> Assigned: назначить
    Deferred --> Assigned: назначить
    Assigned --> Accepted: вернуть на принятие
    Assigned --> Assigned: переназначить
    Assigned --> AtWork: начать работу
    Accepted --> AtWork: горячая линия через назначение
    AtWork --> Paused: приостановить работу
    Paused --> AtWork: продолжить работу
    AtWork --> Review: завершить работу
    Review --> Assigned: назначить заново
    Review --> Accepted: вернуть на принятие
    Review --> Executed: завершить проверку
    Review --> Confirmed: подтверждение User вне v3
    Accepted --> Cancelled: отменить
    Deferred --> Cancelled: отменить
    Assigned --> Cancelled: отменить
    AtWork --> Cancelled: отменить с ограничением
    Paused --> Cancelled: отменить
    Review --> Cancelled: отменить
    CreatedRequest --> CancelledUser: отмена User вне v3
    CreatedUser --> CancelledUser: отмена User вне v3
    Created --> Suspended: отключение клиента или связанного User
    CreatedRequest --> Suspended: отключение клиента или связанного User
    CreatedUser --> Suspended: отключение клиента или связанного User
    Accepted --> Suspended: отключение клиента или связанного User
    Deferred --> Suspended: отключение клиента или связанного User
    Assigned --> Suspended: отключение клиента или связанного User
    Paused --> Suspended: отключение клиента или связанного User
    Review --> Suspended: отключение клиента или связанного User
    Rejected --> [*]
    Executed --> [*]
    Confirmed --> [*]
    Cancelled --> [*]
    CancelledUser --> [*]
    Suspended --> [*]
```

Из «В работе» также разрешены переназначение и откладывание с дополнительным ограничением для текущего исполнителя; из «Назначено» и «Работа приостановлена» возможно откладывание. Эти ветви и операции без смены статуса приведены в полной таблице, чтобы схема оставалась читаемой.

[Статическая схема основных переходов для печати](../images/15_ticket_states_overview.png) дополняет полную диаграмму выше. Для условий каждого перехода используйте таблицу жизненного цикла.
