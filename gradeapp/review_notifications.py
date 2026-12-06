"""成绩复查导航提醒及学生已读记录。"""
from sqlalchemy import ForeignKey, Integer, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Mapped, mapped_column

from .extensions import db
from .models import Course, GradeReview


class GradeReviewRead(db.Model):
    __tablename__ = "grade_review_read"

    review_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("grade_review.id", ondelete="CASCADE"), primary_key=True
    )


def has_review_notification(user):
    if not user:
        return False
    if user.role == "teacher" and user.teacher:
        return bool(db.session.scalar(select(GradeReview.id).join(Course).where(
            Course.teacher_id == user.teacher.id, GradeReview.status == "pending"
        ).limit(1)))
    if user.role == "student":
        return bool(db.session.scalar(select(GradeReview.id).where(
            GradeReview.student_user_id == user.id, GradeReview.status == "completed",
            ~select(GradeReviewRead.review_id).where(GradeReviewRead.review_id == GradeReview.id).exists(),
        ).limit(1)))
    return False


def mark_reviews_read(reviews):
    ids = [review.id for review in reviews if review.status == "completed"]
    if not ids:
        return
    existing = set(db.session.scalars(select(GradeReviewRead.review_id).where(GradeReviewRead.review_id.in_(ids))))
    for review_id in ids:
        if review_id not in existing:
            try:
                with db.session.begin_nested():
                    db.session.add(GradeReviewRead(review_id=review_id))
                    db.session.flush()
            except IntegrityError:
                # Another request may have marked the same review concurrently.
                pass
    db.session.commit()
