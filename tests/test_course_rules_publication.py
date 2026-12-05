from datetime import datetime, time, timedelta
from io import BytesIO

from openpyxl import Workbook, load_workbook
from flask import template_rendered
from sqlalchemy import select

from gradeapp.extensions import db
from gradeapp.models import Enrollment, ScoreChange
from test_score import add_scores, enroll, login, make_course, make_student, make_teacher, make_user


def test_publication_controls_student_views_and_export(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    course.grades_published = False
    add_scores(entry, 平时=91, 期中=92, 期末=93)
    student_client = app.test_client()
    login(student_client, student.user.username)
    login(client, teacher.user.username)

    assert "未发布" in student_client.get("/score/my-scores").get_data(as_text=True)
    assert "93.0" not in student_client.get(f"/score/courses/{course.id}").get_data(as_text=True)
    workbook = load_workbook(BytesIO(student_client.get("/score/my-scores/export").data))
    assert workbook.active.cell(2, 8).value is None
    assert student_client.post(f"/score/courses/{course.id}/publication", data={"action": "publish"}).status_code == 403
    assert client.post(f"/score/courses/{course.id}/publication", data={"action": "publish"}).status_code == 302
    assert "93.0" in student_client.get("/score/my-scores").get_data(as_text=True)
    client.post(f"/score/courses/{course.id}/scores", data={"exam_type": "期末", f"score_{entry.id}": "94"})
    assert "94.0" not in student_client.get("/score/my-scores").get_data(as_text=True)
    assert not db.session.get(type(course), course.id).grades_published


def test_unpublished_scores_are_hidden_from_student_outputs(app, client):
    from test_pdf import pdf_text

    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=91, 期中=92, 期末=93)
    course.grades_published = False
    db.session.commit()
    login(client, student.user.username)
    contexts = []

    def capture(sender, template, context, **extra):
        if template.name == "report/overview.html":
            contexts.append(context)

    with template_rendered.connected_to(capture, app):
        assert client.get('/report/overview').status_code == 200
    assert contexts[-1]['summary']['graded'] == 0
    assert contexts[-1]['summary']['average'] is None
    assert contexts[-1]['course_chart'] == []
    assert all(item['count'] == 0 for item in contexts[-1]['distribution'])
    assert all(value is None for value in list(load_workbook(BytesIO(client.get('/score/my-scores/export').data)).active.values)[1][5:])
    assert '92.1' not in pdf_text(client.get('/score/my-scores/export-pdf').data)
    course.grades_published = True
    db.session.commit()
    with template_rendered.connected_to(capture, app):
        client.get('/report/overview')
    assert contexts[-1]['summary']['average'] == 92.1
    assert '92.1' in pdf_text(client.get('/score/my-scores/export-pdf').data)


def test_actual_changes_retract_and_audit_is_visible_only_to_authorized_users(app, client):
    teacher = make_teacher()
    other = make_teacher('other')
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=91, 期中=92, 期末=93)
    login(client, teacher.user.username)
    url = f'/score/courses/{course.id}'
    client.post(url + '/scores', data={'exam_type': '期末', f'score_{entry.id}': '93'})
    client.post(url + '/weights', data={'weight_regular': 30, 'weight_midterm': 30, 'weight_final': 40})
    wb = Workbook()
    wb.active.append(['学号', '期末'])
    wb.active.append([student.sno, 93])
    data = BytesIO()
    wb.save(data)
    data.seek(0)
    client.post(url + '/import', data={'file': (data, 'scores.xlsx')})
    assert db.session.get(type(course), course.id).grades_published
    assert db.session.scalars(select(ScoreChange)).all() == []
    client.post(url + '/scores', data={'exam_type': '期末', f'score_{entry.id}': '94'})
    assert not db.session.get(type(course), course.id).grades_published
    page = client.get(url).get_data(as_text=True)
    assert 'href="#score-changes"' in page and 'id="score-changes"' in page
    assert student.sno in page and '94.0' in page and teacher.user.username in page
    other_client = app.test_client()
    login(other_client, other.user.username)
    assert other_client.get(url).status_code == 403
    student_client = app.test_client()
    login(student_client, student.user.username)
    assert '成绩变更记录' not in student_client.get(url).get_data(as_text=True)


