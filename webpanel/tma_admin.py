"""Administrative Mini App routes with an independently checked Telegram identity."""
import re

from aiohttp import web

from database import administrators, content_requests, instant_settings, provider_batches, stats
from database.connection import database
from services import project_ratings, provider_catalog


def role(user_id):
    # Project codes are sequential. A code alone must not grant administrative access.
    owners = administrators.owners()
    if user_id in owners:
        if stats.find_user_by_code('KT_00002') == user_id:
            return 'creator'
        return 'admin'
    return 'admin' if user_id in administrators.additional() else None


def _authorized(handler, *, creator_only=False):
    from webpanel.tma_api import _auth_user

    async def authorized(request):
        actor = _auth_user(request, allow_preview=False)
        privilege = role(actor)
        if not privilege or creator_only and privilege != 'creator':
            raise web.HTTPForbidden(reason='Недостаточно прав для этого действия.')
        request['admin_id'] = actor
        request['admin_role'] = privilege
        return await handler(request)

    return authorized


def _scope(request):
    return None if request['admin_role'] == 'creator' else request['admin_id']


def _public_batch(batch, *, include_choices=False):
    payload = batch['payload']
    result = {key: batch[key] for key in ('id', 'status', 'counts', 'publication', 'error', 'skipped')}
    result.update({k: payload[k] for k in ('title', 'year', 'content_type')})
    if include_choices and batch['status'] == 'selecting':
        result['choices'] = provider_batches.variant_choices(batch)
    return result


async def dashboard(request):
    return web.json_response({
        'role': request['admin_role'],
        'enabled': instant_settings.effective()[0],
        'batches': [_public_batch(batch) for batch in provider_batches.recent(_scope(request))],
    })


async def _batch_project(data):
    if 'catalog_number' in data:
        number = data['catalog_number']
        if 'tmdb_id' in data or type(number) is not int or not 0 < number < 2**63:
            raise ValueError('Некорректная карточка каталога.')
        row = database.execute(
            "SELECT movie_title,content_type FROM Movies WHERE movie_number=? AND content_type IN ('movie','series')",
            (number,),
        ).fetchone()
        if not row or not row[0]:
            raise web.HTTPNotFound(reason='Карточка каталога не найдена.')
        title, stored_year = provider_catalog.split_title(row[0])
        year = data.get('year')
        if stored_year and year not in (None, '', stored_year):
            raise ValueError('Год должен совпадать с годом в карточке каталога.')
        return {'title': title, 'year': stored_year or year, 'content_type': row[1], 'catalog_number': number}
    if 'tmdb_id' in data:
        from services import tmdb

        number = data['tmdb_id']
        # Older Mini App clients only supported series and omitted the kind.
        kind = data.get('content_type', 'series')
        if type(number) is not int or not 0 < number < 10**15 or kind not in ('movie', 'series'):
            raise ValueError('Некорректная карточка TMDB.')
        card = await tmdb.details(number, kind)
        if not card:
            raise web.HTTPNotFound(reason='Проект в TMDB не найден.')
        project_ratings.remember(kind, {**card, 'tmdb_id': number})
        return {
            'tmdb_id': number,
            'title': card['title'], 'year': card.get('year') or data.get('year'), 'content_type': kind,
            'metadata': {'description': str(card.get('overview') or '')[:2500],
                         'poster_url': str(card.get('poster_url') or '')[:1000]},
        }
    return {key: data.get(key) for key in ('title', 'year', 'content_type')}


async def create_batch(request):
    from webpanel.tma_api import _json

    if not instant_settings.effective()[0]:
        raise ValueError('Массовая загрузка выключена в настройках быстрой выдачи.')
    data = await _json(request)
    project = await _batch_project(data)
    if not role(request['admin_id']):
        raise web.HTTPForbidden(reason='Недостаточно прав для этого действия.')
    if not instant_settings.effective()[0]:
        raise ValueError('Массовая загрузка выключена в настройках быстрой выдачи.')
    title, year, kind = (project[key] for key in ('title', 'year', 'content_type'))
    if (not isinstance(title, str) or not 1 <= len(title.strip()) <= 180
            or not isinstance(year, str) or not re.fullmatch(r'(?:19|20)[0-9]{2}', year)
            or kind not in ('movie', 'series')):
        raise ValueError('Укажите название, тип проекта и четырёхзначный год.')
    project.update(title=title.strip(), query=title.strip(), select_variants=True)
    with database.transaction():
        if 'catalog_number' in project:
            provider_catalog.title_number(project)
        batch = provider_batches.create(request['admin_id'], project)
        batch = provider_batches.control(batch['id'], request['admin_id'], 'start')
    return web.json_response(_public_batch(batch), status=201)


