"""Persistent additional administrators; configured owners retain recovery access."""
from database.connection import database


def owners():
    from data.config import ADMIN
    return set(ADMIN)


def additional():
    if database.connection is None:
        return set()
    if not database.execute("SELECT 1 FROM sqlite_master WHERE name='AdditionalAdmins' AND type='table'").fetchone():
        return set()
    return {row[0] for row in database.execute('SELECT user_id FROM AdditionalAdmins').fetchall()}


def change(actor, user_id, *, add):
    if actor not in owners():
        raise ValueError('Изменять список может только владелец из конфигурации бота.')
    if type(user_id) is not int or not 0 < user_id < 2**63:
        raise ValueError('Нужен положительный числовой Telegram ID.')
    if user_id in owners():
        raise ValueError('Это владелец из ADMIN_IDS. Его доступ меняется в настройках запуска.')
    with database.transaction():
        database.execute('CREATE TABLE IF NOT EXISTS AdditionalAdmins (user_id INTEGER PRIMARY KEY)')
        if add:
            database.execute('INSERT OR IGNORE INTO AdditionalAdmins(user_id) VALUES (?)', (user_id,))
        else:
            database.execute('DELETE FROM AdditionalAdmins WHERE user_id=?', (user_id,))
