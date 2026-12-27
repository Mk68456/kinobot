"""Telegram Mini App: JSON API с авторизацией через initData."""
import asyncio
import io
import json
import logging
import re
import time
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote, urlsplit

from aiohttp import web
from aiogram.utils.web_app import safe_parse_webapp_init_data

from database.connection import database
from database import tma_playback
from database import age_access, categories, people, progress, stats, viewer_feed, viewer_ratings, wishlist
from database.search import get_movie_from_numb, get_movies_by_title
from services import instant, project_cast, project_ratings, tmdb
from services.subscriptions import check_subscription
from webpanel import tma_discovery, tma_variants

logger = logging.getLogger(__name__)

INIT_DATA_TTL = 24 * 60 * 60
CATALOG_PAGE = 24
SEARCH_LIMIT = 30
MEDIA_CACHE_SECONDS = 600
MEDIA_CACHE_ENTRIES = 32
MAX_POSTER_BYTES = 2 * 1024 * 1024
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

_IMAGE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

TMA_STATIC = Path(__file__).parent / "static" / "tma"
ASSET_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")

_CATALOG_CAST = """
    SELECT m.movie_number,m.movie_title,COALESCE(m.content_type,'movie'),r.body,COALESCE(t.tmdb_id,link.tmdb_id)
    FROM Movies m
    LEFT JOIN TmdbLinks t ON t.movie_number=m.movie_number AND t.kind=m.content_type
    LEFT JOIN RatingCache r ON r.cache_key='id:'||m.rating_source_id
    LEFT JOIN (
        SELECT movie_number,content_type,MIN(tmdb_id) AS tmdb_id
        FROM ContentRequests WHERE movie_number IS NOT NULL AND tmdb_id IS NOT NULL
        GROUP BY movie_number,content_type HAVING COUNT(DISTINCT tmdb_id)=1
    ) link ON link.movie_number=m.movie_number AND link.content_type=COALESCE(m.content_type,'movie')
"""


def bot_token(bot):
    """Токен для проверки подписи initData: атрибуты Bot или fallback на config."""
    for attr in ("_BaseBot__token", "_token"):
        token = getattr(bot, attr, None)
        if token:
            return token
    from data import config
    return getattr(config, "BOT_TOKEN", "")


def _auth_user(request, *, allow_preview=True):
    """ID пользователя из подписанного initData, со сроком давности 24 часа."""
    header = request.headers.get("Authorization", "")
    if not header.startswith("tma ") or not header[4:].strip():
        dev = request.app.get("tma_dev_user")
        if (
            allow_preview and dev and not header and request.remote in ("127.0.0.1", "::1")
            and urlsplit("//" + request.host).hostname in LOCAL_HOSTS
            and not any(name.lower() == "forwarded" or name.lower().startswith("x-forwarded-")
                        for name in request.headers)
        ):
            return int(dev)
        raise web.HTTPUnauthorized(reason="Откройте приложение из Telegram.")
    try:
        data = safe_parse_webapp_init_data(request.app["tma_token"], header[4:], json.loads)
    except ValueError:
        raise web.HTTPUnauthorized(reason="Сессия недействительна. Переоткройте приложение.")
    try:
        issued = int(data.get("auth_date") or 0)
    except (TypeError, ValueError):
        issued = 0
    if not issued or abs(time.time() - issued) > INIT_DATA_TTL:
        raise web.HTTPUnauthorized(reason="Сессия истекла. Переоткройте приложение.")
    user = data.get("user") or {}
    if not isinstance(user, dict) or type(user.get("id")) is not int or not 0 < user["id"] < 2**63:
        raise web.HTTPUnauthorized(reason="Сессия без пользователя.")
    request["tma_user_info"] = user
    return user["id"]


def _viewer(handler):
    async def authorized(request):
        user_id = _auth_user(request)
        bot = request.app["contest_bot"]
        if not await check_subscription(user_id, bot):
            raise web.HTTPForbidden(reason="Подпишитесь на каналы в боте и откройте приложение снова.")
        request["viewer_id"] = user_id
        return await handler(request)

    return authorized


async def _json(request, limit=4096):
    payload = bytearray()
    async for chunk in request.content.iter_chunked(4096):
        payload.extend(chunk)
        if len(payload) > limit:
            raise web.HTTPRequestEntityTooLarge(max_size=limit, actual_size=len(payload))
    value = json.loads(payload)
    if not isinstance(value, dict):
        raise ValueError("Ожидается объект запроса.")
    return value


