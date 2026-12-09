"""Dialog routing and business rules for the college poster bot."""
import csv
import io
import json
from datetime import date, datetime, timedelta, timezone
from db import CATEGORIES, FIELDS, STATUSES


def button(label, action, color='secondary', **data):
    return (label, {'a':action, **data}, color)


def menu_button():
    return [button('Главное меню','menu')]


def parse_date(text):
    for fmt in ('%d.%m.%Y','%Y-%m-%d'):
        try: return datetime.strptime(text,fmt).date().isoformat()
        except ValueError: pass
    raise ValueError('Укажи дату в формате ДД.ММ.ГГГГ.')


def shown_date(value):
    return date.fromisoformat(value).strftime('%d.%m.%Y')


def safe_csv(value):
    value = str(value)
    return "'"+value if value.lstrip().startswith(('=','+','-','@')) or value.startswith(('\t','\r','\n')) else value


PROMPTS = {'title':'Введи название мероприятия.', 'description':'Введи описание мероприятия.', 'date':'Введи дату (ДД.ММ.ГГГГ).', 'time':'Введи время (ЧЧ:ММ).', 'place':'Введи место проведения.', 'category':'Выбери категорию мероприятия.'}
FIELD_NAMES = {'title':'Название','description':'Описание','date':'Дата','time':'Время','place':'Место','category':'Категория'}


