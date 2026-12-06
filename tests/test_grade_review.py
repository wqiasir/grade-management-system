from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Event

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from gradeapp import create_app
from gradeapp.extensions import db
from gradeapp.models import GradeReview, Score, User
from test_score import add_scores, enroll, login, make_course, make_student, make_teacher, make_user


def test_review_workflow_and_reassignment(app, client):
    teacher = make_teacher()
    other = make_teacher("other")
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=80, 期中=85, 期末=90)
    student_client = app.test_client()
    other_client = app.test_client()
    admin_client = app.test_client()
    login(student_client, student.user.username)
    login(client, teacher.user.username)
    login(other_client, other.user.username)
    login(admin_client, make_user("admin-review", "admin").username)
    url = f"/grade-reviews/apply/{entry.id}"
    assert "总评" in student_client.get("/grade-reviews/").get_data(as_text=True)
    assert student_client.post(url, data={"exam_type": "总评", "description": "请复核"}).status_code == 302
    review = db.session.scalar(select(GradeReview))
    assert review and review.status == "pending"
    assert "已有未完成" in student_client.post(url, data={"exam_type": "期末", "description": "再次申请"}, follow_redirects=True).get_data(as_text=True)
    assert "请复核" in admin_client.get("/grade-reviews/").get_data(as_text=True)
    assert "请复核" not in other_client.get("/grade-reviews/").get_data(as_text=True)
    assert other_client.post(f"/grade-reviews/{review.id}/handle", data={"response": "已核对"}).status_code == 404
    assert other_client.post("/grade-reviews/999999/handle", data={"response": "已核对"}).status_code == 404
    assert admin_client.post(f"/grade-reviews/{review.id}/handle", data={"response": "已核对"}).status_code == 404
    course.teacher_id = other.id
    db.session.commit()
    assert client.post(f"/grade-reviews/{review.id}/handle", data={"response": "已核对"}).status_code == 404
    assert "请复核" in other_client.get("/grade-reviews/").get_data(as_text=True)
    assert "处理意见" in other_client.post(f"/grade-reviews/{review.id}/handle", data={"response": "  "}, follow_redirects=True).get_data(as_text=True)
    other_client.post(f"/grade-reviews/{review.id}/handle", data={"response": "核对无误", "decision": "rejected"})
    assert "核对无误" in student_client.get("/grade-reviews/").get_data(as_text=True)
    assert "处理结论：不通过" in student_client.get("/grade-reviews/").get_data(as_text=True)
    assert db.session.scalar(select(Score.score).where(Score.enrollment_id == entry.id, Score.exam_type == "期末")) == 90
    assert course.grades_published
    student_client.post(url, data={"exam_type": "期末", "description": "新的申请"})
    assert len(db.session.scalars(select(GradeReview)).all()) == 2


def test_review_validation_and_privacy(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    stranger = make_student("other")
    entry = enroll(student, course)
    add_scores(entry, 平时=70)
    login(client, student.user.username)
    stranger_client = app.test_client()
    login(stranger_client, stranger.user.username)
    url = f"/grade-reviews/apply/{entry.id}"
    assert stranger_client.post(url, data={"exam_type": "平时", "description": "x"}).status_code == 404
    assert stranger_client.post("/grade-reviews/apply/999999", data={"exam_type": "平时", "description": "x"}).status_code == 404
    for kind, description in [("总评", "x"), ("期末", "x"), ("非法", "x"), ("平时", " "), ("平时", "x" * 1001)]:
        client.post(url, data={"exam_type": kind, "description": description})
    course.grades_published = False
    db.session.commit()
    client.post(url, data={"exam_type": "平时", "description": "x"})
    assert db.session.scalars(select(GradeReview)).all() == []
    course.grades_published = True
    db.session.commit()
    client.post(url, data={"exam_type": "平时", "description": "私密内容"})
    assert "私密内容" not in stranger_client.get("/grade-reviews/").get_data(as_text=True)


@pytest.mark.parametrize("exam", ["平时", "总评"])
def test_approved_review_opens_student_grade_and_preserves_publication_rules(app, client, exam):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=80, 期中=85, 期末=90)
    student_client = app.test_client()
    login(student_client, student.user.username)
    login(client, teacher.user.username)
    student_client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": exam, "description": "复查"})
    review = db.session.scalar(select(GradeReview))
    handle_url = f"/grade-reviews/{review.id}/handle"
    for decision in ("", "invalid"):
        client.post(handle_url, data={"decision": decision, "response": "核实"})
        db.session.expire_all()
        assert review.status == "pending" and review.decision is None
    result = client.post(handle_url, data={"decision": "approved", "response": "需要调整"})
    assert result.status_code == 302 and f"#enrollment-{entry.id}" in result.location
    page = client.get(result.location).get_data(as_text=True)
    assert f'id="enrollment-{entry.id}"' in page
    assert f'name="score_{entry.id}"' in page
    assert ('总评由各项成绩和课程占比计算' in page) == (exam == "总评")
    assert f'value="{exam if exam != "总评" else "期末"}"' in page
    db.session.expire_all()
    assert review.decision == "approved" and review.status == "completed"
    assert course.grades_published
    assert "处理结论：通过" in student_client.get("/grade-reviews/").get_data(as_text=True)
    repeat = client.post(handle_url, data={"decision": "rejected", "response": "重复处理"})
    assert "/grade-reviews/" in repeat.location
    db.session.expire_all()
    assert review.decision == "approved"
    client.post(f"/score/courses/{course.id}/scores", data={"exam_type": "平时", f"score_{entry.id}": "81"})
    db.session.expire_all()
    assert not course.grades_published
    client.post(f"/score/courses/{course.id}/publication", data={"action": "publish"})
    db.session.expire_all()
    assert course.grades_published


