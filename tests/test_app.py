"""R1 验证：应用骨架、6 张表、CLI 命令、数据库约束。

对应第 7 节 R1 的完成标准：至少 1 条 smoke test，且 pytest 全绿。
"""

from __future__ import annotations

import pytest
from flask import Flask
from flask.testing import FlaskCliRunner, FlaskClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from gradeapp import SCHOOL_NAME, SYSTEM_NAME, __version__, create_app
from gradeapp.extensions import db
from gradeapp.models import MODELS, Course, Enrollment, Score, Student, Teacher, User

EXPECTED_TABLES = {"user", "student", "teacher", "course", "enrollment", "score", "score_change", "grade_review"}


# --------------------------------------------------------------------------- #
# 冒烟测试：应用能创建、首页能打开
# --------------------------------------------------------------------------- #
def test_create_app_returns_working_app(app: Flask) -> None:
    assert app.name == "gradeapp"
    assert app.config["TESTING"] is True
    assert create_app({"TESTING": True}).name == "gradeapp"


def test_index_page_reports_system_started(client: FlaskClient) -> None:
    """匿名首页：门户版欢迎页 + 登录入口（原 R1"系统已启动"状态页已由门户版首页替代）。"""
    response = client.get("/")
    assert response.status_code == 200

    html = response.get_data(as_text=True)
    assert "请 <a href=\"/auth/login\">登录</a> 后使用" in html
    assert "/auth/login" in html
    assert "请使用学校分配的账号登录" in html


def test_branding_is_the_hdu_cs_system(client: FlaskClient, app: Flask) -> None:
    """更名后的品牌一致性：系统名 / 学院名只写在配置里，页面里不残留旧名。

    系统原名"学生成绩管理系统"，现定名为"杭电计算机学院学生成绩管理系统"。
    旧名是系统名的后缀，所以断言"出现次数相等"——只要有一处没带前缀就会失败。
    """
    assert app.config["SYSTEM_NAME"] == SYSTEM_NAME
    assert app.config["SCHOOL_NAME"] == SCHOOL_NAME
    assert SYSTEM_NAME == "杭电计算机学院学生成绩管理系统"
    assert SCHOOL_NAME == "杭州电子科技大学计算机学院"

    for path in ("/", "/auth/login"):
        html = client.get(path).get_data(as_text=True)
        assert SYSTEM_NAME in html, f"{path} 缺少系统名"
        assert SCHOOL_NAME in html, f"{path} 缺少学院名"
        assert html.count("学生成绩管理系统") == html.count(SYSTEM_NAME), f"{path} 残留旧系统名"


# --------------------------------------------------------------------------- #
# 数据模型：6 张表与冻结的设计
# --------------------------------------------------------------------------- #
def test_models_declare_expected_tables(app: Flask) -> None:
    assert {model.__tablename__ for model in MODELS} == EXPECTED_TABLES
    assert len(MODELS) == len(EXPECTED_TABLES)
    # conftest 已 create_all，实际库里也应存在这些表
    assert EXPECTED_TABLES <= set(inspect(db.engine).get_table_names())


def test_expected_columns_exist(app: Flask) -> None:
    """字段与第 5 节表格逐条对齐。"""
    expected_columns = {
        "user": {"id", "username", "password_hash", "role", "real_name", "email", "phone", "is_active", "created_at"},
        "student": {"id", "user_id", "sno", "name", "gender", "class_name", "enroll_year"},
        "teacher": {"id", "user_id", "tno", "name", "title", "department"},
        "course": {
            "id", "code", "name", "credit", "hours", "teacher_id", "semester", "capacity",
            "weight_regular", "weight_midterm", "weight_final",
            "prerequisite_id", "enrollment_start", "enrollment_end", "weekday", "class_start", "class_end",
            "location", "grades_published", "start_week", "end_week",
        },
        "enrollment": {"id", "student_id", "course_id", "enrolled_at"},
        "score": {"id", "enrollment_id", "exam_type", "score", "updated_by", "updated_at"},
        "score_change": {"id", "course_id", "enrollment_id", "student_sno", "student_name", "exam_type",
                         "old_score", "new_score", "actor_id", "actor_name", "source", "created_at"},
    }
    inspector = inspect(db.engine)
    for table, expected in expected_columns.items():
        actual = {column["name"] for column in inspector.get_columns(table)}
        assert actual == expected, f"{table} 字段不符：{actual ^ expected}"


