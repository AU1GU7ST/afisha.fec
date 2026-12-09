"""SQLite repository. All role-sensitive operations are called through Bot."""
import sqlite3
from datetime import datetime, timezone

CATEGORIES = ('Учебные', 'Спортивные', 'Культурные', 'Карьерные')
FIELDS = ('title', 'description', 'date', 'time', 'place', 'category')
STATUSES = {'draft': 'Черновик', 'pending': 'На модерации', 'approved': 'Одобрено', 'rejected': 'Отклонено'}


class Database:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute('PRAGMA foreign_keys=ON')
        self.conn.executescript('''
        CREATE TABLE IF NOT EXISTS events (
          id INTEGER PRIMARY KEY, organizer_id INTEGER NOT NULL,
          title TEXT NOT NULL, description TEXT NOT NULL, date TEXT NOT NULL,
          time TEXT NOT NULL, place TEXT NOT NULL, category TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','pending','approved','rejected'))
        );
        CREATE TABLE IF NOT EXISTS registrations (
          event_id INTEGER NOT NULL REFERENCES events(id), student_id INTEGER NOT NULL,
          full_name TEXT NOT NULL, student_group TEXT NOT NULL, registered_at TEXT NOT NULL,
          PRIMARY KEY(event_id, student_id)
        );
        CREATE INDEX IF NOT EXISTS events_status_date ON events(status,date,time);
        CREATE INDEX IF NOT EXISTS registrations_student ON registrations(student_id,event_id);
        CREATE TABLE IF NOT EXISTS reminder_deliveries (
          event_id INTEGER NOT NULL, student_id INTEGER NOT NULL,
          event_start TEXT NOT NULL, hours_before INTEGER NOT NULL CHECK(hours_before IN (24,1)),
          random_id INTEGER NOT NULL, last_attempt TEXT NOT NULL, sent_at TEXT,
          PRIMARY KEY(event_id,student_id,event_start,hours_before),
          FOREIGN KEY(event_id,student_id) REFERENCES registrations(event_id,student_id) ON DELETE CASCADE
        );
        ''')

    def get(self, event_id):
        return self.conn.execute('SELECT * FROM events WHERE id=?', (event_id,)).fetchone()

    def create(self, uid, data):
        with self.conn:
            return self.conn.execute('INSERT INTO events(organizer_id,title,description,date,time,place,category) VALUES(?,?,?,?,?,?,?)', (uid, *(data[k] for k in FIELDS))).lastrowid

    def edit(self, event_id, uid, data):
        with self.conn:
            return self.conn.execute('UPDATE events SET title=?,description=?,date=?,time=?,place=?,category=?,status=\'draft\' WHERE id=? AND organizer_id=? AND status<>\'pending\'', (*(data[k] for k in FIELDS), event_id, uid)).rowcount == 1

    def submit(self, event_id, uid):
        with self.conn:
            return self.conn.execute("UPDATE events SET status='pending' WHERE id=? AND organizer_id=? AND status IN ('draft','rejected')", (event_id, uid)).rowcount == 1

    def moderate(self, event_id, status):
        if status not in ('approved','rejected'):
            raise ValueError('Invalid status')
        with self.conn:
            return self.conn.execute("UPDATE events SET status=? WHERE id=? AND status='pending'", (status, event_id)).rowcount == 1

    def list(self, mode, uid=0, filters=None, page=0, size=4):
        conditions, args = [], []
        if mode == 'public':
            conditions.append("status='approved'")
            for k, op in (('start','>='),('end','<='),('category','=')):
                if (filters or {}).get(k):
                    conditions.append(('category' if k == 'category' else 'date') + op + '?')
                    args.append(filters[k])
        elif mode == 'own':
            conditions.append('organizer_id=?'); args.append(uid)
        elif mode == 'pending':
            conditions.append("status='pending'")
        elif mode != 'all':
            raise ValueError('Invalid list mode')
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        total = self.conn.execute('SELECT COUNT(*) FROM events'+where, args).fetchone()[0]
        rows = self.conn.execute('SELECT * FROM events'+where+' ORDER BY date,time,id LIMIT ? OFFSET ?', (*args,size,page*size)).fetchall()
        return rows,total

    def is_registered(self, event_id, uid):
        return self.conn.execute('SELECT 1 FROM registrations WHERE event_id=? AND student_id=?', (event_id,uid)).fetchone() is not None

    def register(self, event_id, uid, profile):
        with self.conn:
            result = self.conn.execute('''INSERT OR IGNORE INTO registrations(event_id,student_id,full_name,student_group,registered_at)
                SELECT id,?,?,?,? FROM events WHERE id=? AND status='approved' ''',
                (uid,profile['full_name'],profile['student_group'],datetime.now(timezone.utc).isoformat(timespec='seconds'),event_id))
            return result.rowcount == 1

    def cancel_registration(self, event_id, uid):
        with self.conn:
            return self.conn.execute('DELETE FROM registrations WHERE event_id=? AND student_id=?', (event_id,uid)).rowcount == 1

    def my_registrations(self, uid, page=0, size=4):
        total = self.conn.execute('SELECT COUNT(*) FROM registrations WHERE student_id=?', (uid,)).fetchone()[0]
        rows = self.conn.execute('''SELECT e.* FROM events e JOIN registrations r ON r.event_id=e.id
            WHERE r.student_id=? ORDER BY e.date,e.time,e.id LIMIT ? OFFSET ?''', (uid,size,page*size)).fetchall()
        return rows,total

    def reminder_candidates(self, start_date, end_date):
        return self.conn.execute('''SELECT e.*, r.student_id FROM events e JOIN registrations r ON r.event_id=e.id
            WHERE e.status='approved' AND e.date BETWEEN ? AND ? ORDER BY e.date,e.time,e.id,r.student_id''', (start_date,end_date)).fetchall()

    def reminder_record(self, event_id, uid, event_start, hours):
        return self.conn.execute('SELECT * FROM reminder_deliveries WHERE event_id=? AND student_id=? AND event_start=? AND hours_before=?', (event_id,uid,event_start,hours)).fetchone()

    def reminder_attempt(self, event_id, uid, event_start, hours, random_id, now):
        with self.conn:
            self.conn.execute('''INSERT INTO reminder_deliveries(event_id,student_id,event_start,hours_before,random_id,last_attempt)
                VALUES(?,?,?,?,?,?) ON CONFLICT(event_id,student_id,event_start,hours_before)
                DO UPDATE SET last_attempt=excluded.last_attempt''', (event_id,uid,event_start,hours,random_id,now))

    def reminder_sent(self, event_id, uid, event_start, hours, now):
        with self.conn:
            self.conn.execute('UPDATE reminder_deliveries SET sent_at=? WHERE event_id=? AND student_id=? AND event_start=? AND hours_before=?', (now,event_id,uid,event_start,hours))

    def participants(self, event_id, page=None, size=15):
        sql = 'SELECT * FROM registrations WHERE event_id=? ORDER BY registered_at, student_id'
        args = (event_id,)
        if page is not None:
            sql += ' LIMIT ? OFFSET ?'; args += (size,page*size)
        return self.conn.execute(sql,args).fetchall()

    def count(self, event_id):
        return self.conn.execute('SELECT COUNT(*) FROM registrations WHERE event_id=?',(event_id,)).fetchone()[0]
