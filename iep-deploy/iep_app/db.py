import sqlite3
from pathlib import Path
from datetime import date, timedelta

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "progress.db"


def connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(DB_PATH,timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON"); db.execute("PRAGMA journal_mode=WAL")
    return db


def init_db():
    with connect() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, grade TEXT,
            case_manager TEXT, meeting_date TEXT, notes TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
            area TEXT NOT NULL, description TEXT NOT NULL, metric TEXT NOT NULL,
            target REAL NOT NULL, unit TEXT NOT NULL, FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL, goal_id INTEGER,
            observed_on TEXT NOT NULL, value REAL NOT NULL, setting TEXT, period TEXT,
            behavior TEXT, elopement INTEGER DEFAULT 0, noncompliance INTEGER DEFAULT 0,
            para_level TEXT, supervisor TEXT, notes TEXT DEFAULT '', source TEXT DEFAULT 'Manual entry',
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY(goal_id) REFERENCES goals(id) ON DELETE SET NULL
        );
        CREATE TABLE IF NOT EXISTS tracker_rows (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
            record_date TEXT NOT NULL, weekday TEXT, time_label TEXT, activity TEXT,
            behavior_s INTEGER, behavior_t INTEGER, adaptive_s INTEGER, adaptive_t INTEGER,
            sel_s INTEGER, sel_t INTEGER, elopement INTEGER, noncompliance INTEGER,
            para_level TEXT DEFAULT '', stayed TEXT DEFAULT '', notes TEXT DEFAULT '',
            attendance TEXT DEFAULT '', staff TEXT DEFAULT '',
            source_type TEXT DEFAULT '', source_file TEXT DEFAULT '',
            source_page INTEGER, source_sheet TEXT DEFAULT '', source_row INTEGER,
            review_status TEXT DEFAULT 'Needs review',
            CHECK (behavior_s IS NULL OR behavior_t IS NULL OR behavior_s <= behavior_t),
            CHECK (adaptive_s IS NULL OR adaptive_t IS NULL OR adaptive_s <= adaptive_t),
            CHECK (sel_s IS NULL OR sel_t IS NULL OR sel_s <= sel_t),
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS teacher_inputs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
            goal_area TEXT DEFAULT '', observed_on TEXT NOT NULL, teacher TEXT DEFAULT '',
            setting TEXT DEFAULT '', activity TEXT DEFAULT '', rating TEXT NOT NULL,
            strategies TEXT DEFAULT '', comment TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS student_teachers (
            id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL,
            teacher_name TEXT DEFAULT '', teacher_email TEXT NOT NULL, role TEXT DEFAULT 'Gen ed',
            UNIQUE(student_id,teacher_email),
            FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS sdi_rows (
 id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL, record_date TEXT NOT NULL,
 time_label TEXT, activity TEXT, service_location TEXT, plan_min REAL, actual_sdi_min REAL, staff TEXT,
 transition_prompt TEXT, task_min REAL, left_area TEXT, two_step_prompt TEXT, social_codes TEXT,
 safety_e INTEGER, safety_a INTEGER, notes TEXT DEFAULT '', source_file TEXT DEFAULT '',
 FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE);
 CREATE TABLE IF NOT EXISTS abc_rows (id INTEGER PRIMARY KEY AUTOINCREMENT, student_id INTEGER NOT NULL, record_date TEXT NOT NULL, time_label TEXT, setting TEXT, antecedent TEXT, behavior TEXT, duration TEXT, consequence TEXT, gained_avoided TEXT, outcome TEXT, possible_function TEXT, FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE);
 CREATE TABLE IF NOT EXISTS student_features (student_id INTEGER NOT NULL, feature TEXT NOT NULL, enabled INTEGER DEFAULT 0, PRIMARY KEY(student_id,feature), FOREIGN KEY(student_id) REFERENCES students(id) ON DELETE CASCADE);
 CREATE TABLE IF NOT EXISTS uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT, filename TEXT NOT NULL, uploaded_at TEXT NOT NULL,
            status TEXT NOT NULL, notes TEXT DEFAULT ''
        );
        """)
        if db.execute("SELECT COUNT(*) FROM students").fetchone()[0] == 0:
            students = [
                ("Avery Chen", "Grade 4", "Jordan Lee", "2026-10-14", "Fictional demo profile."),
                ("Miles Rivera", "Grade 6", "Sam Patel", "2026-11-02", "Fictional demo profile."),
                ("Noah Brooks", "Grade 3", "Jordan Lee", "2026-09-28", "Fictional demo profile."),
            ]
            db.executemany("INSERT INTO students(name,grade,case_manager,meeting_date,notes) VALUES(?,?,?,?,?)", students)
            goals = [
                (1,"Communication","Use a 4+ word request during structured activities","Percent of opportunities",80,"%"),
                (1,"Independence","Complete morning routine with no more than one prompt","Steps independent",6,"steps"),
                (2,"Academic","Solve single-step word problems independently","Percent correct",80,"%"),
                (2,"Behavior","Remain in assigned area during transitions","Successful transitions",4,"of 5"),
                (3,"Social","Initiate a peer interaction during a group activity","Initiations",3,"per session"),
                (3,"Behavior","Follow first direction within 30 seconds","Percent of directions",85,"%"),
            ]
            db.executemany("INSERT INTO goals(student_id,area,description,metric,target,unit) VALUES(?,?,?,?,?,?)", goals)
            today = date.today()
            rows=[]
            for student_id, goal_id, base, trend, lo, hi in [(1,1,48,1.4,35,88),(1,2,2,.13,1,6),(2,3,44,1.2,30,85),(2,4,2,.06,1,4),(3,5,1,.05,0,4),(3,6,50,1.0,35,90)]:
                for i in range(28):
                    val=max(lo,min(hi,base+trend*i+((i*7+goal_id*3)%9)-4))
                    d=today-timedelta(days=27-i)
                    rows.append((student_id,goal_id,d.isoformat(),round(val,1),["Classroom","Resource room","Community" if goal_id==4 else "Classroom"][i%3], ["AM","Midday","PM"][i%3], "Transition" if goal_id in (4,6) and i%4==0 else "", 1 if goal_id in (4,6) and i%11==0 else 0, 1 if goal_id==6 and i%7==0 else 0, ["Independent","Visual cue","Verbal prompt"][i%3], "Case manager", "Demo observation", "Seeded demo"))
            db.executemany("""INSERT INTO observations(student_id,goal_id,observed_on,value,setting,period,behavior,elopement,noncompliance,para_level,supervisor,notes,source) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",rows)


def rows(query, params=()):
    with connect() as db:
        return [dict(r) for r in db.execute(query, params).fetchall()]


def execute(query, params=()):
    with connect() as db:
        cur=db.execute(query,params)
        return cur.lastrowid
