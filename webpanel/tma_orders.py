"""Signed viewer requests and instant jobs. Only server-side choices reach the worker."""
import asyncio
import json
import time

from aiohttp import web

from database import age_access, content_requests as requests, instant_jobs as jobs, provider_options, provider_queue
from database.connection import database
from database.search import get_movie_from_numb
from services import instant, project_cast, project_ratings, provider_catalog, request_target, request_voices, tmdb
from webpanel import tma_api, tma_discovery


def viewer(request):
    if not request.get('tma_user_info'):
        raise web.HTTPUnauthorized(reason='Откройте приложение из Telegram.')
    return request['viewer_id']


def access(user_id, number=None, *, quick=False):
    if number is not None and not age_access.allowed(user_id, get_movie_from_numb(number)):
        raise web.HTTPForbidden(reason='Карточка недоступна с текущими возрастными настройками.')
    if (quick or number is None) and age_access.preferences(user_id)['max_age'] != 18:
        raise web.HTTPForbidden(reason='Доступно только при настройке 18+.')
    if quick and not instant.enabled(user_id):
        raise web.HTTPForbidden(reason='Моментальная выгрузка сейчас недоступна.')


def integer(value, maximum, minimum=0):
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError('Некорректный номер.')
    return value


async def project(user_id, data, quick):
    number = data.get('catalog_number')
    if number is not None:
        integer(number, 2**63 - 1, 1)
        if 'tmdb_id' in data:
            raise ValueError('Выберите одну карточку.')
    access(user_id, number, quick=quick)
    if number is None:
        kind = data.get('content_type')
        if kind not in ('movie', 'series'):
            raise ValueError('Выберите фильм или сериал.')
        key = integer(data.get('tmdb_id'), 10**15 - 1, 1)
        local = None
    else:
        _, title, kind, body, key = database.execute(
            tma_api._CATALOG_CAST + ' WHERE m.movie_number=?', (number,)).fetchone()
        title, year = provider_catalog.split_title(title)
        record = tma_discovery.rating_record(body)
        year = year or str(record.get('year') or '')
        key = key or tma_discovery.rating_id(record)
        local = {'title': title, 'year': year}
        if not key and tmdb.TMDB_API_KEY:
            match = await project_cast._resolve_project(title + (f' ({year})' if year else ''), kind)
            key = match['tmdb_id'] if match else None
    details = await tmdb.details(key, kind) if key else None
    if number is None and not details:
        raise web.HTTPNotFound(reason='Не удалось получить карточку TMDB. Попробуйте ещё раз.')
    card = {**(details or {}), 'content_type': kind, 'tmdb_id': key, 'catalog_number': number}
    if local:
        card['title'] = local['title']
        card['year'] = local['year'] or card.get('year')
    card['year'] = str(card.get('year') or '')
    if not (card.get('title') or '').strip():
        raise ValueError('У карточки нет названия.')
    if quick and not card['year']:
        raise ValueError('Не удалось однозначно определить год. Отправьте заявку администратору.')
    access(user_id, number, quick=quick)
    return card


def request_item(item):
    return {k: item.get(k) for k in ('id', 'title', 'content_type', 'season', 'episode', 'voice',
                                     'year', 'status', 'movie_number', 'tmdb_id', 'votes')}


def record_vote(user_id, card, voice, evidence=None, *, ordinary=False):
    kind, key = card['content_type'], card['tmdb_id']
    project_ratings.remember(kind, card)
    title = card['title'] + (f" ({card['year']})" if card.get('year') else '')
    row = requests.vote(user_id, title, kind, card['season'], key, year=card['year'],
                        overview=card.get('overview'), poster_url=card.get('poster_url'),
                        episode=card['episode'], voice=voice, verification=card['verification'],
                        expected_episodes=card['expected'], voice_evidence=evidence)
    database.execute("""INSERT INTO TmaRequests(user_id,request_id,catalog_number,ordinary) VALUES (?,?,?,?)
        ON CONFLICT(user_id,request_id) DO UPDATE SET
        catalog_number=COALESCE(excluded.catalog_number,TmaRequests.catalog_number),
        ordinary=MAX(TmaRequests.ordinary,excluded.ordinary)""",
        (user_id, row['id'], card['catalog_number'], int(ordinary)))
    return row


