from datetime import time

from gradeapp.extensions import db
from gradeapp.models import Course, Enrollment, Student, Teacher, User


def user(username, role):
    account = User(username=username, role=role, real_name=username)
    account.set_password("password")
    db.session.add(account)
    db.session.flush()
    return account


def login(client, name):
    assert client.post('/auth/login', data={'username': name, 'password': 'password'}).status_code == 302


def test_timetable_isolation_and_week_display(app):
    accounts = [user(name, role) for name, role in [('teacher1', 'teacher'), ('teacher2', 'teacher'),
                                                    ('student1', 'student'), ('student2', 'student')]]
    teacher = Teacher(user=accounts[0], tno='T1', name='张老师')
    other_teacher = Teacher(user=accounts[1], tno='T2', name='李老师')
    student = Student(user=accounts[2], sno='S1', name='学生一')
    other_student = Student(user=accounts[3], sno='S2', name='学生二')
    own = Course(code='C1', name='本人课程', semester='2026-1', teacher=teacher, weekday=1,
                 class_start=time(9), class_end=time(10), location='教室A', start_week=2, end_week=3)
    unscheduled = Course(code='C2', name='待安排课程', semester='2026-1', teacher=teacher,
                         start_week=1, end_week=20)
    hidden = Course(code='C3', name='他人课程', semester='秘密学期', teacher=other_teacher)
    db.session.add_all([Enrollment(student=student, course=own), Enrollment(student=student, course=unscheduled),
                        Enrollment(student=other_student, course=hidden)])
    db.session.commit()

    client = app.test_client()
    login(client, 'student1')
    html = client.get('/score/timetable?week=2&student_id=2').get_data(as_text=True)
    assert '本人课程' in html and '待安排课程' in html
    assert '他人课程' not in html and '秘密学期' not in html
    assert '09:00' in html and '教室A' in html and '张老师' in html
    assert '第 2–3 周' in html and '时间未安排' in html
    assert 'timetable-card is-active' in html
    html = client.get('/score/timetable?week=4').get_data(as_text=True)
    assert 'timetable-card is-inactive' in html and '本周无课' in html
    assert '第 1 周' in client.get('/score/timetable?week=21').get_data(as_text=True)
    assert '他人课程' not in client.get('/score/timetable?semester=秘密学期').get_data(as_text=True)

    teacher_client = app.test_client()
    login(teacher_client, 'teacher1')
    html = teacher_client.get('/score/timetable?week=3').get_data(as_text=True)
    assert '本人课程' in html and '待安排课程' in html and '他人课程' not in html
    assert 'timetable-card is-active' in html


def test_timetable_permissions_and_empty_states(app):
    user('admin', 'admin')
    user('missing', 'student')
    teacher = Teacher(user=user('emptyteacher', 'teacher'), tno='T0', name='无课教师')
    db.session.add(teacher)
    db.session.commit()
    anonymous = app.test_client()
    assert anonymous.get('/score/timetable').status_code == 302
    admin = app.test_client()
    login(admin, 'admin')
    assert admin.get('/score/timetable').status_code == 403
    assert '/score/timetable' not in admin.get('/').get_data(as_text=True)
    missing = app.test_client()
    login(missing, 'missing')
    assert '没有关联的学生档案' in missing.get('/score/timetable').get_data(as_text=True)
    assert '/score/timetable' in missing.get('/').get_data(as_text=True)
    empty = app.test_client()
    login(empty, 'emptyteacher')
    assert '还没有授课课程' in empty.get('/score/timetable').get_data(as_text=True)
    assert '/score/timetable' in empty.get('/').get_data(as_text=True)