def _poster_url(value):
    if not value:
        return None
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and not (url.username or url.password):
            return value
    except ValueError:
        return None
    if re.fullmatch(r"[A-Za-z0-9_-]+", value):
        return f"/tma/media/{quote(value, safe='')}"
    return None


def _item(number, title, info=None):
    info = info or get_movie_from_numb(number) or {}
    poster = _poster_url(info.get("poster_image")) or _poster_url(tma_discovery.rating_poster(number))
    return {
        "number": number,
        "title": title or info.get("movie_title"),
        "poster": poster,
        "kp": info.get("rating_kp"),
        "imdb": info.get("rating_imdb"),
        "tmdb_rating": project_ratings.rating(number),
        "age_rating": info.get("age_rating"),
        "content_type": info.get("content_type") or "movie",
        "section": info.get("catalog_section"),
    }


def _feed(rows, cache=None):
    if cache is None:
        cache = {}
    items = []
    for number, title, _reason in rows:
        if number not in cache:
            cache[number] = _item(number, title)
        items.append(cache[number])
    return items


async def home(request):
    user_id = request["viewer_id"]
    from database.catalog_sections import enabled_sections
    from webpanel.tma_admin import role
    bot_username = ""
    try:
        me = await request.app["contest_bot"].me
        bot_username = me.username or ""
    except Exception:
        logger.exception("TMA: get_me failed")
    sections = enabled_sections()
    cache = {}
    return web.json_response({
        "user_id": user_id,
        "bot_username": bot_username,
        "prefs": age_access.preferences(user_id),
        "external_search": bool(tmdb.TMDB_API_KEY),
        "admin_role": role(user_id) if request.get("tma_user_info") else None,
        "sections": [
            {"key": s["key"], "title": s["title"], "emoji": s["emoji"],
             "items": _feed(viewer_feed.new_releases(12, s["key"], user_id=user_id), cache)} for s in sections
        ],
        "continue": _feed(tma_playback.recent(user_id, viewer_feed.continue_watching(user_id, 12)), cache),
        "foryou": _feed(viewer_feed.personal(user_id, 12), cache),
        "liked": _feed(viewer_feed.liked(user_id, 12), cache),
        "new": _feed(viewer_feed.new_releases(12, user_id=user_id), cache),
        "popular": _feed(viewer_feed.popular(limit=12, user_id=user_id), cache),
    })


async def trends(request):
    user_id = request["viewer_id"]
    result = {kind: [] for kind in tma_discovery.KINDS}
    if not tmdb.TMDB_API_KEY:
        return web.json_response(result)
    charts = request.app["tma_charts"]
    lists = await asyncio.gather(*(charts.get(kind) for kind in result))
    if not any(lists):
        return web.json_response(result)
    match = tma_discovery.catalog_index(user_id)
    external = age_access.preferences(user_id)["max_age"] == 18
    for kind, cards in zip(result, lists):
        seen = set()
        for card in cards:
            number, allowed = match(card)
            if not allowed or (not number and not external):
                continue
            if number:
                item = _item(number, None)
                item["poster"] = item["poster"] or _poster_url(card["poster_url"])
            else:
                item = _project(kind, card)
            if item["number"] not in seen:
                result[kind].append(item)
                seen.add(item["number"])
    return web.json_response(result)


async def movie_poster(request):
    number = int(request.match_info["number"])
    info = _movie_info(number)
    if not age_access.allowed(request["viewer_id"], info):
        raise web.HTTPForbidden(reason="Недоступно при текущих возрастных настройках.")
    _, title, kind, body, tmdb_id = database.execute(_CATALOG_CAST + " WHERE m.movie_number=?", (number,)).fetchone()
    record = tma_discovery.rating_record(body)
    tmdb_id = tmdb_id or tma_discovery.rating_id(record)
    if not tmdb_id and title and not project_cast.title_key(title)[1] and record.get("year"):
        title = f"{title} ({record['year']})"
    fallback = await project_cast.catalog_poster(title or "", kind, tmdb_id)
    posters = [_poster_url(tma_discovery.rating_poster(number)), _poster_url(fallback)]
    return web.json_response({"posters": list(dict.fromkeys(p for p in posters if p))})


