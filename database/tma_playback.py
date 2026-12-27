"""Playback checkpoints are separate from explicit watched marks and download history."""
import time

from database import age_access, progress
from database.connection import database


def positions(user_id, number, job_id=''):
    rows = database.execute("""SELECT episode_id,entry,variant,elapsed,duration FROM TmaPlayback
        WHERE user_id=? AND movie_number=? AND job_id=? ORDER BY updated DESC""",
                            (user_id, number, job_id)).fetchall()
    return [dict(episode=ep, entry=entry, variant=variant, elapsed=elapsed, duration=duration)
            for ep, entry, variant, elapsed, duration in rows]


def record(user_id, number, job_id, episode, entry, variant, elapsed, duration, ended):
    with database.transaction():
        database.execute("""INSERT INTO TmaPlayback VALUES (?,?,?,?,?,?,?,?,?)
            ON CONFLICT(user_id,movie_number,job_id,episode_id) DO UPDATE SET
            entry=excluded.entry,variant=excluded.variant,elapsed=excluded.elapsed,
            duration=excluded.duration,updated=excluded.updated""",
                         (user_id, number, job_id, episode, entry, variant, 0 if ended else elapsed, duration, time.time()))
        if ended and number:
            progress.set_watched(user_id, 'e' if episode else 'f', episode or number, True)


def reset(user_id, number, kind, item_id):
    """A manual watched/unwatched choice replaces resume points for just that selection."""
    scope = ('episode_id IN (SELECT id FROM MovieSubcategories WHERE category_id=?)'
             if kind == 's' else 'episode_id=?')
    database.execute(f"DELETE FROM TmaPlayback WHERE user_id=? AND movie_number=? AND job_id='' AND {scope}",
                     (user_id, number, 0 if kind == 'f' else item_id))


def recent(user_id, previous, limit=12):
    age, args = age_access.sql_filter(user_id, 'm.age_rating')
    rows = database.execute(f"""SELECT m.movie_number,m.movie_title,'resume'
        FROM TmaPlayback p JOIN Movies m ON m.movie_number=p.movie_number
        WHERE p.user_id=? AND p.job_id='' AND p.elapsed>0 AND {age}
        AND (p.episode_id=0 OR EXISTS (SELECT 1 FROM MovieSubcategories s JOIN MovieCategories c
            ON c.id=s.category_id WHERE c.movie_number=m.movie_number AND s.id=p.episode_id))
        GROUP BY m.movie_number ORDER BY MAX(p.updated) DESC LIMIT ?""", (user_id, *args, limit)).fetchall()
    seen = {row[0] for row in rows}
    return (rows + [r for r in previous if r[0] not in seen])[:limit]
