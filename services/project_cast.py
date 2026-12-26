"""Cast from catalogue metadata and the existing TMDB connection."""

import asyncio
import json
import re
import time
from collections import OrderedDict, defaultdict

import aiohttp

from services import tmdb

CAST_LIMIT = 12
_PEOPLE_LIMIT = 4
_CACHE_SIZE = 256
_CACHE_TTL = 3600
_cache = OrderedDict()
_YEAR_SUFFIX = re.compile(r"\s*\(((?:18|19|20)\d{2})\)\s*$")
_PROFILE_PATH = re.compile(r"/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)", re.I)
_CACHED_PHOTO = re.compile(
    r"https://(?:st\.kp\.yandex\.net|avatars\.mds\.yandex\.net|image\.openmoviedb\.com|image\.tmdb\.org)/\S+"
)


def _words(text):
    return re.findall(r"[^\W_]+", text.casefold().replace("ё", "е"))


def title_key(title):
    """Split the year suffix used by stored catalogue titles."""
    title = str(title)
    year = _YEAR_SUFFIX.search(title)
    name = title[:year.start()] if year else title
    return " ".join(_words(name)), year[1] if year else None


def _text(value):
    return " ".join(value.split())[:120] if isinstance(value, str) else ""


def _portrait(person, kinopoisk):
    if kinopoisk:
        photo = person.get("photo")
        return photo if isinstance(photo, str) and _CACHED_PHOTO.fullmatch(photo) else None
    path = person.get("profile_path")
    if isinstance(path, str) and _PROFILE_PATH.fullmatch(path):
        return f"https://image.tmdb.org/t/p/w185{path}"
    return None


def _cast(people, *, kinopoisk=False):
    result = {}
    for person in people:
        if not isinstance(person, dict):
            continue
        if kinopoisk and person.get("enProfession") != "actor":
            continue
        name = _text(person.get("name"))
        original = _text(person.get("enName" if kinopoisk else "original_name"))
        label = name or original
        if not label:
            continue
        role = person.get("description" if kinopoisk else "character")
        roles = person.get("roles")
        if not role and isinstance(roles, list) and roles and isinstance(roles[0], dict):
            role = roles[0].get("character")
        result.setdefault(
            " ".join(_words(label)),
            {"name": label, "role": _text(role), "photo_url": _portrait(person, kinopoisk),
             "aliases": [original] if original and original != label else []},
        )
    return list(result.values())


def cached_cast(body):
    """Ratings fetched by an administrator can also contain cast information."""
    if not body:
        return []
    try:
        record, = json.loads(body)
    except (ValueError, TypeError):
        return []
    return _cast(record.get("persons") or [], kinopoisk=True) if isinstance(record, dict) else []


def tmdb_cast(credits):
    return _cast(credits.get("cast") or [])


def matches_actor(query, cast):
    requested = _words(query)
    return bool(requested) and any(
        all(any(word.startswith(token) for word in _words(name)) for token in requested)
        for actor in cast for name in (actor["name"], *actor["aliases"])
    )


async def _cached(key, load, *args):
    now = time.monotonic()
    cached = _cache.get(key)
    if cached and cached[0] > now:
        _cache.move_to_end(key)
        return cached[1]
    try:
        value = await asyncio.wait_for(load(*args), timeout=12)
    except (aiohttp.ClientError, TimeoutError, RuntimeError, json.JSONDecodeError) as error:
        # Provider exception text can include request credentials.
        tmdb.logger.warning("TMDB metadata unavailable (%s)", type(error).__name__)
        return []
    _cache[key] = (time.monotonic() + (_CACHE_TTL if value else 300), value)
    _cache.move_to_end(key)
    if len(_cache) > _CACHE_SIZE:
        _cache.popitem(last=False)
    return value


async def _fetch(path, **params):
    async with tmdb._new_session() as session:
        return await tmdb._get_json(
            session, f"{tmdb._BASE_URL}/{path}",
            {"api_key": tmdb.TMDB_API_KEY, "language": "ru-RU", **params},
        )


async def _project_credits(kind, tmdb_id):
    path = f"tv/{tmdb_id}/aggregate_credits" if kind == "series" else f"movie/{tmdb_id}/credits"
    return tmdb_cast(await _fetch(path))


async def _resolve_project(title, kind):
    term, year = title_key(title)
    candidate_title = _YEAR_SUFFIX.sub("", str(title)).strip()
    if not term:
        return None
    results = await tmdb.search(candidate_title, kind, limit=20)
    matches = [
        item for item in results
        if item.get("tmdb_id") and title_key(item["title"])[0] == term and (not year or item.get("year") == year)
    ]
    return matches[0] if len(matches) == 1 else None


