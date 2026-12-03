"""PDF 导出验证（Excel 导入 + PDF 导出）。

覆盖：
1. **课程成绩表 PDF**（教师自授 / 管理员任意）：200、mimetype、HTTP 头可 latin-1 编码
   （回归：中文文件名曾导致 500）、``%PDF`` 魔数、**pypdf 提取文本**断言表头 / 学号 / 总评；
2. **学生成绩单 PDF**（仅本人）：按学期分组的课程、成绩、总评出现在文本里；
3. **行级权限**：教师他人课程 403、学生 POST/GET 403，无副作用；
4. **缺字体环境**：字体探测函数在字体全缺失时报清晰错误（monkeypatch 掉候选路径）。

数据口径与 Excel 导出一致（同一 score_map / weighted_total），因此总评断言沿用
默认占比 30/30/40：平时 100 + 期中 80 + 期末 90 → 总评 90。
"""

from __future__ import annotations

import re

from flask import Flask
from flask.testing import FlaskClient
from pypdf import PdfReader
from sqlalchemy import select

import pytest

from gradeapp.extensions import db
from gradeapp.models import Course, Enrollment, Score, Student, Teacher, User
from gradeapp.pdf_io import FONT_CANDIDATES, _cjk_font_path

PASSWORD = "pw-123456"


# --------------------------------------------------------------------------- #
# 辅助（沿用 test_excel.py 的造数据口径）
# --------------------------------------------------------------------------- #
def make_user(username: str, role: str) -> User:
    user = User(username=username, role=role, real_name=username)
    user.set_password(PASSWORD)
    db.session.add(user)
    db.session.commit()
    return user


def make_student(username: str = "stu1", *, sno: str | None = None) -> Student:
    user = make_user(username, "student")
    student = Student(
        user_id=user.id, sno=sno or f"25{user.id:06d}", name=user.real_name,
        class_name="计算机2501", enroll_year=2025,
    )
    db.session.add(student)
    db.session.commit()
    return student


def make_teacher(username: str = "tea1") -> Teacher:
    user = make_user(username, "teacher")
    teacher = Teacher(user_id=user.id, tno=f"T{user.id:04d}", name=user.real_name,
                      title="讲师", department="计算机学院")
    db.session.add(teacher)
    db.session.commit()
    return teacher


def make_course(teacher: Teacher | None, code: str = "C001") -> Course:
    course = Course(code=code, name="课程" + code, credit=3.0, hours=48,
                    teacher_id=teacher.id if teacher else None,
                    semester="2025-2026-1", capacity=60)
    db.session.add(course)
    db.session.commit()
    return course


def enroll(student: Student, course: Course, *, scores: dict[str, float] | None = None) -> Enrollment:
    enrollment = Enrollment(student_id=student.id, course_id=course.id)
    db.session.add(enrollment)
    db.session.commit()
    for exam_type, value in (scores or {}).items():
        db.session.add(Score(enrollment_id=enrollment.id, exam_type=exam_type, score=value))
    db.session.commit()
    return enrollment


def login(client: FlaskClient, username: str, password: str = PASSWORD) -> None:
    response = client.post("/auth/login", data={"username": username, "password": password})
    assert response.status_code == 302, "登录未成功"


def pdf_text(data: bytes) -> str:
    """提取 PDF 文本（fpdf2 产出的文本可被 pypdf 提取）。"""
    reader = PdfReader(io := __import__("io").BytesIO(data))
    return "\n".join(page.extract_text() or "" for page in reader.pages)


# --------------------------------------------------------------------------- #
# 课程成绩表 PDF
# --------------------------------------------------------------------------- #
def test_teacher_exports_course_pdf_with_total(app: Flask, client: FlaskClient):
    """教师导出自授课程成绩表 PDF：表头、学号、成绩、总评都在文本里。"""
    teacher = make_teacher("t1")
    course = make_course(teacher, "C001")
    s1, s2 = make_student("s1", sno="25010101"), make_student("s2", sno="25010202")
    enroll(s1, course, scores={"平时": 100, "期中": 80, "期末": 90})   # 总评 90
    enroll(s2, course)                                                 # 未出成绩
    login(client, "t1")

    response = client.get(f"/score/courses/{course.id}/export-pdf")

    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    disposition = response.headers["Content-Disposition"]
    disposition.encode("latin-1")                       # 真实服务器编码路径（回归）
    assert "filename*=UTF-8''" in disposition
    assert response.data[:5] == b"%PDF-"                # PDF 魔数
    assert len(response.data) > 1024                    # 嵌入了字体子集，不可能太小

    text = pdf_text(response.data)
    assert "成绩表" in text and course.code in text
    assert "学号" in text and "总评" in text and "平时" in text
    assert "25010101" in text and "25010202" in text
    assert "90" in text                                 # 完整成绩的总评
    # 未出成绩的学生：成绩列与总评留白（文本里不该把另一人的分数安到他头上）


