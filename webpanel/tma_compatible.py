"""On-demand HLS for a file already authorized for TMA. Never accept a URL or path from a viewer."""
import asyncio
from collections import OrderedDict
from contextlib import asynccontextmanager
import json
import logging
import math
import os
from pathlib import Path
import secrets
import shutil
import tempfile
import time

from aiohttp import web

from webpanel import tma_api, tma_download, tma_orders, tma_player

logger = logging.getLogger(__name__)
SECONDS = 6
MAX_SEGMENT = 6 * 1024 * 1024
HEADERS = {'Cache-Control': 'private, no-store', 'Referrer-Policy': 'no-referrer',
           'X-Content-Type-Options': 'nosniff', 'Cross-Origin-Resource-Policy': 'same-origin'}
# Exclude playlist and external-reference demuxers. No file or arbitrary input protocols.
INPUT = ['-v', 'error', '-protocol_whitelist', 'http,tcp', '-format_whitelist',
         'mov,matroska,webm,avi,mpegts,mpeg,flv,asf', '-rw_timeout', '20000000']


@asynccontextmanager
async def source(app, session):
    """Expose just this file to one short-lived local reader, including random seeks in Storage."""
    bridge = web.Application()
    # A single probe or seek can read the start, index and tail. Reuse its Bot API result.
    bridge['tma_reader_cache'] = {}
    for name in ('contest_bot', 'media_preview', 'tma_small_files'):
        bridge[name] = app[name]
    source_error = None

    async def read(request):
        nonlocal source_error
        try:
            session.verify()
            return await tma_download.send_file(request, session.file_id, dict(HEADERS), session.verify, inline=True)
        except web.HTTPException as error:
            source_error = error
            return web.Response(status=error.status)

    path = '/' + secrets.token_urlsafe(24)
    bridge.router.add_get(path, read)
    runner = web.AppRunner(bridge, access_log=None)
    await runner.setup()
    try:
        site = web.TCPSite(runner, '127.0.0.1', 0, shutdown_timeout=1)
        await site.start()
        yield f'http://127.0.0.1:{runner.addresses[0][1]}{path}'
    except (ValueError, TimeoutError):
        if source_error is not None:
            raise source_error from None
        raise
    finally:
        await runner.cleanup()


async def run_tool(executable, arguments, limit, output=None):
    # No shell, browser-supplied flags, bot credentials or proxy settings in child processes.
    env = {k: os.environ[k] for k in ('PATH', 'SystemRoot', 'WINDIR', 'TEMP', 'TMP') if k in os.environ}
    process = await asyncio.create_subprocess_exec(
        executable, *arguments, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL, env=env)
    try:
        data = bytearray()
        while chunk := await process.stdout.read(65536):
            if len(data) + len(chunk) > limit:
                raise ValueError('output_limit')
            data.extend(chunk)
        if await process.wait():
            raise ValueError('media_read')
        if output is not None:
            if not 0 < output.stat().st_size <= limit:
                raise ValueError('output_limit')
            return await asyncio.to_thread(output.read_bytes)
        if not data:
            raise ValueError('empty_output')
        return bytes(data)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.communicate()


async def probe(url):
    data = await run_tool('ffprobe', [*INPUT, '-show_entries', 'format=duration:stream=codec_type,codec_name,duration',
                                      '-of', 'json', '-i', url], 65536)
    info = json.loads(data)
    video = next((s for s in info.get('streams', []) if s.get('codec_type') == 'video'), None)
    if not video:
        raise ValueError('no_video')
    duration = float(info.get('format', {}).get('duration') or video.get('duration') or 0)
    if not 0 < duration <= 7 * 86400:
        raise ValueError('duration')
    return duration


async def encode(url, start, duration, mp4):
    # Keyframe at the start of each independently seekable segment. Keep source audio optional.
    args = [
        '-nostdin', *INPUT, '-threads', '2', '-filter_threads', '1',
        '-ss', str(start), '-i', url, '-t', f'{duration:.6f}', '-map', '0:V:0', '-map', '0:a:0?',
        '-sn', '-dn', '-map_metadata', '-1', '-vf',
        "scale=w='min(iw,1280)':h='min(ih,720)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
        '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-tune', 'zerolatency',
        '-pix_fmt', 'yuv420p', '-profile:v', 'main', '-crf', '22', '-maxrate', '3200k', '-bufsize', '4800k',
        '-c:a', 'aac', '-ac', '2', '-ar', '48000', '-b:a', '128k',
    ]
    if mp4:
        # Older native readers need a finalized moov atom and a known duration for each clip.
        with tempfile.TemporaryDirectory(prefix='kinotime-clip-') as folder:
            path = Path(folder) / 'video.mp4'
            return await run_tool('ffmpeg', [*args, '-movflags', '+faststart', '-fs', str(MAX_SEGMENT), str(path)],
                                  MAX_SEGMENT, path)
    return await run_tool('ffmpeg', [*args, '-output_ts_offset', str(start), '-muxdelay', '0', '-muxpreload', '0',
                                     '-f', 'mpegts', 'pipe:1'], MAX_SEGMENT)


