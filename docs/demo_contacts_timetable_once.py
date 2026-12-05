"""One-time, reviewable database backup, migration and demo data operation."""
import hashlib
import json
import os
import random
import sqlite3
import sys
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / "instance" / "gradeapp.sqlite"
sys.path.insert(0, str(ROOT))


def connect(readonly=False):
    return sqlite3.connect(DB.resolve().as_uri() + ("?mode=ro" if readonly else "?mode=rw"), uri=True)


def columns(conn, table):
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def protected(conn):
    result = {}
    for table, fields in (("user", "id, password_hash"), ("enrollment", "*"), ("score", "*")):
        rows = conn.execute(f'SELECT {fields} FROM "{table}" ORDER BY id').fetchall()
        result[table] = hashlib.sha256(repr(rows).encode()).hexdigest()
    return result


def summary(conn):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    result = {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0]
              for t in ("user", "student", "teacher", "course", "enrollment", "score", "score_change") if t in tables}
    result["revision"] = conn.execute("SELECT version_num FROM alembic_version ORDER BY version_num").fetchall()
    result["semesters"] = conn.execute("SELECT semester, count(*) FROM course GROUP BY semester ORDER BY semester").fetchall()
    if {"email", "phone"} <= columns(conn, "user"):
        result["contacts"] = conn.execute("""SELECT
            sum(CASE WHEN email IS NOT NULL AND email != '' THEN 1 ELSE 0 END),
            sum(CASE WHEN phone IS NOT NULL AND phone != '' THEN 1 ELSE 0 END),
            sum(CASE WHEN email IS NOT NULL AND email != '' AND phone IS NOT NULL AND phone != '' THEN 1 ELSE 0 END),
            sum(CASE WHEN (email IS NULL OR email = '') AND (phone IS NULL OR phone = '') THEN 1 ELSE 0 END)
            FROM user""").fetchone()
    if {"weekday", "class_start", "class_end"} <= columns(conn, "course"):
        result["scheduled"] = conn.execute("SELECT count(*) FROM course WHERE weekday IS NOT NULL AND class_start IS NOT NULL AND class_end IS NOT NULL").fetchone()[0]
        result["partial_schedules"] = conn.execute("SELECT count(*) FROM course WHERE (weekday IS NOT NULL OR class_start IS NOT NULL OR class_end IS NOT NULL) AND (weekday IS NULL OR class_start IS NULL OR class_end IS NULL)").fetchone()[0]
    return result


def conflicts(conn):
    overlap = """a.semester=b.semester AND a.id<b.id AND a.weekday=b.weekday
        AND a.class_start<b.class_end AND b.class_start<a.class_end
        AND a.start_week<=b.end_week AND b.start_week<=a.end_week"""
    teacher = conn.execute(f"SELECT a.id,b.id FROM course a JOIN course b ON {overlap} AND a.teacher_id=b.teacher_id WHERE a.teacher_id IS NOT NULL").fetchall()
    student = conn.execute(f"SELECT DISTINCT a.id,b.id FROM course a JOIN course b ON {overlap} JOIN enrollment ea ON ea.course_id=a.id JOIN enrollment eb ON eb.course_id=b.id AND eb.student_id=ea.student_id").fetchall()
    return {"teacher": teacher, "student": student}