def test_review_grade_save_does_not_overwrite_concurrent_classmate_change(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    target = make_student()
    classmate = make_student("classmate")
    target_entry = enroll(target, course)
    other_entry = enroll(classmate, course)
    add_scores(target_entry, 平时=80)
    add_scores(other_entry, 平时=70)
    student_client, other_teacher_client = app.test_client(), app.test_client()
    login(student_client, target.user.username)
    login(client, teacher.user.username)
    login(other_teacher_client, teacher.user.username)
    student_client.post(f"/grade-reviews/apply/{target_entry.id}", data={"exam_type": "平时", "description": "复查"})
    review = db.session.scalar(select(GradeReview))
    handle_page = client.get("/grade-reviews/").get_data(as_text=True)
    assert "学生将收到复查通过的通知" in handle_page and "另行保存" in handle_page
    result = client.post(f"/grade-reviews/{review.id}/handle", data={"decision": "approved", "response": "同意"})
    page = client.get(result.location).get_data(as_text=True)
    assert f'name="review_enrollment" value="{target_entry.id}"' in page
    assert f'name="score_{target_entry.id}"' in page
    assert f'name="score_{other_entry.id}"' not in page

    score_url = f"/score/courses/{course.id}/scores"
    other_teacher_client.post(score_url, data={"exam_type": "平时", f"score_{other_entry.id}": "95"})
    result = client.post(score_url, data={"exam_type": "平时", "review_enrollment": str(target_entry.id),
                                          f"score_{target_entry.id}": "82", f"score_{other_entry.id}": "70"})
    assert result.status_code == 302 and f"#enrollment-{target_entry.id}" in result.location
    db.session.expire_all()
    scores = {s.enrollment_id: s.score for s in db.session.scalars(select(Score).where(Score.exam_type == "平时"))}
    assert scores == {target_entry.id: 82, other_entry.id: 95}

    other_course = make_course(teacher, "OTHER")
    foreign_entry = enroll(classmate, other_course)
    for invalid, status in [("", 400), ("invalid", 400), (str(foreign_entry.id), 404), ("999999", 404)]:
        assert client.post(score_url, data={"exam_type": "平时", "review_enrollment": invalid,
                                            f"score_{target_entry.id}": "1"}).status_code == status
    db.session.expire_all()
    assert db.session.scalar(select(Score.score).where(Score.enrollment_id == target_entry.id)) == 82

    normal_page = client.get(f"/score/courses/{course.id}?exam=平时").get_data(as_text=True)
    assert f'name="score_{target_entry.id}"' in normal_page and f'name="score_{other_entry.id}"' in normal_page
    client.post(score_url, data={"exam_type": "平时", f"score_{target_entry.id}": "83", f"score_{other_entry.id}": "96"})
    db.session.expire_all()
    scores = {s.enrollment_id: s.score for s in db.session.scalars(select(Score).where(Score.exam_type == "平时"))}
    assert scores == {target_entry.id: 83, other_entry.id: 96}
    cleared = client.post(f"{score_url}/{target_entry.id}/clear", data={"exam_type": "平时", "review_enrollment": target_entry.id})
    page = client.get(cleared.location).get_data(as_text=True)
    assert f'name="score_{other_entry.id}"' not in page
    assert f'name="review_enrollment" value="{target_entry.id}"' in page


def test_deleted_course_and_student_preserve_records(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=70)
    login(client, student.user.username)
    client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "平时", "description": "保留记录"})
    admin = app.test_client()
    login(admin, make_user("review-admin", "admin").username)
    admin.post(f"/admin/courses/{course.id}/delete")
    review = db.session.scalar(select(GradeReview))
    assert review.course_id is None and review.status == "completed"
    assert "课程已删除" in client.get("/grade-reviews/").get_data(as_text=True)
    admin.post(f"/admin/students/{student.id}/delete")
    assert "保留记录" in admin.get("/grade-reviews/").get_data(as_text=True)
    assert db.session.get(GradeReview, review.id).student_user_id is None


