import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from bot import Bot
from config import load_env
from db import Database
from reminders import Reminders
from vk import VK, VKError


class FakeVK:
    def __init__(self):
        self.messages = []
        self.attempts = []
        self.fail = False

    def send(self, uid, text, buttons=None, attachment=None, random_id=None):
        if random_id is not None:
            self.attempts.append(random_id)
            if self.fail:
                raise VKError('temporary failure')
        self.messages.append((uid, text, buttons, random_id))


class ReminderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'data.sqlite3'
        self.db = Database(self.path)
        self.vk = FakeVK()
        self.tz = ZoneInfo('Europe/Moscow')
        self.now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        self.start = self.now + timedelta(days=2)
        self.users = {1: {'role':'organizer','full_name':'Organizer','student_group':''},
                      2: {'role':'student','full_name':'Student','student_group':'ИТ-21'},
                      3: {'role':'student','full_name':'Other','student_group':'ИТ-22'},
                      4: {'role':'admin','full_name':'Admin','student_group':''}}
        self.bot = Bot(self.vk, self.db, self.users, self.tz)
        local = self.start.astimezone(self.tz)
        self.event = self.db.create(1, dict(title='Турнир', description='Описание', date=local.date().isoformat(), time=local.strftime('%H:%M'), place='Зал', category='Спортивные'))
        self.db.submit(self.event,1)
        self.db.moderate(self.event,'approved')
        self.reminders = Reminders(self.vk, self.db, self.users, self.tz)

    def tearDown(self):
        self.db.conn.close()
        self.temp.cleanup()

    def action(self, uid, a, **kw):
        self.bot.handle({'from_id':uid,'peer_id':uid,'payload':json.dumps({'a':a,**kw})})

    def register(self, uid=2):
        self.action(uid,'register',id=self.event)
        self.action(uid,'confirm_register',id=self.event)

    def cancel(self, uid=2):
        self.action(uid,'cancel_registration',id=self.event)
        self.action(uid,'confirm_cancel_registration',id=self.event)

    def sent(self):
        return [m for m in self.vk.messages if m[3] is not None]

    def test_my_registrations_cancel_and_register_again(self):
        self.register()
        self.register(3)
        self.action(2,'my_registrations')
        self.assertIn('Турнир', self.vk.messages[-1][1])
        self.action(2,'cancel_registration',id=self.event)
        self.assertEqual(self.db.count(self.event),2)
        self.action(2,'confirm_cancel_registration',id=self.event)
        self.assertEqual(self.db.count(self.event),1)
        self.assertFalse(self.db.is_registered(self.event,2))
        self.assertTrue(self.db.is_registered(self.event,3))
        self.action(2,'my_registrations')
        self.assertIn('пока нет записей', self.vk.messages[-1][1])
        self.register()
        self.assertEqual(self.db.count(self.event),2)

    def test_cancel_requires_confirmation_and_own_registration(self):
        self.register()
        self.action(2,'confirm_cancel_registration',id=self.event)
        self.cancel(3)
        self.cancel(4)
        self.action(2,'cancel_registration',id=self.event)
        self.action(2,'my_registrations')
        self.action(2,'confirm_cancel_registration',id=self.event)
        self.assertTrue(self.db.is_registered(self.event,2))

    def test_24_and_1_hour_no_duplicates_after_restart(self):
        self.register()
        self.assertEqual(self.reminders.check(self.start-timedelta(hours=24,seconds=1)),0)
        self.reminders.check(self.start-timedelta(hours=24))
        self.reminders.check(self.start-timedelta(hours=23))
        self.assertEqual(len(self.sent()),1)
        self.assertIn('24 часов',self.sent()[0][1])
        self.db.conn.close()
        self.db = Database(self.path)
        self.reminders = Reminders(self.vk,self.db,self.users,self.tz)
        self.reminders.check(self.start-timedelta(hours=2))
        self.reminders.check(self.start-timedelta(hours=1))
        self.reminders.check(self.start-timedelta(minutes=1))
        self.assertEqual(len(self.sent()),2)
        self.assertIn('часа',self.sent()[1][1])
        self.assertTrue(all(m[0]==2 for m in self.sent()))

    def test_cancel_stops_reminders_and_removes_delivery_rows(self):
        self.register()
        self.reminders.check(self.start-timedelta(hours=24))
        self.cancel()
        self.reminders.check(self.start-timedelta(hours=1))
        self.assertEqual(len(self.sent()),1)
        self.assertEqual(self.db.conn.execute('SELECT COUNT(*) FROM reminder_deliveries').fetchone()[0],0)

    def test_upgrade_existing_database_preserves_registrations(self):
        self.register()
        self.db.conn.execute('DROP TABLE reminder_deliveries')
        self.db.conn.commit()
        self.db.conn.close()
        self.db = Database(self.path)
        self.assertTrue(self.db.is_registered(self.event,2))
        self.assertEqual(self.db.get(self.event)['status'],'approved')
        self.reminders = Reminders(self.vk,self.db,self.users,self.tz)
        self.reminders.check(self.start-timedelta(hours=24))
        self.assertEqual(len(self.sent()),1)

    def test_skip_past_and_unapproved_events(self):
        self.register()
        self.reminders.check(self.start)
        self.assertEqual(len(self.sent()),0)
        self.db.conn.execute("UPDATE events SET status='pending' WHERE id=?",(self.event,))
        self.db.conn.commit()
        self.reminders.check(self.start-timedelta(hours=1))
        self.assertEqual(len(self.sent()),0)
        # A registered student can still cancel a temporarily unpublished event.
        self.cancel()
        self.assertEqual(self.db.count(self.event),0)

    def test_late_start_only_current_window(self):
        self.register()
        self.reminders.check(self.start-timedelta(minutes=30))
        self.assertEqual(len(self.sent()),1)
        self.assertIn('часа',self.sent()[0][1])
        self.reminders.check(self.start+timedelta(minutes=1))
        self.assertEqual(len(self.sent()),1)

    def test_retry_uses_persisted_random_id(self):
        self.register()
        self.vk.fail=True
        when = self.start-timedelta(hours=24)
        self.reminders.check(when)
        self.reminders.check(when+timedelta(minutes=1))
        self.assertEqual(len(self.vk.attempts),1)
        self.vk.fail=False
        self.reminders.check(when+timedelta(minutes=5))
        self.assertEqual(len(self.sent()),1)
        self.assertEqual(len(self.vk.attempts),2)
        self.assertEqual(self.vk.attempts[0],self.vk.attempts[1])

    def test_rescheduled_event_uses_new_time(self):
        self.register()
        self.reminders.check(self.start-timedelta(hours=24))
        new_start = self.start+timedelta(days=2)
        local = new_start.astimezone(self.tz)
        e=self.db.get(self.event)
        data=dict(e); data.update(date=local.date().isoformat(),time=local.strftime('%H:%M'))
        self.db.edit(self.event,1,data)
        self.db.submit(self.event,1)
        self.db.moderate(self.event,'approved')
        self.reminders.check(self.start-timedelta(hours=1))
        self.assertEqual(len(self.sent()),1)
        self.reminders.check(new_start-timedelta(hours=24))
        self.assertEqual(len(self.sent()),2)

    def test_registration_closed_for_past_event(self):
        self.register()
        local = (self.now-timedelta(hours=2)).astimezone(self.tz)
        self.db.conn.execute('UPDATE events SET date=?,time=? WHERE id=?',(local.date().isoformat(),local.strftime('%H:%M'),self.event))
        self.db.conn.commit()
        self.register(3)
        self.cancel(2)
        self.assertTrue(self.db.is_registered(self.event,2))
        self.assertFalse(self.db.is_registered(self.event,3))


class ConfigAndVKTests(unittest.TestCase):
    def test_env_overrides_stale_process_values(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ,{'VK_TOKEN':'stale'}):
            path=Path(d)/'.env'; path.write_text('VK_TOKEN=fresh\n',encoding='utf-8')
            load_env(path)
            self.assertEqual(os.environ['VK_TOKEN'],'fresh')

    def test_vk_error_includes_detail_without_token(self):
        vk=VK('fake-secret',123,'5.199')
        with patch.object(vk.session,'post') as post:
            post.return_value.json.return_value={'error':{'error_code':15,'error_msg':'Access denied fake-secret'}}
            with self.assertRaises(VKError) as ctx:
                vk.call('groups.getLongPollServer',group_id=123)
        self.assertIn('Access denied',str(ctx.exception))
        self.assertNotIn('fake-secret',str(ctx.exception))


if __name__=='__main__':
    unittest.main()
