"""One score per catalogue card and viewer."""

from database.connection import database


def summary(user_id, movie_number):
    average, count, mine = database.execute(
        "SELECT AVG(score),COUNT(*),MAX(CASE WHEN user_id=? THEN score END)"
        " FROM MovieRatings WHERE movie_number=?",
        (user_id, movie_number),
    ).fetchone()
    return {"mine": mine, "average": round(average, 1) if count else None, "count": count}


def set_score(user_id, movie_number, score):
    if score is not None and (type(score) is not int or not 1 <= score <= 10):
        raise ValueError("Оценка должна быть целым числом от 1 до 10.")
    with database.transaction():
        if score is None:
            database.execute("DELETE FROM MovieRatings WHERE movie_number=? AND user_id=?", (movie_number, user_id))
        else:
            database.execute(
                """INSERT INTO MovieRatings(movie_number,user_id,score) VALUES (?,?,?)
                ON CONFLICT(movie_number,user_id) DO UPDATE SET score=excluded.score""",
                (movie_number, user_id, score),
            )
        return summary(user_id, movie_number)


def merge(source, target):
    """Keep the viewer's target score when both copies have been rated."""
    database.execute(
        """INSERT OR IGNORE INTO MovieRatings(movie_number,user_id,score)
        SELECT ?,user_id,score FROM MovieRatings WHERE movie_number=?""",
        (target, source),
    )
    database.execute("DELETE FROM MovieRatings WHERE movie_number=?", (source,))