def test_review_migration(tmp_path):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'review.sqlite').as_posix()}"})
    runner = app.test_cli_runner()
    assert runner.invoke(args=["db", "upgrade", "d4e7a92c1380"]).exit_code == 0
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    result = runner.invoke(args=["db", "downgrade", "d4e7a92c1380"])
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize("foreign_keys", [False, True])
def test_migration_preserves_legacy_orphans(tmp_path, foreign_keys):
    app = create_app({"TESTING": True, "SECRET_KEY": "test", "SQLALCHEMY_DATABASE_URI": f"sqlite:///{(tmp_path / 'orphans.sqlite').as_posix()}"})
    runner = app.test_cli_runner()
    assert runner.invoke(args=["db", "upgrade", "d4e7a92c1380"]).exit_code == 0
    with app.app_context():
        db.session.execute(text("INSERT INTO enrollment (id, student_id, course_id, enrolled_at) VALUES (42, 998, 999, CURRENT_TIMESTAMP)"))
        db.session.commit()
        if foreign_keys:
            db.session.execute(text("PRAGMA foreign_keys=ON"))
            db.session.commit()
        db.session.remove()
    result = runner.invoke(args=["db", "upgrade"])
    assert result.exit_code == 0, result.output
    with app.app_context():
        assert db.session.execute(text("SELECT course_id FROM enrollment WHERE id = 42")).scalar_one() == 999
        assert db.session.execute(text("SELECT version_num FROM alembic_version")).scalar_one() == "7b4c9a21e305"
        assert db.session.execute(text("PRAGMA foreign_keys")).scalar_one() == int(foreign_keys)
        if foreign_keys:
            db.session.execute(text("PRAGMA foreign_keys=OFF"))


@pytest.mark.parametrize("foreign_keys", [False, True])
def test_deletion_of_former_teacher_and_prerequisite(app, client, foreign_keys):
    if foreign_keys:
        db.session.execute(text("PRAGMA foreign_keys=ON"))
    teacher = make_teacher()
    replacement = make_teacher("new-teacher")
    prerequisite = make_course(teacher, "PREREQ")
    course = make_course(replacement, "NEXT")
    course.prerequisite_id = prerequisite.id
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=80)
    score = db.session.scalar(select(Score).where(Score.enrollment_id == entry.id))
    score.updated_by = teacher.user_id
    prerequisite.teacher_id = replacement.id
    db.session.commit()
    teacher_id, user_id, prerequisite_id, score_id = teacher.id, teacher.user_id, prerequisite.id, score.id
    login(client, make_user("delete-admin", "admin").username)
    assert client.post(f"/admin/teachers/{teacher_id}/delete").status_code == 302
    assert db.session.get(Score, score_id).updated_by is None
    assert db.session.get(User, user_id) is None
    assert client.post(f"/admin/courses/{prerequisite_id}/delete").status_code == 302
    db.session.expire_all()
    assert course.prerequisite_id is None
    assert db.session.get(Score, score_id).score == 80
    if foreign_keys:
        db.session.execute(text("PRAGMA foreign_keys=OFF"))


def test_removed_enrollment_closes_pending_review(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=70)
    login(client, student.user.username)
    client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "平时", "description": "复核"})
    db.session.delete(db.session.scalar(select(Score).where(Score.enrollment_id == entry.id)))
    db.session.commit()
    admin = app.test_client()
    login(admin, make_user("drop-review-admin", "admin").username)
    admin.post(f"/score/enrollments/{entry.id}/drop")
    review = db.session.scalar(select(GradeReview))
    assert review.status == "completed" and review.pending_enrollment_id is None
    assert "选课记录已删除" in review.response


