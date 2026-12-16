"""Supabase serves every table in `public` over its REST API to anyone holding the app's anon key.

Row level security with no policies closes that door: only the API, which owns the tables, can use
them. SQLite has no RLS, so this needs an EMPTY throwaway Postgres in TEST_POSTGRES_URL. CI sets it.
"""
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

BACKEND = Path(__file__).resolve().parents[1]
POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "")

pytestmark = pytest.mark.skipif(not POSTGRES_URL, reason="TEST_POSTGRES_URL is not set")


def _alembic(*args):
    env = {**os.environ, "DATABASE_URL": POSTGRES_URL, "ENVIRONMENT": "test", "PYTHONPATH": str(BACKEND)}
    subprocess.run(
        [sys.executable, "-m", "alembic", *args], cwd=BACKEND, env=env, capture_output=True, text=True, check=True
    )


@pytest.fixture
def engine():
    engine = create_engine(POSTGRES_URL)
    _alembic("upgrade", "head")
    yield engine
    engine.dispose()
    _alembic("downgrade", "base")


def test_every_public_table_has_rls_and_no_policies(engine):
    with engine.connect() as conn:
        unprotected = conn.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                "WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p') AND NOT c.relrowsecurity"
            )
        ).scalars().all()
        policies = conn.execute(text("SELECT policyname FROM pg_policies WHERE schemaname = 'public'")).all()
    assert unprotected == [], f"Enable RLS in the migration that creates: {unprotected}"
    assert policies == []


def test_a_supabase_client_role_cannot_read_or_write_profiles(engine):
    with engine.connect() as conn:
        # Rolled back at the end. Supabase grants its client roles full access to public tables.
        conn.execute(text("CREATE ROLE rls_probe NOLOGIN"))
        conn.execute(text("GRANT USAGE ON SCHEMA public TO rls_probe"))
        conn.execute(text("GRANT ALL ON ALL TABLES IN SCHEMA public TO rls_probe"))
        insert = text(
            "INSERT INTO profiles (id, email, display_name, explanation_language, proficiency_level, learning_goal, "
            "daily_target_minutes, interests, total_xp, current_streak, longest_streak, subscription_tier, "
            "ai_requests_today, created_at, updated_at) VALUES (:id, :email, 'T', 'bn', 'beginner', "
            "'daily_conversation', 15, '[]', 0, 1, 1, 'free', 0, now(), now())"
        )
        conn.execute(insert, {"id": "owner-row", "email": "owner@example.com"})
        assert conn.execute(text("SELECT count(*) FROM profiles")).scalar_one() == 1

        conn.execute(text("SET LOCAL ROLE rls_probe"))
        assert conn.execute(text("SELECT count(*) FROM profiles")).scalar_one() == 0
        assert conn.execute(text("UPDATE profiles SET total_xp = 9999")).rowcount == 0
        with pytest.raises(ProgrammingError, match="row-level security"):
            conn.execute(insert, {"id": "attacker-row", "email": "attacker@example.com"})
        conn.rollback()