def menu(item):
    status = item['status']
    if status in ('ready', 'clarify', 'working') and item['expires'] <= time.time():
        status = 'expired'
    value = {'id': item['id'], 'status': status, 'voice': item['payload'].get('voice') or ''}
    if status == 'clarify':
        value.update(stage='candidate', choices=[c['label'] for c in item['candidates']])
    if status == 'ready':
        value.update(stage='quality' if value['voice'] else 'voice', choices=item['choices'])
    if status == 'queued':
        value['note'] = provider_queue.status('options', item['id'])
    return value


def lookup(user_id, card, voice='', binding=None):
    payload = dict(query=card['title'], title=card['title'], year=card['year'], content_type=card['content_type'],
                   season=card['season'], episode=card['episode'], voice=voice, provider_binding=binding,
                   identity={'tmdb_id': card['tmdb_id'], 'original_title': card.get('original_title', ''),
                             'countries': card.get('countries') or []})
    with database.transaction():
        item = provider_options.create(user_id, payload)
        database.execute('DELETE FROM TmaOptions WHERE created<?', (time.time() - 172800,))
        database.execute('INSERT OR IGNORE INTO TmaOptions VALUES (?,?,?)',
                         (item['id'], json.dumps(card, ensure_ascii=False), time.time()))
    return web.json_response(menu(item))


async def voices(card):
    try:
        result = await asyncio.wait_for(request_voices.lookup(card['tmdb_id'], card['content_type']), 5)
    except TimeoutError:
        return []
    return result['voices']


async def start(request):
    user_id = viewer(request)
    data = await tma_api._json(request)
    action = data.get('action')
    if action not in ('voices', 'request', 'instant'):
        raise ValueError('Неизвестный тип запроса.')
    quick = action == 'instant'
    season = integer(data.get('season', 0), 999)
    episode = integer(data.get('episode', 0), 999 if quick else 9999)
    if episode and not season:
        raise ValueError('Укажите сезон.')
    voice = data.get('voice', '')
    if not isinstance(voice, str) or len(voice) > 80:
        raise ValueError('Укажите озвучку до 80 символов.')
    card = await project(user_id, data, quick)
    if action == 'voices':
        return web.json_response({'voices': [v['name'] for v in await voices(card)]})
    if card['content_type'] == 'movie' and (season or episode):
        raise ValueError('Для фильма сезон и серия не нужны.')
    if quick and card['content_type'] == 'series' and not (season and episode):
        raise ValueError('Для моментальной выгрузки укажите сезон и одну серию.')
    note, expected = '', ''
    if card['content_type'] == 'series':
        note, expected = await request_target.verify(card['tmdb_id'], season, episode)
    card.update(season=season, episode=episode, verification=note, expected=expected)
    if quick:
        access(user_id, card['catalog_number'], quick=True)
        if not jobs.online():
            raise ValueError('Обработчик не на связи. Можно отправить обычную заявку.')
        return lookup(user_id, card)
    studios = await voices(card) if voice else []
    evidence = next((v.get('evidence') for v in studios if v['name'] == voice), None)
    access(user_id, card['catalog_number'])
    with database.transaction():
        row = record_vote(user_id, card, voice.strip(), evidence, ordinary=True)
    return web.json_response({'request': request_item(row)})


def job_item(job):
    payload = job['payload']
    item = {k: payload.get(k) for k in ('title', 'content_type', 'season', 'episode', 'voice', 'quality', 'year')}
    item.update(id=job['id'], status=job['status'])
    if job['status'] == 'queued':
        item['note'] = provider_queue.status('job', job['id'])
    if job['status'] == 'ready':
        row = database.execute("""SELECT d.movie_number,m.age_rating FROM WebDrafts d
            JOIN Movies m ON m.movie_number=d.movie_number WHERE d.id=? AND d.status='published'""",
                               (job['draft_id'],)).fetchone()
        if row and age_access.allowed(job['user_id'], {'age_rating': row[1]}):
            item.update(publication='published', movie_number=row[0])
            selection = database.execute("""SELECT s.id,COALESCE(v.id,0) FROM MovieSubcategories s
                JOIN MovieCategories c ON c.id=s.category_id
                LEFT JOIN EpisodeVariants v ON v.episode_id=s.id AND v.file_id=?
                WHERE c.movie_number=? AND (s.file_id=? OR v.id IS NOT NULL) LIMIT 1""",
                                         (job['file_id'], row[0], job['file_id'])).fetchone()
            if selection:
                item['play_choice'] = dict(entry=selection[0], variant=selection[1])
        elif row is None:
            item['publication'] = 'review' if provider_catalog.policy()[0] else 'private'
    return item


