"""Local regression coverage for the dashboard New Members card."""

from datetime import date, timedelta
import re
import uuid

import psycopg2
import pytest
from psycopg2.extras import Json
from werkzeug.security import generate_password_hash

from system_app import queries
from system_app.func import get_cairo_date


def _next_month_start(today):
    if today.month == 12:
        return date(today.year + 1, 1, 1)
    return date(today.year, today.month + 1, 1)


def _cleanup(conn, tag, user_id=None):
    conn.rollback()
    cur = conn.cursor()
    cur.execute(
        "SELECT id FROM members WHERE phone LIKE %s OR name ILIKE %s",
        (f"{tag}%", f"%{tag}%"),
    )
    member_ids = [row[0] for row in cur.fetchall()]
    cur.execute(
        "SELECT id FROM crm_leads WHERE phone LIKE %s OR name ILIKE %s",
        (f"{tag}%", f"%{tag}%"),
    )
    lead_ids = [row[0] for row in cur.fetchall()]

    if lead_ids:
        cur.execute("DELETE FROM crm_activities WHERE lead_id = ANY(%s)", (lead_ids,))
        cur.execute("DELETE FROM crm_leads WHERE id = ANY(%s)", (lead_ids,))

    if member_ids:
        for table in (
            "private_training_subscriptions",
            "member_training_plans",
            "pending_member_edits",
            "progress_tracking",
            "attendance",
            "invitations",
            "member_logs",
            "action_logs",
            "renewal_logs",
            "invoices",
        ):
            cur.execute(f"DELETE FROM {table} WHERE member_id = ANY(%s)", (member_ids,))
        cur.execute("DELETE FROM members WHERE id = ANY(%s)", (member_ids,))

    if user_id is not None:
        cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
    conn.commit()
    cur.close()


def _fetchone(conn, sql, params=()):
    conn.rollback()
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    conn.commit()
    cur.close()
    return row


def _insert_expired_member(conn, tag, today):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO members (
            name, phone, age, gender, birthdate, actual_starting_date,
            starting_date, end_date, membership_packages, membership_fees,
            membership_status, invitations, comment, national_id
        ) VALUES (%s, %s, 30, 'Male', '1990-01-01', %s, %s, %s,
                  '1 year', 3000, 'EX', 0, %s, NULL)
        RETURNING id
        """,
        (
            f"{tag}-expired",
            f"{tag}-expired",
            (today - timedelta(days=30)).isoformat(),
            (today - timedelta(days=30)).isoformat(),
            (today - timedelta(days=1)).isoformat(),
            f"local new-member test {tag}",
        ),
    )
    member_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    return member_id


def _new_members_card(html):
    marker = '<div class="stat-item-label">New Members This Month</div>'
    after = html.split(marker, 1)[1]
    match = re.search(r'<div class="stat-item-value">\s*(\d+)', after)
    assert match, "New Members card value was not rendered"
    return int(match.group(1))


@pytest.fixture(scope="module")
def local_app():
    conn = psycopg2.connect(queries.get_database_url())
    cur = conn.cursor()
    cur.execute("SELECT current_database()")
    database_name = cur.fetchone()[0]
    cur.close()
    if database_name != "rival_gym_dev":
        conn.close()
        pytest.fail(f"Safety stop: expected rival_gym_dev, got {database_name!r}")

    tag = f"codex-new-{uuid.uuid4().hex[:10]}"
    _cleanup(conn, tag)
    username = f"{tag}_user"
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO users (username, email, password, email_verified, is_approved, permissions)
        VALUES (%s, %s, %s, TRUE, TRUE, %s)
        RETURNING id
        """,
        (
            username,
            f"{tag}@example.invalid",
            generate_password_hash("local-only-test-password"),
            Json({"super_admin": True, "index": True, "crm_convert": True}),
        ),
    )
    user_id = cur.fetchone()[0]
    conn.commit()
    cur.close()

    import importlib

    app_module = importlib.import_module("system_app.app")
    app_module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    app_module._cache.clear()
    app_module._cache_timeout.clear()

    yield app_module, conn, tag, user_id, username

    _cleanup(conn, tag, user_id)
    conn.close()


