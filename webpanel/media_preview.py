"""Authenticated HTTP ranges from accepted Telegram uploads and Storage backups."""

import asyncio
import logging
import os
import re
from pathlib import Path

from aiohttp import web

from data import settings
from database.connection import database
from services.storage_backup import storage_reference
from webpanel import repository
from webpanel.storage_reader import BotStorageReader, Delivery, StorageProblem, delivery_reference

logger = logging.getLogger(__name__)


def byte_range(header, size):
    if not header:
        return 0, size - 1, 200
    match = re.fullmatch(r'bytes=(\d*)-(\d*)', header)
    if not match or not any(match.groups()):
        raise ValueError('Invalid range')
    left, right = match.groups()
    if not left:
        suffix = int(right)
        if suffix <= 0:
            raise ValueError('Invalid range')
        return max(0, size - suffix), size - 1, 206
    start = int(left)
    end = min(int(right), size - 1) if right else size - 1
    if start >= size or start > end:
        raise ValueError('Invalid range')
    return start, end, 206


def connection_settings():
    api_id = os.environ.get('STORAGE_PREVIEW_API_ID', os.environ.get('TELEGRAM_API_ID', ''))
    api_hash = os.environ.get('STORAGE_PREVIEW_API_HASH', os.environ.get('TELEGRAM_API_HASH', ''))
    session = Path(os.environ.get('STORAGE_PREVIEW_SESSION', settings.DATA_DIR / 'storage-preview.session'))
    return api_id, api_hash, session