async def catalog(request):
    user_id = request["viewer_id"]
    try:
        page = int(request.query.get("page", "0"))
        if not 0 <= page <= (2**63 - 1) // CATALOG_PAGE:
            raise ValueError
    except ValueError:
        raise ValueError("Некорректная страница каталога.")
    section = _optional(request.query, "section")
    content_type = _optional(request.query, "type")
    age_filter, params = age_access.sql_filter(user_id)
    sql = f"SELECT movie_number, movie_title FROM Movies WHERE {age_filter}"
    if section:
        sql += " AND catalog_section=?"
        params.append(section)
    if content_type:
        sql += " AND COALESCE(content_type,'movie')=?"
        params.append(content_type)
    sql += " ORDER BY movie_number LIMIT ? OFFSET ?"
    params += [CATALOG_PAGE + 1, page * CATALOG_PAGE]
    rows = database.execute(sql, params).fetchall()
    return web.json_response({
        "items": [_item(number, title) for number, title in rows[:CATALOG_PAGE]],
        "page": page,
        "has_more": len(rows) > CATALOG_PAGE,
    })


def _optional(query, name):
    value = query.get(name) or None
    return None if value == "all" else value


async def search(request):
    user_id = request["viewer_id"]
    query = (request.query.get("q") or "").strip()
    if len(query) > 160:
        raise ValueError("Поисковый запрос слишком длинный.")
    mode = request.query.get("by", "title")
    if mode not in ("title", "actor"):
        raise ValueError("Выберите поиск по названию или актёру.")
    if len(query) < 2:
        return web.json_response({"items": []})
    content_type = _optional(request.query, "type")
    if mode == "actor":
        return web.json_response(await _search_actors(user_id, query, content_type))
    rows = get_movies_by_title(query, content_type=content_type)
    items = []
    for title, number in rows:
        info = get_movie_from_numb(number)
        if age_access.allowed(user_id, info):
            items.append(_item(number, title, info))
        if len(items) >= SEARCH_LIMIT:
            break
    return web.json_response({"items": items})


async def _search_actors(user_id, query, content_type):
    projects = await project_cast.by_actor(query)
    if content_type:
        projects = [card for card in projects if card["content_type"] == content_type]
    index = project_cast.project_index(projects)
    age_filter, params = age_access.sql_filter(user_id, "m.age_rating")
    sql = _CATALOG_CAST + f" WHERE {age_filter}"
    if content_type:
        sql += " AND COALESCE(m.content_type,'movie')=?"
        params.append(content_type)
    items = []
    linked = set()
    for number, title, kind, body, tmdb_id in database.execute(sql + " ORDER BY m.movie_number", params):
        project = project_cast.match_project(index, title or "", kind, tmdb_id)
        if project:
            linked.add((kind, project["tmdb_id"]))
        if len(items) < SEARCH_LIMIT and (
            project or project_cast.matches_actor(query, project_cast.cached_cast(body))
        ):
            items.append(_item(number, title))
    external = []
    if age_access.preferences(user_id)["max_age"] == 18:
        external = [
            _project(card["content_type"], card) for card in projects
            if (card["content_type"], card["tmdb_id"]) not in linked
        ][:SEARCH_LIMIT]
    return {"items": items, "external_items": external}


def _external_access(user_id):
    if age_access.preferences(user_id)["max_age"] != 18:
        raise web.HTTPForbidden(reason="Поиск вне каталога доступен при настройке 18+ в профиле.")
    if not tmdb.TMDB_API_KEY:
        raise web.HTTPServiceUnavailable(reason="Поиск вне каталога временно недоступен.")


def _project(kind, card):
    tmdb_id = card["tmdb_id"]
    return {
        "number": f"external:{kind}:{tmdb_id}",
        "tmdb_id": tmdb_id,
        "title": card["title"],
        "year": card.get("year"),
        "poster": _poster_url(card.get("poster_url")),
        "content_type": kind,
        "description": card.get("overview"),
    }


def _already_in_catalog(kind, card):
    from services.provider_catalog import identity

    payload = {"content_type": kind, "title": card["title"], "year": card.get("year") or ""}
    if database.execute("SELECT 1 FROM ProviderTitles WHERE identity=?", (identity(payload),)).fetchone():
        return True
    title = card["title"].casefold()
    year = card.get("year")
    same_year = f"{title} ({year})"
    for stored, _number in get_movies_by_title(card["title"], content_type=kind):
        if stored.casefold().strip() in (title, same_year):
            return True
    return False


