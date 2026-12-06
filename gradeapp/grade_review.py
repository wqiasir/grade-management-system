"""已发布成绩的复查申请。"""
from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from flask_wtf import FlaskForm
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from wtforms import SelectField, TextAreaField
from wtforms.validators import DataRequired, Length

from .decorators import login_required, role_required
from .extensions import db
from .models import Course, Enrollment, EXAM_TYPES, GradeReview, Score, Student, utcnow
from .review_lock import lock_row
from .review_notifications import mark_reviews_read

bp = Blueprint("grade_review", __name__, url_prefix="/grade-reviews")


class ReviewForm(FlaskForm):
    exam_type = SelectField("复查类型", choices=[(x, x) for x in (*EXAM_TYPES, "总评")], validators=[DataRequired()])
    description = TextAreaField("申请说明", filters=[lambda x: x.strip() if x else ""], validators=[DataRequired(), Length(max=1000)])


class HandleForm(FlaskForm):
    decision = SelectField("处理结论", choices=[("approved", "通过"), ("rejected", "不通过")], validators=[DataRequired()])
    response = TextAreaField("处理意见", filters=[lambda x: x.strip() if x else ""], validators=[DataRequired(), Length(max=1000)])


@bp.get("/")
@role_required("student", "teacher", "admin")
def index():
    stmt = select(GradeReview).order_by(GradeReview.id.desc())
    enrollments = []
    if g.user.role == "student":
        stmt = stmt.where(GradeReview.student_user_id == g.user.id)
        if g.user.student:
            enrollments = db.session.scalars(select(Enrollment).join(Course).where(
                Enrollment.student_id == g.user.student.id, Course.grades_published.is_(True)
            ).order_by(Course.code)).all()
    elif g.user.role == "teacher":
        stmt = stmt.join(Course, GradeReview.course_id == Course.id).where(
            Course.teacher_id == (g.user.teacher.id if g.user.teacher else -1))
    reviews = db.session.scalars(stmt).all()
    if g.user.role == "student":
        mark_reviews_read(reviews)
    return render_template("grade_review/index.html", reviews=reviews,
                           enrollments=enrollments, form=ReviewForm(), handle_form=HandleForm(), exam_types=EXAM_TYPES)


@bp.post("/apply/<int:enrollment_id>")
@login_required
def apply(enrollment_id):
    if g.user.role != "student":
        abort(404)
    ids = db.session.execute(select(Enrollment.course_id, Enrollment.student_id).where(Enrollment.id == enrollment_id)).first()
    if not ids:
        abort(404)
    course = lock_row(Course, ids.course_id)
    student = lock_row(Student, ids.student_id)
    enrollment = lock_row(Enrollment, enrollment_id)
    if not course or not student or not enrollment or (enrollment.course_id, enrollment.student_id) != tuple(ids):
        abort(404)
    if student.user_id != g.user.id:
        abort(404)
    form = ReviewForm()
    if not form.validate_on_submit():
        flash("请选择有效类型并填写不超过 1000 字的申请说明。", "error")
    elif not course.grades_published:
        flash("课程成绩尚未发布。", "error")
    else:
        scores = {s.exam_type: s.score for s in db.session.scalars(
            select(Score).where(Score.enrollment_id == enrollment.id).with_for_update()
            .execution_options(populate_existing=True))}
        total = course.weighted_total(scores)
        valid = total is not None if form.exam_type.data == "总评" else form.exam_type.data in scores
        if not valid:
            flash("所选成绩不存在或总评尚无法计算。", "error")
        else:
            db.session.add(GradeReview(course_id=course.id, student_user_id=g.user.id,
                pending_enrollment_id=enrollment.id, course_code=course.code, course_name=course.name,
                semester=course.semester, student_sno=student.sno, student_name=student.name,
                exam_type=form.exam_type.data, description=form.description.data,
                score_snapshot=total if form.exam_type.data == "总评" else scores[form.exam_type.data],
                regular_snapshot=scores.get("平时") if form.exam_type.data == "总评" else None,
                midterm_snapshot=scores.get("期中") if form.exam_type.data == "总评" else None,
                final_snapshot=scores.get("期末") if form.exam_type.data == "总评" else None,
                weight_regular_snapshot=course.weight_regular if form.exam_type.data == "总评" else None,
                weight_midterm_snapshot=course.weight_midterm if form.exam_type.data == "总评" else None,
                weight_final_snapshot=course.weight_final if form.exam_type.data == "总评" else None))
            try:
                db.session.commit()
                flash("复查申请已提交。", "success")
            except IntegrityError:
                db.session.rollback()
                flash("该课程已有未完成的复查申请。", "error")
    return redirect(url_for("grade_review.index"))


@bp.post("/<int:review_id>/handle")
@login_required
def handle(review_id):
    if g.user.role != "teacher":
        abort(404)
    review = db.get_or_404(GradeReview, review_id)
    teacher = g.user.teacher
    course = db.session.get(Course, review.course_id) if review.course_id else None
    if not teacher or not course or course.teacher_id != teacher.id:
        abort(404)
    form = HandleForm()
    if not form.validate_on_submit():
        flash("请选择有效处理结论并填写不超过 1000 字的处理意见。", "error")
    else:
        enrollment_id = review.pending_enrollment_id
        exam_type = review.exam_type
        result = db.session.execute(update(GradeReview).where(
            GradeReview.id == review.id, GradeReview.status == "pending",
            GradeReview.course_id.in_(select(Course.id).where(Course.teacher_id == teacher.id))
        ).values(status="completed", pending_enrollment_id=None, decision=form.decision.data, response=form.response.data,
                 handler_name=g.user.real_name, handled_at=utcnow()))
        db.session.commit()
        flash("处理完成。" if result.rowcount else "申请已处理或课程已改派。", "success" if result.rowcount else "error")
        if result.rowcount and form.decision.data == "approved":
            return redirect(url_for("score.course_detail", course_id=course.id,
                                    exam=exam_type if exam_type in EXAM_TYPES else "期末",
                                    review_enrollment=enrollment_id, review_total=1 if exam_type == "总评" else None,
                                    _anchor=f"enrollment-{enrollment_id}"))
    return redirect(url_for("grade_review.index"))
