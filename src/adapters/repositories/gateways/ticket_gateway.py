    # src/adapters/repositories/gateways/ticket_gateway.py


class TicketGateway:

    SELECT_BASE = """
    SELECT
        ticket_id,
        client_id,
        text_of_ticket,
        user_id,
        contact_user_id,
        user_ticket_id,
        date_created,
        planned_at,
        department_id,
        remote_work_recommended,
        urgency_level,
        description,
        version 
    FROM tickets
    """

    SELECT_BY_ID = SELECT_BASE + """
    WHERE ticket_id = :ticket_id
    """

    SELECT_REPORT_TICKETS = """
    SELECT
        ticket.ticket_id,
        ticket.client_id,
        client.name,
        ticket.department_id,
        department.name,
        ticket.date_created,
        ticket.date_finished,
        ticket.text_of_ticket
    FROM tickets AS ticket
    LEFT JOIN clients AS client ON client.client_id = ticket.client_id
    LEFT JOIN departments AS department ON department.department_id = ticket.department_id
    {where}
    ORDER BY ticket.ticket_id
    """

    SELECT_ALL = SELECT_BASE + """
    ORDER BY ticket_id
    """

    SELECT_BY_USER_TICKET_ID = SELECT_BASE + """
    WHERE user_ticket_id = :user_ticket_id
    """

    SELECT_BY_CLIENT_ID = SELECT_BASE + """
        WHERE client_id=:client_id
        """

    SELECT_BY_USER_ID = SELECT_BASE + """
            WHERE user_id=:user_id
            """

    SELECT_BY_CONTACT_USER_ID = SELECT_BASE + """
                WHERE contact_user_id=:contact_user_id
                """

    SELECT_BY_DEPARTMENT_ID = SELECT_BASE + """
                WHERE department_id=:department_id
                """

    SELECT_BY_EXECUTOR_ID = SELECT_BASE + """
    WHERE current_executor_id=:current_executor_id
    """



    SELECT_BY_OPEN = SELECT_BASE + """
                WHERE date_finished is NULL
            """

    SELECT_BY_FINISHED = SELECT_BASE + """
        WHERE date_finished is NOT  NULL
    """


    SELECT_BY_OPEN_CLIENT_ID = SELECT_BY_OPEN + " AND client_id=:client_id"

    SELECT_BY_FINISHED_CLIENT_ID = SELECT_BY_FINISHED + " AND client_id=:client_id"




    SELECT_BY_CLIENT_ID_BATCH = SELECT_BASE + """
    WHERE client_id = :client_id
      AND ticket_id > :last_id
    ORDER BY ticket_id
    LIMIT :limit
"""


    SELECT_ALL_BATCH = SELECT_BASE + """
    WHERE ticket_id > :last_id
    ORDER BY ticket_id
    LIMIT :limit
"""


    INSERT = """
    INSERT INTO tickets (
        client_id,
        user_id,
        contact_user_id,
        user_ticket_id,
        department_id,
        text_of_ticket,
        description,
        date_created,
        remote_work_recommended,
        planned_at, 
        urgency_level,
        version,
        current_executor_id,
        date_finished       
    )
    VALUES (
        :client_id,
        :user_id,
        :contact_user_id,
        :user_ticket_id,
        :department_id,
        :text_of_ticket,
        :description,
        :date_created,
        :remote_work_recommended,
        :planned_at,
        :urgency_level,
        :version,
        :current_executor_id,
        :date_finished
    )
    """





    UPDATE = """
    UPDATE tickets
    SET
    contact_user_id = :contact_user_id,
    department_id = :department_id,
    description = :description,
    planned_at = :planned_at,
    urgency_level = :urgency_level,
    remote_work_recommended= :remote_work_recommended,
    current_executor_id = :current_executor_id,
    date_finished = :date_finished,
    version = COALESCE(version, 0) + 1
    WHERE ticket_id = :ticket_id
    AND COALESCE(version, 0) = :version
    """

    DELETE = """
    DELETE FROM tickets
    WHERE ticket_id = :ticket_id
    """

    #
    COUNT_BY_CLIENT_ID = """
    SELECT COUNT(*) AS cnt
    FROM tickets
    WHERE client_id = :client_id
    """
    #
    COUNT_BY_USER_TICKET_ID = """
    SELECT COUNT(*) AS cnt
    FROM tickets
    WHERE user_ticket_id = :user_ticket_id
    """

    EXISTS_BY_EXECUTOR_ID = """
    SELECT 1 AS one
    FROM tickets
    WHERE current_executor_id = :current_executor_id
    LIMIT 1
    """

    EXISTS_BY_DEPARTMENT_ID = """
    SELECT 1 AS one
    FROM tickets
    WHERE department_id = :department_id
    LIMIT 1
    """

    TOUCH = """
        UPDATE tickets
        SET version = COALESCE(version, 0) + 1
        WHERE ticket_id = :ticket_id
          AND COALESCE(version, 0) = :version
    """