def test_snapshot_survives_grade_and_weight_changes(app, client):
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=80, 期中=85, 期末=90)
    login(client, student.user.username)
    client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "总评", "description": "核对总评"})
    review = db.session.scalar(select(GradeReview))
    assert review.score_snapshot == 85.5
    assert (review.regular_snapshot, review.midterm_snapshot, review.final_snapshot) == (80, 85, 90)
    assert (review.weight_regular_snapshot, review.weight_midterm_snapshot, review.weight_final_snapshot) == (30, 30, 40)
    db.session.scalar(select(Score).where(Score.enrollment_id == entry.id, Score.exam_type == "期末")).score = 10
    course.weight_regular, course.weight_midterm, course.weight_final = 100, 0, 0
    db.session.commit()
    html = client.get("/grade-reviews/").get_data(as_text=True)
    assert "85.5" in html and "90.0 × 40%" in html
    assert db.session.get(GradeReview, review.id).score_snapshot == 85.5


@pytest.mark.parametrize("target", ["course", "student"])
def test_concurrent_apply_and_delete_preserves_history(app, monkeypatch, target):
    import gradeapp.admin as admin_module
    import gradeapp.grade_review as review_module

    assert db.session.execute(text("PRAGMA foreign_keys")).scalar_one() == 0

    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=70)
    admin_user = make_user("concurrent-admin", "admin")
    student_client, admin_client = app.test_client(), app.test_client()
    login(student_client, student.user.username)
    login(admin_client, admin_user.username)
    entry_id, course_id, student_id = entry.id, course.id, student.id
    locked, deleting, release = Event(), Event(), Event()
    original = review_module.lock_row

    def apply_lock(model, row_id):
        row = original(model, row_id)
        if model.__name__ == "Course":
            locked.set()
            assert release.wait(10)
        return row

    def delete_lock(model, row_id):
        deleting.set()
        return original(model, row_id)

    monkeypatch.setattr(review_module, "lock_row", apply_lock)
    monkeypatch.setattr(admin_module, "lock_row", delete_lock)
    delete_url = f"/admin/courses/{course_id}/delete" if target == "course" else f"/admin/students/{student_id}/delete"
    with ThreadPoolExecutor(max_workers=2) as pool:
        apply_future = pool.submit(student_client.post, f"/grade-reviews/apply/{entry_id}", data={"exam_type": "平时", "description": "并发复核"})
        assert locked.wait(10)
        delete_future = pool.submit(admin_client.post, delete_url)
        assert deleting.wait(10)
        release.set()
        assert apply_future.result(timeout=15).status_code == 302
        assert delete_future.result(timeout=15).status_code == 302
    db.session.expire_all()
    review = db.session.scalar(select(GradeReview))
    assert review.status == "completed" and review.pending_enrollment_id is None
    assert (review.course_id if target == "course" else review.student_user_id) is None
    assert abs((datetime.now(timezone.utc).replace(tzinfo=None) - review.handled_at.replace(tzinfo=None)).total_seconds()) < 30
    assert "并发复核" in admin_client.get("/grade-reviews/").get_data(as_text=True)


def test_foreign_keys_reject_orphan_pending_review(app):
    db.session.execute(text("PRAGMA foreign_keys=ON"))
    teacher = make_teacher()
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    review = GradeReview(course_id=course.id, student_user_id=student.user_id,
                         pending_enrollment_id=entry.id, course_code=course.code, course_name=course.name,
                         semester=course.semester, student_sno=student.sno, student_name=student.name,
                         exam_type="平时", description="复核", score_snapshot=70)
    db.session.add(review)
    db.session.commit()
    db.session.delete(entry)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    review.pending_enrollment_id = 999999
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
    db.session.execute(text("PRAGMA foreign_keys=OFF"))


def test_deleted_course_id_reuse_does_not_expose_history(app, client):
    teacher = make_teacher()
    other = make_teacher("replacement")
    course = make_course(teacher)
    student = make_student()
    entry = enroll(student, course)
    add_scores(entry, 平时=70)
    login(client, student.user.username)
    client.post(f"/grade-reviews/apply/{entry.id}", data={"exam_type": "平时", "description": "旧课程隐私"})
    admin = app.test_client()
    login(admin, make_user("reuse-admin", "admin").username)
    old_id = course.id
    admin.post(f"/admin/courses/{old_id}/delete")
    replacement = make_course(other, "REPLACEMENT")
    assert replacement.id == old_id
    other_client = app.test_client()
    login(other_client, other.user.username)
    assert "旧课程隐私" not in other_client.get("/grade-reviews/").get_data(as_text=True)
    assert "旧课程隐私" in admin.get("/grade-reviews/").get_data(as_text=True)