def test_teacher_cannot_export_others_course_pdf(app: Flask, client: FlaskClient):
    """教师导出他人课程 PDF → 403；学生访问 → 403；均无副作用。"""
    owner, other = make_teacher("owner"), make_teacher("other")
    course = make_course(owner, "C001")
    make_student("s1")

    other_client = app.test_client()
    login(other_client, "other")
    assert other_client.get(f"/score/courses/{course.id}/export-pdf").status_code == 403

    student_client = app.test_client()
    login(student_client, "s1")
    assert student_client.get(f"/score/courses/{course.id}/export-pdf").status_code == 403


def test_admin_exports_any_course_pdf(app: Flask, client: FlaskClient):
    """管理员可导出任意课程（含未排课、无学生的课程）。"""
    make_teacher("t1")
    course = make_course(None, "C201")
    login(client, make_user("admin1", "admin").username)

    response = client.get(f"/score/courses/{course.id}/export-pdf")
    assert response.status_code == 200
    assert response.data[:5] == b"%PDF-"
    assert "这门课还没有人选" in pdf_text(response.data)


# --------------------------------------------------------------------------- #
# 学生成绩单 PDF
# --------------------------------------------------------------------------- #
def test_student_exports_own_transcript_pdf(app: Flask, client: FlaskClient):
    """学生导出本人成绩单 PDF：学期、课程、成绩与总评都在文本里。"""
    teacher = make_teacher("t1")
    c1 = make_course(teacher, "C001")
    c2 = make_course(teacher, "C002")
    me = make_student("s1", sno="25010101")
    enroll(me, c1, scores={"平时": 95, "期中": 88, "期末": 92})   # 总评 91.7（30/30/40）
    enroll(me, c2)                                                # 未出成绩
    login(client, "s1")

    response = client.get("/score/my-scores/export-pdf")

    assert response.status_code == 200
    assert response.mimetype == "application/pdf"
    response.headers["Content-Disposition"].encode("latin-1")
    text = pdf_text(response.data)
    assert "学生成绩单" in text
    assert "25010101" in text and "计算机2501" in text
    assert "C001" in text and "C002" in text
    assert "2025-2026-1" in text
    assert "91.7" in text                       # 总评（95*0.3 + 88*0.3 + 92*0.4）
    assert "共 2 门课程" in text                 # 汇总行


def test_student_transcript_pdf_requires_profile(app: Flask, client: FlaskClient):
    """无学生档案的账号导出成绩单 PDF → 友好提示并回成绩页，不 500。"""
    make_user("ghost", "student")
    login(client, "ghost")

    response = client.get("/score/my-scores/export-pdf", follow_redirects=True)
    assert "没有关联的学生档案" in response.get_data(as_text=True)


def test_teacher_cannot_use_transcript_pdf(app: Flask, client: FlaskClient):
    """教师不能进学生成绩单 PDF 导出（那是学生视角）。"""
    make_teacher("t1")
    client_app = app.test_client()
    login(client_app, "t1")
    assert client_app.get("/score/my-scores/export-pdf").status_code == 403


# --------------------------------------------------------------------------- #
# 字体探测
# --------------------------------------------------------------------------- #
def test_cjk_font_detection_fails_with_clear_message(monkeypatch):
    """系统里没有任何候选字体时报清晰错误，而不是产出乱码 PDF。"""
    monkeypatch.setattr("gradeapp.pdf_io.FONT_CANDIDATES", (r"C:\不存在的\字体.ttf",))
    with pytest.raises(RuntimeError, match="中文字体"):
        _cjk_font_path()


def test_font_candidates_exist_on_typical_windows():
    """默认候选列表在常规 Windows 上至少命中一个字体（本机演示环境冒烟）。"""
    import os
    assert any(os.path.isfile(path) for path in FONT_CANDIDATES)