# --------------------------------------------------------------------------- #
# CLI：init-db 走 Alembic 迁移建表
# --------------------------------------------------------------------------- #
def test_init_db_command_builds_tables_from_migration(app: Flask, runner: FlaskCliRunner) -> None:
    db.drop_all()
    assert not (EXPECTED_TABLES <= set(inspect(db.engine).get_table_names()))

    result = runner.invoke(args=["init-db", "--force"])

    assert result.exit_code == 0, result.output
    tables = set(inspect(db.engine).get_table_names())
    assert EXPECTED_TABLES <= tables
    assert "alembic_version" in tables  # 证明表是迁移建的，不是 create_all


def test_migration_schema_matches_models(app: Flask, runner: FlaskCliRunner) -> None:
    """防止"模型改了但没生成迁移"的漂移：迁移建出的表结构应与模型一致。"""
    db.drop_all()
    runner.invoke(args=["init-db", "--force"])

    inspector = inspect(db.engine)
    for model in MODELS:
        table = model.__tablename__
        migrated = {column["name"] for column in inspector.get_columns(table)}
        declared = {column.name for column in model.__table__.columns}
        assert migrated == declared, f"{table} 迁移与模型不一致：{migrated ^ declared}"


def test_contact_migration_preserves_existing_users(app: Flask, runner: FlaskCliRunner) -> None:
    from sqlalchemy import text

    db.drop_all()
    result = runner.invoke(args=["db", "upgrade", "c3f1a9d24b70"])
    assert result.exit_code == 0, result.output
    db.session.execute(text(
        "INSERT INTO user (username, password_hash, role, real_name, is_active, created_at) "
        "VALUES ('existing', 'hash', 'admin', '已有用户', 1, '2026-01-01')"
    ))
    db.session.commit()
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    user = db.session.scalar(db.select(User).filter_by(username="existing"))
    assert user.real_name == "已有用户"
    assert user.email is None and user.phone is None


# --------------------------------------------------------------------------- #
# CLI：seed 幂等
# --------------------------------------------------------------------------- #
def test_seed_command_creates_sample_data_idempotently(app: Flask, runner: FlaskCliRunner) -> None:
    result = runner.invoke(args=["seed"])
    assert result.exit_code == 0, result.output

    users = db.session.scalars(db.select(User)).all()
    assert {user.username for user in users} == {"admin", "teacher", "student"}
    assert {user.role for user in users} == {"admin", "teacher", "student"}
    assert db.session.scalar(db.select(db.func.count()).select_from(Student)) == 1
    assert db.session.scalar(db.select(db.func.count()).select_from(Teacher)) == 1
    assert db.session.scalar(db.select(db.func.count()).select_from(Course)) == 1

    # 教师/学生档案与账号正确挂接
    teacher = db.session.scalar(db.select(Teacher))
    student = db.session.scalar(db.select(Student))
    assert teacher.user.username == "teacher"
    assert student.user.username == "student"
    assert student.sno == "25010101"  # 25 年 + 01 计算机学院 + 01 班 + 01 号
    course = db.session.scalar(db.select(Course))
    assert course.teacher_id == teacher.id
    assert course.weights == {"平时": 30, "期中": 30, "期末": 40}

    # 再跑一次不应产生重复记录
    again = runner.invoke(args=["seed"])
    assert again.exit_code == 0, again.output
    assert db.session.scalar(db.select(db.func.count()).select_from(User)) == 3


