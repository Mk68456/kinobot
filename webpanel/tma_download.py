"""Short-lived grants for an instant job or one published catalogue file."""
import asyncio
from collections import OrderedDict
from pathlib import Path
import secrets
import time

from aiohttp import web

from data import settings
from database.connection import database
from services.storage_backup import storage_reference
from webpanel import tma_api, tma_orders, tma_variants

TTL = 600
VIDEO_EXTENSIONS = {'.mp4', '.mkv', '.mov', '.webm', '.avi', '.m4v', '.mpg', '.mpeg'}


def ready(key, user_id):
    job = tma_orders.owned_job(key, user_id)
    if job['status'] != 'ready' or not job['file_id']:
        raise web.HTTPConflict(reason='Файл ещё не готов.')
    return job


async def ticket(request):
    user_id = tma_orders.viewer(request)
    job = ready(request.match_info['key'], user_id)
    return issue(request, user_id, job['id'], job['file_id'], filename(job))


async def catalog_ticket(request):
    user_id = tma_orders.viewer(request)
    data = await tma_api._json(request)
    if set(data) != {'entry', 'variant'}:
        raise ValueError('Укажите вариант файла из карточки.')
    number = tma_orders.integer(int(request.match_info['number']), 2**63 - 1, 1)
    entry = tma_orders.integer(data['entry'], 2**63 - 1)
    variant = tma_orders.integer(data['variant'], 2**63 - 1)
    key = number, entry, variant
    file_id = tma_variants.resolve(key, user_id)
    row = database.execute("SELECT filename FROM WebAssets WHERE file_id=? AND status='ready' LIMIT 1",
                           (file_id,)).fetchone()
    ext = Path(row[0]).suffix.lower() if row else ''
    return issue(request, user_id, key, file_id, f'KinoTime-{number}-{entry}-{variant}' +
                 (ext if ext in VIDEO_EXTENSIONS else '.mp4'))


def issue(request, user_id, key, file_id, name):
    tickets = request.app['tma_downloads']
    now = time.monotonic()
    for token, (expiry, owner, saved_key, saved_file, _) in list(tickets.items()):
        if expiry < now:
            tickets.pop(token)
        elif owner == user_id and saved_key == key and saved_file == file_id and expiry > now + 60:
            break
    else:
        token = secrets.token_urlsafe(32)
        tickets[token] = (now + TTL, user_id, key, file_id, name)
        if len(tickets) > 1024:
            tickets.popitem(last=False)
    return web.json_response({'url': request.app['origin'] + '/tma/download?key=' + token,
                              'file_name': name})


def filename(job):
    payload = job['payload']
    episode = f"-S{payload['season']:02d}E{payload['episode']:02d}" if payload['season'] else ''
    return f"KinoTime-{job['id'][:8]}{episode}-{payload['quality']}.mp4"


async def download(request):
    grant = request.app['tma_downloads'].get(request.query.get('key'))
    if not grant or grant[0] <= time.monotonic():
        raise web.HTTPForbidden(reason='Ссылка истекла. Нажмите «Скачать файл» ещё раз.')
    _, user_id, key, file_id, name = grant
    bot = request.app['contest_bot']
    if not await tma_api.check_subscription(user_id, bot):
        raise web.HTTPForbidden(reason='Проверьте подписку.')

    def check_file():
        current = tma_variants.resolve(key, user_id) if isinstance(key, tuple) else ready(key, user_id)['file_id']
        if current != file_id:
            raise web.HTTPGone(reason='Файл изменился. Обновите карточку.')

    check_file()
    headers = {'Content-Disposition': 'attachment; filename="' + name + '"',
               'Content-Type': 'application/octet-stream', 'Cache-Control': 'private, no-store',
               'X-Content-Type-Options': 'nosniff', 'Access-Control-Allow-Origin': 'https://web.telegram.org',
               'Referrer-Policy': 'no-referrer'}
    reference = storage_reference(file_id)
    if reference:
        try:
            return await request.app['media_preview'].stream(request, reference=reference, download_headers=headers)
        except (ValueError, web.HTTPNotFound, OSError):
            pass
    try:
        file = await bot.get_file(file_id)
        path = Path(file.file_path)
        if path.is_absolute():
            if settings.BOT_API_BASE != 'http://127.0.0.1:8081':
                raise ValueError
            root = (settings.DATA_DIR / 'telegram-bot-api').resolve()
            path = path.resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                raise ValueError
            check_file()
            return web.FileResponse(path, headers=headers)
        if not 0 < (file.file_size or 0) <= 20 * 1024 * 1024 or '..' in path.parts:
            raise ValueError
        async with request.app['tma_small_files']:
            result = await bot.download_file(file.file_path, timeout=60)
            check_file()
            return web.Response(body=result.getvalue(), headers=headers)
    except web.HTTPException:
        raise
    except Exception:
        raise web.HTTPServiceUnavailable(reason='Файл временно недоступен. Проверьте подключение хранилища.') from None


def configure(app):
    app['tma_downloads'] = OrderedDict()
    app['tma_small_files'] = asyncio.Semaphore(2)
    app.add_routes([
        web.post('/tma/api/orders/jobs/{key}/download', tma_api._viewer(ticket)),
        web.post('/tma/api/movie/{number}/download', tma_api._viewer(catalog_ticket)),
        web.get('/tma/download', download),
    ])