def test_enrollment_rules_and_admin_cannot_bypass(app, client):
    teacher = make_teacher()
    previous = make_course(teacher, "PRE", semester="2024-2025-1")
    course = make_course(teacher, "NEW")
    student = make_student()
    course.enrollment_start = datetime.now() + timedelta(days=1)
    db.session.commit()
    login(client, student.user.username)
    url = f"/score/enroll/{course.id}"
    assert "尚未开放" in client.post(url, follow_redirects=True).get_data(as_text=True)
    course.enrollment_start = None
    course.enrollment_end = datetime.now() - timedelta(seconds=1)
    db.session.commit()
    assert "选课已结束" in client.post(url, follow_redirects=True).get_data(as_text=True)
    admin_client = app.test_client()
    login(admin_client, make_user("rule-admin", "admin").username)
    response = admin_client.post(f"/score/courses/{course.id}/enroll", data={"student_id": student.id}, follow_redirects=True)
    assert "选课已结束" in response.get_data(as_text=True)
    course.enrollment_end = None
    course.prerequisite_id = previous.id
    db.session.commit()
    assert "先修课程" in client.post(url, follow_redirects=True).get_data(as_text=True)
    prior = enroll(student, previous)
    add_scores(prior, 平时=60, 期中=60, 期末=60)
    previous.grades_published = False
    db.session.commit()
    assert "先修课程" in client.post(url, follow_redirects=True).get_data(as_text=True)
    previous.grades_published = True
    conflict = make_course(teacher, "BUSY")
    conflict.weekday, conflict.class_start, conflict.class_end = 1, time(9), time(10)
    course.weekday, course.class_start, course.class_end = 1, time(9, 30), time(10, 30)
    enroll(student, conflict)
    assert "冲突" in client.post(url, follow_redirects=True).get_data(as_text=True)
    course.class_start, course.class_end = time(10), time(11)
    app.config["MAX_SEMESTER_CREDITS"] = 5
    db.session.commit()
    assert "学分上限" in client.post(url, follow_redirects=True).get_data(as_text=True)
    app.config["MAX_SEMESTER_CREDITS"] = 6
    assert "已选上课程" in client.post(url, follow_redirects=True).get_data(as_text=True)
    assert db.session.scalar(select(Enrollment).where(Enrollment.student_id == student.id, Enrollment.course_id == course.id))


def test_upgrade_and_downgrade_course_rules(tmp_path):
    from gradeapp import create_app
    from sqlalchemy import inspect

    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'migration.sqlite').as_posix()}"})
    runner = app.test_cli_runner()
    result = runner.invoke(args=["db", "upgrade", "e41b62d7a915"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        from sqlalchemy import text
        db.session.execute(text("INSERT INTO course (code, name, credit, hours, semester, capacity) VALUES ('OLD', 'old course', 3, 48, '2025-2026-1', 10)"))
        db.session.execute(text("INSERT INTO user (id, username, password_hash, role, real_name, is_active, created_at) VALUES (1, 'old', 'hash', 'student', 'student', 1, CURRENT_TIMESTAMP)"))
        db.session.execute(text("INSERT INTO student (id, user_id, sno, name) VALUES (1, 1, '25010101', 'student')"))
        db.session.execute(text("INSERT INTO enrollment (id, student_id, course_id, enrolled_at) VALUES (1, 1, 1, CURRENT_TIMESTAMP)"))
        db.session.execute(text("INSERT INTO score (enrollment_id, exam_type, score, updated_at) VALUES (1, '期末', 87, CURRENT_TIMESTAMP)"))
        db.session.commit()
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        columns = {column["name"] for column in inspect(db.engine).get_columns("course")}
        assert {"grades_published", "prerequisite_id", "class_start"} <= columns
        assert db.session.execute(text("SELECT grades_published FROM course WHERE code = 'OLD'")).scalar_one() == 1
        assert db.session.execute(text("SELECT score FROM score WHERE enrollment_id = 1")).scalar_one() == 87
    result = runner.invoke(args=["db", "downgrade", "e41b62d7a915"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        columns = {column["name"] for column in inspect(db.engine).get_columns("course")}
        assert "grades_published" not in columns