def test_seed_passwords_are_hashed(app: Flask, runner: FlaskCliRunner) -> None:
    """为 R2 登录做准备：库里只有哈希，且校验函数可用。"""
    runner.invoke(args=["seed"])
    admin = db.session.scalar(db.select(User).filter_by(username="admin"))
    assert admin.password_hash != "admin123"
    assert admin.check_password("admin123") is True
    assert admin.check_password("wrong-password") is False


# --------------------------------------------------------------------------- #
# 数据库约束：唯一性与取值范围
# --------------------------------------------------------------------------- #
def _make_enrollment() -> tuple[User, Teacher, Student, Course, Enrollment]:
    """构造一条最小可用链路：用户 → 教师/学生 → 课程 → 选课。"""
    admin = User(username="u_admin", role="admin", real_name="管理员")
    admin.set_password("x")
    teacher_user = User(username="u_teacher", role="teacher", real_name="教师")
    teacher_user.set_password("x")
    student_user = User(username="u_student", role="student", real_name="学生")
    student_user.set_password("x")
    db.session.add_all([admin, teacher_user, student_user])
    db.session.flush()

    teacher = Teacher(user_id=teacher_user.id, tno="T9001", name="教师")
    student = Student(user_id=student_user.id, sno="9001", name="学生")
    db.session.add_all([teacher, student])
    db.session.flush()

    course = Course(
        code="C9001",
        name="测试课程",
        credit=2.0,
        hours=32,
        teacher_id=teacher.id,
        semester="2025-2026-1",
        capacity=10,
    )
    db.session.add(course)
    db.session.flush()

    enrollment = Enrollment(student_id=student.id, course_id=course.id)
    db.session.add(enrollment)
    db.session.commit()
    return admin, teacher, student, course, enrollment


