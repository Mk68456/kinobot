"""Authenticated playback, bounded single-file grants and season artwork for the Mini App."""
import asyncio
from collections import OrderedDict
from dataclasses import dataclass
import re
import secrets
import time

from aiohttp import web

from database import categories, tma_playback
from database.connection import database
from database.search import get_movie_from_numb
from services import tmdb
from webpanel import tma_api, tma_discovery, tma_download, tma_orders, tma_variants

IDLE = 600


@dataclass
class Session:
    user_id: int
    number: int
    job: str
    episode: int
    entry: int
    variant: int
    file_id: str
    expires: float
    sequence: int = 0
    compat_duration: float = 0
    compat_checked: float = 0

    def verify(self):
        if self.expires <= time.monotonic():
            raise web.HTTPForbidden(reason='Сеанс просмотра истёк.')
        if self.job:
            current = tma_download.ready(self.job, self.user_id)['file_id']
        else:
            current = tma_variants.resolve((self.number, self.entry, self.variant), self.user_id)
        if current != self.file_id:
            raise web.HTTPGone(reason='Файл изменился. Обновите карточку.')


def session_for(request, token):
    if not isinstance(token, str) or token not in request.app['tma_streams']:
        raise web.HTTPForbidden(reason='Откройте плеер заново.')
    return request.app['tma_streams'][token]


async def open_player(request):
    user = tma_orders.viewer(request)
    data = await tma_api._json(request)
    job = ''
    number = entry = variant = episode = 0
    if set(data) == {'job'} and isinstance(data['job'], str):
        job = data['job']
        file_id = tma_download.ready(job, user)['file_id']
    elif set(data) == {'number', 'entry', 'variant'}:
        number = tma_orders.integer(data['number'], 2**63 - 1, 1)
        entry = tma_orders.integer(data['entry'], 2**63 - 1)
        variant = tma_orders.integer(data['variant'], 2**63 - 1)
        file_id = tma_variants.resolve((number, entry, variant), user)
        if get_movie_from_numb(number)['content_type'] == 'series':
            episode = entry
    else:
        raise ValueError('Выберите файл из карточки или готовой выгрузки.')
    token = secrets.token_urlsafe(32)
    sessions = request.app['tma_streams']
    now = time.monotonic()
    for expired in [k for k, s in sessions.items() if s.expires <= now]:
        del sessions[expired]
    sessions[token] = Session(user, number, job, episode, entry, variant, file_id, now + IDLE)
    if len(sessions) > 1024:
        sessions.popitem(last=False)
    checkpoints = tma_playback.positions(user, number, job)
    resume = next((p['elapsed'] for p in checkpoints if p['episode'] == episode), 0)
    return web.json_response({'url': '/tma/stream?key=' + token, 'key': token, 'elapsed': resume},
                             headers={'Cache-Control': 'private, no-store'})


async def stream(request):
    session = session_for(request, request.query.get('key'))
    session.verify()
    if not await tma_api.check_subscription(session.user_id, request.app['contest_bot']):
        raise web.HTTPForbidden(reason='Проверьте подписку.')
    session.verify()
    headers = {'Content-Disposition': 'inline', 'Cache-Control': 'private, no-store',
               'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
               'Cross-Origin-Resource-Policy': 'same-origin'}
    return await tma_download.send_file(request, session.file_id, headers, session.verify, inline=True)


async def checkpoint(request):
    user = tma_orders.viewer(request)
    data = await tma_api._json(request)
    token = data.get('key')
    session = session_for(request, token)
    if session.user_id != user:
        raise web.HTTPForbidden(reason='Сеанс просмотра недоступен.')
    session.verify()
    duration = tma_orders.integer(data.get('duration'), 86400 * 7, 1)
    elapsed = tma_orders.integer(data.get('elapsed'), duration)
    sequence = tma_orders.integer(data.get('sequence'), 2**31 - 1, 1)
    ended = data.get('ended', False)
    if type(ended) is not bool or ended and elapsed < duration - 1:
        raise ValueError('Проверьте позицию просмотра.')
    if sequence > session.sequence:
        tma_playback.record(user, session.number, session.job, session.episode, session.entry,
                            session.variant, elapsed, duration, ended)
        session.sequence = sequence
        session.expires = time.monotonic() + IDLE
        request.app['tma_streams'].move_to_end(token)
    return web.json_response({'ok': True})


async def season_art(request):
    user = tma_orders.viewer(request)
    number = tma_orders.integer(int(request.match_info['number']), 2**63 - 1, 1)
    season = tma_orders.integer(int(request.match_info['season']), 999)
    tma_orders.access(user, number)
    row = database.execute(tma_api._CATALOG_CAST + ' WHERE m.movie_number=?', (number,)).fetchone()
    if not row or row[2] != 'series':
        raise web.HTTPNotFound(reason='Сериал недоступен.')
    key = row[4] or tma_discovery.rating_id(tma_discovery.rating_record(row[3]))
    episodes = database.execute("""SELECT s.id,s.name FROM MovieSubcategories s
        JOIN MovieCategories c ON c.id=s.category_id WHERE c.movie_number=? AND c.season_number=?""",
                                (number, season)).fetchall()
    if not key or not episodes or not tmdb.TMDB_API_KEY:
        return web.json_response({})
    cache = request.app['tma_season_art']
    cached = cache.get((key, season))
    if not cached or cached[0] < time.monotonic():
        try:
            data = await asyncio.wait_for(tmdb.series_structure(key, season), timeout=4)
        except TimeoutError:
            data = None
        art = {}
        for part in (data or {}).get('episodes') or []:
            if not isinstance(part, dict) or type(part.get('episode_number')) is not int:
                continue
            path = part.get('still_path')
            image = ('https://image.tmdb.org/t/p/w300' + path if isinstance(path, str)
                     and re.fullmatch(r'/[A-Za-z0-9_-]+\.(jpg|png|webp)', path) else None)
            runtime = part.get('runtime')
            art[part['episode_number']] = dict(image=image, title=str(part.get('name') or '')[:160],
                                              minutes=runtime if type(runtime) is int and runtime > 0 else None)
        cached = cache[(key, season)] = (time.monotonic() + (21600 if art else 120), art)
        if len(cache) > 128:
            cache.popitem(last=False)
    tma_orders.access(user, number)
    result = {}
    for episode in episodes:
        matched, index, _ = categories.episode_order(episode)
        if matched == 0 and index in cached[1]:
            result[episode[0]] = cached[1][index]
    return web.json_response(result)


def configure(app):
    from webpanel import tma_compatible
    tma_compatible.configure(app)
    app['tma_streams'] = OrderedDict()
    app['tma_season_art'] = OrderedDict()
    app.add_routes([
        web.post('/tma/api/player', tma_api._viewer(open_player)),
        web.post('/tma/api/player/position', tma_api._viewer(checkpoint)),
        web.get('/tma/api/movie/{number}/seasons/{season}/art', tma_api._viewer(season_art)),
        web.get('/tma/stream', stream),
    ])
