"""Configuration: secrets from local .env, roles from a trusted local CSV."""
import csv
import os
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent


def load_env(path=ROOT / '.env'):
    if path.exists():
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if line and not line.startswith('#') and '=' in line:
                key, value = line.split('=', 1)
                os.environ[key.strip()] = value.strip().strip('"').strip("'")


def load_users(path):
    users = {}
    with Path(path).open(encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f, delimiter=';')
        if set(reader.fieldnames or []) != {'vk_id', 'role', 'full_name', 'student_group'}:
            raise ValueError('Ожидаются столбцы vk_id;role;full_name;student_group')
        for row in reader:
            if not (row['vk_id'] or '').strip():
                continue
            uid = int(row['vk_id'])
            role = row['role'].strip()
            name = row['full_name'].strip()
            group = row['student_group'].strip()
            if uid <= 0 or uid in users or role not in ('student', 'organizer', 'admin') or not name or (role == 'student' and not group):
                raise ValueError(f'Некорректная или повторная запись в CSV, строка {reader.line_num}')
            users[uid] = {'role': role, 'full_name': name, 'student_group': group}
    return users


class Config:
    def __init__(self):
        load_env()
        self.token = os.getenv('VK_TOKEN', '')
        self.group_id = int(os.getenv('VK_GROUP_ID', '0'))
        self.version = os.getenv('VK_API_VERSION', '5.199')
        self.tz = ZoneInfo(os.getenv('COLLEGE_TIMEZONE', 'Europe/Moscow'))
        self.database = ROOT / os.getenv('DB_PATH', 'college.sqlite3')
        self.users = load_users(ROOT / os.getenv('USERS_CSV', 'users.csv'))
        if not self.token or self.group_id <= 0:
            raise ValueError('Заполни VK_TOKEN и VK_GROUP_ID в файле .env')
