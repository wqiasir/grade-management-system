"""成绩变更与成绩写入放在同一事务中。"""
from flask import g

from .extensions import db
from .models import ScoreChange


def record_change(enrollment, exam_type, old_score, new_score, source):
    if old_score == new_score:
        return False
    db.session.add(ScoreChange(
        course_id=enrollment.course_id, enrollment_id=enrollment.id,
        student_sno=enrollment.student.sno, student_name=enrollment.student.name,
        exam_type=exam_type, old_score=old_score, new_score=new_score,
        actor_id=g.user.id, actor_name=g.user.username, source=source,
    ))
    return True
