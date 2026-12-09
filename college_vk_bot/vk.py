"""Minimal VK API client, with no secrets in exception messages."""
import json
import logging
import secrets
import time
import requests


class VKError(Exception):
    pass


class VK:
    def __init__(self, token, group_id, version):
        self.token, self.group_id, self.version = token, group_id, version
        self.session = requests.Session()

    def call(self, method, **params):
        for attempt in range(3):
            try:
                r = self.session.post('https://api.vk.com/method/'+method, data={**params,'access_token':self.token,'v':self.version},timeout=20)
                r.raise_for_status()
                data = r.json()
            except (requests.RequestException, ValueError):
                if attempt < 2:
                    time.sleep(attempt+1); continue
                raise VKError(f'Сетевая ошибка VK API: {method}') from None
            if 'error' not in data:
                return data['response']
            code = data['error'].get('error_code')
            if code in (6, 9, 10) and attempt < 2:
                time.sleep(attempt+1); continue
            detail = str(data['error'].get('error_msg', ''))
            if self.token:
                detail = detail.replace(self.token, '[скрыто]')
            raise VKError(f'Ошибка VK API {code}: {method} — {detail}')
        raise VKError(f'Ошибка VK API: {method}')

    def send(self, peer, text, buttons=None, attachment=None, random_id=None):
        params = dict(peer_id=peer,message=text,random_id=random_id if random_id is not None else secrets.randbelow(2147483646)+1)
        if buttons:
            rows = []
            for row in buttons:
                rows.append([{'action':{'type':'text','label':label,'payload':json.dumps(payload,ensure_ascii=False)},'color':color} for label,payload,color in row])
            params['keyboard'] = json.dumps({'inline':True,'buttons':rows},ensure_ascii=False)
        if attachment:
            params['attachment'] = attachment
        self.call('messages.send',**params)

    def send_csv(self, peer, filename, content):
        upload = self.call('docs.getMessagesUploadServer',type='doc',peer_id=peer)['upload_url']
        try:
            response = self.session.post(upload,files={'file':(filename,content,'text/csv')},timeout=60)
            response.raise_for_status()
            file_key = response.json()['file']
        except (requests.RequestException, ValueError, KeyError):
            raise VKError('Не удалось загрузить CSV в VK') from None
        result = self.call('docs.save',file=file_key,title=filename)
        doc = result.get('doc',result) if isinstance(result,dict) else result[0]
        attachment = f"doc{doc['owner_id']}_{doc['id']}"
        if doc.get('access_key'):
            attachment += '_'+doc['access_key']
        self.send(peer,'Список участников (CSV). Не передавай его посторонним.',attachment=attachment)

    def poll(self, handler, tick=None):
        server = self.call('groups.getLongPollServer',group_id=self.group_id)
        ts = server['ts']
        logging.info('Бот запущен. Для остановки нажми Ctrl+C.')
        next_tick = 0.0
        while True:
            if tick is not None and time.monotonic() >= next_tick:
                try:
                    tick()
                except Exception as e:
                    logging.error('Ошибка проверки напоминаний: %s', type(e).__name__)
                next_tick = time.monotonic() + 10
            try:
                r = self.session.get(server['server'],params={'act':'a_check','key':server['key'],'ts':ts,'wait':10},timeout=20)
                r.raise_for_status(); data = r.json()
                if data.get('failed') == 1:
                    ts = data['ts']; continue
                if 'failed' in data:
                    server = self.call('groups.getLongPollServer',group_id=self.group_id); ts = server['ts']; continue
                ts = data['ts']
                for update in data.get('updates',[]):
                    if update.get('type') != 'message_new':
                        continue
                    msg = update.get('object',{}).get('message',{})
                    if msg.get('from_id',0) <= 0 or msg.get('peer_id') != msg.get('from_id'):
                        continue
                    try:
                        handler(msg)
                    except VKError as e:
                        logging.warning('%s',e)
                    except Exception as e:
                        logging.error('Ошибка обработки: %s',type(e).__name__)
                        try: self.send(msg['peer_id'],'Не удалось выполнить действие. Напиши «Меню» и попробуй снова.')
                        except VKError: pass
            except (requests.RequestException, ValueError, KeyError, VKError):
                logging.warning('Сбой Long Poll, повтор через 3 секунды.')
                time.sleep(3)