async def _resolve_credits(title, kind):
    match = await _resolve_project(title, kind)
    return await _project_credits(kind, match["tmdb_id"]) if match else []


async def _poster(title, kind, tmdb_id):
    item = await tmdb.details(tmdb_id, kind) if tmdb_id else await _resolve_project(title, kind)
    return item.get("poster_url") if item else None


async def catalog_poster(title, kind, tmdb_id=None):
    if not tmdb.TMDB_API_KEY:
        return None
    return await _cached(("poster", kind, tmdb_id or title), _poster, title, kind, tmdb_id) or None


async def for_catalog(title, kind, tmdb_id=None):
    if not tmdb.TMDB_API_KEY:
        return []
    if tmdb_id:
        return await _cached(("cast", kind, tmdb_id), _project_credits, kind, tmdb_id)
    return await _cached(("cast", kind, title), _resolve_credits, title, kind)


def _actor_keys(actor):
    return {tuple(_words(name)) for name in (actor["name"], *actor["aliases"])} - {()}


async def catalog_cast(body, title, kind, tmdb_id=None):
    """Keep local order and roles. Fill gaps from one project's credits, never by position."""
    local = cached_cast(body)[:CAST_LIMIT]
    if not local:
        return (await for_catalog(title, kind, tmdb_id))[:CAST_LIMIT]
    if not tmdb.TMDB_API_KEY or all(person["photo_url"] for person in local):
        return local
    try:
        credits = await asyncio.wait_for(for_catalog(title, kind, tmdb_id), timeout=3)
    except TimeoutError:
        return local
    index = defaultdict(set)
    for i, person in enumerate(credits):
        for key in _actor_keys(person):
            index[key].add(i)
    for person in local:
        if not person["photo_url"]:
            matches = {i for key in _actor_keys(person) for i in index.get(key, ())}
            if len(matches) == 1:
                person["photo_url"] = credits[matches.pop()]["photo_url"]
    return local


def tmdb_project(item):
    kind = {"movie": "movie", "tv": "series"}.get(item.get("media_type"))
    title = item.get("title") or item.get("name")
    tmdb_id = item.get("id")
    if item.get("adult") or not kind or not title or type(tmdb_id) is not int or tmdb_id <= 0:
        return None
    date = item.get("release_date") or item.get("first_air_date") or ""
    poster = item.get("poster_path")
    return {
        "tmdb_id": tmdb_id,
        "content_type": kind,
        "title": title,
        "original_title": item.get("original_title") or item.get("original_name") or title,
        "year": date.split("-")[0] or None,
        "poster_url": f"{tmdb._IMAGE_BASE}{poster}" if poster else None,
        "overview": item.get("overview"),
    }


async def _acting_projects(query):
    data = await _fetch("search/person", query=query, include_adult="false")
    people = [person for person in data.get("results") or []
              if type(person.get("id")) is int and person["id"] > 0 and not person.get("adult")]
    exact = [person for person in people
             if any(_words(name) == _words(query)
                    for name in (person.get("name") or "", person.get("original_name") or ""))]
    results = await asyncio.gather(
        *(_fetch(f"person/{person['id']}/combined_credits") for person in (exact or people)[:_PEOPLE_LIMIT])
    )
    projects = {}
    credits = [item for result in results for item in result.get("cast") or []]
    for item in sorted(credits, key=lambda credit: credit.get("popularity") or 0, reverse=True):
        card = tmdb_project(item)
        if card:
            projects.setdefault((card["content_type"], card["tmdb_id"]), card)
    return list(projects.values())


async def by_actor(query):
    if not tmdb.TMDB_API_KEY or not _words(query):
        return []
    return await _cached(("person", query.casefold()), _acting_projects, query)


def project_index(projects):
    index = defaultdict(list)
    for card in projects:
        index[card["content_type"], card["tmdb_id"]].append(card)
        aliases = {title_key(card["title"])[0], title_key(card["original_title"])[0]}
        for name in aliases:
            index[card["content_type"], name].append(card)
    return index


def match_project(index, title, kind, tmdb_id=None):
    if tmdb_id:
        matches = index.get((kind, tmdb_id), ())
        return matches[0] if matches else None
    name, year = title_key(title)
    matches = index.get((kind, name), ())
    matches = [card for card in matches if not year or card["year"] == year]
    return matches[0] if len(matches) == 1 else None
