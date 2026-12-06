from sqlalchemy import inspect, select

from gradeapp import create_app
from gradeapp.extensions import db
from gradeapp.models import GradeReview
from gradeapp.review_notifications import GradeReviewRead
from test_score import add_scores, enroll, login, make_course, make_student, make_teacher, make_user


def dots(client, path="/"):
    return client.get(path).get_data(as_text=True).count('class="nav-menu__dot"')


def test_notifications_follow_review_and_course_ownership(app):
    teacher, other = make_teacher(), make_teacher("other-notify")
    student, stranger = make_student(), make_student("student-other-notify")
    course = make_course(teacher)
    entry = enroll(student, course)
    add_scores(entry, 平时=80)
    teacher_client, other_client = app.test_client(), app.test_client()
    student_client, stranger_client, admin_client = app.test_client(), app.test_client(), app.test_client()
    for client, user in ((teacher_client, teacher.user), (other_client, other.user),
                         (student_client, student.user), (stranger_client, stranger.user),
                         (admin_client, make_user("notify-admin", "admin"))):
        login(client, user.username)

    assert dots(teacher_client) == dots(student_client) == 0
    student_client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "平时", "description": "复查"})
    review = db.session.scalar(select(GradeReview))
    assert dots(teacher_client) == 2
    assert dots(teacher_client, "/grade-reviews/") == 2
    assert dots(student_client) == dots(other_client) == dots(admin_client) == 0
    course.teacher_id = other.id
    db.session.commit()
    assert dots(teacher_client) == 0
    assert dots(other_client) == 2
    other_client.post(f"/grade-reviews/{review.id}/handle", data={"decision": "rejected", "response": "已核对"})
    assert dots(other_client) == dots(stranger_client) == dots(admin_client) == 0
    assert dots(student_client) == 2
    assert dots(student_client, "/grade-reviews/") == 0
    assert db.session.get(GradeReviewRead, review.id) is not None
    assert dots(student_client) == 0
    assert dots(student_client, "/grade-reviews/") == 0

    student_client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "平时", "description": "再次复查"})
    second = db.session.scalar(select(GradeReview).where(GradeReview.status == "pending"))
    other_client.post(f"/grade-reviews/{second.id}/handle", data={"decision": "rejected", "response": "再次核对"})
    assert dots(student_client) == 2


def test_notification_migration_from_review_schema(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'notify.sqlite').as_posix()}"})
    runner = app.test_cli_runner()
    result = runner.invoke(args=["db", "upgrade", "f15a03d4c821"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        assert "grade_review_read" in inspect(db.engine).get_table_names()
    result = runner.invoke(args=["db", "downgrade", "f15a03d4c821"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        assert "grade_review_read" not in inspect(db.engine).get_table_names()