class PreviewStream:
    def __init__(self):
        self.client = None
        self.bot_reader = BotStorageReader()
        self.lock = asyncio.Lock()
        self.connections = asyncio.Semaphore(12)
        self.slots = asyncio.Semaphore(2)

    @property
    def configured(self):
        api_id, api_hash, session = connection_settings()
        return self.bot_reader.configured or bool(api_id.isdecimal() and api_hash and session.is_file())

    async def connected(self):
        async with self.lock:
            if self.client and self.client.is_connected():
                return self.client
            api_id, api_hash, session = connection_settings()
            if not api_id.isdecimal() or not api_hash or not session.is_file():
                raise ValueError('Плеер ещё не подключён. Настройте Telegram-сессию просмотра на сервере.')
            from telethon import TelegramClient
            client = TelegramClient(str(session), int(api_id), api_hash, receive_updates=False)
            try:
                await client.connect()
                if not await client.is_user_authorized():
                    raise ValueError('Сессия просмотра недействительна. Подключите её заново.')
                if (await client.get_me()).bot:
                    raise ValueError('Для чтения Storage подключите аккаунт с доступом к каналу.')
                # Populate private channel access hashes once, including channels without usernames.
                await client.get_dialogs(limit=None)
            except BaseException:
                await client.disconnect()
                raise
            self.client = client
            return client

    async def close(self):
        await self.bot_reader.close()
        if self.client:
            await self.client.disconnect()
            self.client = None

    async def source(self, asset_id, admin_id):
        file = repository.asset(asset_id, admin_id)
        if not file:
            raise web.HTTPNotFound(reason='Файл недоступен.')
        reference = storage_reference(file['file_id']) if file['file_id'] else None
        if not reference:
            row = database.execute('SELECT source_chat_id,source_message_id FROM WebAssets WHERE id=? AND admin_id=?',
                                   (asset_id, admin_id)).fetchone()
            if row and row[0] and row[1] and str(row[0]).startswith('-100'):
                reference = {'chat_id': row[0], 'message_id': row[1]}
        if not reference:
            raise ValueError('Для файла нет ссылки на сообщение Storage.')
        return await self.storage_source(reference)

    async def storage_source(self, reference):
        # Preserve a configured preview account. A bot reader needs no user session at all.
        if self.bot_reader.configured and not connection_settings()[2].is_file():
            return await self.bot_reader.source(reference)
        try:
            client = await self.connected()
            message = await client.get_messages(reference['chat_id'], ids=reference['message_id'])
            if not message or not message.document:
                raise StorageProblem('missing')
            return client, message
        except Exception as error:
            if not self.bot_reader.configured:
                if isinstance(error, StorageProblem):
                    raise
                raise StorageProblem('login' if self.configured else 'setup') from None
            logger.warning('Storage account failed (%s), trying main bot MTProto', type(error).__name__)
            return await self.bot_reader.source(reference)

    async def check_read(self, chat_id):
        """Admin diagnostic. Read one block, never send a Telegram message or change the catalogue."""
        row = database.execute("""SELECT storage_message_id FROM TelegramStorageFiles
            WHERE status='ready' AND storage_chat_id=? AND storage_message_id>0
            ORDER BY storage_message_id DESC LIMIT 1""", (chat_id,)).fetchone()
        if not row:
            return 'В этом канале ещё нет сохранённых файлов для проверки плеера.'
        return await self._check_block({'chat_id': chat_id, 'message_id': row[0]})

    async def check_delivery(self, file_id):
        reference = delivery_reference(file_id)
        if not reference:
            return str(StorageProblem('unlinked'))
        return await self._check_block(reference)

    async def _message(self, reference):
        if isinstance(reference, Delivery):
            return await self.bot_reader.delivery(reference)
        return await self.storage_source(reference)

    async def _check_block(self, reference):
        try:
            async with asyncio.timeout(30), self.slots:
                client, message = await self._message(reference)
                stream = client.iter_download(message.media, offset=0, request_size=4096)
                try:
                    if not await anext(aiter(stream), None):
                        raise StorageProblem('read')
                finally:
                    await stream.close()
            if isinstance(reference, Delivery):
                return 'Плеер получил данные исходного видео без Storage.'
            return 'Плеер получил данные видео из Storage.'
        except StorageProblem as error:
            return str(error)
        except Exception as error:
            logger.warning('Telegram video test failed (%s)', type(error).__name__)
            return str(StorageProblem('read'))

    async def handle(self, request):
        return await self.stream(request, request.match_info['id'], request['admin_id'])

    async def _blocks(self, stream):
        # A paused player can leave a TCP write pending. It must not occupy a Telegram read slot.
        iterator = aiter(stream)
        while True:
            async with self.slots:
                block = await anext(iterator, None)
            if block is None:
                return
            yield block

    async def _resolve(self, request, reference, asset_id, admin_id):
        async with self.slots:
            if reference is not None:
                # The private FFmpeg bridge reads several ranges for one probe/segment.
                # Resolve the reference once per bridge, never across different grants.
                cache = request.app.get('tma_reader_cache')
                if cache is not None and cache.get('reference') == reference:
                    client, message = cache['source']
                else:
                    client, message = await self._message(reference)
                    if cache is not None:
                        cache.update(reference=reference, source=(client, message))
            else:
                client, message = await self.source(asset_id, admin_id)
            return client, message

    async def stream(self, request, asset_id=None, admin_id=None, download_headers=None, *, reference=None, verify=None):
        async with self.connections:
            client, message = await self._resolve(request, reference, asset_id, admin_id)
            if verify:
                verify()
            size = message.document.size
            if not size:
                raise ValueError('Видео пустое.')
            try:
                start, end, status = byte_range(request.headers.get('Range'), size)
            except ValueError:
                return web.Response(status=416, headers={'Content-Range': f'bytes */{size}'})
            mime = message.document.mime_type or 'application/octet-stream'
            headers = {'Content-Type': mime, 'Content-Length': str(end-start+1),
                       'Accept-Ranges': 'bytes', 'Cache-Control': 'no-store',
                       'X-Content-Type-Options': 'nosniff'}
            if download_headers:
                headers.update(download_headers)
                if verify and mime not in ('video/mp4', 'video/webm', 'video/quicktime', 'video/x-matroska',
                                          'video/mpeg', 'video/x-msvideo'):
                    from webpanel.tma_download import video_mime
                    headers['Content-Type'] = video_mime(Path(getattr(getattr(message, 'file', None), 'name', '') or ''))
            if status == 206:
                headers['Content-Range'] = f'bytes {start}-{end}/{size}'
            if request.method == 'HEAD':
                return web.Response(status=status, headers=headers)
            # Telegram is most efficient at block boundaries. The browser may seek to any byte.
            block = 512 * 1024
            skip = start % block
            stream = client.iter_download(message.media, offset=start - skip, request_size=block)
            remaining = end-start+1
            response = None
            try:
                async for chunk in self._blocks(stream):
                    if skip >= len(chunk):
                        skip -= len(chunk)
                        continue
                    data = bytes(chunk[skip:skip+remaining])
                    skip = 0
                    if response is None:
                        # Do not commit a successful HTTP response until we have the first bytes.
                        if verify:
                            verify()
                        response = web.StreamResponse(status=status, headers=headers)
                        await response.prepare(request)
                    await response.write(data)
                    remaining -= len(data)
                    if remaining == 0:
                        break
                if response is None:
                    raise ValueError('Не удалось прочитать файл из Storage.')
                if remaining:
                    response.force_close()
                    logger.warning('Preview stream ended before the requested range was complete')
                await response.write_eof()
            except (ConnectionResetError, BrokenPipeError):
                if response is None:
                    raise
                response.force_close()
            except web.HTTPException:
                raise
            except Exception as error:
                if response is None:
                    raise StorageProblem('read') from error
                response.force_close()
                logger.warning('Preview stream interrupted (%s)', type(error).__name__)
            finally:
                try:
                    await stream.close()
                except Exception as error:
                    logger.warning('Preview cleanup failed (%s)', type(error).__name__)
            return response
