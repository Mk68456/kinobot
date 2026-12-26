"""Персональные ленты зрителя: продолжение, желаемое, недавнее, новинки, популярное, похожее."""

from database.age_access import sql_filter
from database.connection import database


def _since(days):
    """Граница окна для TEXT-дат CURRENT_TIMESTAMP, как в database.stats."""
    from datetime import datetime, timedelta
    return (datetime.utcnow() - timedelta(days=days)).isoformat(sep=" ")


def continue_watching(user_id, limit=8):
    """Сериалы с незавершёнными сезонами, свежие отметки сверху."""
    age, params = sql_filter(user_id, "m.age_rating")
    return database.execute(
        f"""SELECT m.movie_number, m.movie_title, 'continue'
        FROM Movies m
        JOIN MovieCategories c ON c.movie_number=m.movie_number
        JOIN MovieSubcategories s ON s.category_id=c.id
        LEFT JOIN EpisodeProgress p ON p.episode_id=s.id AND p.user_id=?
        WHERE m.content_type='series' AND {age}
        GROUP BY m.movie_number
        HAVING SUM(p.episode_id IS NOT NULL)>0 AND SUM(p.episode_id IS NOT NULL)<COUNT(s.id)
        ORDER BY MAX(p.watched_at) DESC, m.movie_number DESC
        LIMIT ?""",
        (user_id, *params, limit),
    ).fetchall()


def from_wishlist(user_id, limit=8):
    age, params = sql_filter(user_id, "m.age_rating")
    return database.execute(
        f"""SELECT w.movie_number, m.movie_title, 'wishlist'
        FROM WishList w JOIN Movies m ON m.movie_number=w.movie_number
        WHERE w.user_id=? AND {age}
        ORDER BY w.created_at DESC, w.movie_number DESC
        LIMIT ?""",
        (user_id, *params, limit),
    ).fetchall()


def recent(user_id, limit=8):
    """Карточки, которые зритель недавно открывал."""
    age, params = sql_filter(user_id, "m.age_rating")
    return database.execute(
        f"""SELECT m.movie_number, m.movie_title, 'recent'
        FROM (SELECT movie_number, MAX(created_at) AS last_at FROM WatchEvents
              WHERE user_id=? GROUP BY movie_number) e
        JOIN Movies m ON m.movie_number=e.movie_number
        WHERE {age}
        ORDER BY e.last_at DESC
        LIMIT ?""",
        (user_id, *params, limit),
    ).fetchall()


def new_releases(limit=8, section=None, *, user_id=None, random_order=False):
    age, params = sql_filter(user_id, "m.age_rating") if user_id is not None else ("1=1", [])
    sql = f"""SELECT m.movie_number, m.movie_title, 'new'
        FROM Movies m JOIN CatalogSections s ON s.section_key=m.catalog_section AND s.enabled=1
        WHERE {age}"""
    if section:
        sql += " AND m.catalog_section=?"
        params.append(section)
    # Older catalogues use separate number ranges for films and series.
    # Movies has no creation timestamp, so use SQLite insertion order.
    order = "RANDOM()" if random_order else "m.rowid DESC"
    return database.execute(sql + f" ORDER BY {order} LIMIT ?", (*params, limit)).fetchall()


def popular(days=30, limit=8, *, user_id=None):
    age, params = sql_filter(user_id, "m.age_rating") if user_id is not None else ("1=1", [])
    return database.execute(
        f"""SELECT m.movie_number, m.movie_title, 'popular'
        FROM (SELECT movie_number, COUNT(*) AS cnt FROM WatchEvents
              WHERE created_at>=? GROUP BY movie_number) w
        JOIN Movies m ON m.movie_number=w.movie_number
        JOIN CatalogSections s ON s.section_key=m.catalog_section AND s.enabled=1
        WHERE {age}
        ORDER BY w.cnt DESC, m.movie_number DESC
        LIMIT ?""",
        (_since(days), *params, limit),
    ).fetchall()


def similar(movie_number, limit=6, *, user_id=None):
    """Кино, которое смотрят те же зрители, что и эту карточку."""
    age, params = sql_filter(user_id, "m.age_rating") if user_id is not None else ("1=1", [])
    return database.execute(
        f"""SELECT m.movie_number, m.movie_title, 'similar'
        FROM WatchEvents w1
        JOIN WatchEvents w2 ON w2.user_id=w1.user_id AND w2.movie_number<>w1.movie_number
        JOIN Movies m ON m.movie_number=w2.movie_number
        WHERE w1.movie_number=? AND {age}
        GROUP BY m.movie_number
        ORDER BY COUNT(DISTINCT w2.user_id) DESC, m.movie_number DESC
        LIMIT ?""",
        (movie_number, *params, limit),
    ).fetchall()


def liked(user_id, limit=8):
    age, params = sql_filter(user_id, "m.age_rating")
    return database.execute(
        f"""SELECT m.movie_number, m.movie_title, 'liked'
        FROM MovieFeedback f JOIN Movies m ON m.movie_number=f.movie_number
        WHERE f.user_id=? AND f.state='liked' AND {age}
        ORDER BY f.updated_at DESC, m.movie_number DESC LIMIT ?""",
        (user_id, *params, limit),
    ).fetchall()


def personal(user_id, limit=12):
    """Смешанная лента «Для вас»: продолжение → понравилось → желаемое → недавнее → новинки.

    Карточки с реакцией «не нравится» не попадают ни в одну подборку.
    """
    excluded = {number for (number,) in database.execute(
        "SELECT movie_number FROM MovieFeedback WHERE user_id=? AND state='disliked'", (user_id,)
    )}
    buckets = [
        list(continue_watching(user_id, limit)),
        list(liked(user_id, limit)),
        list(from_wishlist(user_id, limit)),
        list(recent(user_id, limit)),
        list(new_releases(limit * 2, user_id=user_id)),
    ]
    seen, feed = set(excluded), []
    index = 0
    while len(feed) < limit and any(buckets):
        bucket = buckets[index % len(buckets)]
        index += 1
        if bucket:
            row = bucket.pop(0)
            if row[0] not in seen:
                seen.add(row[0])
                feed.append(row)
    return feed