def _batch(request):
    batch = provider_batches.get(request.match_info['id'], _scope(request))
    if not batch:
        raise web.HTTPNotFound(reason='Партия не найдена.')
    return batch


async def batch_detail(request):
    return web.json_response(_public_batch(_batch(request), include_choices=True))


async def batch_action(request):
    from webpanel.tma_api import _json

    batch = _batch(request)
    data = await _json(request, limit=256_000)
    action = data.get('action')
    if action == 'select':
        if not instant_settings.effective()[0]:
            raise ValueError('Массовая загрузка выключена.')
        updated = provider_batches.confirm_selection(batch['id'], batch['admin_id'], data.get('choices'))
    elif action in ('start', 'pause', 'resume', 'retry', 'cancel'):
        if action in ('start', 'resume', 'retry') and not instant_settings.effective()[0]:
            raise ValueError('Массовая загрузка выключена.')
        updated = provider_batches.control(batch['id'], batch['admin_id'], action, require_selection=True)
    else:
        raise ValueError('Неизвестное действие.')
    return web.json_response(_public_batch(updated, include_choices=True))


def _settings():
    automatic, age = provider_catalog.policy()
    members = []
    owners = administrators.owners()
    for user_id in sorted(owners | administrators.additional()):
        row = database.execute('SELECT project_code, username FROM Users WHERE id=?', (user_id,)).fetchone()
        code, username = row if row else (None, None)
        members.append({'code': code, 'username': username, 'role': role(user_id),
                        'config_owner': user_id in owners})
    return {'instant_mode': instant_settings.mode(), 'automatic': automatic,
            'publication_age': age, 'administrators': members}


async def settings_get(request):
    return web.json_response(_settings())


async def settings_save(request):
    from webpanel.tma_api import _json

    data = await _json(request)
    automatic, age, mode = data.get('automatic'), data.get('publication_age'), data.get('instant_mode')
    if automatic is True and not age:
        raise ValueError('Укажите возрастную маркировку новых карточек.')
    if not isinstance(mode, str):
        raise ValueError('Неизвестный режим быстрой выдачи.')
    with database.transaction():
        provider_catalog.set_policy(automatic, age)
        instant_settings.set_mode(mode, request['admin_id'])
    return web.json_response(_settings())


async def administrator_change(request):
    from webpanel.tma_api import _json

    data = await _json(request)
    code, add = data.get('code'), data.get('add')
    if not isinstance(code, str) or not re.fullmatch(r'KT_[0-9]{5,19}', code, re.IGNORECASE) or type(add) is not bool:
        raise ValueError('Укажите код пользователя вида KT_00003.')
    user_id = stats.find_user_by_code(code)
    if user_id is None:
        raise ValueError('Пользователь не найден.')
    administrators.change(request['admin_id'], user_id, add=add)
    return web.json_response(_settings())


def _blocked_publication(request, item):
    """Only offer the old missing-age failure to the owner of the file or the creator."""
    from webpanel import repository
    if item['status'] not in ('new', 'planned') or not item['draft_id'] or not provider_catalog.policy()[0]:
        return None
    row = database.execute("""SELECT f.admin_id,f.asset_id FROM ProviderFiles f
            JOIN InstantJobs j ON j.draft_id=f.draft_id AND j.asset_id=f.asset_id
            JOIN TmaOrders t ON t.job_id=j.id JOIN WebAssets a ON a.id=f.asset_id AND a.admin_id=f.admin_id
            WHERE f.draft_id=? AND j.request_id=? AND f.publish_error=? AND j.status='ready'
            AND a.status='ready' AND a.file_id=j.file_id LIMIT 1""",
                           (item['draft_id'], item['id'], provider_catalog.MISSING_AGE)).fetchone()
    if not row or _scope(request) not in (None, row[0]):
        return None
    draft = repository.draft(item['draft_id'], row[0])
    if not draft or draft['status'] != 'draft' or draft['stream_pending']:
        return None
    body = draft['body']
    if body.get('age_rating') or len(body['items']) != 1 or body['items'][0]['asset_id'] != row[1]:
        return None
    return row[0], repository.review_token(draft)


