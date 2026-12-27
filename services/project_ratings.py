"""TMDB metadata keyed by media type and provider ID, separate from viewer scores."""
import json
import time

from database import age_access
from database.connection import database


def remember(kind, card):
    key = card.get('tmdb_id')
    if not key or 'tmdb_age' not in card:
        return
    with database.transaction():
        database.execute("""INSERT OR REPLACE INTO TmdbProjects(kind,tmdb_id,score,votes,age,fetched)
            VALUES (?,?,?,?,?,?)""", (kind, key, card.get('tmdb_rating'), card.get('tmdb_votes', 0),
                                      card.get('tmdb_age'), time.time()))


def project_id(payload):
    return payload.get('tmdb_id') or (payload.get('identity') or {}).get('tmdb_id')


def certification(kind, key):
    if not key:
        return None
    row = database.execute('SELECT age FROM TmdbProjects WHERE kind=? AND tmdb_id=?', (kind, key)).fetchone()
    ages = {row[0]} if row and row[0] else set()
    # Use only cached KP records with a verified link in the same namespace.
    for raw, in database.execute("SELECT body FROM RatingCache WHERE cache_key LIKE 'id:%' AND body LIKE '%tmdb%'"):
        try:
            item, = json.loads(raw)
            if str(item['externalId']['tmdb']) != str(key):
                continue
            if 'isSeries' not in item and 'type' not in item:
                continue
            series = item.get('isSeries') or item.get('type') in ('tv-series', 'animated-series')
            if bool(series) == (kind == 'series') and type(item.get('ageRating')) is int:
                ages.add(str(item['ageRating']) + '+')
        except (KeyError, TypeError, ValueError):
            continue
    return next(iter(ages)) if len(ages) == 1 and ages.issubset(age_access.RATINGS) else None


def link(number, kind, key):
    if key:
        database.execute("INSERT OR IGNORE INTO TmdbLinks VALUES (?,?,?)", (number, kind, key))


def rating(number):
    row = database.execute("""SELECT p.score FROM TmdbLinks l JOIN TmdbProjects p
                            ON p.kind=l.kind AND p.tmdb_id=l.tmdb_id WHERE l.movie_number=?""", (number,)).fetchone()
    return row[0] if row else None


def published(draft_id, number, payload):
    from database import content_requests
    request = content_requests.by_draft(draft_id)
    kind = payload.get('content_type') or (request or {}).get('content_type')
    key = project_id(payload) or (request or {}).get('tmdb_id')
    if not kind:
        return
    link(number, kind, key)
    # A bulk upload may fulfil several individual requests for this title.
    rows = database.execute("""SELECT DISTINCT r.id FROM ContentRequests r JOIN TmaRequests t ON t.request_id=r.id
        WHERE r.status IN ('new','planned') AND r.content_type=?
        AND (r.draft_id=? OR r.tmdb_id=? OR t.catalog_number=?)""", (kind, draft_id, key, number)).fetchall()
    for request_id, in rows:
        item = content_requests.get(request_id)
        if content_requests.target_available(item, number):
            database.execute("UPDATE ContentRequests SET status='added',movie_number=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (number, request_id))
