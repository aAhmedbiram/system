"""Local integration coverage for subscription revenue and package pricing.

This test is intentionally guarded to run only against rival_gym_dev.  Every
row it creates is tagged with a unique synthetic phone/name and is removed in
the fixture finalizer.
"""

from datetime import date, datetime, timedelta
import uuid

import psycopg2
import pytest
from psycopg2.extras import Json
from werkzeug.security import generate_password_hash

from system_app import queries
from system_app.func import (
    MEMBERSHIP_PACKAGE_14_MONTHS_2900,
    MEMBERSHIP_PACKAGE_14_MONTHS_3500,
    calculate_end_date,
    get_cairo_date,
    get_cairo_now,
    membership_duration_months,
    membership_fees,
    resolve_membership_fees,
)


def _next_month_start(today):
    if today.month == 12:
        return date(today.year + 1, 1, 1)
    return date(today.year, today.month + 1, 1)


def _month_bounds(today):
    start = datetime(today.year, today.month, 1)
    next_start = datetime(_next_month_start(today).year, _next_month_start(today).month, 1)
    return start, next_start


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


def _insert_member(conn, tag, suffix, package, fee, starting_date, end_date, status="EX"):
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO members (
            name, phone, age, gender, birthdate, actual_starting_date,
            starting_date, end_date, membership_packages, membership_fees,
            membership_status, invitations, comment, national_id
        ) VALUES (%s, %s, 30, 'Male', '1990-01-01', %s, %s, %s, %s, %s, %s, 0, %s, NULL)
        RETURNING id
        """,
        (
            f"{tag}-{suffix}",
            f"{tag}-{suffix}",
            starting_date.isoformat(),
            starting_date.isoformat(),
            end_date,
            package,
            fee,
            status,
            f"local test {tag}",
        ),
    )
    member_id = cur.fetchone()[0]
    conn.commit()
    cur.close()
    return member_id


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

    tag = f"codex-{uuid.uuid4().hex[:10]}"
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
            Json({"super_admin": True, "crm_convert": True, "index": True}),
        ),
    )
    user_id = cur.fetchone()[0]
    conn.commit()
    cur.close()

    # Importing the Flask app is intentional only inside this local integration
    # test; it is not used by the read-only source/schema audit.
    import importlib

    app_module = importlib.import_module("system_app.app")
    app_module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)
    app_module._cache.clear()
    app_module._cache_timeout.clear()

    yield app_module, conn, tag, user_id, username

    _cleanup(conn, tag, user_id)
    conn.close()


def test_revenue_packages_and_all_subscription_paths(local_app):
    app_module, conn, tag, user_id, username = local_app
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = user_id
        session["username"] = username

    today = get_cairo_date()
    next_start = _next_month_start(today)
    month_start, next_month = _month_bounds(today)

    assert get_cairo_now().date() == today
    assert membership_duration_months(MEMBERSHIP_PACKAGE_14_MONTHS_2900) == 14
    assert membership_duration_months(MEMBERSHIP_PACKAGE_14_MONTHS_3500) == 14
    assert membership_fees(MEMBERSHIP_PACKAGE_14_MONTHS_2900) == 2900.0
    assert membership_fees(MEMBERSHIP_PACKAGE_14_MONTHS_3500) == 3500.0
    assert resolve_membership_fees(MEMBERSHIP_PACKAGE_14_MONTHS_2900, 1) == 2900.0
    assert resolve_membership_fees(MEMBERSHIP_PACKAGE_14_MONTHS_3500, 1) == 3500.0
    assert membership_duration_months("2 years") == 24

    revenue_before = queries.get_monthly_total(today.year, today.month)

    # Main form: new member with the 2,900 EGP 14-month choice.
    app_module._cache["revenue_this_month"] = -1
    main_phone = f"{tag}-main"
    response = client.post(
        "/add_member",
        data={
            "member_name": f"{tag}-main",
            "member_phone": main_phone,
            "member_birthdate": "1990-01-01",
            "choice": "Male",
            "member_actual_starting_date": today.isoformat(),
            "member_starting_date": today.isoformat(),
            "member_membership_packages": MEMBERSHIP_PACKAGE_14_MONTHS_2900,
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    assert "revenue_this_month" not in app_module._cache

    main_member = _fetchone(
        conn,
        "SELECT id, end_date, membership_packages, membership_fees FROM members WHERE phone = %s",
        (main_phone,),
    )
    assert main_member[2] == MEMBERSHIP_PACKAGE_14_MONTHS_2900
    assert float(main_member[3]) == 2900.0
    assert main_member[1] == calculate_end_date(today.isoformat(), "14")
    main_invoice = _fetchone(
        conn,
        """
        SELECT invoice_type, package_name, amount, invoice_time
        FROM invoices WHERE member_id = %s ORDER BY id DESC LIMIT 1
        """,
        (main_member[0],),
    )
    assert main_invoice[0] == "new_member"
    assert main_invoice[1] == MEMBERSHIP_PACKAGE_14_MONTHS_2900
    assert float(main_invoice[2]) == 2900.0
    assert month_start <= main_invoice[3] < next_month
    revenue_after_main = queries.get_monthly_total(today.year, today.month)
    assert revenue_after_main == pytest.approx(revenue_before + 2900.0)

    # Main form renewal: operation is this month, but the new membership starts
    # on the first day of next month.  Invoice and renewal log must agree.
    app_module._cache["revenue_this_month"] = -1
    response = client.post(
        f"/edit_member/{main_member[0]}",
        data={
            "edit_member_name": f"{tag}-main",
            "edit_member_national_id": "",
            "edit_member_phone": main_phone,
            "edit_member_birthdate": "1990-01-01",
            "edit_member_gender": "Male",
            "edit_starting_date": next_start.isoformat(),
            "edit_membership_packages": MEMBERSHIP_PACKAGE_14_MONTHS_3500,
            "edit_comment": "",
        },
    )
    assert response.status_code in (301, 302, 303, 307)
    assert "revenue_this_month" not in app_module._cache
    renewal_invoice = _fetchone(
        conn,
        """
        SELECT amount, invoice_time FROM invoices
        WHERE member_id = %s AND invoice_type = 'renewal'
        ORDER BY id DESC LIMIT 1
        """,
        (main_member[0],),
    )
    renewal_log = _fetchone(
        conn,
        """
        SELECT package_name, renewal_date, renewal_time, fees FROM renewal_logs
        WHERE member_id = %s ORDER BY id DESC LIMIT 1
        """,
        (main_member[0],),
    )
    updated_main = _fetchone(
        conn,
        "SELECT end_date, membership_packages, membership_fees FROM members WHERE id = %s",
        (main_member[0],),
    )
    assert float(renewal_invoice[0]) == 3500.0
    assert month_start <= renewal_invoice[1] < next_month
    assert renewal_log[0] == MEMBERSHIP_PACKAGE_14_MONTHS_3500
    assert renewal_log[1].isoformat() == next_start.isoformat()
    assert month_start <= renewal_log[2] < next_month
    assert float(renewal_log[3]) == 3500.0
    assert updated_main[1] == MEMBERSHIP_PACKAGE_14_MONTHS_3500
    assert float(updated_main[2]) == 3500.0
    assert updated_main[0] == calculate_end_date(next_start.isoformat(), "14")
    revenue_after_main_renewal = queries.get_monthly_total(today.year, today.month)
    assert revenue_after_main_renewal == pytest.approx(revenue_after_main + 3500.0)

    # CRM new-prospect conversion: manual fee is deliberately wrong, but the
    # server keeps the canonical 2,900 EGP package fee.
    from system_app.crm import queries as crm_queries

    crm_new_phone = f"{tag}-crm-new"
    crm_new_lead_id = crm_queries.create_lead(
        None,
        f"{tag}-crm-new",
        crm_new_phone,
        f"{tag}-crm-new@example.invalid",
        "TEST",
        "local test",
        user_id,
    )
    app_module._cache["revenue_this_month"] = -1
    response = client.post(
        f"/crm/leads/{crm_new_lead_id}/convert",
        json={
            "starting_date": next_start.isoformat(),
            "actual_starting_date": next_start.isoformat(),
            "membership_packages": MEMBERSHIP_PACKAGE_14_MONTHS_2900,
            "membership_fees": 1,
            "gender": "Male",
            "birthdate": "1990-01-01",
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert "revenue_this_month" not in app_module._cache
    crm_new_member = _fetchone(
        conn,
        "SELECT id, end_date, membership_fees FROM members WHERE phone = %s",
        (crm_new_phone,),
    )
    crm_new_invoice = _fetchone(
        conn,
        "SELECT invoice_type, amount, invoice_time FROM invoices WHERE member_id = %s",
        (crm_new_member[0],),
    )
    assert crm_new_member[1] == calculate_end_date(next_start.isoformat(), "14")
    assert float(crm_new_member[2]) == 2900.0
    assert crm_new_invoice[0] == "new_member"
    assert float(crm_new_invoice[1]) == 2900.0
    assert month_start <= crm_new_invoice[2] < next_month
    revenue_after_crm_new = queries.get_monthly_total(today.year, today.month)
    assert revenue_after_crm_new == pytest.approx(revenue_after_main_renewal + 2900.0)

    # CRM existing-member reactivation/renewal: again send a conflicting manual
    # fee and verify member, invoice, and renewal log all use 3,500 EGP.
    old_end = today - timedelta(days=1)
    reactivate_member_id = _insert_member(
        conn,
        tag,
        "crm-reactivation",
        "1 Month",
        600,
        today - timedelta(days=30),
        old_end.isoformat(),
    )
    crm_reactivation_lead_id = crm_queries.create_lead(
        reactivate_member_id,
        f"{tag}-crm-reactivation",
        f"{tag}-crm-reactivation",
        None,
        "TEST",
        "local test",
        user_id,
    )
    app_module._cache["revenue_this_month"] = -1
    response = client.post(
        f"/crm/leads/{crm_reactivation_lead_id}/convert",
        json={
            "starting_date": next_start.isoformat(),
            "membership_packages": MEMBERSHIP_PACKAGE_14_MONTHS_3500,
            "membership_fees": 1,
        },
    )
    assert response.status_code == 200, response.get_data(as_text=True)
    assert "revenue_this_month" not in app_module._cache
    react_member = _fetchone(
        conn,
        "SELECT end_date, membership_packages, membership_fees FROM members WHERE id = %s",
        (reactivate_member_id,),
    )
    react_invoice = _fetchone(
        conn,
        "SELECT invoice_type, amount, invoice_time FROM invoices WHERE member_id = %s",
        (reactivate_member_id,),
    )
    react_log = _fetchone(
        conn,
        "SELECT package_name, fees, renewal_time FROM renewal_logs WHERE member_id = %s",
        (reactivate_member_id,),
    )
    assert react_member[0] == calculate_end_date(next_start.isoformat(), "14")
    assert react_member[1] == MEMBERSHIP_PACKAGE_14_MONTHS_3500
    assert float(react_member[2]) == 3500.0
    assert react_invoice[0] == "renewal"
    assert float(react_invoice[1]) == 3500.0
    assert month_start <= react_invoice[2] < next_month
    assert react_log[0] == MEMBERSHIP_PACKAGE_14_MONTHS_3500
    assert float(react_log[1]) == 3500.0
    assert month_start <= react_log[2] < next_month
    revenue_after_reactivation = queries.get_monthly_total(today.year, today.month)
    assert revenue_after_reactivation == pytest.approx(revenue_after_crm_new + 3500.0)

    # The revenue query must count the renewal invoice once, not invoice + log.
    cur = conn.cursor()
    cur.execute(
        """
        SELECT COALESCE(SUM(amount), 0), COUNT(*)
        FROM invoices
        WHERE member_id = %s AND invoice_type = 'renewal'
          AND invoice_time >= %s AND invoice_time < %s
        """,
        (main_member[0], month_start, next_month),
    )
    invoice_sum, invoice_count = cur.fetchone()
    cur.close()
    assert invoice_count == 1
    assert float(invoice_sum) == 3500.0

    # Legacy 2-year rows remain readable and retain their 24-month date logic.
    old_member_id = _insert_member(
        conn,
        tag,
        "legacy-two-years",
        "2 years",
        6000,
        today,
        calculate_end_date(today.isoformat(), "24"),
        status="VAL",
    )
    legacy_response = client.get(f"/edit_member/{old_member_id}")
    assert legacy_response.status_code == 200
    assert b"2 years" in legacy_response.data

    # Dashboard card is rendered in EGP and gets the invoice-backed total.
    app_module._cache.clear()
    app_module._cache_timeout.clear()
    dashboard_response = client.get("/")
    assert dashboard_response.status_code == 200
    dashboard_html = dashboard_response.get_data(as_text=True)
    revenue_card_start = dashboard_html.index("Revenue This Month")
    revenue_card = dashboard_html[revenue_card_start:revenue_card_start + 700]
    assert "EGP" in revenue_card
    assert "$" not in revenue_card

    assert revenue_after_reactivation == pytest.approx(revenue_before + 12800.0)