def test_username_and_sno_must_be_unique(app: Flask) -> None:
    _make_enrollment()

    db.session.add(User(username="u_admin", role="student", real_name="重复账号"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    other_user = User(username="u_student2", role="student", real_name="另一学生")
    other_user.set_password("x")
    db.session.add(other_user)
    db.session.flush()
    db.session.add(Student(user_id=other_user.id, sno="9001", name="学号重复"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_role_is_restricted_to_three_values(app: Flask) -> None:
    db.session.add(User(username="u_boss", role="boss", real_name="非法角色"))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_cannot_enroll_same_course_twice(app: Flask) -> None:
    _, _, student, course, _ = _make_enrollment()
    db.session.add(Enrollment(student_id=student.id, course_id=course.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


def test_score_unique_per_exam_type_and_range(app: Flask) -> None:
    """成绩挂在选课记录上：同一考核类型不可重复，且分值必须在 0~100。"""
    admin, _, _, _, enrollment = _make_enrollment()

    db.session.add(Score(enrollment_id=enrollment.id, exam_type="期末", score=88.0,
                         updated_by=admin.id))
    db.session.commit()

    # 同一选课 + 同一考核类型重复录入 → 拒绝
    db.session.add(Score(enrollment_id=enrollment.id, exam_type="期末", score=90.0,
                         updated_by=admin.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    # 不同考核类型可以录入
    db.session.add(Score(enrollment_id=enrollment.id, exam_type="期中", score=75.0,
                         updated_by=admin.id))
    db.session.commit()
    assert db.session.scalar(db.select(db.func.count()).select_from(Score)) == 2

    # 分数越界 → 拒绝
    db.session.add(Score(enrollment_id=enrollment.id, exam_type="平时", score=150.0,
                         updated_by=admin.id))
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()


# --------------------------------------------------------------------------- #
# R12 部署与交付：密钥管理 / 生产入口
# --------------------------------------------------------------------------- #
def test_missing_secret_key_generates_random_one_with_warning(monkeypatch) -> None:
    """未配置 SECRET_KEY 时自动生成随机密钥并告警（不会以空密钥启动）。

    显式清掉 FLASK_* 环境变量：CLI runner 的测试会把 .flaskenv 里的 FLASK_DEBUG
    留在 os.environ 里，使本测试的 app 进入 debug 模式（app.logger 变成
    DebugLogger 新实例，捕获不到告警）。这里保持干净环境。
    """
    import logging

    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("FLASK_APP", raising=False)
    messages: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    logger = logging.getLogger("gradeapp")
    handler = Capture()
    logger.addHandler(handler)
    try:
        app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://", "WTF_CSRF_ENABLED": False})
        app2 = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://", "WTF_CSRF_ENABLED": False})
    finally:
        logger.removeHandler(handler)

    key = app.config["SECRET_KEY"]
    assert isinstance(key, str) and len(key) >= 64  # token_hex(32) -> 64 字符
    assert app2.config["SECRET_KEY"] != key          # 随机性：两次创建得到的密钥不同
    assert any("SECRET_KEY" in m for m in messages)  # 告警文案明确提到密钥


def test_explicit_secret_key_is_kept_and_no_warning(monkeypatch) -> None:
    """配置了 SECRET_KEY 时不告警，值原样保留（测试 / 生产注入路径）。"""
    import logging

    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("FLASK_APP", raising=False)
    messages: list[str] = []

    class Capture(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    logger = logging.getLogger("gradeapp")
    handler = Capture()
    logger.addHandler(handler)
    try:
        app = create_app({
            "TESTING": True,
            "SECRET_KEY": "known-key",
            "SQLALCHEMY_DATABASE_URI": "sqlite://",
            "WTF_CSRF_ENABLED": False,
        })
    finally:
        logger.removeHandler(handler)

    assert app.config["SECRET_KEY"] == "known-key"
    assert not any("SECRET_KEY" in m for m in messages)


def test_wsgi_entry_exposes_app() -> None:
    """生产入口 wsgi.py 暴露可用的 Flask 应用（waitress-serve wsgi:app）。"""
    import os
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    os.environ.setdefault("SECRET_KEY", "wsgi-test-key")
    import wsgi

    assert wsgi.app is not None
    assert wsgi.app.config["SECRET_KEY"] == "wsgi-test-key"
    client = wsgi.app.test_client()
    assert client.get("/").status_code == 200


def test_env_example_documents_secret_key() -> None:
    """.env.example 模板随仓库交付且包含 SECRET_KEY 说明（.env 本身不入库）。"""
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    example = root / ".env.example"
    assert example.is_file()
    content = example.read_text(encoding="utf-8")
    assert "SECRET_KEY" in content

    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    assert ".env" in gitignore  # 真实 .env 永不入库


def _dbg_probe(monkeypatch) -> dict:
    import logging
    info = {}
    monkeypatch.delenv("FLASK_DEBUG", raising=False)
    monkeypatch.delenv("FLASK_APP", raising=False)
    messages = []
    class Capture(logging.Handler):
        def emit(self, record): messages.append(record.getMessage())
    logger = logging.getLogger("gradeapp")
    handler = Capture(); logger.addHandler(handler)
    info["handlers_before"] = list(logger.handlers)
    info["level"] = logger.level
    info["disabled"] = logger.disabled
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": "sqlite://", "WTF_CSRF_ENABLED": False})
    info["logger_identity"] = app.logger is logger
    info["logger_type"] = type(app.logger).__name__
    info["messages"] = list(messages)
    info["handlers_after"] = list(logger.handlers)
    info["propagate"] = logger.propagate
    logger.removeHandler(handler)
    return info


def test_dbg_probe_a(app: Flask, monkeypatch) -> None:
    print(_dbg_probe(monkeypatch))


def test_dbg_probe_b(monkeypatch) -> None:
    print(_dbg_probe(monkeypatch))