async def requests_list(request):
    from webpanel.tma_orders import request_item
    page = content_requests.web_page(request.query.get('offset', 0), 20)
    items = []
    for row in page['items']:
        item = request_item(row)
        blocked = _blocked_publication(request, row)
        if blocked:
            item['publication_token'] = blocked[1]
        link = database.execute("""SELECT DISTINCT catalog_number FROM TmaRequests
            WHERE request_id=? AND catalog_number IS NOT NULL LIMIT 2""", (row['id'],)).fetchall()
        item['catalog_number'] = link[0][0] if len(link) == 1 else None
        items.append(item)
    return web.json_response({**page, 'items': items})


async def request_update(request):
    from webpanel.tma_api import _json
    from webpanel.tma_orders import integer, request_item
    data = await _json(request)
    key = int(request.match_info['id'])
    current = content_requests.get(key)
    if not current:
        raise web.HTTPNotFound(reason='Заявка не найдена.')
    if current['status'] == 'added':
        raise ValueError('Проект уже добавлен.')
    if data.get('action') == 'publish':
        with database.transaction():
            blocked = _blocked_publication(request, current)
            if not blocked or data.get('token') != blocked[1]:
                raise ValueError('Черновик изменился или недоступен. Обновите заявки.')
            provider_catalog.publish(current['draft_id'], blocked[0], automatic=True)
    elif data.get('status') == 'added':
        number = integer(data.get('movie_number'), 2**63 - 1, 1)
        card = database.execute("""SELECT content_type FROM Movies m WHERE movie_number=? AND (
            COALESCE(m.movie_file,'')<>'' OR EXISTS (
                SELECT 1 FROM MovieCategories c JOIN MovieSubcategories s ON s.category_id=c.id
                LEFT JOIN EpisodeVariants v ON v.episode_id=s.id WHERE c.movie_number=m.movie_number
                AND (COALESCE(s.file_id,'')<>'' OR COALESCE(v.file_id,'')<>'')))""", (number,)).fetchone()
        if not card or card[0] != current['content_type'] or not content_requests.target_available(current, number, manual=True):
            raise ValueError('Проверьте номер карточки и наличие запрошенных файлов.')
        linked = database.execute('SELECT tmdb_id FROM TmdbLinks WHERE movie_number=?', (number,)).fetchone()
        if linked and current['tmdb_id'] and linked[0] != current['tmdb_id']:
            raise ValueError('Карточка относится к другому проекту.')
        with database.transaction():
            database.execute("UPDATE ContentRequests SET status='added',movie_number=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                             (number, key))
            project_ratings.link(number, card[0], current.get('tmdb_id'))
    else:
        content_requests.set_status(key, data.get('status'))
    return web.json_response(request_item(content_requests.get(key)))


def configure(app):
    app.add_routes([
        web.get('/tma/api/admin/requests', _authorized(requests_list)),
        web.post('/tma/api/admin/requests/{id}', _authorized(request_update)),
        web.get('/tma/api/admin', _authorized(dashboard)),
        web.post('/tma/api/admin/batches', _authorized(create_batch)),
        web.get('/tma/api/admin/batches/{id}', _authorized(batch_detail)),
        web.post('/tma/api/admin/batches/{id}', _authorized(batch_action)),
        web.get('/tma/api/admin/settings', _authorized(settings_get, creator_only=True)),
        web.post('/tma/api/admin/settings', _authorized(settings_save, creator_only=True)),
        web.post('/tma/api/admin/administrators', _authorized(administrator_change, creator_only=True)),
    ])
