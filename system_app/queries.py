# queries.py - Final guaranteed version on Railway
try:
    from . import env_loader
except ImportError:
    import env_loader
import os
import psycopg2
from psycopg2.extras import RealDictCursor
from psycopg2 import IntegrityError, OperationalError, InterfaceError
from psycopg2 import pool
from datetime import date, datetime
from .func import get_cairo_date, get_cairo_now
import threading

# === Read DATABASE_URL ===
DATABASE_URL = os.getenv("DATABASE_URL") or os.getenv("PGURL")

def get_database_url():
    """Get DATABASE_URL and raise error if not found"""
    if not DATABASE_URL:
        raise Exception("DATABASE_URL not found. Make sure it's set in environment variables.")
    return DATABASE_URL

# === Connection Pool for Performance ===
# Create a connection pool to reuse connections instead of creating new ones
_connection_pool = None
_pool_lock = threading.Lock()

_CONNECTION_OPTIONS = {
    'connect_timeout': 10,
    'keepalives': 1,
    'keepalives_idle': 30,
    'keepalives_interval': 10,
    'keepalives_count': 5,
}

def get_connection_pool():
    """Get or create database connection pool"""
    global _connection_pool
    if _connection_pool is None:
        with _pool_lock:
            if _connection_pool is None:
                try:
                    db_url = get_database_url()
                    _connection_pool = psycopg2.pool.ThreadedConnectionPool(
                        minconn=1,
                        maxconn=20,  # Maximum 20 connections in pool
                        dsn=db_url,
                        **_CONNECTION_OPTIONS,
                    )
                    print("Database connection pool created successfully")
                except Exception as e:
                    print(f"Error creating connection pool: {e}")
                    _connection_pool = None
    return _connection_pool

