"""Persistent reminders; run in the same event loop as bot actions."""
import logging
import secrets
from datetime import datetime, timedelta, timezone

from bot import button, menu_button, shown_date
from vk import VKError


class Reminders:
    def __init__(self, vk, db, users, tz):
        self.vk, self.db, self.users, self.tz = vk, db, users, tz

    def check(self, now=None, limit=10):
        # Single-process execution: no race with confirmation/cancellation handlers.
        # Production time is rechecked before each attempt so no past event is notified.
        clock = (lambda: now) if now is not None else (lambda: datetime.now(timezone.utc))
        current = clock().astimezone(timezone.utc)
        today = current.astimezone(self.tz).date()
        last_day = (current + timedelta(hours=24)).astimezone(self.tz).date()
        attempted = 0
        for event in self.db.reminder_candidates(today.isoformat(), last_day.isoformat()):
            uid = event['student_id']
            if self.users.get(uid, {}).get('role') != 'student':
                continue
            start = datetime.fromisoformat(f"{event['date']}T{event['time']}").replace(tzinfo=self.tz).astimezone(timezone.utc)
            current = clock().astimezone(timezone.utc)
            remaining = start - current
            if not timedelta(0) < remaining <= timedelta(hours=24):
                continue
            # If the bot was offline or the student registered late, send only the
            # reminder for the current time window, never both at once.
            hours = 1 if remaining <= timedelta(hours=1) else 24
            stamp = start.isoformat(timespec='seconds')
            record = self.db.reminder_record(event['id'], uid, stamp, hours)
            if record and (record['sent_at'] or current - datetime.fromisoformat(record['last_attempt']) < timedelta(minutes=5)):
                continue
            random_id = record['random_id'] if record else secrets.randbelow(2147483646) + 1
            self.db.reminder_attempt(event['id'], uid, stamp, hours, random_id, current.isoformat(timespec='seconds'))
            attempted += 1
            window = 'часа' if hours == 1 else '24 часов'
            text = (f"🔔 Напоминание о мероприятии\n\nДо начала осталось не более {window}.\n\n"
                    f"{event['title']}\nДата: {shown_date(event['date'])}\nВремя: {event['time']}\nМесто: {event['place']}")
            try:
                self.vk.send(uid, text, [[button('Открыть мероприятие','event',id=event['id'])],
                                        [button('Мои регистрации','my_registrations')],menu_button()], random_id=random_id)
            except VKError as exc:
                logging.warning('Не удалось отправить напоминание (%s): %s', hours, exc)
            else:
                self.db.reminder_sent(event['id'],uid,stamp,hours,clock().astimezone(timezone.utc).isoformat(timespec='seconds'))
            if attempted >= limit:
                break
        return attempted