async def external_search(request):
    user_id = request["viewer_id"]
    _external_access(user_id)
    query = request.query.get("q", "").strip()
    if not 2 <= len(query) <= 160:
        raise ValueError("Введите от 2 до 160 символов.")
    match = re.fullmatch(r"(.*?)\s*\(?((?:19|20)\d{2})\)?", query)
    title = match[1].strip() if match else query
    if len(title) < 2:
        return web.json_response({"items": []})
    kinds = ("movie", "series")
    results = await asyncio.gather(*(tmdb.search(title, kind, limit=8) for kind in kinds))
    cards = [_project(kind, card) for kind, matches in zip(kinds, results) for card in matches
             if (not match or str(card.get("year")) == match[2]) and not _already_in_catalog(kind, card)]
    return web.json_response({"items": cards})


async def external_project(request):
    user_id = request["viewer_id"]
    _external_access(user_id)
    kind, raw_id = request.match_info["kind"], request.match_info["tmdb_id"]
    if kind not in ("movie", "series") or not re.fullmatch(r"[1-9][0-9]{0,14}", raw_id):
        raise web.HTTPNotFound(reason="Произведение не найдено.")
    card = await tmdb.details(int(raw_id), kind, include_cast=True)
    if not card:
        raise web.HTTPNotFound(reason="Произведение не найдено.")
    return web.json_response({
        **_project(kind, card),
        "instant_available": instant.enabled(user_id),
        "cast": project_cast.tmdb_cast(card.get("credits") or {})[:project_cast.CAST_LIMIT],
        "tmdb_rating": card.get("tmdb_rating"),
        "age_rating": card.get("tmdb_age") if card.get("tmdb_age") in age_access.RATINGS else None,
    })


async def random_movie(request):
    user_id = request["viewer_id"]
    cards = viewer_feed.new_releases(limit=1, user_id=user_id, random_order=True)
    return web.json_response({"number": cards[0][0] if cards else None})


def _groups(user_id, number, content_type, variants):
    if content_type == "series":
        cats = categories.get_seasons_by_movie(number)
        season_marks = progress.season_progress(user_id, number)
    else:
        cats = categories.get_categories_by_movie(number)
        season_marks = {}
    groups = []
    for category in cats:
        cid, name = category[0], category[1]
        season_number = category[2] if content_type == "series" else None
        marks = progress.episode_marks(user_id, cid)
        episodes = [
            {"id": episode[0], "title": episode[1], "type": episode[3], "watched": episode[0] in marks,
             "variants": variants.get(episode[0], [])}
            for episode in categories.get_subcategories_by_category(cid)
        ]
        group = {"id": cid, "name": name, "episodes": episodes}
        if season_number is not None:
            group["season_number"] = season_number
            watched, total = season_marks.get(cid, (0, 0))
            group["watched_count"], group["total"] = watched, total
        groups.append(group)
    return groups


def _movie_info(number):
    if type(number) is not int or not 0 < number < 2**63:
        raise ValueError("Некорректный номер карточки.")
    info = get_movie_from_numb(number)
    if not info:
        raise web.HTTPNotFound(reason="Карточка не найдена.")
    return info


async def movie(request):
    user_id = request["viewer_id"]
    try:
        number = int(request.match_info["number"])
    except ValueError:
        raise ValueError("Некорректный номер фильма.")
    info = _movie_info(number)
    item = _item(number, None, info)
    age_allowed = age_access.allowed(user_id, info)
    if age_allowed:
        stats.log_watch(user_id, number, info.get("movie_title"))
        row = database.execute("""SELECT t.tmdb_id,p.fetched FROM TmdbLinks t LEFT JOIN TmdbProjects p
            ON p.kind=t.kind AND p.tmdb_id=t.tmdb_id WHERE t.movie_number=? AND t.kind=?""",
                               (number, item['content_type'])).fetchone()
        if row and tmdb.TMDB_API_KEY and (row[1] or 0) < time.time() - 86400:
            try:
                details = await asyncio.wait_for(tmdb.details(row[0], item['content_type']), 2)
            except TimeoutError:
                details = None
            if details:
                project_ratings.remember(item['content_type'], details)
                item['tmdb_rating'] = project_ratings.rating(number)
    age_allowed = age_allowed and age_access.allowed(user_id, get_movie_from_numb(number))
    variants = tma_variants.choices(number, item["content_type"] == "series") if age_allowed else {}
    item.update({
        "description": info.get("card_description"),
        "trailer": info.get("movie_trailer") if age_allowed else None,
        "age_allowed": age_allowed,
        "instant_available": age_allowed and age_access.preferences(user_id)["max_age"] == 18
        and instant.enabled(user_id),
        "wishlist": wishlist.has(user_id, number),
        "feedback": wishlist.feedback_state(user_id, number),
        "rating": viewer_ratings.summary(user_id, number) if age_allowed else None,
        "watched": progress.is_watched(user_id, number, item["content_type"]),
        "groups": _groups(user_id, number, item["content_type"], variants) if age_allowed else [],
        "main_file": bool(age_allowed and item["content_type"] == "movie" and info.get("movie_file")),
        "playback": tma_playback.positions(user_id, number) if age_allowed else [],
        "similar": _feed(viewer_feed.similar(number, user_id=user_id)) if age_allowed else [],
    })
    return web.json_response(item)


