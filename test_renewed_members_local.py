"""Local regression coverage for Renewed Members on rival_gym_dev."""

from datetime import datetime, timedelta
import re
import uuid

import psycopg2
import pytest
from psycopg2.extras import Json
from werkzeug.security import generate_password_hash

from system_app import queries
from system_app.func import get_cairo_date


def _month_bounds(today):
    start = datetime(today.year, today.month, 1)
    if today.month == 12:
        next_start = datetime(today.year + 1, 1, 1)
    else:
        next_start = datetime(today.year, today.month + 1, 1)
    return start, next_start


def _fetchone(conn, sql, params=()):
    conn.rollback()
    cur = conn.cursor()
    cur.execute(sql, params)
    row = cur.fetchone()
    conn.commit()
    cur.close()
    return row


def _cleanup_members(conn, tag):
    conn.rollback()
    cur = conn.cursor()
    cur.execute(
        "SELECT id FROM members WHERE phone LIKE %s OR name ILIKE %s",
        (f"{tag}%", f"%{tag}%"),
    )
    member_ids = [row[0] for row in cur.fetchall()]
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
    conn.commit()
    cur.close()


def _card_value(html, label, revenue=False):
    marker = f'<div class="stat-item-label">{label}</div>'
    after = html.split(marker, 1)[1]
    if revenue:
        match = re.search(r'<div class="stat-item-value revenue-value">\s*EGP\s*([\d,.]+)', after)
        assert match, f"Could not find revenue value for {label!r}"
        return float(match.group(1).replace(',', ''))
    match = re.search(r'<div class="stat-item-value">\s*(\d+)', after)
    assert match, f"Could not find value for {label!r}"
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

    tag = f"codex-renewed-{uuid.uuid4().hex[:10]}"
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
            Json({"super_admin": True, "index": True}),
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

    yield app_module, conn, user_id, username

    conn.rollback()
    cur = conn.cursor()
    cur.execute("DELETE FROM users WHERE id = %s", (user_id,))
    conn.commit()
    cur.close()
    conn.close()


def test_current_dashboard_uses_existing_renewal(local_app):
    app_module, conn, user_id, username = local_app
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username

    today = get_cairo_date()
    month_start, next_month_start = _month_bounds(today)
    current_values = (
        queries.get_new_members_count(today.year, today.month),
        queries.get_renewed_members_count(today.year, today.month),
        queries.get_active_members_count(today),
        queries.get_monthly_total(today.year, today.month),
    )
    assert current_values == (2, 1, 2, pytest.approx(10000.0))

    before_invoices = _fetchone(
        conn,
        """
        SELECT COUNT(*), COALESCE(SUM(amount), 0)
        FROM invoices
        WHERE invoice_time >= %s AND invoice_time < %s
        """,
        (month_start, next_month_start),
    )

    # Simulate the stale value that existed before the fix.  The new helper is
    # deliberately uncached, so this must still render the real value 1.
    app_module._cache.clear()
    app_module._cache_timeout.clear()
    app_module._cache["updated_members_count"] = 0
    dashboard = client.get("/home")
    assert dashboard.status_code == 200
    html = dashboard.get_data(as_text=True)
    assert _card_value(html, "New Members This Month") == 2
    assert _card_value(html, "Renewed Members") == 1
    assert _card_value(html, "Total Active Members") == 2
    assert _card_value(html, "Revenue This Month", revenue=True) == pytest.approx(10000.0)

    after_invoices = _fetchone(
        conn,
        """
        SELECT COUNT(*), COALESCE(SUM(amount), 0)
        FROM invoices
        WHERE invoice_time >= %s AND invoice_time < %s
        """,
        (month_start, next_month_start),
    )
    assert after_invoices == before_invoices


def test_renewed_count_deduplicates_sources_and_excludes_new_registration(local_app):
    _app_module, conn, _user_id, _username = local_app
    tag = f"codex-renewed-data-{uuid.uuid4().hex[:10]}"
    today = get_cairo_date()
    month_start, _next_month_start_value = _month_bounds(today)
    operation_time = month_start + timedelta(days=1, hours=12)
    previous_time = month_start - timedelta(days=1)
    baseline = queries.get_renewed_members_count(today.year, today.month)

    def insert_member(suffix):
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO members (
                name, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees,
                membership_status, invitations, comment, national_id
            ) VALUES (%s, %s, 30, 'Male', '1990-01-01', %s, %s, %s,
                      '1 year', 3000, 'VAL', 0, %s, NULL)
            RETURNING id
            """,
            (
                f"{tag}-{suffix}",
                f"{tag}-{suffix}",
                previous_time.date().isoformat(),
                previous_time.date().isoformat(),
                (today + timedelta(days=300)).isoformat(),
                f"local renewed-count test {tag}",
            ),
        )
        member_id = cur.fetchone()[0]
        conn.commit()
        cur.close()
        return member_id

    def insert_invoice(member_id, invoice_type, invoice_time, suffix):
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO invoices (
                invoice_number, member_id, member_name, invoice_type,
                package_name, amount, invoice_date, invoice_time, created_by, notes
            ) VALUES (%s, %s, %s, %s, '1 year', 3500, %s, %s, 'codex', 'test')
            """,
            (
                f"{tag}-{invoice_type}-{suffix}-{member_id}",
                member_id,
                f"{tag}-{member_id}",
                invoice_type,
                invoice_time.date(),
                invoice_time,
            ),
        )
        conn.commit()
        cur.close()

    def insert_renewal_log(member_id, renewal_time):
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO renewal_logs (
                member_id, package_name, renewal_date, renewal_time, fees, edited_by
            ) VALUES (%s, '1 year', %s, %s, 3500, 'codex')
            """,
            (member_id, renewal_time.date(), renewal_time),
        )
        conn.commit()
        cur.close()

    def insert_starting_date_log(member_id, edit_time):
        cur = conn.cursor()
        cur.execute(
            """
            INSERT INTO member_logs (
                member_id, member_name, field_name, old_value, new_value,
                edited_by, edit_time
            ) VALUES (%s, %s, 'starting_date', 'old', 'new', 'codex', %s)
            """,
            (member_id, f"{tag}-{member_id}", edit_time),
        )
        conn.commit()
        cur.close()

    try:
        # Renewal invoice + two renewal logs + two starting-date logs: one
        # member despite five matching records.
        renewal_member = insert_member("invoice-and-log")
        insert_invoice(renewal_member, "new_member", previous_time, "old")
        insert_invoice(renewal_member, "renewal", operation_time, "one")
        insert_invoice(renewal_member, "renewal", operation_time + timedelta(minutes=1), "two")
        insert_renewal_log(renewal_member, operation_time)
        insert_renewal_log(renewal_member, operation_time + timedelta(minutes=1))
        insert_starting_date_log(renewal_member, operation_time)
        insert_starting_date_log(renewal_member, operation_time + timedelta(minutes=1))

        # An old member with only a starting-date change is also a renewal event.
        log_only_member = insert_member("log-only")
        insert_invoice(log_only_member, "new_member", previous_time, "old")
        insert_starting_date_log(log_only_member, operation_time)

        # A first registration this month with an incidental starting-date log
        # must remain a New Member, not a Renewed Member.
        new_member = insert_member("new-this-month")
        insert_invoice(new_member, "new_member", operation_time, "new")
        insert_starting_date_log(new_member, operation_time)

        assert queries.get_renewed_members_count(today.year, today.month) == baseline + 2
    finally:
        _cleanup_members(conn, tag)