# === Create tables (once on startup) ===
def create_table():
    db_url = get_database_url()
    conn = psycopg2.connect(db_url)
    cr = conn.cursor()
    try:
        cr.execute('''
            CREATE TABLE IF NOT EXISTS members (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT UNIQUE,
                phone TEXT,
                age INTEGER,
                gender TEXT,
                birthdate TEXT,
                actual_starting_date TEXT,
                starting_date TEXT,
                end_date TEXT,
                membership_packages TEXT,
                membership_fees REAL,
                membership_status TEXT,
                invitations INTEGER DEFAULT 0,
                comment TEXT,
                national_id TEXT UNIQUE
            )
        ''')

        # Add national_id column if it doesn't exist (for existing databases)
        try:
            cr.execute('ALTER TABLE members ADD COLUMN IF NOT EXISTS national_id TEXT')
            # Create unique index for national_id but allow multiple NULLs
            cr.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_members_national_id_unique ON members(national_id) WHERE national_id IS NOT NULL AND national_id != \'\'')
        except:
            pass

        # Add invitations column if it doesn't exist (for existing databases)
        try:
            cr.execute('ALTER TABLE members ADD COLUMN IF NOT EXISTS invitations INTEGER DEFAULT 0')
        except:
            pass

        # Add comment column if it doesn't exist (for existing databases)
        try:
            cr.execute('ALTER TABLE members ADD COLUMN IF NOT EXISTS comment TEXT')
        except:
            pass

        # Add freeze_used column if it doesn't exist (for existing databases)
        try:
            cr.execute('ALTER TABLE members ADD COLUMN IF NOT EXISTS freeze_used BOOLEAN DEFAULT FALSE')
        except:
            pass

        cr.execute('''
            CREATE TABLE IF NOT EXISTS attendance (
                num SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                name TEXT,
                end_date TEXT,
                membership_status TEXT,
                attendance_time TEXT,
                attendance_date TEXT,
                day TEXT
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                email TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                email_verified BOOLEAN DEFAULT FALSE,
                verification_token TEXT,
                token_expires TIMESTAMP,
                is_approved BOOLEAN DEFAULT FALSE,
                permissions JSONB
            )
        ''')

        # Add email verification columns to users table if they don't exist
        try:
            cr.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified BOOLEAN DEFAULT FALSE')
        except:
            pass
        try:
            cr.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS verification_token TEXT')
        except:
            pass
        try:
            cr.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS token_expires TIMESTAMP')
        except:
            pass

        # Add authorization columns for existing databases
        try:
            cr.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS is_approved BOOLEAN DEFAULT FALSE')
        except:
            pass
        try:
            cr.execute('ALTER TABLE users ADD COLUMN IF NOT EXISTS permissions JSONB')
        except:
            pass

        cr.execute('''
            CREATE TABLE IF NOT EXISTS attendance_backup (
                id SERIAL PRIMARY KEY,
                member_id INTEGER,
                name TEXT,
                end_date TEXT,
                membership_status TEXT,
                attendance_time TEXT,
                attendance_date TEXT,
                day TEXT
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS attendance_backup_runs (
                id SERIAL PRIMARY KEY,
                run_date DATE UNIQUE NOT NULL,
                executed_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                status TEXT NOT NULL,
                rows_moved INTEGER DEFAULT 0,
                rows_deleted INTEGER DEFAULT 0,
                error_message TEXT
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS member_logs (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                member_name TEXT,
                field_name TEXT NOT NULL,
                old_value TEXT,
                new_value TEXT,
                edited_by TEXT,
                edit_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create action_logs table for undo functionality
        cr.execute('''
            CREATE TABLE IF NOT EXISTS action_logs (
                id SERIAL PRIMARY KEY,
                action_type TEXT NOT NULL,
                member_id INTEGER,
                member_name TEXT,
                action_data JSONB,
                performed_by TEXT,
                action_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                undone BOOLEAN DEFAULT FALSE,
                undo_time TIMESTAMP
            )
        ''')

        # Add undone column if it doesn't exist (for existing databases)
        try:
            cr.execute('ALTER TABLE action_logs ADD COLUMN IF NOT EXISTS undone BOOLEAN DEFAULT FALSE')
        except:
            pass
        try:
            cr.execute('ALTER TABLE action_logs ADD COLUMN IF NOT EXISTS undo_time TIMESTAMP')
        except:
            pass

        cr.execute('''
            CREATE TABLE IF NOT EXISTS invitations (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                member_name TEXT NOT NULL,
                friend_name TEXT NOT NULL,
                friend_phone TEXT,
                friend_email TEXT,
                used_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                used_by TEXT
            )
        ''')

        # Create supplements/products table
        cr.execute('''
            CREATE TABLE IF NOT EXISTS supplements (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                category TEXT,
                subcategory TEXT,
                price REAL DEFAULT 0,
                cost REAL DEFAULT 0,
                stock_quantity INTEGER DEFAULT 0,
                unit TEXT DEFAULT 'piece',
                description TEXT,
                supplier TEXT,
                barcode TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create supplement sales table
        cr.execute('''
            CREATE TABLE IF NOT EXISTS supplement_sales (
                id SERIAL PRIMARY KEY,
                supplement_id INTEGER REFERENCES supplements(id) ON DELETE CASCADE,
                supplement_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                total_price REAL NOT NULL,
                sale_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                sold_by TEXT,
                customer_name TEXT,
                payment_method TEXT DEFAULT 'cash'
            )
        ''')

        # Create staff table
        cr.execute('''
            CREATE TABLE IF NOT EXISTS staff (
                id SERIAL PRIMARY KEY,
                name TEXT NOT NULL,
                role TEXT NOT NULL,
                phone TEXT,
                email TEXT,
                hire_date DATE,
                status TEXT DEFAULT 'active',
                notes TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create staff purchases table
        cr.execute('''
            CREATE TABLE IF NOT EXISTS staff_purchases (
                id SERIAL PRIMARY KEY,
                staff_id INTEGER REFERENCES staff(id) ON DELETE CASCADE,
                staff_name TEXT NOT NULL,
                supplement_id INTEGER REFERENCES supplements(id) ON DELETE SET NULL,
                supplement_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL NOT NULL,
                total_price REAL NOT NULL,
                purchase_date TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                notes TEXT,
                recorded_by TEXT
            )
        ''')

        # Create renewal_logs table to track membership renewals
        cr.execute('''
            CREATE TABLE IF NOT EXISTS renewal_logs (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                package_name TEXT NOT NULL,
                renewal_date DATE NOT NULL,
                renewal_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                fees REAL NOT NULL,
                edited_by TEXT
            )
        ''')

        # Create invoices table
        cr.execute('''
            CREATE TABLE IF NOT EXISTS invoices (
                id SERIAL PRIMARY KEY,
                invoice_number TEXT UNIQUE NOT NULL,
                member_id INTEGER REFERENCES members(id) ON DELETE SET NULL,
                member_name TEXT NOT NULL,
                invoice_type TEXT NOT NULL,
                package_name TEXT,
                amount REAL NOT NULL,
                invoice_date DATE NOT NULL,
                invoice_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                created_by TEXT,
                notes TEXT
            )
        ''')

        # Create training_templates table (نظام خطط تدريب جاهزة)
        cr.execute('''
            CREATE TABLE IF NOT EXISTS training_templates (
                id SERIAL PRIMARY KEY,
                template_name TEXT NOT NULL,
                category TEXT NOT NULL,
                description TEXT,
                exercises TEXT NOT NULL,
                created_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create member_training_plans table (الخطط المخصصة للأعضاء)
        cr.execute('''
            CREATE TABLE IF NOT EXISTS member_training_plans (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                template_id INTEGER REFERENCES training_templates(id) ON DELETE SET NULL,
                plan_name TEXT NOT NULL,
                exercises TEXT NOT NULL,
                start_date DATE,
                end_date DATE,
                status TEXT DEFAULT 'active',
                assigned_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create pending_member_edits table for approval system
        cr.execute('''
            CREATE TABLE IF NOT EXISTS pending_member_edits (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                requested_by TEXT NOT NULL,
                old_data JSONB NOT NULL,
                new_data JSONB NOT NULL,
                status TEXT DEFAULT 'pending',
                approved_by TEXT,
                approved_at TIMESTAMP,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # Create progress_tracking table (نظام متابعة التقدم)
        cr.execute('''
            CREATE TABLE IF NOT EXISTS progress_tracking (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id) ON DELETE CASCADE,
                tracking_date DATE NOT NULL,
                weight REAL,
                body_fat REAL,
                muscle_mass REAL,
                measurements JSONB,
                photos TEXT[],
                notes TEXT,
                tracked_by TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        ''')

        # --- CRM MODULE TABLES (Phase 1A) ---
        cr.execute('''
            CREATE TABLE IF NOT EXISTS crm_campaigns (
                id SERIAL PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                description TEXT NULL,
                created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
                is_active BOOLEAN NOT NULL DEFAULT TRUE
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS crm_leads (
                id SERIAL PRIMARY KEY,
                member_id INTEGER NULL REFERENCES members(id) ON DELETE SET NULL,
                name VARCHAR(255) NOT NULL,
                phone VARCHAR(50) NOT NULL,
                email VARCHAR(255) NULL,
                source VARCHAR(50) NOT NULL,
                stage VARCHAR(50) NOT NULL DEFAULT 'NEW',
                assigned_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                assigned_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                assigned_at TIMESTAMP WITH TIME ZONE NULL,
                campaign_id INTEGER NULL REFERENCES crm_campaigns(id) ON DELETE SET NULL,
                next_follow_up_at TIMESTAMP WITH TIME ZONE NULL,
                lost_reason VARCHAR(100) NULL,
                notes TEXT NULL,
                created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
                converted_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                converted_at TIMESTAMP WITH TIME ZONE NULL,
                is_archived BOOLEAN NOT NULL DEFAULT FALSE,
                CONSTRAINT chk_crm_leads_stage CHECK (stage IN ('NEW', 'CONTACTED', 'FOLLOW_UP', 'INTERESTED', 'TRIAL', 'WON', 'LOST'))
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS crm_activities (
                id SERIAL PRIMARY KEY,
                lead_id INTEGER NOT NULL REFERENCES crm_leads(id) ON DELETE RESTRICT,
                user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                user_username_snapshot VARCHAR(255) NULL,
                activity_type VARCHAR(50) NOT NULL,
                note TEXT NULL,
                result TEXT NULL,
                old_stage VARCHAR(50) NULL,
                new_stage VARCHAR(50) NULL,
                old_assigned_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                new_assigned_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                follow_up_at TIMESTAMP WITH TIME ZONE NULL,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
                CONSTRAINT chk_crm_activities_type CHECK (activity_type IN ('CALL', 'WHATSAPP', 'VISIT', 'NOTE', 'FOLLOW_UP', 'STAGE_CHANGE', 'ASSIGNED', 'REASSIGNED', 'CONVERTED', 'REACTIVATED', 'LOST', 'REOPENED'))
            )
        ''')

        cr.execute('''
            CREATE TABLE IF NOT EXISTS crm_bulk_lead_operations (
                id SERIAL PRIMARY KEY,
                token VARCHAR(128) NOT NULL UNIQUE,
                created_by_user_id INTEGER NULL REFERENCES users(id) ON DELETE SET NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'PREVIEW',
                snapshot JSONB NOT NULL,
                created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
                started_at TIMESTAMP WITH TIME ZONE NULL,
                completed_at TIMESTAMP WITH TIME ZONE NULL,
                CONSTRAINT chk_crm_bulk_lead_operations_status CHECK (status IN ('PREVIEW', 'EXECUTING', 'COMPLETED', 'FAILED'))
            )
        ''')

        # Create indexes for better query performance
        try:
            # Indexes for members table (frequently queried columns)
            cr.execute('CREATE INDEX IF NOT EXISTS idx_members_name ON members(name)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_members_phone ON members(phone)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_members_email ON members(email)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_members_id ON members(id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_invoices_invoice_time ON invoices(invoice_time)')

            # Indexes for CRM module (Phase 1A)
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_member_id ON crm_leads(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_assigned_user ON crm_leads(assigned_user_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_stage ON crm_leads(stage)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_next_follow_up ON crm_leads(next_follow_up_at)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_campaign ON crm_leads(campaign_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_leads_created_at ON crm_leads(created_at)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_activities_lead_id ON crm_activities(lead_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_activities_created_at ON crm_activities(created_at)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_activities_user_id ON crm_activities(user_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_bulk_lead_operations_created_by ON crm_bulk_lead_operations(created_by_user_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_bulk_lead_operations_status ON crm_bulk_lead_operations(status)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_crm_bulk_lead_operations_expires_at ON crm_bulk_lead_operations(expires_at)')
            cr.execute('''
                CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_active_member_lead
                ON crm_leads(member_id)
                WHERE member_id IS NOT NULL
                  AND stage IN ('NEW', 'CONTACTED', 'FOLLOW_UP', 'INTERESTED', 'TRIAL')
                  AND is_archived = FALSE
            ''')

            # Indexes for training templates and plans
            cr.execute('CREATE INDEX IF NOT EXISTS idx_training_templates_category ON training_templates(category)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_member_training_plans_member_id ON member_training_plans(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_member_training_plans_template_id ON member_training_plans(template_id)')

            # Indexes for pending member edits
            cr.execute('CREATE INDEX IF NOT EXISTS idx_pending_edits_status ON pending_member_edits(status)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_pending_edits_member_id ON pending_member_edits(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_pending_edits_requested_by ON pending_member_edits(requested_by)')

            # Indexes for progress tracking
            cr.execute('CREATE INDEX IF NOT EXISTS idx_progress_tracking_member_id ON progress_tracking(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_progress_tracking_date ON progress_tracking(tracking_date)')

            # Indexes for attendance table
            cr.execute('CREATE INDEX IF NOT EXISTS idx_attendance_member_id ON attendance(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_attendance_date ON attendance(attendance_date)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_attendance_num ON attendance(num)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_attendance_member_date ON attendance(member_id, attendance_date)')

            # Indexes for member_logs table
            cr.execute('CREATE INDEX IF NOT EXISTS idx_member_logs_member_id ON member_logs(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_member_logs_edit_time ON member_logs(edit_time)')

            # Indexes for invitations table
            cr.execute('CREATE INDEX IF NOT EXISTS idx_invitations_member_id ON invitations(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_invitations_used_date ON invitations(used_date)')

            # Indexes for action_logs table
            cr.execute('CREATE INDEX IF NOT EXISTS idx_action_logs_member_id ON action_logs(member_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_action_logs_action_time ON action_logs(action_time)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_action_logs_undone ON action_logs(undone)')

            # Indexes for supplements tables
            cr.execute('CREATE INDEX IF NOT EXISTS idx_supplements_name ON supplements(name)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_supplements_category ON supplements(category)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_supplement_sales_date ON supplement_sales(sale_date)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_supplement_sales_supplement_id ON supplement_sales(supplement_id)')

            # Indexes for staff tables
            cr.execute('CREATE INDEX IF NOT EXISTS idx_staff_role ON staff(role)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_staff_status ON staff(status)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_staff_purchases_staff_id ON staff_purchases(staff_id)')
            cr.execute('CREATE INDEX IF NOT EXISTS idx_staff_purchases_date ON staff_purchases(purchase_date)')

            conn.commit()
            print("PostgreSQL tables and indexes created successfully!")
        except Exception as e:
            print(f"Error creating indexes: {e}")
            # Don't fail if indexes already exist
            conn.rollback()

        conn.commit()
        print("PostgreSQL tables created successfully!")
    except Exception as e:
        print(f"Error creating tables: {e}")
        conn.rollback()
    finally:
        cr.close()
        conn.close()


# === Execute queries - Using connection pool for better performance ===
def query_db(query, args=(), one=False, commit=False):
    """Execute a query with safe pool recovery and one safe SELECT retry."""
    query_upper = query.lstrip().upper()
    retryable_select = query_upper.startswith('SELECT') and not commit
    attempts = 2 if retryable_select else 1

    for attempt in range(attempts):
        connection_pool = get_connection_pool()
        conn = None
        cursor = None
        pooled_connection = False
        broken_connection = False

        # A pool checkout and a direct fallback have different ownership rules.
        try:
            if connection_pool is not None:
                try:
                    conn = connection_pool.getconn()
                    pooled_connection = True
                except Exception:
                    conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)
            else:
                conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)
        except (OperationalError, InterfaceError):
            if retryable_select and attempt == 0:
                continue
            raise

        try:
            cursor = conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute(query, args)

            if commit:
                conn.commit()

            if query_upper.startswith('SELECT') or 'RETURNING' in query_upper:
                rows = cursor.fetchall()
                return (rows[0] if rows else None) if one else rows
            return None if one else []

        except IntegrityError:
            try:
                conn.rollback()
            except Exception:
                pass
            raise ValueError("Duplicate entry (email or username already exists)")

        except (OperationalError, InterfaceError):
            broken_connection = True
            try:
                conn.rollback()
            except Exception:
                pass
            if retryable_select and attempt == 0:
                continue
            raise

        except Exception:
            try:
                conn.rollback()
            except Exception:
                pass
            raise

        finally:
            if cursor:
                try:
                    cursor.close()
                except Exception:
                    pass
            if conn:
                if pooled_connection:
                    try:
                        if broken_connection:
                            connection_pool.putconn(conn, close=True)
                        else:
                            connection_pool.putconn(conn)
                    except Exception:
                        # A failed return must not hide the query result/error.
                        try:
                            if not broken_connection:
                                conn.close()
                        except Exception:
                            pass
                else:
                    try:
                        conn.close()
                    except Exception:
                        pass


# === Shared membership statistics ===
def get_active_members_count(as_of_date=None):
    """Count memberships active on the Cairo business date.

    ``members.end_date`` is legacy text, so the same validation and date
    extraction must be used by every page that presents the active-member
    count.  The caller may provide a date for deterministic tests; otherwise
    the business date is taken from Africa/Cairo.
    """
    business_date = as_of_date or get_cairo_date()
    result = query_db(
        """
        SELECT COUNT(*) AS count
        FROM members
        WHERE end_date IS NOT NULL
          AND end_date <> ''
          AND LENGTH(TRIM(end_date)) >= 10
          AND SUBSTRING(TRIM(end_date), 1, 10) ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
          AND CAST(SUBSTRING(TRIM(end_date), 1, 10) AS DATE) >= %s
        """,
        (business_date,),
        one=True,
    )
    return int(result['count']) if result else 0


def get_new_members_count(year=None, month=None):
    """Count members first registered during a Cairo calendar month.

    The members table has no creation timestamp.  Both supported creation
    paths write a ``new_member`` invoice with ``invoice_time`` at registration,
    so the earliest such timestamp per member is the authoritative fallback.
    Renewal/reactivation invoices are intentionally excluded, and grouping by
    member_id ensures a member is counted once even if bad historical data has
    more than one new-member invoice.
    """
    if not year or not month:
        business_date = get_cairo_date()
        year = business_date.year
        month = business_date.month

    month_start = datetime(int(year), int(month), 1)
    if int(month) == 12:
        next_month_start = datetime(int(year) + 1, 1, 1)
    else:
        next_month_start = datetime(int(year), int(month) + 1, 1)

    result = query_db(
        """
        SELECT COUNT(*) AS count
        FROM (
            SELECT member_id, MIN(invoice_time) AS first_new_member_time
            FROM invoices
            WHERE invoice_type = 'new_member'
              AND member_id IS NOT NULL
              AND invoice_time IS NOT NULL
            GROUP BY member_id
        ) AS first_new_member_invoice
        WHERE first_new_member_time >= %s
          AND first_new_member_time < %s
        """,
        (month_start, next_month_start),
        one=True,
    )
    return int(result['count']) if result else 0


def get_renewed_members_count(year=None, month=None):
    """Count distinct existing members renewed or reactivated in a Cairo month.

    A renewal can leave evidence in more than one table: a renewal invoice,
    ``renewal_logs`` and/or a ``starting_date`` entry in ``member_logs``.  The
    UNION collapses those sources to one member.  A member whose first
    ``new_member`` invoice is in this month is still a first registration, not
    a renewal, even if an incidental starting-date log exists.
    """
    if not year or not month:
        business_date = get_cairo_date()
        year = business_date.year
        month = business_date.month

    month_start = datetime(int(year), int(month), 1)
    if int(month) == 12:
        next_month_start = datetime(int(year) + 1, 1, 1)
    else:
        next_month_start = datetime(int(year), int(month) + 1, 1)

    result = query_db(
        """
        SELECT COUNT(*) AS count
        FROM (
            WITH first_new_member AS (
                SELECT member_id, MIN(invoice_time) AS first_new_member_time
                FROM invoices
                WHERE invoice_type = 'new_member'
                  AND member_id IS NOT NULL
                  AND invoice_time IS NOT NULL
                GROUP BY member_id
            ), explicit_renewal_events AS (
                SELECT member_id
                FROM invoices
                WHERE invoice_type = 'renewal'
                  AND member_id IS NOT NULL
                  AND invoice_time >= %s
                  AND invoice_time < %s
                UNION
                SELECT member_id
                FROM renewal_logs
                WHERE member_id IS NOT NULL
                  AND renewal_time >= %s
                  AND renewal_time < %s
            ), starting_date_events AS (
                SELECT l.member_id
                FROM member_logs l
                LEFT JOIN first_new_member n ON n.member_id = l.member_id
                WHERE l.member_id IS NOT NULL
                  AND l.field_name = 'starting_date'
                  AND l.edit_time >= %s
                  AND l.edit_time < %s
                  AND (
                      n.member_id IS NULL
                      OR n.first_new_member_time < %s
                      OR n.first_new_member_time >= %s
                  )
            ), renewal_events AS (
                SELECT member_id FROM explicit_renewal_events
                UNION
                SELECT member_id FROM starting_date_events
            )
            SELECT member_id FROM renewal_events
        ) AS distinct_renewed_members
        """,
        (
            month_start, next_month_start,
            month_start, next_month_start,
            month_start, next_month_start,
            month_start, next_month_start,
        ),
        one=True,
    )
    return int(result['count']) if result else 0


# === Rest of functions (as they are, because they're excellent) ===
def add_member(name, email, phone, age, gender, birthdate,
            actual_starting_date, starting_date, end_date,
            membership_packages, membership_fees, membership_status,
            custom_id=None, invitations=0, comment=None, national_id=None):
    try:
        if custom_id is not None:
            result = query_db('''
                INSERT INTO members
                (id, name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            ''', (
                custom_id, name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id
            ), one=True, commit=True)
            return result['id']
        else:
            result = query_db('''
                INSERT INTO members
                (name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
            ''', (
                name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id
            ), one=True, commit=True)
            return result['id']
    except Exception as e:
        print(f"DB Error in add_member: {e}")
        raise e


def bulk_add_members(members_list):
    """
    Bulk insert members for faster import.
    members_list: List of tuples, each tuple contains member data in order:
    (custom_id, name, email, phone, age, gender, birthdate, actual_starting_date,
     starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id)
    Returns: number of successfully inserted members
    """
    if not members_list:
        return 0

    conn = None
    cur = None
    inserted = 0

    try:
        db_url = get_database_url()
        conn = psycopg2.connect(db_url)
        cur = conn.cursor()

        # Check if first member has custom_id
        has_custom_id = members_list[0][0] is not None if len(members_list) > 0 else False

        if has_custom_id:
            # Bulk insert with custom_id
            insert_query = '''
                INSERT INTO members
                (id, name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            '''
        else:
            # Bulk insert without custom_id
            insert_query = '''
                INSERT INTO members
                (name, email, phone, age, gender, birthdate, actual_starting_date,
                starting_date, end_date, membership_packages, membership_fees, membership_status, invitations, comment, national_id)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            '''

        # Use execute_batch for efficient bulk insert
        from psycopg2.extras import execute_batch
        execute_batch(cur, insert_query, members_list, page_size=len(members_list))

        conn.commit()
        inserted = len(members_list)

    except Exception as e:
        if conn:
            conn.rollback()
        print(f"Bulk insert error: {e}")
        # Fall back to individual inserts if bulk fails
        print("Falling back to individual inserts...")
        for member_data in members_list:
            try:
                # Check length of each individual tuple to handle mixed batches correctly
                if len(member_data) == 16:
                    add_member(
                        name=member_data[1],
                        email=member_data[2],
                        phone=member_data[3],
                        age=member_data[4],
                        gender=member_data[5],
                        birthdate=member_data[6],
                        actual_starting_date=member_data[7],
                        starting_date=member_data[8],
                        end_date=member_data[9],
                        membership_packages=member_data[10],
                        membership_fees=member_data[11],
                        membership_status=member_data[12],
                        invitations=member_data[13],
                        comment=member_data[14],
                        national_id=member_data[15],
                        custom_id=member_data[0]
                    )
                else:
                    add_member(
                        name=member_data[0],
                        email=member_data[1],
                        phone=member_data[2],
                        age=member_data[3],
                        gender=member_data[4],
                        birthdate=member_data[5],
                        actual_starting_date=member_data[6],
                        starting_date=member_data[7],
                        end_date=member_data[8],
                        membership_packages=member_data[9],
                        membership_fees=member_data[10],
                        membership_status=member_data[11],
                        invitations=member_data[12],
                        comment=member_data[13],
                        national_id=member_data[14] if len(member_data) > 14 else None
                    )
                inserted += 1
            except Exception as individual_error:
                print(f"Error inserting individual member: {individual_error}")
                continue
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()

    return inserted


def get_member(member_id):
    return query_db('SELECT * FROM members WHERE id = %s', (member_id,), one=True)


def update_member(member_id, **kwargs):
    if not kwargs:
        return
    # Get old values before updating
    old_member = get_member(member_id)
    if not old_member:
        return

    # Extract edited_by for logging (it's not a column in members table)
    edited_by = kwargs.pop('edited_by', 'Unknown')
    member_name = old_member.get('name', 'Unknown')

    # Update the member (edited_by is now removed from kwargs)
    if not kwargs:  # If only edited_by was passed, nothing to update
        return

    fields = [f"{k} = %s" for k in kwargs.keys()]
    values = list(kwargs.values()) + [member_id]
    query = f"UPDATE members SET {', '.join(fields)} WHERE id = %s"
    query_db(query, tuple(values), commit=True)

    # Log the changes
    from datetime import datetime
    for field, new_value in kwargs.items():
        old_value = old_member.get(field)

        # Convert values to strings for comparison
        old_str = str(old_value) if old_value is not None else ''
        new_str = str(new_value) if new_value is not None else ''

        # Only log if value actually changed
        if old_str != new_str:
            add_member_log(member_id, member_name, field, old_str, new_str, edited_by)


def delete_member(member_id):
    query_db('DELETE FROM members WHERE id = %s', (member_id,), commit=True)


def delete_all_data():
    """Delete all data from all tables (except users table)"""
    db_url = get_database_url()
    conn = psycopg2.connect(db_url)
    cur = conn.cursor()
    try:
        # Use CASCADE to truncate members table and all child tables that reference it
        # This will automatically truncate: attendance, member_logs, invitations
        cur.execute('TRUNCATE TABLE members RESTART IDENTITY CASCADE')

        # Truncate attendance_backup separately (it has no foreign keys to members)
        cur.execute('TRUNCATE TABLE attendance_backup RESTART IDENTITY')

        conn.commit()
        print("All data deleted successfully!")
        print("Deleted: All Members, All Attendance Records, All Edit Logs, All Invitation Records, All Attendance Backup Records")
        return True
    except Exception as e:
        conn.rollback()
        print(f"Error deleting all data: {e}")
        import traceback
        traceback.print_exc()
        raise e
    finally:
        cur.close()
        conn.close()


def search_members(name=None, phone=None, national_id=None):
    conditions = []
    args = []
    if name:
        conditions.append("name ILIKE %s")
        args.append(f"%{name}%")
    if phone:
        conditions.append("phone ILIKE %s")
        args.append(f"%{phone}%")
    if national_id:
        conditions.append("national_id ILIKE %s")
        args.append(f"%{national_id}%")

    query = "SELECT * FROM members"
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY id DESC"
    return query_db(query, tuple(args))


# === Attendance functions ===
def add_attendance(member_id, name, end_date, membership_status):
    from .func import get_cairo_now
    try:
        now = get_cairo_now()
        attendance_time = now.strftime("%H:%M:%S")
        attendance_date = now.strftime("%Y-%m-%d")
        day = now.strftime("%A")

        query_db('''
            INSERT INTO attendance
            (member_id, name, end_date, membership_status, attendance_time, attendance_date, day)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        ''', (member_id, name, end_date, membership_status, attendance_time, attendance_date, day), commit=True)

    except Exception as e:
        print("Error in add_attendance:", e)
        raise e


def record_attendance_transaction(
    member_id, *, reject_inactive_membership=False,
    business_date=None, attendance_at=None,
    connection=None, cursor=None, commit=True,
):
    """Record one attendance row under the member/Cairo-date advisory lock.

    This is the single write path shared by the legacy online form and offline
    synchronization.  The online form historically allowed an expired member
    row to be recorded, so that behavior remains the default; offline sync can
    opt into the existing membership validation policy explicitly.
    """
    from .func import get_cairo_now
    import pytz

    cairo_tz = pytz.timezone('Africa/Cairo')
    if attendance_at is None:
        now = get_cairo_now()
    else:
        if attendance_at.tzinfo is None:
            raise ValueError('attendance_at must be timezone-aware')
        now = attendance_at.astimezone(cairo_tz)
    if business_date is None:
        business_date = now.date()
    if not isinstance(business_date, date) or isinstance(business_date, datetime):
        raise ValueError('business_date must be a date')
    if now.date() != business_date:
        raise ValueError('attendance_at and business_date disagree')
    owns_connection = connection is None
    connection_pool = get_connection_pool() if owns_connection else None
    conn = connection
    pooled_connection = False
    broken_connection = False

    try:
        if owns_connection and connection_pool is not None:
            try:
                conn = connection_pool.getconn()
                pooled_connection = True
            except Exception:
                conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)
        elif owns_connection:
            conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)

        if cursor is None:
            cursor = conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute(
            'SELECT pg_advisory_xact_lock(%s, hashtext(%s))',
            (int(member_id), business_date.isoformat()),
        )
        cursor.execute(
            '''
            SELECT id, name, end_date, membership_status
            FROM members
            WHERE id = %s
            FOR SHARE
            ''',
            (member_id,),
        )
        member = cursor.fetchone()
        if not member:
            if commit:
                conn.commit()
            return {'result_code': 'invalid_member', 'member_id': member_id}

        if reject_inactive_membership:
            status = str(member.get('membership_status') or '').strip().upper()
            end_date_text = str(member.get('end_date') or '').strip()[:10]
            parsed_end_date = None
            for date_format in (
                '%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y',
                '%m-%d-%Y', '%d-%m-%Y', '%Y/%m/%d',
            ):
                try:
                    parsed_end_date = datetime.strptime(end_date_text, date_format).date()
                    break
                except ValueError:
                    continue
            if status in {'EX', 'EXPIRED', 'INACTIVE'} or (
                parsed_end_date and parsed_end_date < business_date
            ):
                if commit:
                    conn.commit()
                return {
                    'result_code': 'inactive_membership',
                    'member_id': member_id,
                    'name': member['name'],
                }

        cursor.execute(
            '''
            SELECT 1
            FROM attendance
            WHERE member_id = %s AND attendance_date = %s
            LIMIT 1
            ''',
            (member_id, business_date.isoformat()),
        )
        if cursor.fetchone():
            if commit:
                conn.commit()
            return {
                'result_code': 'duplicate_attendance',
                'member_id': member_id,
                'name': member['name'],
            }

        cursor.execute(
            '''
            INSERT INTO attendance
                (member_id, name, end_date, membership_status,
                 attendance_time, attendance_date, day)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING num, attendance_time, attendance_date, day
            ''',
            (
                member['id'], member['name'], member['end_date'],
                member['membership_status'], now.strftime('%H:%M:%S'),
                business_date.isoformat(), now.strftime('%A'),
            ),
        )
        inserted = cursor.fetchone()
        if commit:
            conn.commit()
        return {
            'result_code': 'synced',
            'member_id': member_id,
            'name': member['name'],
            'attendance': dict(inserted or {}),
        }
    except (OperationalError, InterfaceError):
        broken_connection = True
        if owns_connection:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    except Exception:
        if owns_connection:
            try:
                conn.rollback()
            except Exception:
                pass
        raise
    finally:
        if cursor and owns_connection:
            try:
                cursor.close()
            except Exception:
                pass
        if conn and owns_connection:
            if pooled_connection:
                try:
                    connection_pool.putconn(conn, close=broken_connection)
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
            else:
                try:
                    conn.close()
                except Exception:
                    pass


def process_offline_attendance_operations(operations, user_id, username):
    """Process a validated batch atomically with durable idempotency."""
    connection_pool = get_connection_pool()
    conn = None
    cursor = None
    pooled_connection = False
    broken_connection = False

    try:
        if connection_pool is not None:
            try:
                conn = connection_pool.getconn()
                pooled_connection = True
            except Exception:
                conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)
        else:
            conn = psycopg2.connect(get_database_url(), **_CONNECTION_OPTIONS)

        cursor = conn.cursor(cursor_factory=RealDictCursor)
        results = []
        batch_results = {}
        for operation in operations:
            operation_id = operation['client_operation_id']
            if operation_id in batch_results:
                replay = dict(batch_results[operation_id])
                replay['replayed'] = True
                results.append(replay)
                continue
            cursor.execute(
                '''
                INSERT INTO offline_attendance_operations
                    (client_operation_id, member_id, user_id, username,
                     server_business_date, status, result_code, created_at)
                VALUES (%s, %s, %s, %s, %s, 'processed', 'processing', CURRENT_TIMESTAMP)
                ON CONFLICT (client_operation_id) DO NOTHING
                RETURNING client_operation_id
                ''',
                (
                    operation_id, operation['member_id'], user_id, username,
                    operation['server_business_date'],
                ),
            )
            inserted = cursor.fetchone()
            if not inserted:
                cursor.execute(
                    '''
                    SELECT user_id, status, result_code
                    FROM offline_attendance_operations
                    WHERE client_operation_id = %s
                    FOR SHARE
                    ''',
                    (operation_id,),
                )
                previous = cursor.fetchone()
                if not previous or previous['user_id'] != user_id:
                    result = {
                        'client_operation_id': operation_id,
                        'result_code': 'unauthorized',
                    }
                    results.append(result)
                    batch_results[operation_id] = result
                elif previous['status'] == 'processed':
                    result = {
                        'client_operation_id': operation_id,
                        'result_code': previous['result_code'],
                        'replayed': True,
                    }
                    results.append(result)
                    batch_results[operation_id] = result
                else:
                    result = {
                        'client_operation_id': operation_id,
                        'result_code': 'temporary_error',
                    }
                    results.append(result)
                    batch_results[operation_id] = result
                continue

            attendance_result = record_attendance_transaction(
                operation['member_id'],
                reject_inactive_membership=False,
                business_date=operation['server_business_date'],
                attendance_at=operation['attendance_at'],
                connection=conn,
                cursor=cursor,
                commit=False,
            )
            result_code = attendance_result['result_code']
            cursor.execute(
                '''
                UPDATE offline_attendance_operations
                SET status = 'processed', result_code = %s, synced_at = CURRENT_TIMESTAMP
                WHERE client_operation_id = %s AND user_id = %s
                ''',
                (result_code, operation_id, user_id),
            )
            result = {
                'client_operation_id': operation_id,
                'result_code': result_code,
            }
            results.append(result)
            batch_results[operation_id] = result

        conn.commit()
        return results
    except (OperationalError, InterfaceError):
        broken_connection = True
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if cursor:
            try:
                cursor.close()
            except Exception:
                pass
        if conn:
            if pooled_connection:
                try:
                    connection_pool.putconn(conn, close=broken_connection)
                except Exception:
                    try:
                        conn.close()
                    except Exception:
                        pass
            else:
                try:
                    conn.close()
                except Exception:
                    pass




def get_today_attendance():
    today = get_cairo_date().isoformat()
    return query_db('SELECT * FROM attendance WHERE attendance_date = %s ORDER BY num DESC', (today,))


def delete_attendance(num):
    """Delete a specific attendance record by its primary key 'num'"""
    query_db('DELETE FROM attendance WHERE num = %s', (num,), commit=True)


# === User functions ===
def add_user(username, email, password_hash):
    try:
        query_db('INSERT INTO users (username, email, password) VALUES (%s, %s, %s)',
                (username, email, password_hash), commit=True)
    except IntegrityError:
        raise ValueError("Username or email already exists")


def get_user_by_username(username):
    return query_db('SELECT * FROM users WHERE username = %s', (username,), one=True)


# === Verification functions ===
def check_name_exists(name):
    result = query_db('SELECT 1 FROM members WHERE name = %s LIMIT 1', (name,), one=True)
    return result is not None


def check_id_exists(member_id):
    result = query_db('SELECT 1 FROM members WHERE id = %s LIMIT 1', (member_id,), one=True)
    return result is not None          # ← correct like this


# === Logging functions ===
def add_member_log(member_id, member_name, field_name, old_value, new_value, edited_by):
    """Add a log entry for a member edit"""
    try:
        query_db('''
            INSERT INTO member_logs
            (member_id, member_name, field_name, old_value, new_value, edited_by)
            VALUES (%s, %s, %s, %s, %s, %s)
        ''', (member_id, member_name, field_name, old_value, new_value, edited_by), commit=True)
    except Exception as e:
        print(f"Error adding log: {e}")
        # Don't raise - logging failure shouldn't break the update


def get_member_logs(member_id=None):
    """Get logs for a specific member or all logs"""
    if member_id:
        return query_db('''
            SELECT * FROM member_logs
            WHERE member_id = %s
            ORDER BY id ASC
        ''', (member_id,))
    else:
        return query_db('''
            SELECT * FROM member_logs
            ORDER BY id ASC
        ''')


def get_all_logs():
    """Get all logs ordered by ID ascending"""
    return query_db('''
        SELECT * FROM member_logs
        ORDER BY id ASC
    ''')


# === Action Logging for Undo ===
try:
    import json
except ImportError:
    import simplejson as json

def log_action(action_type, member_id=None, member_name=None, action_data=None, performed_by=None):
    """Log an action for undo functionality"""
    try:
        action_data_json = json.dumps(action_data) if action_data else None
        query_db('''
            INSERT INTO action_logs
            (action_type, member_id, member_name, action_data, performed_by)
            VALUES (%s, %s, %s, %s, %s)
        ''', (action_type, member_id, member_name, action_data_json, performed_by), commit=True)
    except Exception as e:
        print(f"Error logging action: {e}")
        import traceback
        traceback.print_exc()


def get_undoable_actions(limit=100):
    """Get recent actions that can be undone"""
    try:
        return query_db('''
            SELECT * FROM action_logs
            WHERE undone = FALSE
            ORDER BY action_time DESC
            LIMIT %s
        ''', (limit,))
    except Exception as e:
        print(f"Error getting undoable actions: {e}")
        return []


def mark_action_undone(action_id):
    """Mark an action as undone"""
    try:
        query_db('''
            UPDATE action_logs
            SET undone = TRUE, undo_time = CURRENT_TIMESTAMP
            WHERE id = %s
        ''', (action_id,), commit=True)
    except Exception as e:
        print(f"Error marking action as undone: {e}")
        raise


def get_action_by_id(action_id):
    """Get a specific action by ID"""
    try:
        return query_db('SELECT * FROM action_logs WHERE id = %s', (action_id,), one=True)
    except Exception as e:
        print(f"Error getting action: {e}")
        return None


# === Invitation functions ===
def use_invitation(member_id, friend_name, friend_phone=None, friend_email=None, used_by=None):
    """Use one invitation from a member and record the friend's information"""
    try:
        # Get member info
        member = get_member(member_id)
        if not member:
            raise ValueError(f"Member with ID {member_id} not found")

        # Check if member's end date has expired
        end_date_str = member.get('end_date')
        if end_date_str:
            from datetime import datetime

            try:
                # Parse the end date - handle various formats
                if isinstance(end_date_str, str):
                    end_date_str = end_date_str.strip()
                    end_date = None

                    # Try common date formats
                    date_formats = [
                        '%Y-%m-%d',      # 2024-12-31
                        '%m/%d/%Y',       # 12/31/2024
                        '%d/%m/%Y',       # 31/12/2024
                        '%m-%d-%Y',       # 12-31-2024
                        '%d-%m-%Y',       # 31-12-2024
                        '%Y/%m/%d',       # 2024/12/31
                    ]

                    for fmt in date_formats:
                        try:
                            end_date = datetime.strptime(end_date_str, fmt).date()
                            break
                        except ValueError:
                            continue

                    # If parsing succeeded, check if expired using Cairo date
                    if end_date:
                        today = get_cairo_date()
                        if end_date < today:
                            raise ValueError(f"Member {member['name']} (ID: {member_id}) cannot use invitations because their membership has expired. End date: {end_date_str}")
                    else:
                        # If we couldn't parse the date, log warning but allow (graceful degradation)
                        print(f"Warning: Could not parse end_date '{end_date_str}' for member {member_id}. Allowing invitation usage.")
            except ValueError as ve:
                # Re-raise ValueError (our custom error about expired membership)
                raise ve
            except Exception as e:
                # For other exceptions, log but don't block
                print(f"Warning: Error checking end date for member {member_id}: {e}")

        # Check if member has available invitations
        current_invitations = member.get('invitations', 0) or 0
        if current_invitations <= 0:
            raise ValueError(f"Member {member['name']} (ID: {member_id}) has no available invitations")

        # Record the invitation usage
        query_db('''
            INSERT INTO invitations
            (member_id, member_name, friend_name, friend_phone, friend_email, used_by)
            VALUES (%s, %s, %s, %s, %s, %s)
        ''', (member_id, member['name'], friend_name, friend_phone, friend_email, used_by), commit=True)

        # Deduct one invitation from member
        query_db('''
            UPDATE members
            SET invitations = invitations - 1
            WHERE id = %s
        ''', (member_id,), commit=True)

        return True
    except Exception as e:
        print(f"Error using invitation: {e}")
        raise e


def get_all_invitations():
    """Get all invitation records ordered by ID ascending"""
    return query_db('''
        SELECT * FROM invitations
        ORDER BY id ASC
    ''')


def get_member_invitations(member_id):
    """Get all invitations used by a specific member"""
    return query_db('''
        SELECT * FROM invitations
        WHERE member_id = %s
        ORDER BY id ASC
    ''', (member_id,))


def log_renewal(member_id, package_name, renewal_date, fees, edited_by=None):
    """Log a membership renewal when start_date is edited"""
    try:
        from datetime import datetime
        # Parse renewal_date to ensure it's a date
        if isinstance(renewal_date, str):
            # Try to parse various date formats
            date_formats = [
                '%Y-%m-%d', '%m/%d/%Y', '%d/%m/%Y',
                '%m-%d-%Y', '%d-%m-%Y', '%Y/%m/%d'
            ]
            renewal_date_parsed = None
            for fmt in date_formats:
                try:
                    renewal_date_parsed = datetime.strptime(renewal_date.strip()[:10], fmt).date()
                    break
                except (ValueError, IndexError):
                    continue
            if renewal_date_parsed:
                renewal_date = renewal_date_parsed
            else:
                print(f"Warning: Could not parse renewal_date: {renewal_date}")
                return False

        query_db('''
            INSERT INTO renewal_logs (member_id, package_name, renewal_date, renewal_time, fees, edited_by)
            VALUES (%s, %s, %s, CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Cairo', %s, %s)
        ''', (member_id, package_name, renewal_date, fees, edited_by), commit=True)
        return True
    except Exception as e:
        print(f"Error logging renewal: {e}")
        return False


def get_renewal_logs():
    """Get all renewal logs ordered by ID ascending"""
    return query_db(
        'SELECT * FROM renewal_logs ORDER BY id ASC',
        ()
    )


def get_daily_totals():
    """Get daily income totals from renewals"""
    try:
        results = query_db('''
            SELECT
                renewal_date::date as date,
                COALESCE(SUM(fees), 0) as sum
            FROM renewal_logs
            GROUP BY renewal_date::date
            ORDER BY renewal_date::date DESC
        ''', ())

        # Ensure all sums are floats
        if results:
            for result in results:
                if result.get('sum') is None:
                    result['sum'] = 0.0
                else:
                    result['sum'] = float(result['sum'])

        return results or []
    except Exception as e:
        print(f"Error getting daily totals: {e}")
        return []


def get_monthly_total(year=None, month=None):
    """Get subscription revenue by invoice creation time in Cairo.

    A single invoice is the revenue source for each new-member or renewal
    operation.  This deliberately does not add renewal_logs, which would
    double-count renewals that have both records.
    """
    try:
        if not year or not month:
            now = get_cairo_now()
            year = now.year
            month = now.month

        month_start = datetime(int(year), int(month), 1)
        if int(month) == 12:
            next_month_start = datetime(int(year) + 1, 1, 1)
        else:
            next_month_start = datetime(int(year), int(month) + 1, 1)

        result = query_db('''
            SELECT COALESCE(SUM(amount), 0) as total
            FROM invoices
            WHERE invoice_type IN ('new_member', 'renewal')
              AND invoice_time IS NOT NULL
              AND invoice_time >= %s
              AND invoice_time < %s
        ''', (month_start, next_month_start), one=True)

        if result:
            total = result.get('total')
            if total is None:
                return 0.0
            return float(total)
        return 0.0
    except Exception as e:
        print(f"Error getting monthly total: {e}")
        return 0.0


def generate_invoice_number():
    """Generate a unique invoice number"""
    from datetime import datetime
    now = datetime.now()
    prefix = f"INV-{now.year}{now.month:02d}{now.day:02d}-"

    # Get the last invoice number for today
    last_invoice = query_db(
        "SELECT invoice_number FROM invoices WHERE invoice_number LIKE %s ORDER BY id DESC LIMIT 1",
        (f"{prefix}%",),
        one=True
    )

    if last_invoice:
        try:
            last_num = int(last_invoice['invoice_number'].split('-')[-1])
            new_num = last_num + 1
        except:
            new_num = 1
    else:
        new_num = 1

    return f"{prefix}{new_num:04d}"


def create_invoice(member_id, member_name, invoice_type, package_name=None, amount=0, created_by=None, notes=None):
    """Create a new invoice"""
    try:
        invoice_number = generate_invoice_number()
        invoice_date = get_cairo_date()

        result = query_db('''
            INSERT INTO invoices (
                invoice_number, member_id, member_name, invoice_type,
                package_name, amount, invoice_date, invoice_time, created_by, notes
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s,
                    CURRENT_TIMESTAMP AT TIME ZONE 'Africa/Cairo', %s, %s)
            RETURNING id
        ''', (invoice_number, member_id, member_name, invoice_type, package_name, amount, invoice_date, created_by, notes), commit=True, one=True)

        # Return both invoice_number and invoice_id
        if result:
            return {'invoice_number': invoice_number, 'invoice_id': result.get('id')}
        return {'invoice_number': invoice_number, 'invoice_id': None}
    except Exception as e:
        print(f"Error creating invoice: {e}")
        return None


def get_invoice(invoice_id):
    """Get a single invoice by ID"""
    return query_db('SELECT * FROM invoices WHERE id = %s', (invoice_id,), one=True)


def get_invoice_by_number(invoice_number):
    """Get a single invoice by invoice number"""
    return query_db('SELECT * FROM invoices WHERE invoice_number = %s', (invoice_number,), one=True)


def get_all_invoices():
    """Get all invoices ordered by ID ascending, including member phone number"""
    return query_db(
        '''SELECT i.*, m.phone as member_phone
           FROM invoices i
           LEFT JOIN members m ON i.member_id = m.id
           ORDER BY i.id ASC''',
        ()
    )


# === Supplement/Product Management Functions ===
def add_supplement(name, category=None, subcategory=None, price=0, cost=0, stock_quantity=0, unit='piece', description=None, supplier=None, barcode=None):
    """Add a new supplement/product"""
    try:
        result = query_db('''
            INSERT INTO supplements
            (name, category, subcategory, price, cost, stock_quantity, unit, description, supplier, barcode)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        ''', (name, category, subcategory, price, cost, stock_quantity, unit, description, supplier, barcode), one=True, commit=True)
        return result['id'] if result else None
    except Exception as e:
        print(f"Error adding supplement: {e}")
        raise e


def get_supplement(supplement_id):
    """Get a supplement by ID"""
    return query_db('SELECT * FROM supplements WHERE id = %s', (supplement_id,), one=True)


def get_all_supplements():
    """Get all supplements"""
    return query_db('SELECT * FROM supplements ORDER BY name ASC')


def update_supplement(supplement_id, **kwargs):
    """Update supplement fields"""
    if not kwargs:
        return
    from datetime import datetime
    kwargs['updated_at'] = datetime.now()
    fields = [f"{k} = %s" for k in kwargs.keys()]
    values = list(kwargs.values()) + [supplement_id]
    query = f"UPDATE supplements SET {', '.join(fields)} WHERE id = %s"
    query_db(query, tuple(values), commit=True)


def delete_supplement(supplement_id):
    """Delete a supplement"""
    query_db('DELETE FROM supplements WHERE id = %s', (supplement_id,), commit=True)


def add_supplement_sale(supplement_id, supplement_name, quantity, unit_price, total_price, sold_by=None, customer_name=None, payment_method='cash'):
    """Record a supplement sale"""
    try:
        # Record the sale
        query_db('''
            INSERT INTO supplement_sales
            (supplement_id, supplement_name, quantity, unit_price, total_price, sold_by, customer_name, payment_method)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        ''', (supplement_id, supplement_name, quantity, unit_price, total_price, sold_by, customer_name, payment_method), commit=True)

        # Update stock quantity
        query_db('''
            UPDATE supplements
            SET stock_quantity = stock_quantity - %s, updated_at = CURRENT_TIMESTAMP
            WHERE id = %s
        ''', (quantity, supplement_id), commit=True)
    except Exception as e:
        print(f"Error adding supplement sale: {e}")
        raise e


def get_supplement_sales(limit=100):
    """Get recent supplement sales"""
    try:
        return query_db('''
            SELECT * FROM supplement_sales
            ORDER BY sale_date DESC
            LIMIT %s
        ''', (limit,))
    except Exception as e:
        print(f"Error getting supplement sales: {e}")
        return []


def get_supplement_statistics():
    """Get statistics for supplements"""
    stats = {}

    try:
        # Total products
        total_products = query_db('SELECT COUNT(*) as count FROM supplements', one=True)
        stats['total_products'] = total_products['count'] if total_products else 0
    except Exception as e:
        print(f"Error getting total products: {e}")
        stats['total_products'] = 0

    try:
        # Low stock items (stock < 10)
        low_stock = query_db('SELECT COUNT(*) as count FROM supplements WHERE stock_quantity < 10', one=True)
        stats['low_stock'] = low_stock['count'] if low_stock else 0
    except Exception as e:
        print(f"Error getting low stock: {e}")
        stats['low_stock'] = 0

    # Total sales today
    from datetime import datetime
    today = datetime.now().strftime('%Y-%m-%d')
    try:
        today_sales = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM supplement_sales
            WHERE sale_date::date = %s
        ''', (today,), one=True)
        stats['today_sales'] = float(today_sales['total']) if today_sales else 0
    except:
        stats['today_sales'] = 0

    # Cash sales today
    try:
        cash_sales_today = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM supplement_sales
            WHERE sale_date::date = %s AND payment_method = 'cash'
        ''', (today,), one=True)
        stats['cash_sales_today'] = float(cash_sales_today['total']) if cash_sales_today else 0
    except:
        stats['cash_sales_today'] = 0

    # Visa/Card sales today
    try:
        visa_sales_today = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM supplement_sales
            WHERE sale_date::date = %s AND (payment_method = 'card' OR payment_method = 'visa')
        ''', (today,), one=True)
        stats['visa_sales_today'] = float(visa_sales_today['total']) if visa_sales_today else 0
    except:
        stats['visa_sales_today'] = 0

    # Total sales this month
    month_start = datetime.now().replace(day=1).strftime('%Y-%m-%d')
    try:
        month_sales = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM supplement_sales
            WHERE sale_date::date >= %s
        ''', (month_start,), one=True)
        stats['month_sales'] = float(month_sales['total']) if month_sales else 0
    except:
        stats['month_sales'] = 0

    # Total all-time sales
    try:
        total_sales = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM supplement_sales
        ''', one=True)
        stats['total_sales'] = float(total_sales['total']) if total_sales else 0
    except Exception as e:
        print(f"Error getting total sales: {e}")
        stats['total_sales'] = 0

    # Total sales count
    try:
        total_sales_count = query_db('''
            SELECT COUNT(*) as count
            FROM supplement_sales
        ''', one=True)
        stats['total_sales_count'] = total_sales_count['count'] if total_sales_count else 0
    except Exception as e:
        print(f"Error getting total sales count: {e}")
        stats['total_sales_count'] = 0

    # Top selling products
    try:
        top_products = query_db('''
            SELECT supplement_name, SUM(quantity) as total_quantity, SUM(total_price) as total_revenue, COUNT(*) as sales_count
            FROM supplement_sales
            GROUP BY supplement_name
            ORDER BY total_quantity DESC
            LIMIT 5
        ''')
        stats['top_products'] = top_products or []
    except Exception as e:
        print(f"Error getting top products: {e}")
        stats['top_products'] = []

    # Per-product statistics
    try:
        product_stats = query_db('''
            SELECT
                s.id,
                s.name,
                s.stock_quantity,
                s.cost,
                COALESCE(SUM(sa.quantity), 0) as total_sold,
                COALESCE(SUM(sa.total_price), 0) as total_revenue,
                COALESCE(COUNT(sa.id), 0) as sales_count,
                (s.stock_quantity * s.cost) as inventory_value
            FROM supplements s
            LEFT JOIN supplement_sales sa ON s.id = sa.supplement_id
            GROUP BY s.id, s.name, s.stock_quantity, s.cost
            ORDER BY s.name ASC
        ''')
        stats['product_stats'] = product_stats or []
    except Exception as e:
        print(f"Error getting product stats: {e}")
        stats['product_stats'] = []

    # Total inventory value
    try:
        inventory_value = query_db('''
            SELECT COALESCE(SUM(stock_quantity * cost), 0) as total
            FROM supplements
        ''', one=True)
        stats['inventory_value'] = float(inventory_value['total']) if inventory_value else 0
    except Exception as e:
        print(f"Error getting inventory value: {e}")
        stats['inventory_value'] = 0

    # Per-user sales statistics
    try:
        user_sales = query_db('''
            SELECT
                sold_by,
                COUNT(*) as sales_count,
                SUM(quantity) as total_quantity,
                SUM(total_price) as total_revenue,
                SUM(CASE WHEN payment_method = 'cash' THEN total_price ELSE 0 END) as cash_revenue,
                SUM(CASE WHEN payment_method = 'card' OR payment_method = 'visa' THEN total_price ELSE 0 END) as card_revenue
            FROM supplement_sales
            WHERE sold_by IS NOT NULL
            GROUP BY sold_by
            ORDER BY total_revenue DESC
        ''')
        stats['user_sales'] = user_sales or []
    except Exception as e:
        print(f"Error getting user sales: {e}")
        stats['user_sales'] = []

    # Per-user sales today
    try:
        user_sales_today = query_db('''
            SELECT
                sold_by,
                COUNT(*) as sales_count,
                SUM(quantity) as total_quantity,
                SUM(total_price) as total_revenue
            FROM supplement_sales
            WHERE sold_by IS NOT NULL AND sale_date::date = %s
            GROUP BY sold_by
            ORDER BY total_revenue DESC
        ''', (today,))
        stats['user_sales_today'] = user_sales_today or []
    except:
        stats['user_sales_today'] = []

    return stats

def get_attendance_backup_runs():
    """Get all attendance backup runs ordered by execution time DESC"""
    return query_db('''
        SELECT id, run_date, executed_at, status, rows_moved, error_message
        FROM attendance_backup_runs
        ORDER BY executed_at DESC
    ''')


# === Staff Management Functions ===
def add_staff(name, role, phone=None, email=None, hire_date=None, status='active', notes=None):
    """Add a new staff member"""
    try:
        result = query_db('''
            INSERT INTO staff (name, role, phone, email, hire_date, status, notes)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id
        ''', (name, role, phone, email, hire_date, status, notes), one=True, commit=True)
        return result['id'] if result else None
    except Exception as e:
        print(f"Error adding staff: {e}")
        raise e


def get_staff(staff_id):
    """Get a staff member by ID"""
    try:
        return query_db('SELECT * FROM staff WHERE id = %s', (staff_id,), one=True)
    except Exception as e:
        print(f"Error getting staff: {e}")
        return None


def get_all_staff():
    """Get all staff members"""
    try:
        return query_db('SELECT * FROM staff ORDER BY name ASC')
    except Exception as e:
        print(f"Error getting all staff: {e}")
        return []


def update_staff(staff_id, **kwargs):
    """Update staff fields"""
    if not kwargs:
        return
    try:
        from datetime import datetime
        kwargs['updated_at'] = datetime.now()
        fields = [f"{k} = %s" for k in kwargs.keys()]
        values = list(kwargs.values()) + [staff_id]
        query = f"UPDATE staff SET {', '.join(fields)} WHERE id = %s"
        query_db(query, tuple(values), commit=True)
    except Exception as e:
        print(f"Error updating staff: {e}")
        raise e


def delete_staff(staff_id):
    """Delete a staff member"""
    try:
        query_db('DELETE FROM staff WHERE id = %s', (staff_id,), commit=True)
    except Exception as e:
        print(f"Error deleting staff: {e}")
        raise e


def add_staff_purchase(staff_id, staff_name, supplement_id, supplement_name, quantity, unit_price, total_price, notes=None, recorded_by=None):
    """Record a staff purchase"""
    try:
        query_db('''
            INSERT INTO staff_purchases
            (staff_id, staff_name, supplement_id, supplement_name, quantity, unit_price, total_price, notes, recorded_by)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
        ''', (staff_id, staff_name, supplement_id, supplement_name, quantity, unit_price, total_price, notes, recorded_by), commit=True)

        # Update stock quantity
        if supplement_id:
            query_db('''
                UPDATE supplements
                SET stock_quantity = stock_quantity - %s, updated_at = CURRENT_TIMESTAMP
                WHERE id = %s
            ''', (quantity, supplement_id), commit=True)
    except Exception as e:
        print(f"Error adding staff purchase: {e}")
        raise e


def get_staff_purchases(staff_id=None, limit=100):
    """Get staff purchases"""
    try:
        if staff_id:
            return query_db('''
                SELECT * FROM staff_purchases
                WHERE staff_id = %s
                ORDER BY purchase_date DESC
                LIMIT %s
            ''', (staff_id, limit))
        else:
            return query_db('''
                SELECT * FROM staff_purchases
                ORDER BY purchase_date DESC
                LIMIT %s
            ''', (limit,))
    except Exception as e:
        print(f"Error getting staff purchases: {e}")
        return []


def get_staff_statistics():
    """Get statistics for staff"""
    stats = {}

    try:
        # Total staff
        total_staff = query_db('SELECT COUNT(*) as count FROM staff WHERE status = %s', ('active',), one=True)
        stats['total_staff'] = total_staff['count'] if total_staff else 0
    except Exception as e:
        print(f"Error getting total staff: {e}")
        stats['total_staff'] = 0

    try:
        # Staff by role
        staff_by_role = query_db('''
            SELECT role, COUNT(*) as count
            FROM staff
            WHERE status = 'active'
            GROUP BY role
        ''')
        stats['staff_by_role'] = staff_by_role or []
    except Exception as e:
        print(f"Error getting staff by role: {e}")
        stats['staff_by_role'] = []

    try:
        # Per-staff purchase statistics
        staff_purchase_stats = query_db('''
            SELECT
                s.id,
                s.name,
                s.role,
                COALESCE(COUNT(sp.id), 0) as purchase_count,
                COALESCE(SUM(sp.quantity), 0) as total_quantity,
                COALESCE(SUM(sp.total_price), 0) as total_spent
            FROM staff s
            LEFT JOIN staff_purchases sp ON s.id = sp.staff_id
            WHERE s.status = 'active'
            GROUP BY s.id, s.name, s.role
            ORDER BY total_spent DESC
        ''')
        stats['staff_purchase_stats'] = staff_purchase_stats or []
    except Exception as e:
        print(f"Error getting staff purchase stats: {e}")
        stats['staff_purchase_stats'] = []

    try:
        # Total staff purchases
        total_staff_purchases = query_db('''
            SELECT
                COALESCE(SUM(total_price), 0) as total,
                COALESCE(COUNT(*), 0) as count,
                COALESCE(SUM(quantity), 0) as total_quantity
            FROM staff_purchases
        ''', one=True)
        stats['total_staff_purchases'] = float(total_staff_purchases['total']) if total_staff_purchases else 0
        stats['total_staff_purchase_count'] = total_staff_purchases['count'] if total_staff_purchases else 0
        stats['total_staff_purchase_quantity'] = total_staff_purchases['total_quantity'] if total_staff_purchases else 0
    except Exception as e:
        print(f"Error getting total staff purchases: {e}")
        stats['total_staff_purchases'] = 0
        stats['total_staff_purchase_count'] = 0
        stats['total_staff_purchase_quantity'] = 0

    try:
        # Staff purchases this month
        from datetime import datetime
        month_start = datetime.now().replace(day=1).strftime('%Y-%m-%d')
        month_staff_purchases = query_db('''
            SELECT COALESCE(SUM(total_price), 0) as total
            FROM staff_purchases
            WHERE purchase_date::date >= %s
        ''', (month_start,), one=True)
        stats['month_staff_purchases'] = float(month_staff_purchases['total']) if month_staff_purchases else 0
    except Exception as e:
        print(f"Error getting month staff purchases: {e}")
        stats['month_staff_purchases'] = 0

    return stats