def test_new_member_card_uses_registration_invoice_time(local_app):
    app_module, conn, tag, user_id, username = local_app
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username

    from system_app.crm import queries as crm_queries

    today = get_cairo_date()
    next_month = _next_month_start(today)
    baseline = queries.get_new_members_count(today.year, today.month)

    main_phone = f"{tag}-main"
    response = client.post(
        "/add_member",
        data={
            "member_name": f"{tag}-main",
            "member_phone": main_phone,
            "member_birthdate": "1990-01-01",
            "choice": "Male",
            # Registration is this month even though the entered actual start
            # is in September.
            "member_actual_starting_date": date(today.year, 9, 1).isoformat(),
            "member_starting_date": today.isoformat(),
            "member_membership_packages": "1 year",
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    main_member_id = _fetchone(
        conn, "SELECT id FROM members WHERE phone = %s", (main_phone,)
    )[0]

    # Open the dashboard before the second member is registered.  The old
    # implementation cached this value for five minutes.
    dashboard_before = client.get("/")
    assert dashboard_before.status_code == 200
    assert _new_members_card(dashboard_before.get_data(as_text=True)) == baseline + 1
    assert "new_members_count" not in app_module._cache

    crm_phone = f"{tag}-crm-new"
    lead_id = crm_queries.create_lead(
        None,
        f"{tag}-crm-new",
        crm_phone,
        f"{tag}-crm-new@example.invalid",
        "TEST",
        "local new-member test",
        user_id,
    )
    response = client.post(
        f"/crm/leads/{lead_id}/convert",
        json={
            # The member is registered this month but starts next month.
            "starting_date": next_month.isoformat(),
            "actual_starting_date": next_month.isoformat(),
            "membership_packages": "1 year",
            "membership_fees": 1,
            "gender": "Male",
            "birthdate": "1990-01-01",
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    crm_member_id = _fetchone(
        conn, "SELECT id FROM members WHERE phone = %s", (crm_phone,)
    )[0]

    expected = baseline + 2
    dashboard_after = client.get("/")
    assert dashboard_after.status_code == 200
    assert _new_members_card(dashboard_after.get_data(as_text=True)) == expected
    assert queries.get_new_members_count(today.year, today.month) == expected

    # Main-form renewal of an existing member must not change the new-member
    # count, even though it creates a renewal invoice.
    response = client.post(
        f"/edit_member/{main_member_id}",
        data={
            "edit_member_name": f"{tag}-main",
            "edit_member_national_id": "",
            "edit_member_phone": main_phone,
            "edit_member_birthdate": "1990-01-01",
            "edit_member_gender": "Male",
            "edit_starting_date": next_month.isoformat(),
            "edit_membership_packages": "1 year",
            "edit_comment": "",
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    assert queries.get_new_members_count(today.year, today.month) == expected

    # CRM reactivation of an existing expired member also creates only a
    # renewal invoice and must not be classified as a new member.
    expired_member_id = _insert_expired_member(conn, tag, today)
    reactivation_lead_id = crm_queries.create_lead(
        expired_member_id,
        f"{tag}-expired",
        f"{tag}-expired",
        None,
        "TEST",
        "local new-member test",
        user_id,
    )
    response = client.post(
        f"/crm/leads/{reactivation_lead_id}/convert",
        json={
            "starting_date": today.isoformat(),
            "membership_packages": "1 year",
            "membership_fees": 1,
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert queries.get_new_members_count(today.year, today.month) == expected

    invoice_counts = _fetchone(
        conn,
        """
        SELECT
            COUNT(*) FILTER (WHERE invoice_type = 'new_member'),
            COUNT(*) FILTER (WHERE invoice_type = 'renewal')
        FROM invoices
        WHERE member_id IN (%s, %s, %s)
        """,
        (main_member_id, crm_member_id, expired_member_id),
    )
    assert invoice_counts == (2, 2)
