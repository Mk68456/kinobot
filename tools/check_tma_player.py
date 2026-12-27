"""Run from the bot root via python -m tools.check_tma_player [--webkit] [--compatible] [--storage].

Use an isolated in-memory catalogue and a real loopback TMA server. Telegram, Storage
and TMDB are never contacted. Requires ffmpeg (libx264), Node and playwright-core.
"""
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch


async def run(folder):
    from tests.test_tma_api import TmaApiTests, sign_init_data
    from database import categories, episode_variants, progress
    from database.movies import add_new_movie
    from data import settings
    from webpanel import tma_download

    media = folder / 'telegram-bot-api'
    media.mkdir()
    samples = os.environ.get('PLAYER_SAMPLES')
    fallback = '--compatible' in sys.argv
    if fallback:
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=480x270:rate=12',
                        '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo', '-t', '60', '-c:a', 'pcm_s16le',
                        '-c:v', 'ffv1', '-pix_fmt', 'yuv420p', str(media / 'unplayable.mkv')], check=True)
    elif samples:
        for i in range(4):
            shutil.copyfile(Path(samples) / f'sample-p{i}.mp4', media / f'{i}.mp4')
    else:
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=480x270:rate=8',
                        '-t', '60', '-an', '-c:v', 'libx264', '-preset', 'veryfast', '-pix_fmt', 'yuv420p',
                        '-g', '16', '-movflags', '+faststart', str(media / '0.mp4')], check=True)

    async def get_file(key):
        path = media / ((key.split('-')[0] if samples else '0') + '.mp4')
        if fallback:
            path = media / 'unplayable.mkv'
        return SimpleNamespace(file_path=str(path), file_size=path.stat().st_size)

    test = TmaApiTests()
    await test.asyncSetUp()
    try:
        test.bot.get_file = get_file
        if '--storage' in sys.argv:
            class Blocks:
                def __init__(self, path, offset, request_size):
                    assert offset % request_size == 0
                    self.file = path.open('rb')
                    self.file.seek(offset)
                    self.size = request_size

                def __aiter__(self):
                    return self

                async def __anext__(self):
                    data = await asyncio.to_thread(self.file.read, self.size)
                    if not data:
                        raise StopAsyncIteration
                    return data

                async def close(self):
                    self.file.close()

            async def storage_source(reference):
                path = Path((await get_file(reference['file'])).file_path)
                doc = SimpleNamespace(size=path.stat().st_size, mime_type='application/octet-stream')
                return SimpleNamespace(iter_download=Blocks), SimpleNamespace(
                    document=doc, media=path, file=SimpleNamespace(name=path.name))

            test.bot.get_file = AsyncMock(side_effect=AssertionError('Unexpected getFile fallback'))
            test.stack.enter_context(patch.object(tma_download, 'storage_reference', lambda key: {'file': key}))
            test.stack.enter_context(patch.object(test.runner.app['media_preview'], 'storage_source', storage_source))
        number = add_new_movie('Полярная ночь', content_type='series')
        test._rate(number, '16+')
        season = categories.add_movie_category(number, 'Сезон 1', season_number=1)
        for index, name in enumerate(('На север', 'Сигнал с маяка', 'Линия льда', 'За горизонтом')):
            for voice, quality in [('HD Rezka', '1080p'), ('HD Rezka', '720p'), ('ЗаКАДРОМ', '720p')]:
                episode = episode_variants.add_series_file(season, dict(
                    name=f'{index+1}. {name}', quality=quality, voice=voice),
                    dict(file_id=f'{index}-{voice}-{quality}', file_type='video'))
            if index == 0:
                progress.set_watched(123, 'e', episode, True)
        film = add_new_movie('Дальний берег', movie_file='0-main', movie_file_type='video',
                             card_description='Экспедиция возвращается на полярную станцию.')
        test._rate(film, '12+')
        statuses = []
        send_file = tma_download.send_file

        async def observe_stream(*args, **kwargs):
            if os.environ.get('PLAYER_DEBUG'):
                print('STREAM', args[0].method, args[0].headers.get('Range'), flush=True)
            response = await send_file(*args, **kwargs)
            # FileResponse resolves ranges later in prepare(). Inspect it after the browser exits.
            statuses.append(response)
            return response

        with patch.object(settings, 'DATA_DIR', folder), patch.object(settings, 'BOT_API_BASE', 'http://127.0.0.1:8081'), \
                patch.object(tma_download, 'send_file', observe_stream):
            process = await asyncio.create_subprocess_exec(
                'node', str(Path(__file__).with_suffix('.cjs')), *sys.argv[1:], stdin=asyncio.subprocess.PIPE)
            await process.communicate(json.dumps(dict(origin=test.url, signed=sign_init_data(test.token))).encode())
            if process.returncode:
                raise RuntimeError('Player browser test failed')
            if not any(response.status == 206 for response in statuses):
                raise RuntimeError('Missing partial video response')
            if '--storage' in sys.argv:
                test.bot.get_file.assert_not_awaited()
                print('Storage fixture: no getFile calls')
            print('Server: HTTP 206 confirmed')
    finally:
        await test.asyncTearDown()


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as temp:
        os.environ.update(DATA_DIR=temp, DATABASE_PATH=str(Path(temp) / 'test.sqlite'), WEB_ENABLED='0',
                          ADMIN_IDS='99', BOT_TOKEN='123456:unit_test_token', TMA_DEV_USER='0',
                          TMDB_API_KEY='', INSTANT_AGENT_ENABLED='0')
        asyncio.run(run(Path(temp)))
