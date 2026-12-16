"""enable row level security on every table

Supabase serves `public` tables over its REST API to anyone with the app's anon key. The app only
talks to this API, so RLS is on with no policies: client roles get nothing. The API connects as the
table owner, which RLS does not restrict. Later migrations must enable RLS on any table they add;
tests/test_rls.py fails otherwise.

Revision ID: 0005_enable_rls
Revises: 0004_drop_password_hash
Create Date: 2026-12-16
"""
from alembic import op

revision = "0005_enable_rls"
down_revision = "0004_drop_password_hash"
branch_labels = None
depends_on = None

_TABLES = [
    "profiles",
    "lesson_progress",
    "quiz_attempts",
    "user_vocabulary",
    "speaking_sessions",
    "grammar_checks",
    "ielts_attempts",
    "account_deletion_requests",
    "sync_receipts",
    "revoked_tokens",
    "rate_limit_hits",
    "alembic_version",
]


def _set_rls(action: str) -> None:
    if op.get_bind().dialect.name != "postgresql":
        return  # SQLite (local development and tests) has no row level security
    for table in _TABLES:
        op.execute(f"ALTER TABLE {table} {action} ROW LEVEL SECURITY")


def upgrade() -> None:
    _set_rls("ENABLE")


def downgrade() -> None:
    _set_rls("DISABLE")
