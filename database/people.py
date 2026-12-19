from datetime import datetime

from database.connection import database, cursor

NICKNAME_LIMIT = 32


def _columns():
    cursor.execute("PRAGMA table_info(Users)")
    return {row[1] for row in cursor.fetchall()}


_NEXT_PROJECT_CODE = """(
    SELECT printf('KT_%05d', COALESCE(MAX(CAST(SUBSTR(project_code,4) AS INTEGER)),0)+1)
    FROM Users WHERE SUBSTR(project_code,1,3)='KT_'
)"""


def _assign_project_code(user_id):
    database.execute(
        f"UPDATE Users SET project_code={_NEXT_PROJECT_CODE} WHERE rowid=("
        "SELECT rowid FROM Users WHERE id=? ORDER BY rowid LIMIT 1"
        ") AND (project_code IS NULL OR project_code='')",
        (user_id,),
    )


def project_code(user_id):
    """Код проекта. Выдаётся при первом обращении, если ещё не назначен."""
    if "project_code" not in _columns():
        return None
    with database.transaction():
        _assign_project_code(user_id)
        row = database.execute(
            "SELECT project_code FROM Users WHERE id=? ORDER BY rowid LIMIT 1", (user_id,)
        ).fetchone()
    return row[0] if row else None


def add_user(user_id: int, username: str = None):
    columns = _columns()
    values = {"id": user_id}
    if "username" in columns:
        values["username"] = username
    if "joined_at" in columns:
        values["joined_at"] = datetime.utcnow().isoformat()
    if "is_active" in columns:
        values["is_active"] = 1

    names = ", ".join(values)
    placeholders = ", ".join("?" for _ in values)
    with database.transaction():
        # Check existence in the write statement to serialize registrations across connections,
        # including legacy databases without a unique constraint on Users.id.
        inserted = database.execute(
            f"INSERT INTO Users ({names}) SELECT {placeholders}"
            " WHERE NOT EXISTS (SELECT 1 FROM Users WHERE id=?)",
            (*values.values(), user_id),
        ).rowcount
        if not inserted:
            if username and "username" in columns:
                database.execute("UPDATE Users SET username=? WHERE id=?", (username, user_id))
            if "is_active" in columns:
                database.execute("UPDATE Users SET is_active=1 WHERE id=?", (user_id,))
        if "project_code" in columns:
            _assign_project_code(user_id)
    return bool(inserted)


def set_nickname(user_id, nickname):
    """Свой ник зрителя; пустая строка сбрасывает на telegram username."""
    value = (nickname or "").strip()
    if len(value) > NICKNAME_LIMIT:
        raise ValueError(f"Ник длиннее {NICKNAME_LIMIT} символов.")
    if any(char in value for char in "<>[]{}|*\n\t"):
        raise ValueError("В нике нельзя использовать служебные символы.")
    with database.transaction():
        database.execute("UPDATE Users SET nickname=? WHERE id=?", (value or None, user_id))
    return value or username_of(user_id)


def username_of(user_id):
    row = database.execute("SELECT username FROM Users WHERE id=?", (user_id,)).fetchone()
    return row[0] if row and row[0] else None


def profile(user_id):
    """Витрина профиля: код проекта, telegram-ник и отображаемое имя."""
    row = database.execute("SELECT * FROM Users WHERE id=?", (user_id,)).fetchone()
    if row is None:
        return None
    names = [item[1] for item in database.execute("PRAGMA table_info(Users)").fetchall()]
    data = dict(zip(names, row))
    nickname = (data.get("nickname") or "").strip()
    username = data.get("username")
    return {
        "user_id": data.get("id"),
        "project_code": data.get("project_code") or project_code(user_id),
        "username": username,
        "nickname": nickname or None,
        "display_name": nickname or username or f"Зритель {data.get('id')}",
        "joined_at": data.get("joined_at"),
    }


def get_all_bot_users():
    cursor.execute("SELECT id FROM Users")
    users = cursor.fetchall()
    return users