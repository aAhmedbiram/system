"""Local regression coverage for the shared active-member definition.

The fixture is guarded to rival_gym_dev and removes every synthetic row it
creates.  It exercises the Flask add/edit routes so the dashboard is opened
before the second add, reproducing the stale-cache scenario that caused the
original discrepancy.
"""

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
            f"local active-count test {tag}",
        ),
    )
    member_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    return member_id


def _card_value(html, label, label_class):
    marker = f'<div class="{label_class}">{label}</div>'
    after = html.split(marker, 1)[1]
    match = re.search(r'<div class="(?:stat-item-value|stat-value)[^>]*>\s*(\d+)', after)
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

    tag = f"codex-active-{uuid.uuid4().hex[:10]}"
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
            Json({"super_admin": True, "index": True, "members_view": True, "members_edit": True}),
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


def test_active_count_is_shared_and_immediate(local_app):
    app_module, conn, tag, user_id, username = local_app
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username

    today = get_cairo_date()
    baseline = queries.get_active_members_count(today)

    def add_member(suffix, actual_start):
        phone = f"{tag}-{suffix}"
        response = client.post(
            "/add_member",
            data={
                "member_name": f"{tag}-{suffix}",
                "member_phone": phone,
                "member_birthdate": "1990-01-01",
                "choice": "Male",
                "member_actual_starting_date": actual_start.isoformat(),
                "member_starting_date": actual_start.isoformat(),
                "member_membership_packages": "1 year",
            },
        )
        assert response.status_code in (301, 302, 303, 307)
        row = _fetchone(conn, "SELECT id, end_date FROM members WHERE phone = %s", (phone,))
        assert row and row[1].startswith("2027-")
        return row[0], phone

    # One member starts in September; both end in 2027.  This is the shape of
    # the reported discrepancy, with the second member added after the first
    # dashboard render.
    first_id, first_phone = add_member("first", date(today.year, 9, 1))
    first_expected = baseline + 1
    dashboard_before = client.get("/")
    assert dashboard_before.status_code == 200
    assert _card_value(dashboard_before.get_data(as_text=True), "Total Active Members", "stat-item-label") == first_expected
    assert "total_active_members" not in app_module._cache

    all_before = client.get("/all_members")
    assert all_before.status_code == 200
    assert _card_value(all_before.get_data(as_text=True), "Active Members", "stat-label") == first_expected

    second_id, second_phone = add_member("second", today)
    both_expected = baseline + 2

    # The dashboard was already opened above.  A fresh request must not reuse
    # the old active count, and All Members must use the same helper.
    dashboard_after = client.get("/")
    all_after = client.get("/all_members")
    assert dashboard_after.status_code == 200
    assert all_after.status_code == 200
    assert _card_value(dashboard_after.get_data(as_text=True), "Total Active Members", "stat-item-label") == both_expected
    assert _card_value(all_after.get_data(as_text=True), "Active Members", "stat-label") == both_expected

    # Renewing an already-active member must not create a second active member.
    response = client.post(
        f"/edit_member/{second_id}",
        data={
            "edit_member_name": f"{tag}-second",
            "edit_member_national_id": "",
            "edit_member_phone": second_phone,
            "edit_member_birthdate": "1990-01-01",
            "edit_member_gender": "Male",
            "edit_starting_date": _next_month_start(today).isoformat(),
            "edit_membership_packages": "1 year",
            "edit_comment": "",
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    assert queries.get_active_members_count(today) == both_expected

    # A renewal of an expired member increases the count exactly once.
    expired_id = _insert_expired_member(conn, tag, today)
    assert queries.get_active_members_count(today) == both_expected
    response = client.post(
        f"/edit_member/{expired_id}",
        data={
            "edit_member_name": f"{tag}-expired",
            "edit_member_national_id": "",
            "edit_member_phone": f"{tag}-expired",
            "edit_member_birthdate": "1990-01-01",
            "edit_member_gender": "Male",
            "edit_starting_date": today.isoformat(),
            "edit_membership_packages": "1 year",
            "edit_comment": "",
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    assert queries.get_active_members_count(today) == both_expected + 1

    # Moving an end date before the Cairo business date removes that member
    # immediately from both page counts.
    cur = conn.cursor()
    cur.execute("UPDATE members SET end_date = %s WHERE id = %s", ((today - timedelta(days=1)).isoformat(), expired_id))
    conn.commit()
    cur.close()
    dashboard_expired = client.get("/")
    all_expired = client.get("/all_members")
    assert _card_value(dashboard_expired.get_data(as_text=True), "Total Active Members", "stat-item-label") == both_expected
    assert _card_value(all_expired.get_data(as_text=True), "Active Members", "stat-label") == both_expected

    # Keep references explicit so the fixture's tag-based cleanup remains
    # obvious if the test is expanded later.
    assert _fetchone(conn, "SELECT COUNT(*) FROM members WHERE id IN (%s, %s)", (first_id, second_id))[0] == 2
