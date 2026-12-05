import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from gradeapp.menu import menu_for_user


ROOT = Path(__file__).resolve().parents[1]


def test_navigation_has_one_link_per_destination(app):
    for role in (None, "admin", "teacher", "student"):
        with app.test_request_context():
            items = menu_for_user(SimpleNamespace(role=role) if role else None)
        urls = [item["url"] for item in items if item["url"]]
        assert len(urls) == len(set(urls))


@pytest.mark.parametrize("rows,upgrade", [
    ([(1, "202501001", "202501001"), (2, "202501101", "202501101")], True),
    ([(1, "202501001", "202501001"), (2, None, "25010101")], True),
    ([(1, "202501001", "other"), (2, "25010101", "another")], True),
    ([(1, "25010101", "25010101"), (2, None, "202501001")], False),
])
def test_migration_conflicts_are_detected_before_changes(monkeypatch, rows, upgrade):
    path = ROOT / "migrations/versions/c3f1a9d24b70_student_number_and_course_weights.py"
    spec = importlib.util.spec_from_file_location("student_number_migration", path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user (id INTEGER PRIMARY KEY, username TEXT UNIQUE)"))
        conn.execute(text("CREATE TABLE student (id INTEGER PRIMARY KEY, user_id INTEGER, sno TEXT UNIQUE)"))
        for user_id, sno, username in rows:
            conn.execute(text("INSERT INTO user VALUES (:id, :username)"), {"id": user_id, "username": username})
            if sno:
                conn.execute(text("INSERT INTO student VALUES (:id, :id, :sno)"), {"id": user_id, "sno": sno})
        monkeypatch.setattr(migration.op, "get_bind", lambda: conn)
        before = conn.execute(text("SELECT * FROM student ORDER BY id")).fetchall()
        with pytest.raises(RuntimeError, match="冲突"):
            migration._student_number_changes(upgrade)
        assert conn.execute(text("SELECT * FROM student ORDER BY id")).fetchall() == before
    engine.dispose()


def test_wsgi_loads_project_dotenv_without_overriding_environment(monkeypatch, tmp_path):
    import runpy
    import dotenv

    env_file = tmp_path / ".env"
    env_file.write_text("SECRET_KEY=from-file\nPORT=9123\n", encoding="utf-8")
    real_load = dotenv.load_dotenv
    monkeypatch.setattr(dotenv, "load_dotenv", lambda path, override: real_load(env_file, override=override))
    monkeypatch.setenv("SECRET_KEY", "from-environment")
    monkeypatch.delenv("PORT", raising=False)
    result = runpy.run_path(str(ROOT / "wsgi.py"))
    assert result["app"].config["SECRET_KEY"] == "from-environment"
    assert __import__("os").environ["PORT"] == "9123"
