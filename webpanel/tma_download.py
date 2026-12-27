"""Short lived, single-job download grants for Telegram's native download dialog."""
import asyncio
from collections import OrderedDict
from pathlib import Path
import secrets
import time

from aiohttp import web

from data import settings
from database.connection import database
from services.storage_backup import storage_reference
from webpanel import tma_api, tma_orders

TTL = 600


def ready(key, user_id):
    job = tma_orders.owned_job(key, user_id)
    if job['status'] != 'ready' or not job['file_id']:
        raise web.HTTPConflict(reason='Файл ещё не готов.')
    return job


async def ticket(request):
    user_id = tma_orders.viewer(request)
    job = ready(request.match_info['key'], user_id)
    tickets = request.app['tma_downloads']
    now = time.monotonic()
    for token, (expiry, owner, key) in list(tickets.items()):
        if expiry < now:
            tickets.pop(token)
        elif owner == user_id and key == job['id'] and expiry > now + 60:
            break
    else:
        token = secrets.token_urlsafe(32)
        tickets[token] = (now + TTL, user_id, job['id'])
        if len(tickets) > 1024:
            tickets.popitem(last=False)
    return web.json_response({'url': request.app['origin'] + '/tma/download?key=' + token,
                              'file_name': filename(job)})


def filename(job):
    payload = job['payload']
    episode = f"-S{payload['season']:02d}E{payload['episode']:02d}" if payload['season'] else ''
    return f"KinoTime-{job['id'][:8]}{episode}-{payload['quality']}.mp4"


async def download(request):
    grant = request.app['tma_downloads'].get(request.query.get('key'))
    if not grant or grant[0] <= time.monotonic():
        raise web.HTTPForbidden(reason='Ссылка истекла. Скачайте файл заново через профиль.')
    _, user_id, key = grant
    bot = request.app['contest_bot']
    if not await tma_api.check_subscription(user_id, bot):
        raise web.HTTPForbidden(reason='Проверьте подписку.')
    job = ready(key, user_id)
    headers = {'Content-Disposition': 'attachment; filename="' + filename(job) + '"',
               'Content-Type': 'application/octet-stream', 'Cache-Control': 'private, no-store',
               'X-Content-Type-Options': 'nosniff', 'Access-Control-Allow-Origin': 'https://web.telegram.org',
               'Referrer-Policy': 'no-referrer'}
    asset = database.execute('SELECT admin_id FROM WebAssets WHERE id=? AND file_id=? AND status=\'ready\'',
                             (job['asset_id'], job['file_id'])).fetchone()
    if asset and storage_reference(job['file_id']):
        try:
            return await request.app['media_preview'].stream(request, job['asset_id'], asset[0], headers)
        except (ValueError, web.HTTPNotFound, OSError):
            pass
    try:
        file = await bot.get_file(job['file_id'])
        path = Path(file.file_path)
        if path.is_absolute():
            if settings.BOT_API_BASE != 'http://127.0.0.1:8081':
                raise ValueError
            root = (settings.DATA_DIR / 'telegram-bot-api').resolve()
            path = path.resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in (
                    '.mp4', '.mkv', '.mov', '.webm', '.avi', '.m4v', '.mpg', '.mpeg'):
                raise ValueError
            ready(key, user_id)
            return web.FileResponse(path, headers=headers)
        if not 0 < (file.file_size or 0) <= 20 * 1024 * 1024 or '..' in path.parts:
            raise ValueError
        async with request.app['tma_small_files']:
            result = await bot.download_file(file.file_path, timeout=60)
            ready(key, user_id)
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
        web.get('/tma/download', download),
    ])
