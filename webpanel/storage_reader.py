"""Read the bot's own Storage messages over MTProto, independently of Bot API polling."""
import asyncio
import logging
import os
import re
import time

logger = logging.getLogger(__name__)

HINTS = {
    'setup': 'В основном слоте задайте TELEGRAM_API_ID и TELEGRAM_API_HASH и перезапустите бота.',
    'login': 'Проверьте параметры приложения Telegram и доступ основного бота к Telegram.',
    'channel': 'Проверьте, что основной бот всё ещё администратор закрытого канала Storage.',
    'missing': 'Проверьте, что исходное сообщение с видео сохранено в канале Storage.',
    'read': 'Telegram не вернул данные видео. Проверьте сеть и доступ к файлу.',
    'busy': 'Telegram временно ограничил запросы. Повторите проверку позже.',
    'library': 'Проверьте установку Telethon в окружении основного бота.',
}


class StorageProblem(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(HINTS[code])


def bot_credentials():
    # Keep pairs together. No user/Worker sessions or bridge credentials are opened here.
    for prefix in ('TELEGRAM_', 'STORAGE_PREVIEW_'):
        app_id = os.getenv(prefix + 'API_ID', '').strip()
        app_hash = os.getenv(prefix + 'API_HASH', '').strip()
        if (re.fullmatch(r'[1-9][0-9]{0,9}', app_id) and int(app_id) < 2**31
                and re.fullmatch(r'[0-9a-fA-F]{32}', app_hash)):
            return int(app_id), app_hash
    return None


class BotStorageReader:
    def __init__(self):
        self.token = None
        self.client = None
        self.lock = asyncio.Lock()
        self.retry_after = 0
        self.problem = 'login'

    @property
    def configured(self):
        return bool(self.token and bot_credentials())

    async def close(self):
        if self.client is not None:
            client, self.client = self.client, None
            await client.disconnect()

    async def connected(self):
        async with self.lock:
            if self.client is not None and self.client.is_connected():
                return self.client
            credentials = bot_credentials()
            if not self.token or not credentials:
                raise StorageProblem('setup')
            if time.monotonic() < self.retry_after:
                raise StorageProblem(self.problem)
            try:
                from telethon import TelegramClient
                from telethon.sessions import MemorySession
            except ImportError:
                raise StorageProblem('library') from None
            client = TelegramClient(MemorySession(), *credentials, receive_updates=False,
                                    connection_retries=1, request_retries=1, flood_sleep_threshold=0)
            try:
                async with asyncio.timeout(15):
                    await client.connect()
                    identity = await client.sign_in(bot_token=self.token)
                    if not identity or not identity.bot or str(identity.id) != self.token.partition(':')[0]:
                        raise StorageProblem('login')
            except BaseException as error:
                await client.disconnect()
                if not isinstance(error, Exception):
                    raise
                delay = getattr(error, 'seconds', 0)
                self.problem = 'busy' if delay else 'login'
                self.retry_after = time.monotonic() + max(30, delay)
                logger.warning('Storage MTProto login failed (%s)', type(error).__name__)
                raise StorageProblem(self.problem) from None
            self.client = client
            logger.info('Storage MTProto reader connected as the main bot')
            return client

    async def source(self, reference):
        """Reference must come from the server's own storage mapping, never a request parameter."""
        chat, message_id = reference['chat_id'], reference['message_id']
        if type(chat) is not int or chat >= -1000000000000 or type(message_id) is not int or message_id <= 0:
            raise StorageProblem('missing')
        client = await self.connected()
        from telethon import types, utils
        channel_id, peer_type = utils.resolve_id(chat)
        if peer_type != types.PeerChannel:
            raise StorageProblem('channel')
        # A bot can address its own known channels with a zero access hash. No dialog enumeration.
        peer = types.InputPeerChannel(channel_id, 0)
        try:
            async with asyncio.timeout(12):
                message = await client.get_messages(peer, ids=message_id)
        except Exception as error:
            logger.warning('Storage MTProto lookup failed (%s)', type(error).__name__)
            if getattr(error, 'seconds', 0):
                raise StorageProblem('busy') from None
            if type(error).__name__ in ('ChannelInvalidError', 'ChannelPrivateError', 'ChatAdminRequiredError'):
                raise StorageProblem('channel') from None
            raise StorageProblem('read') from None
        if not message or message.id != message_id or message.chat_id != chat or not message.document:
            raise StorageProblem('missing')
        return client, message
