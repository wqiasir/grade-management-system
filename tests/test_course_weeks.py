from datetime import time

from sqlalchemy import text

from gradeapp import create_app
from gradeapp.extensions import db
from gradeapp.models import Enrollment
from test_score import enroll, login, make_course, make_student, make_teacher, make_user


def course_data(course, **changes):
    data = {"code": course.code, "name": course.name, "credit": 3, "hours": 48,
            "semester": course.semester, "capacity": 60, "teacher_id": course.teacher_id or 0,
            "weekday": 1, "class_start": "09:00", "class_end": "10:00",
            "start_week": 1, "end_week": 20, "prerequisite_id": 0}
    data.update(changes)
    return data


def test_enrollment_week_boundaries_and_display(app, client):
    student = make_student()
    first = make_course(None, "FIRST")
    second = make_course(None, "SECOND")
    first.weekday = second.weekday = 1
    first.class_start = second.class_start = time(9)
    first.class_end = second.class_end = time(10)
    first.start_week, first.end_week = 1, 10
    second.start_week, second.end_week = 10, 20
    enroll(student, first)
    login(client, student.user.username)
    url = f"/score/enroll/{second.id}"
    assert "冲突" in client.post(url, follow_redirects=True).get_data(as_text=True)
    second.start_week = 11
    db.session.commit()
    assert "第 11–20 周" in client.get("/score/enroll").get_data(as_text=True)
    assert "已选上课程" in client.post(url, follow_redirects=True).get_data(as_text=True)
    assert db.session.query(Enrollment).filter_by(student_id=student.id, course_id=second.id).count() == 1


def test_edit_validates_weeks_and_protects_students_and_teachers(app, client):
    teacher = make_teacher()
    other_teacher = make_teacher("tea2")
    student = make_student()
    first = make_course(teacher, "FIRST")
    second = make_course(other_teacher, "SECOND")
    first.weekday, first.class_start, first.class_end = 1, time(9), time(10)
    first.start_week, first.end_week = 1, 10
    second.weekday, second.class_start, second.class_end = 1, time(9), time(10)
    second.start_week, second.end_week = 11, 20
    enroll(student, first)
    enroll(student, second)
    login(client, make_user("admin-weeks", "admin").username)
    url = f"/admin/courses/{second.id}/edit"
    for values in ({"start_week": 0}, {"end_week": 21}, {"start_week": 15, "end_week": 10}, {"start_week": ""}):
        assert client.post(url, data=course_data(second, **values)).status_code == 200
        assert (second.start_week, second.end_week) == (11, 20)
    response = client.post(url, data=course_data(second, start_week=10), follow_redirects=True)
    assert "已选学生的时间" in response.get_data(as_text=True)
    assert second.start_week == 11
    response = client.post(url, data=course_data(second, start_week=10, teacher_id=teacher.id), follow_redirects=True)
    assert "授课教师的时间" in response.get_data(as_text=True)
    assert second.teacher_id == other_teacher.id
    response = client.post(url, data=course_data(second, start_week=11, end_week=20), follow_redirects=True)
    assert "更新成功" in response.get_data(as_text=True)


def test_week_migration_preserves_old_data_and_downgrades(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'weeks.sqlite').as_posix()}"})
    runner = app.test_cli_runner()
    result = runner.invoke(args=["db", "upgrade", "b6f0d8224791"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        db.session.execute(text("INSERT INTO course (code, name, credit, hours, semester, capacity) VALUES ('OLD', 'old', 3, 48, '2025-2026-1', 10)"))
        db.session.commit()
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        assert db.session.execute(text("SELECT start_week, end_week FROM course WHERE code='OLD'")).one() == (1, 20)
    result = runner.invoke(args=["db", "downgrade", "b6f0d8224791"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        assert db.session.execute(text("SELECT name FROM course WHERE code='OLD'")).scalar_one() == "old"
