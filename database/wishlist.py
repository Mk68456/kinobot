"""Желаемое и явный фидбек зрителя (обновление viewer-features)."""

from database.connection import database


def add(user_id, movie_number):
    """Добавляет карточку в желаемое; возвращает True, если строки ещё не было."""
    with database.transaction():
        return bool(database.execute(
            "INSERT INTO WishList(user_id,movie_number) VALUES (?,?)"
            " ON CONFLICT(user_id,movie_number) DO NOTHING",
            (user_id, movie_number),
        ).rowcount)


def remove(user_id, movie_number):
    """Убирает карточку из желаемого; возвращает True, если строка была."""
    with database.transaction():
        return bool(database.execute(
            "DELETE FROM WishList WHERE user_id=? AND movie_number=?", (user_id, movie_number)
        ).rowcount)


def has(user_id, movie_number):
    return bool(database.execute(
        "SELECT 1 FROM WishList WHERE user_id=? AND movie_number=?", (user_id, movie_number)
    ).fetchone())


def movie_ids(user_id, limit=50):
    """Идентификаторы желаемого карточек, свежие сверху."""
    return [
        row[0]
        for row in database.execute(
            "SELECT movie_number FROM WishList WHERE user_id=?"
            " ORDER BY created_at DESC, movie_number DESC LIMIT ?",
            (user_id, limit),
        )
    ]


def count(movie_number):
    """Сколько зрителей добавили карточку в желаемое."""
    return database.execute(
        "SELECT COUNT(*) FROM WishList WHERE movie_number=?", (movie_number,)
    ).fetchone()[0]


REACTIONS = ("liked", "disliked")


def set_feedback(user_id, movie_number, state):
    """state: 'liked', 'disliked' или None (снять отметку). Одна реакция на карточку."""
    if state not in REACTIONS + (None,):
        raise ValueError("Неизвестный тип отметки.")
    with database.transaction():
        if state is None:
            database.execute(
                "DELETE FROM MovieFeedback WHERE user_id=? AND movie_number=?", (user_id, movie_number)
            )
            return None
        database.execute(
            """INSERT INTO MovieFeedback(user_id,movie_number,state) VALUES (?,?,?)
            ON CONFLICT(user_id,movie_number) DO UPDATE SET state=excluded.state,
            updated_at=CURRENT_TIMESTAMP""",
            (user_id, movie_number, state),
        )
        return state


def feedback_state(user_id, movie_number):
    row = database.execute(
        "SELECT state FROM MovieFeedback WHERE user_id=? AND movie_number=?", (user_id, movie_number)
    ).fetchone()
    return row[0] if row else None


def reaction_ids(user_id, state, limit=50):
    if state not in REACTIONS:
        raise ValueError("Неизвестный тип отметки.")
    return {
        row[0]
        for row in database.execute(
            "SELECT movie_number FROM MovieFeedback WHERE user_id=? AND state=?"
            " ORDER BY updated_at DESC LIMIT ?",
            (user_id, state, limit),
        )
    }


def disliked_ids(user_id, limit=50):
    return reaction_ids(user_id, "disliked", limit)


def liked_ids(user_id, limit=50):
    return reaction_ids(user_id, "liked", limit)


def reaction_counts(user_id):
    """Сколько у зрителя «нравится» и «не нравится»."""
    return {
        state: int(database.execute(
            "SELECT COUNT(*) FROM MovieFeedback WHERE user_id=? AND state=?", (user_id, state)
        ).fetchone()[0])
        for state in REACTIONS
    }


def feedback_summary(movie_number, state="disliked"):
    """Сколько зрителей отметили карточку так же (по умолчанию «не нравится»)."""
    if state not in REACTIONS:
        raise ValueError("Неизвестный тип отметки.")
    row = database.execute(
        "SELECT COUNT(*) FROM MovieFeedback WHERE movie_number=? AND state=?", (movie_number, state)
    ).fetchone()
    return int(row[0])