def main():
    if not DB.is_file():
        raise RuntimeError(f"Database missing: {DB}")
    with connect(True) as conn:
        before = summary(conn)
        print("BEFORE", json.dumps(before, ensure_ascii=False), flush=True)
        print("FOREIGN_KEYS_BEFORE", conn.execute("PRAGMA foreign_key_check").fetchall(), flush=True)
        if sys.argv[1:] != ["--execute"]:
            return
        if before["course"] != 42 or before.get("partial_schedules", 0):
            raise RuntimeError("Expected 42 courses and no partially configured schedules")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Existing foreign key violations")
        fingerprints = protected(conn)
        backup = DB.with_name(f"{DB.name}.backup-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex}.sqlite")
        fd = os.open(backup, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.close(fd)
        with sqlite3.connect(backup) as dest:
            conn.backup(dest)
            if dest.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Backup integrity check failed")
        print("BACKUP", backup, flush=True)

    from gradeapp import create_app
    from flask_migrate import upgrade
    app = create_app({"SQLALCHEMY_DATABASE_URI": "sqlite:///" + DB.resolve().as_posix()})
    limit = app.config.get("MAX_SEMESTER_CREDITS", 30)
    with app.app_context():
        upgrade(directory=str(ROOT / "migrations"))

    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("BEGIN IMMEDIATE")
        if protected(conn) != fingerprints:
            raise RuntimeError("Protected data changed during migration or concurrently")
        existing_conflicts = conflicts(conn)
        if any(existing_conflicts.values()):
            raise RuntimeError(f"Existing timetable conflicts: {existing_conflicts}")
        if conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError("Foreign key violations after migration")
        credits = conn.execute("""SELECT e.student_id,c.semester,round(sum(c.credit),2)
            FROM enrollment e JOIN course c ON c.id=e.course_id
            GROUP BY e.student_id,c.semester HAVING sum(c.credit)>? ORDER BY e.student_id,c.semester""", (limit or 1e100,)).fetchall()
        print("CREDIT_LIMIT", limit, "EXISTING_EXCESS", json.dumps(credits, ensure_ascii=False), flush=True)

        rng = random.Random(20261205)
        for (user_id,) in conn.execute('SELECT id FROM "user" ORDER BY id').fetchall():
            email = f"demo.user{user_id}@example.com" if rng.random() < .58 else None
            phone = f"0000000{user_id:04d}" if rng.random() < .58 and user_id <= 9999 else None
            conn.execute('UPDATE "user" SET email=CASE WHEN email IS NULL OR email=\'\' THEN coalesce(?,email) ELSE email END, phone=CASE WHEN phone IS NULL OR phone=\'\' THEN coalesce(?,phone) ELSE phone END WHERE id=?', (email, phone, user_id))

        courses = conn.execute("SELECT id,semester,weekday,class_start,class_end,location FROM course ORDER BY semester,id").fetchall()
        slots = [(day, f"{hour:02d}:00:00", f"{hour+2:02d}:00:00") for day in range(1, 8) for hour in (8, 10, 13, 15, 17, 19)]
        occupied = {}
        for course_id, semester, day, start, end, location in courses:
            if any(x is not None for x in (day, start, end)):
                if not all(x is not None for x in (day, start, end)):
                    raise RuntimeError(f"Partial schedule on course {course_id}")
                occupied.setdefault(semester, []).append((day, start, end))
        scheduled = 0
        for course_id, semester, day, start, end, location in courses:
            if day is not None:
                continue
            used = occupied.setdefault(semester, [])
            slot = next((s for s in slots if not any(s[0] == t[0] and s[1] < t[2] and t[1] < s[2] for t in used)), None)
            if slot is None:
                raise RuntimeError(f"No unique slot available for {semester}")
            used.append(slot)
            week_start, week_end = ((1, 20), (1, 16), (2, 17), (5, 20))[course_id % 4]
            conn.execute("UPDATE course SET weekday=?,class_start=?,class_end=?,start_week=?,end_week=?,location=CASE WHEN location IS NULL OR location='' THEN ? ELSE location END WHERE id=?", (*slot, week_start, week_end, f"教学楼{1 + course_id % 4}-{101 + course_id % 20}", course_id))
            scheduled += 1
        clashes = conflicts(conn)
        if any(clashes.values()) or conn.execute("PRAGMA foreign_key_check").fetchall():
            raise RuntimeError(f"Conflict or foreign key violation: {clashes}")
        if protected(conn) != fingerprints:
            raise RuntimeError("Protected data changed")
        after = summary(conn)
        print("AFTER", json.dumps(after, ensure_ascii=False), flush=True)
        print("NEW_SCHEDULES", scheduled, "WEEK_RANGES", conn.execute("SELECT start_week,end_week,count(*) FROM course GROUP BY start_week,end_week ORDER BY start_week,end_week").fetchall(), flush=True)
        print("CONFLICTS", clashes, "FOREIGN_KEYS", conn.execute("PRAGMA foreign_key_check").fetchall(), flush=True)
        conn.commit()
        print("COMMITTED", flush=True)
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    main()