class TicketCommentGateway:
    SELECT_BY_TICKET_ID = """
    SELECT
        ticket_comment_id,
        employee_id,
        comment,
        date_created
    FROM ticket_comments
    WHERE ticket_id = :ticket_id
    ORDER BY ticket_comment_id
    """

    SELECT_BY_TICKET_IDS = """
    SELECT ticket_id, ticket_comment_id, employee_id, comment, date_created
    FROM ticket_comments
    WHERE ticket_id IN ({ticket_ids})
    ORDER BY ticket_id, ticket_comment_id
    """

    INSERT = """
    INSERT INTO ticket_comments (
        ticket_id,
        employee_id,
        comment,
        date_created
    )
    VALUES (
        :ticket_id,
        :employee_id,
        :comment,
        :date_created
    )
    """

    EXISTS_BY_EMPLOYEE_ID = """
    SELECT 1 AS one
    FROM ticket_comments
    WHERE employee_id = :employee_id
    LIMIT 1
    """



class TicketStatusGateway:
    SELECT_WORK_HISTORY_BY_TICKET_ID = """
    SELECT
        history.status,
        history.executor_id,
        history.date_created,
        history.duration,
        history.actual_started_at,
        history.actual_finished_at
    FROM tickets AS ticket
    LEFT JOIN ticket_status_records AS history ON history.ticket_id = ticket.ticket_id
    WHERE ticket.ticket_id = :ticket_id
    ORDER BY history.status_id
    """

    SELECT_REPORT_HISTORIES = """
    SELECT
        history.ticket_id,
        history.status,
        history.executor_id,
        history.date_created,
        history.duration,
        history.actual_started_at,
        history.actual_finished_at,
        employee.first_name,
        employee.last_name,
        admin.department_id,
        department.name
    FROM ticket_status_records AS history
    LEFT JOIN admins AS admin ON admin.employee_id = history.executor_id
    LEFT JOIN employees AS employee ON employee.employee_id = history.executor_id
    LEFT JOIN departments AS department ON department.department_id = admin.department_id
    WHERE history.ticket_id IN ({ticket_ids})
    ORDER BY history.ticket_id, history.status_id
    """

    SELECT_BY_TICKET_ID = """
    SELECT
        status_id,
        status,
        actor_employee_id,
        work_is_remote,
        date_created,
        executor_id,
        actual_started_at,
        actual_finished_at,
        duration,
        comment
    FROM ticket_status_records
    WHERE ticket_id = :ticket_id
    ORDER BY status_id
    """

    SELECT_BY_TICKET_IDS = """
    SELECT ticket_id, status_id, status, actor_employee_id, work_is_remote,
           date_created, executor_id, actual_started_at, actual_finished_at,
           duration, comment
    FROM ticket_status_records
    WHERE ticket_id IN ({ticket_ids})
    ORDER BY ticket_id, status_id
    """

    INSERT = """
    INSERT INTO ticket_status_records (
        ticket_id,
        actor_employee_id,
        status,
        date_created,
        executor_id,
        actual_started_at,
        actual_finished_at,
        work_is_remote,
        duration,
        comment
    )
    VALUES (
        :ticket_id,
        :actor_employee_id,
        :status,
        :date_created,
        :executor_id,
        :actual_started_at,
        :actual_finished_at,
        :work_is_remote,
        :duration,
        :comment
    )
    """

    COUNT_BY_TICKET_ID = """
    SELECT COUNT(*) AS cnt
    FROM ticket_status_records
    WHERE ticket_id = :ticket_id
    """

    EXISTS_BY_EMPLOYEE_ID = """
    SELECT 1 AS one
    FROM ticket_status_records
    WHERE actor_employee_id = :employee_id
       OR executor_id = :employee_id
    LIMIT 1
    """