class Bot:
    def __init__(self, vk, db, users, tz):
        self.vk,self.db,self.users,self.tz = vk,db,users,tz
        self.states,self.filters = {},{}

    def role(self, uid):
        return self.users.get(uid,{}).get('role','guest')

    def send(self, uid, text, rows=None):
        self.vk.send(uid,text,rows or [menu_button()])

    def deny(self, uid):
        self.send(uid,'Действие недоступно для твоей роли или мероприятие больше недоступно.')

    def main(self, uid):
        self.states.pop(uid,None)
        roles={'guest':'Гость','student':'Студент','organizer':'Организатор','admin':'Администратор'}
        rows=[[button('Афиша','list','primary',mode='public')],[button('Мой профиль','profile')]]
        if self.role(uid)=='student': rows.append([button('Мои регистрации','my_registrations')])
        if self.role(uid)=='organizer': rows.append([button('Панель организатора','organizer')])
        if self.role(uid)=='admin': rows.append([button('Панель администратора','admin')])
        rows.append([button('Помощь','help')])
        self.send(uid,f'Афиша колледжа\n\nРоль: {roles[self.role(uid)]}\nВыбери действие:',rows)

    def own(self,uid,e):
        return bool(e and self.role(uid)=='organizer' and e['organizer_id']==uid)

    def can_manage(self,uid,e):
        return bool(e and (self.role(uid)=='admin' or self.own(uid,e)))

    def format_event(self,e):
        return f"{e['title']}\n\nДата: {shown_date(e['date'])}\nВремя: {e['time']}\nМесто: {e['place']}\nКатегория: {e['category']}\n\n{e['description']}"

    def upcoming(self,e):
        start = datetime.fromisoformat(f"{e['date']}T{e['time']}").replace(tzinfo=self.tz)
        return start.astimezone(timezone.utc) > datetime.now(timezone.utc)

    def event(self,uid,event_id,private=False):
        e=self.db.get(event_id)
        if not e or (e['status']!='approved' and not self.can_manage(uid,e)) or (private and not self.can_manage(uid,e)):
            return self.deny(uid)
        rows=[]; text=self.format_event(e)
        if private:
            text+=f"\n\nСтатус: {STATUSES[e['status']]}\nУчастников: {self.db.count(event_id)}"
            if self.own(uid,e) and e['status']!='pending':
                rows.append([button('Редактировать','edit',id=event_id)])
                if e['status'] in ('draft','rejected'):
                    rows.append([button('На модерацию','submit','primary',id=event_id)])
            if self.role(uid)=='admin' and e['status']=='pending':
                rows.append([button('Одобрить','moderate','positive',id=event_id,status='approved'),button('Отклонить','moderate','negative',id=event_id,status='rejected')])
            rows.append([button('Участники','participants',id=event_id),button('CSV','export',id=event_id)])
            rows.append([button('Назад','organizer' if self.own(uid,e) else 'admin')])
        else:
            if self.role(uid)=='student':
                if self.db.is_registered(event_id,uid):
                    text+='\n\nСтатус: Вы записаны.'
                    if self.upcoming(e): rows.append([button('Отменить запись','cancel_registration','negative',id=event_id)])
                elif self.upcoming(e): rows.append([button('Записаться','register','positive',id=event_id)])
                else: text+='\n\nМероприятие уже началось или завершилось.'
                rows.append([button('Мои регистрации','my_registrations')])
            elif self.role(uid)=='guest' and self.upcoming(e): rows.append([button('Записаться','register','primary',id=event_id)])
            rows.append([button('К афише','list',mode='public')])
        rows.append(menu_button()); self.send(uid,text,rows)

    def my_registrations(self,uid,page=0):
        if self.role(uid)!='student': return self.deny(uid)
        page=max(0,page); events,total=self.db.my_registrations(uid,page)
        if page>0 and not events: return self.my_registrations(uid,max(0,(total-1)//4))
        lines=['Мои регистрации']; rows=[]
        for i,e in enumerate(events,1):
            status='Вы записаны' if self.upcoming(e) else 'Мероприятие уже началось или завершилось'
            if e['status']!='approved': status='Временно не опубликовано (на проверке)'
            lines.append(f"{i}. {e['title']}\n{shown_date(e['date'])} · {e['time']}\n{status}")
            row=[]
            if e['status']=='approved': row.append(button(f'Открыть {i}','event',id=e['id']))
            if self.upcoming(e): row.append(button(f'Отменить {i}','cancel_registration','negative',id=e['id']))
            if row: rows.append(row)
        if not events: lines.append('У тебя пока нет записей на мероприятия.')
        else: lines.append(f'Страница {page+1} из {(total+3)//4}')
        nav=[]
        if page: nav.append(button('◀ Назад','my_registrations',page=page-1))
        if (page+1)*4<total: nav.append(button('Далее ▶','my_registrations',page=page+1))
        if nav: rows.append(nav)
        rows.append([button('К афише','list',mode='public')]+menu_button())
        return self.send(uid,'\n\n'.join(lines),rows)

    def event_list(self,uid,mode,page=0):
        if mode not in ('public','own','pending','all') or (mode=='own' and self.role(uid)!='organizer') or (mode in ('pending','all') and self.role(uid)!='admin'):
            return self.deny(uid)
        page=max(0,page); f=self.filters.get(uid,{}) if mode=='public' else None
        rows,total=self.db.list(mode,uid,f,page)
        if page>0 and not rows: return self.event_list(uid,mode,max(0,(total-1)//4))
        title={'public':'Афиша мероприятий','own':'Мои мероприятия','pending':'Очередь модерации','all':'Все мероприятия'}[mode]
        text=[title]
        if f:
            text.append('Фильтры: '+', '.join(v for v in [f.get('label'),f.get('category')] if v))
        kb=[]
        for i,e in enumerate(rows,1):
            status='' if mode=='public' else ' · '+STATUSES[e['status']]
            text.append(f"{i}. {e['title']}\n{shown_date(e['date'])} · {e['time']} · {e['category']}{status}")
            kb.append([button(f'Открыть {i}','event',id=e['id'],private=mode!='public')])
        if not rows: text.append('Мероприятий не найдено.')
        else: text.append(f'Страница {page+1} из {(total+3)//4}')
        nav=[]
        if page: nav.append(button('◀ Назад','list',mode=mode,page=page-1))
        if (page+1)*4<total: nav.append(button('Далее ▶','list',mode=mode,page=page+1))
        if nav: kb.append(nav)
        footer=[button('Фильтры','filters')] if mode=='public' else [button('Назад','organizer' if mode=='own' else 'admin')]
        kb.append(footer+menu_button()); self.send(uid,'\n\n'.join(text),kb)

    def filter_menu(self,uid):
        self.send(uid,'Фильтры афиши. Дату и категорию можно комбинировать.',[
            [button('Сегодня','filter_date',kind='today'),button('Эта неделя','filter_date',kind='week')],
            [button('Диапазон дат','filter_date',kind='custom'),button('Любая дата','filter_date',kind='all')],
            [button('Категории','filter_categories'),button('Сбросить','filter_reset')],
            [button('Показать афишу','list','primary',mode='public')],menu_button()])

    def ask_field(self,uid):
        st=self.states[uid]; field=st['fields'][st['index']]; rows=[]
        if field=='category':
            rows=[[button(c,'input_category',value=c)] for c in CATEGORIES]
        rows.append([button('Отменить ввод','cancel')]); self.send(uid,PROMPTS[field],rows)

    def finish_form(self,uid):
        st=self.states[uid]; data=st['data']; self.states[uid]={**st,'kind':'preview'}
        self.send(uid,'Проверь данные мероприятия:\n\n'+self.format_event(data),[[button('Сохранить','save','positive'),button('Отменить','cancel','negative')]])

    def input_field(self,uid,text):
        st=self.states[uid]; field=st['fields'][st['index']]
        if self.role(uid)!='organizer': self.states.pop(uid,None); return self.deny(uid)
        try:
            text=text.strip()
            if field=='date': text=parse_date(text)
            elif field=='time':
                try: text=datetime.strptime(text,'%H:%M').strftime('%H:%M')
                except ValueError: raise ValueError('Укажи время в формате ЧЧ:ММ.')
            elif field=='category' and text not in CATEGORIES: raise ValueError('Выбери одну из четырёх категорий.')
            elif not text or len(text)>({'title':120,'description':1800,'place':200}.get(field,200)):
                raise ValueError('Поле пустое или текст слишком длинный.')
        except ValueError as e:
            self.send(uid,str(e)); return self.ask_field(uid)
        st['data'][field]=text; st['index']+=1
        if st['index']==len(st['fields']): return self.finish_form(uid)
        self.ask_field(uid)

    def participants(self,uid,event_id,page=0):
        e=self.db.get(event_id)
        if not self.can_manage(uid,e): return self.deny(uid)
        total=self.db.count(event_id); page=min(max(page,0),max(0,(total-1)//15)); rows=self.db.participants(event_id,page)
        lines=[f"Участники: {e['title']}",f'Всего: {total}']
        for i,r in enumerate(rows,page*15+1):
            line=f"{i}. {r['full_name']} — {r['student_group']}"
            if self.role(uid)=='admin': line+=' — '+datetime.fromisoformat(r['registered_at']).astimezone(self.tz).strftime('%d.%m.%Y %H:%M')
            lines.append(line)
        if not rows: lines.append('Записей пока нет.')
        kb=[]; nav=[]
        if page: nav.append(button('◀ Назад','participants',id=event_id,page=page-1))
        if (page+1)*15<total: nav.append(button('Далее ▶','participants',id=event_id,page=page+1))
        if nav: kb.append(nav)
        kb.extend([[button('Экспорт CSV','export','primary',id=event_id)],[button('К мероприятию','event',id=event_id,private=True)],menu_button()])
        self.send(uid,'\n'.join(lines),kb)

    def export(self,uid,event_id):
        e=self.db.get(event_id)
        if not self.can_manage(uid,e): return self.deny(uid)
        stream=io.StringIO(newline=''); writer=csv.writer(stream,delimiter=';')
        writer.writerow(['ФИО','Группа','Мероприятие','Дата регистрации'])
        for r in self.db.participants(event_id):
            stamp=datetime.fromisoformat(r['registered_at']).astimezone(self.tz).strftime('%d.%m.%Y %H:%M:%S')
            writer.writerow([safe_csv(v) for v in (r['full_name'],r['student_group'],e['title'],stamp)])
        self.vk.send_csv(uid,f'participants_{event_id}.csv',stream.getvalue().encode('utf-8-sig'))

    def action(self,uid,p):
        a=p.get('a'); role=self.role(uid); st=self.states.get(uid,{})
        event_id=p.get('id'); e=self.db.get(event_id) if isinstance(event_id,int) else None
        if a not in ('save','input_category','confirm_register','confirm_cancel_registration'): self.states.pop(uid,None)
        if a in ('menu','cancel'): return self.main(uid)
        if a=='help': return self.send(uid,'Открой афишу, выбери мероприятие и нажми «Записаться». Для записи нужна привязанная учётная запись колледжа. Команда «Меню» возвращает в начало.')
        if a=='profile':
            u=self.users.get(uid)
            return self.send(uid,(f"VK ID: {uid}\nФИО: {u['full_name']}\nГруппа: {u['student_group'] or '—'}" if u else f'VK ID: {uid}\nПрофиль колледжа не привязан. Обратись к ответственному сотруднику колледжа.'))
        if a=='my_registrations': return self.my_registrations(uid,int(p.get('page',0)))
        if a=='list': return self.event_list(uid,p.get('mode','public'),int(p.get('page',0)))
        if a=='event': return self.event(uid,event_id,bool(p.get('private')))
        if a=='filters': return self.filter_menu(uid)
        if a=='filter_categories': return self.send(uid,'Выбери категорию:',[[button(c,'filter_category',value=c)] for c in CATEGORIES]+[[button('Все категории','filter_category',value='')],[button('Назад','filters')]])
        if a=='filter_category':
            value=p.get('value'); f=self.filters.setdefault(uid,{})
            if value in CATEGORIES: f['category']=value
            elif value=='': f.pop('category',None)
            return self.filter_menu(uid)
        if a=='filter_reset': self.filters.pop(uid,None); return self.event_list(uid,'public')
        if a=='filter_date':
            f=self.filters.setdefault(uid,{}); kind=p.get('kind'); today=datetime.now(self.tz).date()
            if kind=='custom':
                self.states[uid]={'kind':'filter_start'}; return self.send(uid,'Введи начальную дату (ДД.ММ.ГГГГ).',[[button('Отмена','cancel')]])
            if kind=='today': start=end=today
            elif kind=='week': start=today-timedelta(days=today.weekday()); end=start+timedelta(days=6)
            elif kind=='all':
                for key in ('start','end','label'): f.pop(key,None)
                return self.filter_menu(uid)
            else: return self.deny(uid)
            f.update(start=start.isoformat(),end=end.isoformat(),label='Сегодня' if kind=='today' else 'Эта неделя'); return self.filter_menu(uid)
        if a=='register':
            if not e or e['status']!='approved': return self.deny(uid)
            if role!='student': return self.send(uid,'Запись доступна только студентам с привязанным профилем колледжа. Обратись к ответственному сотруднику.',[[button('Мой профиль','profile')],menu_button()])
            if self.db.is_registered(event_id,uid): return self.event(uid,event_id)
            if not self.upcoming(e): return self.send(uid,'Запись закрыта: мероприятие уже началось.')
            self.states[uid]={'kind':'confirm_register','id':event_id}
            u=self.users[uid]; return self.send(uid,f"Подтвердить запись на «{e['title']}»?\n{u['full_name']} · {u['student_group']}",[[button('Подтвердить','confirm_register','positive',id=event_id),button('Отмена','event',id=event_id)]])
        if a=='confirm_register':
            self.states.pop(uid,None)
            if role!='student' or st.get('kind')!='confirm_register' or st.get('id')!=event_id or not e or e['status']!='approved': return self.deny(uid)
            if not self.upcoming(e): return self.send(uid,'Запись закрыта: мероприятие уже началось.')
            ok=self.db.register(event_id,uid,self.users[uid]); self.send(uid,'Регистрация успешно сохранена. Напоминания будут отправляться за 24 часа и за 1 час до начала мероприятия.' if ok else 'Вы уже записаны.',[[button('К мероприятию','event',id=event_id)],[button('Мои регистрации','my_registrations')],menu_button()]); return
        if a=='cancel_registration':
            if role!='student' or not e or not self.db.is_registered(event_id,uid): return self.deny(uid)
            if not self.upcoming(e): return self.send(uid,'Отмена недоступна: мероприятие уже началось.')
            self.states[uid]={'kind':'confirm_cancel_registration','id':event_id}
            return self.send(uid,f"Отменить запись на «{e['title']}»? Ты будешь исключён из списка участников и перестанешь получать напоминания.",[[button('Да, отменить','confirm_cancel_registration','negative',id=event_id),button('Нет','my_registrations')]])
        if a=='confirm_cancel_registration':
            self.states.pop(uid,None)
            if role!='student' or not e or st.get('kind')!='confirm_cancel_registration' or st.get('id')!=event_id: return self.deny(uid)
            if not self.upcoming(e): return self.send(uid,'Отмена недоступна: мероприятие уже началось.')
            ok=self.db.cancel_registration(event_id,uid)
            return self.send(uid,'Запись отменена. Ты можешь записаться снова через афишу.' if ok else 'Запись уже отменена.',[[button('Мои регистрации','my_registrations')],[button('К афише','list',mode='public')],menu_button()])
        if a=='organizer' and role=='organizer': return self.send(uid,'Панель организатора',[[button('Создать мероприятие','create','primary')],[button('Мои мероприятия','list',mode='own')],menu_button()])
        if a=='admin' and role=='admin': return self.send(uid,'Панель администратора',[[button('Очередь модерации','list','primary',mode='pending')],[button('Все мероприятия','list',mode='all')],menu_button()])
        if a=='create' and role=='organizer':
            self.states[uid]={'kind':'form','fields':FIELDS,'index':0,'data':{},'id':None}; return self.ask_field(uid)
        if a=='edit' and self.own(uid,e) and e['status']!='pending':
            return self.send(uid,'Какое поле изменить? (После сохранения событие станет черновиком.)',[[button(FIELD_NAMES[k],'edit_field',id=event_id,field=k) for k in FIELDS[i:i+2]] for i in range(0,len(FIELDS),2)]+[[button('Назад','event',id=event_id,private=True)]])
        if a=='edit_field' and self.own(uid,e) and e['status']!='pending' and p.get('field') in FIELDS:
            self.states[uid]={'kind':'form','fields':(p['field'],),'index':0,'data':{k:e[k] for k in FIELDS},'id':event_id}; return self.ask_field(uid)
        if a=='input_category' and st.get('kind')=='form' and st['fields'][st['index']]=='category': return self.input_field(uid,p.get('value',''))
        if a=='save' and role=='organizer' and st.get('kind')=='preview':
            self.states.pop(uid,None)
            if st['id'] is None: event_id=self.db.create(uid,st['data'])
            elif self.db.edit(st['id'],uid,st['data']): event_id=st['id']
            else: return self.deny(uid)
            return self.event(uid,event_id,True)
        if a=='submit' and self.own(uid,e):
            if not self.db.submit(event_id,uid): return self.deny(uid)
            self.send(uid,'Мероприятие отправлено на модерацию.',[[button('К мероприятию','event',id=event_id,private=True)],menu_button()]); return
        if a=='moderate' and role=='admin' and e and p.get('status') in ('approved','rejected'):
            if not self.db.moderate(event_id,p['status']): return self.deny(uid)
            self.send(uid,'Мероприятие опубликовано.' if p['status']=='approved' else 'Мероприятие отклонено.',[[button('К очереди','list',mode='pending')],menu_button()]); return
        if a=='participants': return self.participants(uid,event_id,int(p.get('page',0)))
        if a=='export': return self.export(uid,event_id)
        return self.deny(uid)

    def handle(self,msg):
        uid=msg['from_id']
        if msg.get('peer_id')!=uid or uid<=0: return
        text=(msg.get('text') or '').strip(); payload=msg.get('payload')
        if payload:
            try: p=json.loads(payload) if isinstance(payload,str) else payload
            except (ValueError,TypeError): p=None
            if isinstance(p,dict) and isinstance(p.get('a'),str): return self.action(uid,p)
        if text.casefold() in ('начать','старт','start','/start','меню','главное меню','/menu','отмена'):
            return self.main(uid)
        st=self.states.get(uid,{})
        if st.get('kind')=='form': return self.input_field(uid,text)
        if st.get('kind') in ('filter_start','filter_end'):
            try: value=parse_date(text)
            except ValueError as err: return self.send(uid,str(err),[[button('Отмена','cancel')]])
            if st['kind']=='filter_start':
                self.states[uid]={'kind':'filter_end','start':value}; return self.send(uid,'Введи конечную дату (ДД.ММ.ГГГГ).',[[button('Отмена','cancel')]])
            if value<st['start']: return self.send(uid,'Конечная дата не может быть раньше начальной. Введи её повторно.',[[button('Отмена','cancel')]])
            self.filters.setdefault(uid,{}).update(start=st['start'],end=value,label=f"{shown_date(st['start'])} — {shown_date(value)}")
            self.states.pop(uid,None); return self.event_list(uid,'public')
        if st.get('kind') in ('preview','confirm_register','confirm_cancel_registration'): return self.send(uid,'Используй кнопки подтверждения в предыдущем сообщении или напиши «Меню».')
        if text.casefold()=='мои регистрации': return self.my_registrations(uid)
        if text.casefold()=='афиша': return self.event_list(uid,'public')
        return self.main(uid)
