import logging
from config import Config
from db import Database
from vk import VK, VKError
from bot import Bot
from reminders import Reminders


def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    try:
        cfg=Config()
        db=Database(cfg.database)
        vk=VK(cfg.token,cfg.group_id,cfg.version)
        bot=Bot(vk,db,cfg.users,cfg.tz)
        reminders=Reminders(vk,db,cfg.users,cfg.tz)
        vk.poll(bot.handle, tick=reminders.check)
    except KeyboardInterrupt:
        print('\nБот остановлен.')
    except (ValueError, FileNotFoundError, VKError) as e:
        print(f'Не удалось запустить бота: {e}')
        return 1
    return 0


if __name__=='__main__':
    raise SystemExit(main())
