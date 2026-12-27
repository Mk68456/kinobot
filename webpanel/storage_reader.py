"""Read accepted uploads and backup messages using the main bot's MTProto session."""
import asyncio
from dataclasses import dataclass
import logging
import os
import re
import time

from database.connection import database

logger = logging.getLogger(__name__)

HINTS = {
    'unlinked': 'Для этого варианта нет исходного сообщения выгрузки в базе.',
    'deleted': 'Telegram не вернул исходное сообщение выгрузки. Возможно, его удалили.',
    'mismatch': 'Сообщение не совпадает с принятой выгрузкой. Чтение остановлено.',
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


@dataclass(frozen=True)
class Delivery:
    asset_id: str
    sender_id: int
    message_id: int
    size: int


def delivery_reference(file_id):
    """Only accepted private KTFILE uploads, selected by the already authorized file."""
    row = database.execute("""SELECT id,admin_id,source_message_id,size FROM WebAssets
        WHERE file_id=? AND status='ready' AND source='desktop' AND source_chat_id=admin_id
        AND admin_id>0 AND source_message_id>0 AND size>0 AND received=size
        ORDER BY rowid DESC LIMIT 1""", (file_id,)).fetchone()
    if row and re.fullmatch(r'[a-f0-9]{32}', row[0]):
        return Delivery(*row)
    return None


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

    async def delivery(self, reference: Delivery):
        """Read the message the bot received from Worker, using the bot-side message ID."""
        client = await self.connected()
        try:
            async with asyncio.timeout(12):
                # Private message IDs belong to this bot. No channel lookup or chat history scan.
                message = await client.get_messages(None, ids=reference.message_id)
        except Exception as error:
            logger.warning('TMA delivery lookup failed (%s)', type(error).__name__)
            raise StorageProblem('busy' if getattr(error, 'seconds', 0) else 'read') from None
        if not message:
            raise StorageProblem('deleted')
        if (message.id != reference.message_id or not message.is_private or message.out
                or message.chat_id != reference.sender_id or message.sender_id != reference.sender_id
                or (message.message or '').strip() != 'KTFILE:' + reference.asset_id
                or not message.document or message.document.size != reference.size):
            raise StorageProblem('mismatch')
        return client, message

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
        try:
            async with asyncio.timeout(12):
                # Let Telethon resolve the channel for this login before requesting the message.
                # Some channels reject channels.getMessages with a zero access hash.
                try:
                    peer = await client.get_input_entity(types.PeerChannel(channel_id))
                except ValueError:
                    peer = types.InputPeerChannel(channel_id, 0)
                if not isinstance(peer, types.InputPeerChannel) or peer.channel_id != channel_id:
                    raise StorageProblem('channel')
                message = await client.get_messages(peer, ids=message_id)
        except StorageProblem:
            raise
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
