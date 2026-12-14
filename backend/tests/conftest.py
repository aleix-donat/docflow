"""Shared fixtures.

By default tests run against a temporary SQLite database. Set TEST_DATABASE_URL
(e.g. postgresql+psycopg://user@localhost/docautomation_test) to run the same
suite against PostgreSQL; CI does this. All Anthropic calls are mocked.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.db import build_engine
from app.main import create_app
from app.models import Base, Organization, Role, User
from app.samples import invoice_lines, make_pdf
from app.security import hash_password
from app.services import jobs
from app.services.llm import Analyzer, MockAnalyzer
from app.services.pipeline import process_job

PASSWORD = "Correct-Horse-42"
_HASH = hash_password(PASSWORD)


@pytest.fixture(scope="session")
def engine(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Engine]:
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path_factory.mktemp('db') / 'test.db'}"
    eng = build_engine(url)
    Base.metadata.drop_all(eng)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> Iterator[sessionmaker[Session]]:
    factory = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    yield factory
    with factory() as db:  # clean all tables between tests (children first)
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(delete(table))
        db.commit()


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as s:
        yield s


@pytest.fixture
def settings(tmp_path: Path, engine: Engine) -> Settings:
    return Settings(
        _env_file=None,  # type: ignore[call-arg]
        environment="test",
        database_url=str(engine.url),
        storage_dir=tmp_path / "uploads",
        llm_mode="mock",
        login_max_attempts=1000,
        uploads_per_minute=1000,
        processing_mode="worker",
        log_level="WARNING",
    )


class Ctx:
    def __init__(self, client: TestClient, settings: Settings, factory: sessionmaker[Session],
                 users: dict[str, User], app: Any) -> None:
        self.client, self.settings, self.factory, self.users, self.app = client, settings, factory, users, app
        self._tokens: dict[str, str] = {}

    def headers(self, who: str) -> dict[str, str]:
        if who not in self._tokens:
            r = self.client.post("/api/v1/auth/login", json={"email": self.users[who].email, "password": PASSWORD})
            assert r.status_code == 200, r.text
            self._tokens[who] = r.json()["access_token"]
        return {"Authorization": f"Bearer {self._tokens[who]}"}

    def upload(self, who: str, content: bytes, name: str = "doc.pdf") -> Any:
        return self.client.post("/api/v1/documents", headers=self.headers(who),
                                files={"file": (name, content, "application/pdf")})

    def process_all(self, analyzer: Analyzer | None = None) -> int:
        n = 0
        while True:
            with self.factory() as db:
                job = jobs.claim_next(db, "test-worker")
            if job is None:
                return n
            process_job(self.factory, job.id, self.settings, analyzer or self.app.state.analyzer,
                        self.app.state.storage)
            n += 1

    def detail(self, who: str, doc_id: str) -> dict[str, Any]:
        r = self.client.get(f"/api/v1/documents/{doc_id}", headers=self.headers(who))
        assert r.status_code == 200, r.text
        return r.json()  # type: ignore[no-any-return]


@pytest.fixture
def make_ctx(settings: Settings, session_factory: sessionmaker[Session]) -> Callable[..., Ctx]:
    def _make(analyzer: Analyzer | None = None, **overrides: Any) -> Ctx:
        s = settings.model_copy(update=overrides)
        app = create_app(s, session_factory=session_factory, analyzer=analyzer or MockAnalyzer())
        users: dict[str, User] = {}
        with session_factory() as db:
            org_a = Organization(name=f"Org A {uuid.uuid4().hex[:6]}")
            org_b = Organization(name=f"Org B {uuid.uuid4().hex[:6]}")
            db.add_all([org_a, org_b])
            db.flush()
            for key, org, role in [("admin", org_a, Role.ADMIN), ("reviewer", org_a, Role.REVIEWER),
                                   ("uploader", org_a, Role.UPLOADER), ("other_admin", org_b, Role.ADMIN)]:
                u = User(org_id=org.id, email=f"{key}.{uuid.uuid4().hex[:6]}@test.local", role=role,
                         password_hash=_HASH, full_name=key)
                db.add(u)
                users[key] = u
            db.commit()
        return Ctx(TestClient(app), s, session_factory, users, app)

    return _make


@pytest.fixture
def ctx(make_ctx: Callable[..., Ctx]) -> Ctx:
    return make_ctx()


@pytest.fixture
def invoice_pdf() -> bytes:
    return make_pdf(invoice_lines())


def pdf(lines: list[str]) -> bytes:
    return make_pdf(lines)
