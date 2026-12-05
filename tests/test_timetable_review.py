from datetime import time

from gradeapp.extensions import db
from gradeapp.models import Course
from test_score import enroll, login, make_course, make_student, make_teacher, make_user


def test_semester_switch_and_partial_schedule_on_existing_page(app, client):
    student = make_student()
    older = make_course(None, 'OLD', name='旧学期课程', semester='2025-2026-2')
    newer = make_course(None, 'NEW', name='新学期课程', semester='2025-2026-10')
    older.weekday = 1
    enroll(student, older)
    enroll(student, newer)
    login(client, student.user.username)

    html = client.get('/score/timetable').get_data(as_text=True)
    assert '新学期课程' in html and '旧学期课程' not in html
    html = client.get('/score/timetable?semester=2025-2026-2&week=20').get_data(as_text=True)
    assert '旧学期课程' in html and '新学期课程' not in html
    assert '第 20 周' in html and '时间未安排' in html
    response = client.get('/score/enroll')
    assert response.status_code == 200
    assert '时间待安排' in response.get_data(as_text=True)


def test_create_teacher_conflict_and_default_weeks(app, client):
    teacher = make_teacher()
    existing = make_course(teacher, 'EXISTING')
    existing.weekday, existing.class_start, existing.class_end = 1, time(9), time(10)
    db.session.commit()
    login(client, make_user('review-admin', 'admin').username)
    data = {'code': 'NEW', 'name': '新课程', 'credit': 3, 'hours': 48,
            'semester': existing.semester, 'capacity': 60, 'teacher_id': teacher.id,
            'weekday': 1, 'class_start': '09:30', 'class_end': '10:30', 'prerequisite_id': 0}
    response = client.post('/admin/courses/create', data=data, follow_redirects=True)
    assert '授课教师的时间' in response.get_data(as_text=True)
    assert db.session.query(Course).filter_by(code='NEW').count() == 0
    data['class_start'], data['class_end'] = '10:00', '11:00'
    response = client.post('/admin/courses/create', data=data, follow_redirects=True)
    assert '创建成功' in response.get_data(as_text=True)
    course = db.session.query(Course).filter_by(code='NEW').one()
    assert (course.start_week, course.end_week) == (1, 20)