async def movie_cast(request):
    number = int(request.match_info["number"])
    info = _movie_info(number)
    if not age_access.allowed(request["viewer_id"], info):
        raise web.HTTPForbidden(reason="Недоступно при текущих возрастных настройках.")
    _, title, kind, body, tmdb_id = database.execute(_CATALOG_CAST + " WHERE m.movie_number=?", (number,)).fetchone()
    cast = await project_cast.catalog_cast(body, title or "", kind, tmdb_id)
    return web.json_response({"cast": cast})


async def set_rating(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    number = data.get("number")
    if not age_access.allowed(user_id, _movie_info(number)):
        raise web.HTTPForbidden(reason="Недоступно при текущих возрастных настройках.")
    if "score" not in data:
        raise ValueError("Укажите оценку.")
    return web.json_response({"rating": viewer_ratings.set_score(user_id, number, data["score"])})


async def wishlist_state(request):
    user_id = request["viewer_id"]
    items = []
    for number in wishlist.movie_ids(user_id, 100):
        item = _item(number, None)
        item["feedback"] = wishlist.feedback_state(user_id, number)
        items.append(item)
    disliked = [_item(number, None) for number in wishlist.disliked_ids(user_id, 100)]
    liked = [_item(number, None) for number in wishlist.liked_ids(user_id, 100)]
    return web.json_response({"items": items, "liked": liked, "disliked": disliked})


async def toggle_wishlist(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    number = data.get("number")
    _movie_info(number)
    if type(data.get("on")) is not bool:
        raise ValueError("Некорректная отметка желаемого.")
    if data["on"]:
        wishlist.add(user_id, number)
    else:
        wishlist.remove(user_id, number)
    return web.json_response({"wishlist": wishlist.has(user_id, number)})


async def set_feedback(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    number = data.get("number")
    _movie_info(number)
    state = data.get("state")
    if state not in wishlist.REACTIONS + (None,):
        raise ValueError("Недопустимая оценка.")
    wishlist.set_feedback(user_id, number, state)
    return web.json_response({"feedback": wishlist.feedback_state(user_id, number)})


async def set_watched(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    kind = data.get("kind")
    item_id = data.get("id")
    enabled = data.get("enabled")
    if (kind not in ("f", "e", "s") or type(item_id) is not int
            or not 0 < item_id < 2**63 or type(enabled) is not bool):
        raise ValueError("Некорректная отметка.")
    with database.transaction():
        number, _category = progress.set_watched(user_id, kind, item_id, enabled)
        if not age_access.allowed(user_id, get_movie_from_numb(number)):
            raise web.HTTPForbidden(reason="Недоступно при текущих возрастных настройках.")
        tma_playback.reset(user_id, number, kind, item_id)
    return web.json_response({"ok": True})


PROFILE_LISTS = ("wishlist", "liked", "disliked", "films", "series")


def _profile_payload(user_id):
    from database.wishlist import REACTIONS

    data = people.profile(user_id) or {}
    films, episodes = progress.totals(user_id)
    reactions = wishlist.reaction_counts(user_id)
    return {
        "code": data.get("project_code"),
        "display_name": data.get("display_name"),
        "nickname": data.get("nickname"),
        "username": data.get("username"),
        "joined_at": data.get("joined_at"),
        "counts": {
            "wishlist": len(wishlist.movie_ids(user_id, 500)),
            "liked": reactions.get("liked", 0),
            "disliked": reactions.get("disliked", 0),
            "films": films,
            "episodes": episodes,
            "series": len(progress.user_series(user_id, 0, 500)),
        },
        "age": age_access.preferences(user_id),
        "reactions": list(REACTIONS),
    }


async def profile_get(request):
    user_id = request["viewer_id"]
    if people.profile(user_id) is None:
        people.add_user(user_id, request.get("tma_user_info", {}).get("username"))
    return web.json_response(_profile_payload(user_id))


async def profile_name(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    if "nickname" not in data or not isinstance(data["nickname"], (str, type(None))):
        raise ValueError("Не передан ник.")
    if people.profile(user_id) is None:
        people.add_user(user_id, request.get("tma_user_info", {}).get("username"))
    people.set_nickname(user_id, data["nickname"])
    return web.json_response(_profile_payload(user_id))


async def profile_lists(request):
    user_id = request["viewer_id"]
    kind = request.query.get("kind") or "wishlist"
    if kind not in PROFILE_LISTS:
        raise ValueError("Неизвестный список.")
    items = []
    if kind == "wishlist":
        items = [_item(number, None) for number in wishlist.movie_ids(user_id, 60)]
    elif kind in wishlist.REACTIONS:
        numbers = sorted(wishlist.reaction_ids(user_id, kind, 60), reverse=True)
        items = [_item(number, None) for number in numbers]
    elif kind == "films":
        items = [_item(number, title) for number, title, _at in progress.user_films(user_id, 0, 60)]
    else:
        for number, title, watched, total in progress.user_series(user_id, 0, 60):
            card = _item(number, title)
            card.update({"watched_count": watched, "total": total, "watched": watched == total})
            items.append(card)
    return web.json_response({"kind": kind, "items": items})


async def age_get(request):
    user_id = request["viewer_id"]
    return web.json_response(age_access.preferences(user_id))


async def age_set(request):
    user_id = request["viewer_id"]
    data = await _json(request)
    if data.get("pin"):
        limit = data.get("limit")
        if data.get("disable"):
            ok, message = age_access.change_parental(user_id, data["pin"])
        else:
            ok, message = age_access.change_parental(user_id, data["pin"], limit)
        if not ok:
            raise ValueError(message)
        return web.json_response(age_access.preferences(user_id))
    if data.get("limit") is not None and data.get("pin2"):
        age_access.enable_parental(user_id, data["limit"], data["pin2"])
        return web.json_response(age_access.preferences(user_id))
    limit = data.get("max_age")
    if limit == 18:
        age_access.confirm_adult(user_id)
    elif limit == 16:
        age_access.safe_mode(user_id)
    else:
        raise ValueError("Выберите 16+ или подтвердите 18+.")
    return web.json_response(age_access.preferences(user_id))


class _PosterBuffer(io.BytesIO):
    def write(self, data):
        if self.tell() + len(data) > MAX_POSTER_BYTES:
            raise ValueError("Oversized catalog poster")
        return super().write(data)


def _read_local_poster(path):
    from data.settings import BOT_API_BASE, DATA_DIR
    root = (DATA_DIR / "telegram-bot-api").resolve()
    path = path.resolve(strict=True)
    if BOT_API_BASE != "http://127.0.0.1:8081" or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Invalid local poster path")
    with path.open("rb") as stream:
        return stream.read(MAX_POSTER_BYTES + 1)


async def media(request):
    file_id = request.match_info["file_id"]
    if (not re.fullmatch(r"[A-Za-z0-9_-]+", file_id)
            or not database.execute("SELECT 1 FROM Movies WHERE poster_image=? LIMIT 1", (file_id,)).fetchone()):
        raise web.HTTPNotFound(reason="Постер недоступен.")
    cache = request.app["tma_media"]
    cached = cache.get(file_id)
    now = time.monotonic()
    if cached and now < cached[2]:
        body, content_type, _expires = cached
        cache.move_to_end(file_id)
    else:
        try:
            bot = request.app["contest_bot"]
            file = await bot.get_file(file_id)
            content_type = _IMAGE_TYPES.get(Path(file.file_path).suffix.lower())
            if not content_type or (file.file_size or 0) > MAX_POSTER_BYTES:
                raise ValueError("Invalid catalog poster")
            path = Path(file.file_path)
            if path.is_absolute():
                body = await asyncio.to_thread(_read_local_poster, path)
            else:
                result = await bot.download_file(file.file_path, destination=_PosterBuffer(), timeout=10)
                body = result.getvalue()
            if not body or len(body) > MAX_POSTER_BYTES:
                raise ValueError("Oversized catalog poster")
        except Exception as error:
            logger.warning("TMA poster unavailable (%s)", type(error).__name__)
            raise web.HTTPNotFound(reason="Постер недоступен.") from None
        cache[file_id] = (body, content_type, time.monotonic() + MEDIA_CACHE_SECONDS)
        cache.move_to_end(file_id)
        if len(cache) > MEDIA_CACHE_ENTRIES:
            cache.popitem(last=False)
    return web.Response(
        body=body,
        content_type=content_type,
        headers={"Cache-Control": f"private, max-age={MEDIA_CACHE_SECONDS}"},
    )


async def index(request):
    """SPA мини-приложения: сборка Vite из webpanel/tma_app в webpanel/static/tma."""
    if not request.path.endswith("/"):
        raise web.HTTPFound("/tma/")
    path = TMA_STATIC / "index.html"
    if not path.is_file():
        return web.Response(
            text="Мини-приложение не собрано. Выполните сборку webpanel/tma_app (npm run build).",
            content_type="text/plain",
        )
    return web.FileResponse(path)


async def asset(request):
    name = request.match_info["name"]
    if not ASSET_NAME.fullmatch(name):
        raise web.HTTPNotFound()
    # Vite кладёт входные бандлы в static/, а вендорные файлы — в корень сборки.
    for base in (TMA_STATIC / "static", TMA_STATIC, TMA_STATIC / "assets"):
        candidate = base / name
        if candidate.is_file():
            return web.FileResponse(candidate)
    raise web.HTTPNotFound()



def configure(app, bot, config, public_url):
    app["tma_token"] = bot_token(bot)
    app["tma_media"] = OrderedDict()
    app["tma_charts"] = tma_discovery.WeeklyCharts()
    dev_user = getattr(config, "TMA_DEV_USER", 0)
    local_preview = (
        public_url.scheme == "http" and public_url.hostname in LOCAL_HOSTS
        and config.WEB_HOST in LOCAL_HOSTS
    )
    app["tma_dev_user"] = int(dev_user) if local_preview and dev_user else 0
    if app["tma_dev_user"]:
        logger.warning("TMA: локальное превью без Telegram, user_id=%s", app["tma_dev_user"])
    app.add_routes([
        web.get("/tma", index),
        web.get("/tma/", index),
        web.get("/tma/static/{name}", asset),
        web.get("/tma/media/{file_id}", media),
        web.get("/tma/api/home", _viewer(home)),
        web.get("/tma/api/trends", _viewer(trends)),
        web.get("/tma/api/catalog", _viewer(catalog)),
        web.get("/tma/api/search", _viewer(search)),
        web.get("/tma/api/external", _viewer(external_search)),
        web.get("/tma/api/external/{kind}/{tmdb_id}", _viewer(external_project)),
        web.get("/tma/api/random", _viewer(random_movie)),
        web.get("/tma/api/movie/{number}", _viewer(movie)),
        web.get("/tma/api/movie/{number}/cast", _viewer(movie_cast)),
        web.get("/tma/api/movie/{number}/poster", _viewer(movie_poster)),
        web.post("/tma/api/rating", _viewer(set_rating)),
        web.get("/tma/api/profile", _viewer(profile_get)),
        web.post("/tma/api/profile", _viewer(profile_name)),
        web.get("/tma/api/lists", _viewer(profile_lists)),
        web.get("/tma/api/wishlist", _viewer(wishlist_state)),
        web.post("/tma/api/wishlist", _viewer(toggle_wishlist)),
        web.post("/tma/api/feedback", _viewer(set_feedback)),
        web.post("/tma/api/watched", _viewer(set_watched)),
        web.get("/tma/api/age", _viewer(age_get)),
        web.post("/tma/api/age", _viewer(age_set)),
    ])
    from webpanel.tma_admin import configure as configure_admin
    configure_admin(app)
    from webpanel.tma_orders import configure as configure_orders
    configure_orders(app)
    from webpanel.tma_player import configure as configure_player
    configure_player(app)
