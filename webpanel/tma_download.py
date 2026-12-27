"""Short-lived grants for an instant job or one published catalogue file."""
import asyncio
from collections import OrderedDict
import logging
import os
from pathlib import Path
import secrets
import time

from aiohttp import web
from aiogram.utils.exceptions import FileIsTooBig

from data import settings
from database.connection import database
from services.storage_backup import storage_reference
from webpanel import tma_api, tma_orders, tma_variants
from webpanel.storage_reader import StorageProblem, delivery_reference

TTL = 600
logger = logging.getLogger(__name__)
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
    return await send_file(request, file_id, headers, check_file)


def video_mime(path):
    return {'.webm': 'video/webm', '.mov': 'video/quicktime', '.mkv': 'video/x-matroska',
            '.avi': 'video/x-msvideo', '.mpeg': 'video/mpeg', '.mpg': 'video/mpeg'}.get(path.suffix.lower(), 'video/mp4')


def video_range(request, headers, size):
    from webpanel.media_preview import byte_range
    try:
        start, end, status = byte_range(request.headers.get('Range'), size)
    except ValueError:
        raise web.HTTPRequestRangeNotSatisfiable(headers={'Content-Range': f'bytes */{size}'}) from None
    headers.update({'Accept-Ranges': 'bytes', 'Content-Length': str(end - start + 1)})
    if status == 206:
        headers['Content-Range'] = f'bytes {start}-{end}/{size}'
    return start, end, status


async def local_stream(request, path, headers):
    # Windows TransmitFile can hold a cancelled range open when a viewer changes tracks.
    # Bounded writes let the transport release the old stream on a disconnect.
    with path.open('rb') as source:
        size = os.fstat(source.fileno()).st_size
        if not size:
            raise ValueError
        start, end, status = video_range(request, headers, size)
        if request.method == 'HEAD':
            return web.Response(status=status, headers=headers)
        source.seek(start)
        remaining = end - start + 1
        response = web.StreamResponse(status=status, headers=headers)
        await response.prepare(request)
        try:
            while remaining:
                data = await asyncio.to_thread(source.read, min(256 * 1024, remaining))
                if not data:
                    response.force_close()
                    break
                await response.write(data)
                remaining -= len(data)
            await response.write_eof()
        except OSError:
            response.force_close()
        return response


async def send_file(request, file_id, headers, check_file, *, inline=False):
    bot = request.app['contest_bot']
    # Keep downloads on their existing route. Both the native player and FFmpeg use inline.
    delivery = delivery_reference(file_id) if inline else None
    delivery_error = None
    if delivery:
        try:
            return await request.app['media_preview'].stream(
                request, reference=delivery, download_headers=headers, verify=check_file)
        except web.HTTPException:
            # A revoked grant must never be retried against a different source.
            raise
        except Exception as error:
            delivery_error = error.code if isinstance(error, StorageProblem) else 'read'
            logger.warning('TMA delivery failed (%s, %s), trying Storage', delivery_error, type(error).__name__)
    reference = storage_reference(file_id)
    problem = delivery_error or 'missing'
    if reference:
        try:
            return await request.app['media_preview'].stream(request, reference=reference, download_headers=headers,
                                                             verify=check_file if inline else None)
        except web.HTTPNotFound:
            pass
        except web.HTTPException:
            raise
        except Exception as error:
            # Only pre-header failures reach us. RPC/session errors should also try the bot's own copy.
            problem = error.code if isinstance(error, StorageProblem) else 'read'
            logger.warning('Storage read failed (%s, %s), trying Bot API', problem, type(error).__name__)
    try:
        cache = request.app.get('tma_reader_cache')
        file = cache.get('file') if cache is not None else None
        if file is None:
            file = await bot.get_file(file_id)
            if cache is not None:
                cache['file'] = file
        path = Path(file.file_path)
        if inline:
            headers['Content-Type'] = video_mime(path)
        if path.is_absolute():
            if settings.BOT_API_BASE != 'http://127.0.0.1:8081':
                raise ValueError
            root = (settings.DATA_DIR / 'telegram-bot-api').resolve()
            path = path.resolve(strict=True)
            if not path.is_relative_to(root) or not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                raise ValueError
            check_file()
            if inline and os.name == 'nt':
                return await local_stream(request, path, headers)
            return web.FileResponse(path, headers=headers)
        if (file.file_size or 0) > 20 * 1024 * 1024:
            raise FileIsTooBig('File is too big')
        if (file.file_size or 0) <= 0 or '..' in path.parts:
            raise ValueError
        if inline:
            size = file.file_size
            start, end, status = video_range(request, headers, size)
            if request.method == 'HEAD':
                return web.Response(status=status, headers=headers)
        async with request.app['tma_small_files']:
            data = cache.get('bytes') if cache is not None else None
            if data is None:
                result = await bot.download_file(file.file_path, timeout=60)
                data = result.getvalue()
            check_file()
            if inline:
                if len(data) != size:
                    raise ValueError
                if cache is not None:
                    cache['bytes'] = data
                return web.Response(body=data[start:end+1], status=status, headers=headers)
            return web.Response(body=data, headers=headers)
    except FileIsTooBig:
        logger.warning('TMA large file unavailable: delivery=%s, storage=%s, cloud getFile limit reached',
                       delivery_error or ('unlinked' if inline else 'skipped'), problem if reference else 'missing')
        if problem in ('setup', 'login', 'library'):
            reason = 'Плеер не подключён к хранилищу больших видео. Сообщите администратору.'
        elif inline and delivery_error in ('deleted', 'mismatch'):
            reason = 'Исходное видео и резервная копия недоступны. Сообщите администратору.'
        elif inline and not delivery:
            reason = 'У этого варианта нет доступной исходной выгрузки. Сообщите администратору.'
        elif problem in ('channel', 'missing'):
            reason = 'Файл недоступен в хранилище. Сообщите администратору.'
        else:
            reason = 'Хранилище временно недоступно. Повторите попытку позже.'
        raise web.HTTPServiceUnavailable(reason=reason) from None
    except web.HTTPException:
        raise
    except Exception as error:
        logger.warning('TMA media unavailable (%s, storage=%s, local=%s)', type(error).__name__,
                       bool(reference), settings.BOT_API_BASE == 'http://127.0.0.1:8081')
        raise web.HTTPServiceUnavailable(reason='Файл временно недоступен. Проверьте подключение хранилища.') from None


def configure(app):
    app['tma_downloads'] = OrderedDict()
    app['tma_small_files'] = asyncio.Semaphore(2)
    app.add_routes([
        web.post('/tma/api/orders/jobs/{key}/download', tma_api._viewer(ticket)),
        web.post('/tma/api/movie/{number}/download', tma_api._viewer(catalog_ticket)),
        web.get('/tma/download', download),
    ])