class Compatibility:
    def __init__(self):
        self.slots = asyncio.Semaphore(2)
        self.active = {}
        self.clips = OrderedDict()

    async def process(self, app, session, action, *args):
        lock, count = self.active.get(session.user_id, (asyncio.Lock(), 0))
        if count >= 3:
            raise web.HTTPTooManyRequests(reason='Дождитесь подготовки предыдущего фрагмента.')
        self.active[session.user_id] = (lock, count + 1)
        try:
            async with asyncio.timeout(45):
                async with lock, self.slots:
                    session.verify()
                    # A native MP4 reader can issue several Range requests for the same part.
                    cache_key = (session.file_id, *args) if action is encode and args[-1] else None
                    if cache_key and cache_key in self.clips:
                        self.clips.move_to_end(cache_key)
                        return self.clips[cache_key]
                    async with source(app, session) as url:
                        result = await action(url, *args)
                    session.verify()
                    if cache_key:
                        self.clips[cache_key] = result
                        while sum(map(len, self.clips.values())) > 16 * 1024 * 1024 or len(self.clips) > 8:
                            self.clips.popitem(last=False)
                    return result
        except (ValueError, OSError, TimeoutError) as error:
            logger.warning('TMA compatibility %s failed (%s), movie=%d, variant=%d',
                           action.__name__, type(error).__name__, session.number, session.variant)
            raise web.HTTPServiceUnavailable(
                reason='Не удалось прочитать видео. Попробуйте другое качество или скачайте файл.') from None
        finally:
            remaining = self.active[session.user_id][1] - 1
            if remaining:
                self.active[session.user_id] = (lock, remaining)
            else:
                del self.active[session.user_id]


async def prepare(request):
    user = tma_orders.viewer(request)
    data = await tma_api._json(request)
    key = data.get('key')
    session = tma_player.session_for(request, key)
    if user != session.user_id:
        raise web.HTTPForbidden(reason='Сеанс просмотра недоступен.')
    session.verify()
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise web.HTTPServiceUnavailable(reason='На сервере не установлен FFmpeg. Скачайте файл или выберите другое качество.')
    reason = data.get('reason')
    if reason not in ('manual', 'network', 'decode', 'format', 'timeout'):
        raise ValueError('Укажите режим просмотра.')
    logger.info('TMA compatibility requested (%s), movie=%d, variant=%d', reason, session.number, session.variant)
    if not session.compat_duration:
        session.compat_duration = await request.app['tma_compat'].process(request.app, session, probe)
    session.compat_checked = time.monotonic()
    return web.json_response({'url': f'/tma/play/index.m3u8?key={key}', 'seconds': SECONDS,
                              'duration': session.compat_duration}, headers=HEADERS)


async def serve(request):
    key = request.query.get('key')
    session = tma_player.session_for(request, key)
    session.verify()
    if not session.compat_duration:
        raise web.HTTPForbidden(reason='Режим просмотра ещё не запущен.')
    if time.monotonic() - session.compat_checked >= 20:
        if not await tma_api.check_subscription(session.user_id, request.app['contest_bot']):
            raise web.HTTPForbidden(reason='Проверьте подписку.')
        session.verify()
        session.compat_checked = time.monotonic()
    duration = session.compat_duration
    part = request.match_info['part']
    if part == 'index.m3u8':
        lines = ['#EXTM3U', '#EXT-X-VERSION:3', '#EXT-X-PLAYLIST-TYPE:VOD', '#EXT-X-INDEPENDENT-SEGMENTS',
                 f'#EXT-X-TARGETDURATION:{SECONDS}', '#EXT-X-MEDIA-SEQUENCE:0']
        for index in range(math.ceil(duration / SECONDS)):
            lines.extend([f'#EXTINF:{min(SECONDS, duration - index * SECONDS):.6f},', f'{index}.ts?key={key}'])
        return web.Response(text='\n'.join([*lines, '#EXT-X-ENDLIST', '']),
                            content_type='application/vnd.apple.mpegurl', headers=HEADERS)
    start = int(part.split('.')[0]) * SECONDS
    if start >= duration:
        raise web.HTTPNotFound(reason='Фрагмент недоступен.')
    mp4 = part.endswith('.mp4')
    result = await request.app['tma_compat'].process(request.app, session, encode, start,
                                                     min(SECONDS, duration-start), mp4)
    if mp4:
        headers = dict(HEADERS)
        first, last, status = tma_download.video_range(request, headers, len(result))
        return web.Response(body=result[first:last+1], status=status, headers=headers, content_type='video/mp4')
    return web.Response(body=result, headers=HEADERS, content_type='video/mp2t')


def configure(app):
    app['tma_compat'] = Compatibility()
    app.add_routes([
        web.post('/tma/api/player/compatible', tma_api._viewer(prepare)),
        web.get(r'/tma/play/{part:index\.m3u8|[0-9]{1,6}\.(?:ts|mp4)}', serve),
    ])
