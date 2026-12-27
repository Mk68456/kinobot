"""Weekly TMDB charts. Only the public results are cached across viewers."""

import asyncio
import json
import logging
import re
import time
from collections import defaultdict

import aiohttp

from database import age_access
from database.connection import database
from services import project_cast, provider_catalog, tmdb

logger = logging.getLogger(__name__)
KINDS = ("movie", "series")


class WeeklyCharts:
    def __init__(self):
        self.locks = {kind: asyncio.Lock() for kind in KINDS}
        self.cache = {}

    async def get(self, kind):
        async with self.locks[kind]:
            refresh, expires, saved = self.cache.get(kind, (0, 0, []))
            now = time.monotonic()
            if now < refresh:
                return saved if now < expires else []
            try:
                rows = await asyncio.wait_for(tmdb.trending(kind), 5)
                if not isinstance(rows, list):
                    raise ValueError("Invalid trending results")
                cards = {}
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    media = "tv" if kind == "series" else "movie"
                    card = project_cast.tmdb_project({**row, "media_type": media})
                    if card and all(isinstance(card[key], str) and card[key].strip() for key in ("title", "original_title")):
                        cards.setdefault(card["tmdb_id"], card)
            except (aiohttp.ClientError, TimeoutError, RuntimeError, ValueError, KeyError, TypeError, AttributeError) as error:
                logger.warning("TMDB trends unavailable for %s (%s)", kind, type(error).__name__)
                self.cache[kind] = (now + 90, expires, saved)
                return saved if now < expires else []
            result = list(cards.values())[:20]
            self.cache[kind] = (now + 1800, now + 86400, result)
            return result


def rating_record(raw):
    try:
        record, = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return {}
    return record if isinstance(record, dict) else {}


def rating_poster(number):
    row = database.execute(
        "SELECT r.body FROM Movies m JOIN RatingCache r ON r.cache_key='id:'||m.rating_source_id "
        "WHERE m.movie_number=?", (number,),
    ).fetchone()
    poster = rating_record(row[0]).get("poster") if row else None
    if isinstance(poster, dict):
        for field in ("url", "previewUrl"):
            url = poster.get(field)
            if isinstance(url, str) and url.startswith("https://"):
                return url
    return None


def rating_id(record):
    links = record.get("externalId")
    value = links.get("tmdb") if isinstance(links, dict) else None
    if re.fullmatch(r"[1-9][0-9]{0,14}", str(value)):
        return int(value)
    return None


def catalog_index(user_id):
    """Prefer explicit links. Never identify a remake by a partial title match."""
    age, args = age_access.sql_filter(user_id, "m.age_rating")
    rows = database.execute(f"""
        SELECT m.movie_number, m.movie_title, coalesce(m.content_type,'movie'), r.body,
               coalesce(t.tmdb_id,link.tmdb_id), s.enabled AND ({age}),
               coalesce(m.movie_file,'')<>'' OR media.movie_number IS NOT NULL
          FROM Movies m
          LEFT JOIN TmdbLinks t ON t.movie_number=m.movie_number AND t.kind=m.content_type
          JOIN CatalogSections s ON s.section_key=m.catalog_section
          LEFT JOIN RatingCache r ON r.cache_key='id:'||m.rating_source_id
          LEFT JOIN (
             SELECT movie_number,content_type,MIN(tmdb_id) AS tmdb_id FROM ContentRequests
             WHERE movie_number IS NOT NULL AND tmdb_id IS NOT NULL
             GROUP BY movie_number,content_type HAVING COUNT(DISTINCT tmdb_id)=1
          ) link ON link.movie_number=m.movie_number AND link.content_type=coalesce(m.content_type,'movie')
          LEFT JOIN (
             SELECT DISTINCT c.movie_number FROM MovieCategories c
             JOIN MovieSubcategories sub ON sub.category_id=c.id
             LEFT JOIN EpisodeVariants v ON v.episode_id=sub.id
             WHERE coalesce(sub.file_id,'')<>'' OR coalesce(v.file_id,'')<>''
          ) media ON media.movie_number=m.movie_number
    """, args)
    links = defaultdict(set)
    names = defaultdict(set)
    status = {}
    for number, title, kind, body, linked_id, allowed, available in rows:
        record = rating_record(body)
        name, year = project_cast.title_key(title or "")
        tmdb_id = linked_id or rating_id(record)
        status[number] = (allowed, available, kind, tmdb_id)
        if tmdb_id:
            links[kind, tmdb_id].add(number)
        elif name:
            year = year or str(record.get("year") or "")
            names[kind, name, year].add(number)
    provider = dict(database.execute("SELECT identity,movie_number FROM ProviderTitles"))

    def match(card):
        kind, tmdb_id = card["content_type"], card["tmdb_id"]
        matches = links.get((kind, tmdb_id), set())
        if not matches and card["year"]:
            number = provider.get(provider_catalog.identity(card))
            if number in status and status[number][2:] == (kind, None):
                matches = {number}
        if not matches:
            titles = {project_cast.title_key(card[key])[0] for key in ("title", "original_title")}
            for year in (card["year"], ""):
                matches = {n for name in titles for n in names.get((kind, name, year), ())}
                if matches:
                    break
        if not matches:
            return None, True
        if len(matches) != 1:
            return None, False
        number, = matches
        allowed, available, _, _ = status[number]
        return number if available else None, bool(allowed)

    return match