def owned_job(key, user_id):
    job = jobs.get(key, user_id)
    if not job or not database.execute('SELECT 1 FROM TmaOrders WHERE job_id=?', (key,)).fetchone():
        raise web.HTTPNotFound(reason='Выгрузка не найдена.')
    access(user_id, job['payload'].get('catalog_number'), quick=True)
    return job


async def options(request):
    user_id = viewer(request)
    key = request.match_info['key']
    item = provider_options.get(key, user_id)
    row = database.execute('SELECT project FROM TmaOptions WHERE id=?', (key,)).fetchone()
    if not item or not row:
        raise web.HTTPNotFound(reason='Проверка вариантов недоступна.')
    card = json.loads(row[0])
    access(user_id, card['catalog_number'], quick=True)
    if request.method == 'GET':
        return web.json_response(menu(item))
    data = await tma_api._json(request)
    access(user_id, card['catalog_number'], quick=True)
    current = menu(item)
    if current['status'] not in ('ready', 'clarify'):
        raise ValueError('Варианты устарели. Запустите проверку повторно.')
    index = integer(data.get('index'), len(current['choices']) - 1)
    if current['stage'] != data.get('stage'):
        raise ValueError('Обновите список вариантов.')
    if current['stage'] == 'candidate':
        return lookup(user_id, card, binding=provider_options.select_candidate(key, user_id, index))
    choice = current['choices'][index]
    binding = item['binding'] or item['payload'].get('provider_binding')
    if current['stage'] == 'voice':
        return lookup(user_id, card, choice, binding)
    payload = dict(item['payload'], provider_binding=binding, quality=choice, options_id=key, delivery='tma',
                   metadata={'description': (card.get('overview') or '')[:2500],
                             'poster_url': (card.get('poster_url') or '')[:1000]})
    if card['catalog_number']:
        payload['catalog_number'] = card['catalog_number']
    if not provider_options.permits(user_id, payload):
        raise ValueError('Список устарел. Повторите поиск.')
    with database.transaction():
        old = database.execute('SELECT job_id FROM TmaOrders WHERE options_id=? AND quality=?',
                               (key, choice)).fetchone()
        if old:
            job = owned_job(old[0], user_id)
        else:
            vote = record_vote(user_id, card, payload['voice'])
            job = jobs.create(user_id, payload, vote['id'])
            database.execute('INSERT INTO TmaOrders VALUES (?,?,?)', (job['id'], key, choice))
    return web.json_response({'job': job_item(job)})


async def status(request):
    return web.json_response(job_item(owned_job(request.match_info['key'], viewer(request))))


async def history(request):
    user_id = viewer(request)
    orders, votes = [], []
    adult = age_access.preferences(user_id)['max_age'] == 18
    if adult:
        for key, in database.execute("""SELECT j.id FROM InstantJobs j JOIN TmaOrders t ON t.job_id=j.id
            WHERE j.user_id=? ORDER BY j.created_at DESC LIMIT 50""", (user_id,)).fetchall():
            orders.append(job_item(jobs.get(key, user_id)))
    rows = database.execute("""SELECT t.request_id,t.catalog_number FROM TmaRequests t
        WHERE t.user_id=? AND t.ordinary=1
        ORDER BY t.rowid DESC LIMIT 50""", (user_id,)).fetchall()
    for key, number in rows:
        if adult or (number and age_access.allowed(user_id, get_movie_from_numb(number))):
            votes.append(request_item(requests.get(key)))
    return web.json_response({'orders': orders, 'requests': votes})


def configure(app):
    from webpanel import tma_download
    view = tma_api._viewer
    app.add_routes([
        web.get('/tma/api/orders', view(history)),
        web.post('/tma/api/orders', view(start)),
        web.get('/tma/api/orders/options/{key}', view(options)),
        web.post('/tma/api/orders/options/{key}', view(options)),
        web.get('/tma/api/orders/jobs/{key}', view(status)),
    ])
    tma_download.configure(app)
