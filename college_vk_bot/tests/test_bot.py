import json
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from bot import Bot
from db import Database


class FakeVK:
    def __init__(self): self.messages=[]; self.files=[]
    def send(self,uid,text,buttons=None,attachment=None): self.messages.append((uid,text,buttons))
    def send_csv(self,uid,name,content): self.files.append((uid,name,content))


class BotTest(unittest.TestCase):
    def setUp(self):
        self.db=Database(':memory:'); self.vk=FakeVK()
        self.event_date=(datetime.now(ZoneInfo('Europe/Moscow')).date()+timedelta(days=10))
        self.bot=Bot(self.vk,self.db,{1:{'role':'organizer','full_name':'Организатор','student_group':''},2:{'role':'admin','full_name':'Куратор','student_group':''},3:{'role':'student','full_name':'Тестовый Студент','student_group':'ИТ-21'},4:{'role':'organizer','full_name':'Другой','student_group':''}},ZoneInfo('Europe/Moscow'))
    def tearDown(self): self.db.conn.close()
    def action(self,uid,a,**kw): self.bot.handle({'from_id':uid,'peer_id':uid,'payload':json.dumps({'a':a,**kw})})
    def text(self,uid,text): self.bot.handle({'from_id':uid,'peer_id':uid,'text':text})
    def make(self):
        self.action(1,'create')
        for val in ['Тестовое событие','Описание','31.02.2027',self.event_date.strftime('%d.%m.%Y'),'11:30','Кабинет 101']:
            self.text(1,val)
        self.action(1,'input_category',value='Учебные')
        self.action(1,'save')
        e=self.db.get(1); self.assertIsNotNone(e); self.assertEqual(e['status'],'draft'); self.assertEqual(e['date'],self.event_date.isoformat())
        return e['id']
    def publish(self):
        e=self.make(); self.action(1,'submit',id=e); self.action(2,'moderate',id=e,status='approved'); return e
    def register(self,e):
        self.action(3,'register',id=e); self.action(3,'confirm_register',id=e)
    def test_create_and_approve(self):
        e=self.make(); self.assertEqual(self.db.list('public')[1],0)
        self.action(1,'submit',id=e); self.assertEqual(self.db.get(e)['status'],'pending')
        self.action(2,'moderate',id=e,status='approved'); self.assertEqual(self.db.list('public')[1],1)
    def test_reject_edit_resubmit(self):
        e=self.make(); self.action(1,'submit',id=e); self.action(2,'moderate',id=e,status='rejected'); self.assertEqual(self.db.list('public')[1],0)
        self.action(1,'edit_field',id=e,field='place'); self.text(1,'Кабинет 202'); self.action(1,'save'); self.assertEqual(self.db.get(e)['place'],'Кабинет 202')
        self.action(1,'submit',id=e); self.action(2,'moderate',id=e,status='approved'); self.assertEqual(self.db.get(e)['status'],'approved')
    def test_duplicate_and_guest(self):
        e=self.publish(); self.action(5,'register',id=e); self.action(5,'confirm_register',id=e); self.assertEqual(self.db.count(e),0)
        self.register(e); self.register(e); self.assertEqual(self.db.count(e),1)
    def test_role_permissions(self):
        e=self.make(); self.action(4,'submit',id=e); self.assertEqual(self.db.get(e)['status'],'draft')
        self.action(1,'submit',id=e); self.action(3,'moderate',id=e,status='approved'); self.assertEqual(self.db.get(e)['status'],'pending')
        for uid in (3,4,5):
            self.action(uid,'participants',id=e); self.assertIn('недоступно',self.vk.messages[-1][1]); self.action(uid,'export',id=e)
        self.assertEqual(self.vk.files,[])
    def test_csv_and_participants(self):
        e=self.publish(); self.register(e)
        for uid in (1,2):
            self.action(uid,'participants',id=e); self.assertIn('ИТ-21',self.vk.messages[-1][1]); self.action(uid,'export',id=e)
        self.assertEqual(len(self.vk.files),2)
        content=self.vk.files[0][2].decode('utf-8-sig'); self.assertIn('ФИО;Группа;Мероприятие;Дата регистрации',content); self.assertIn('Тестовый Студент;ИТ-21;Тестовое событие',content)
    def test_filters(self):
        self.publish(); self.action(5,'filter_category',value='Спортивные'); self.action(5,'list',mode='public'); self.assertIn('не найдено',self.vk.messages[-1][1])
        self.action(5,'filter_category',value='Учебные'); self.action(5,'filter_date',kind='custom'); self.text(5,(self.event_date-timedelta(days=1)).strftime('%d.%m.%Y')); self.text(5,(self.event_date+timedelta(days=1)).strftime('%d.%m.%Y')); self.assertIn('Тестовое событие',self.vk.messages[-1][1])
    def test_edit_approved_requires_moderation(self):
        e=self.publish(); self.register(e); self.action(1,'edit_field',id=e,field='title'); self.text(1,'Новое название'); self.action(1,'save'); self.assertEqual(self.db.list('public')[1],0); self.assertEqual(self.db.count(e),1)
    def test_cannot_confirm_without_step(self):
        e=self.publish(); self.action(3,'confirm_register',id=e); self.assertEqual(self.db.count(e),0)
    def test_ignore_group_chats(self):
        self.bot.handle({'from_id':1,'peer_id':2000000001,'text':'Меню'}); self.assertEqual(self.vk.messages,[])


if __name__=='__main__': unittest.main()
