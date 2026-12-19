import contextlib
import importlib
import io
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiogram import Bot, types
from aiogram.dispatcher import Dispatcher
from aiogram.dispatcher.filters import StateFilter

import loader
from database.connection import database
from database.migrations import migrate
from database.movies import add_new_movie
from database import wishlist


class DiscoverHandlersTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        if loader.dp is None:
            loader.initialize("123456:FAKE_TOKEN_FOR_OFFLINE_TESTS")
        importlib.import_module("handlers")
        cls.dp = loader.dp

    def setUp(self):
        database.open(":memory:")
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()
        Bot.set_current(loader.bot)
        Dispatcher.set_current(self.dp)
        self.dp.storage.data.clear()
        self.mocks = {}
        for name in ("send_message", "answer_callback_query", "delete_message",
                     "edit_message_reply_markup", "send_photo", "send_video",
                     "copy_message", "send_document", "get_me"):
            self.mocks[name] = AsyncMock()
            patcher = patch.object(loader.bot, name, self.mocks[name])
            patcher.start()
            self.addCleanup(patcher.stop)
        self.mocks["send_photo"].return_value = SimpleNamespace(message_id=11, chat=SimpleNamespace(id=123))
        self.mocks["send_message"].return_value = SimpleNamespace(message_id=12, chat=SimpleNamespace(id=123))
        self.mocks["get_me"].return_value = SimpleNamespace(username="ExampleBot", id=123456)
        from database import age_access
        age_access.confirm_adult(123)

    def tearDown(self):
        database.close()

    def _card_button_data(self, movie_number):
        """Актуальные кнопки карточки: маркер vf:similar:{n}, включая edit_reply_markup."""
        found = []
        for name in ("send_message", "edit_message_reply_markup"):
            for call in self.mocks[name].call_args_list:
                markup = call.kwargs.get("reply_markup")
                if markup is None:
                    continue
                data = [b.callback_data for row in markup.inline_keyboard for b in row]
                if f"vf:similar:{movie_number}" in data:
                    found = data
        return found

    async def send(self, user_id, text=None, callback=None):
        StateFilter.ctx_state.set(await self.dp.storage.get_state(chat=user_id, user=user_id))
        message = {
            "message_id": 10, "date": 1,
            "chat": {"id": user_id, "type": "private"},
            "from": {"id": user_id, "is_bot": False, "first_name": "Test"},
            "text": text or "menu",
        }
        payload = {"update_id": 1}
        if callback is not None:
            payload["callback_query"] = {
                "id": "test", "from": message["from"], "chat_instance": "test",
                "message": message, "data": callback,
            }
        else:
            payload["message"] = message
        return await self.dp.process_update(types.Update(**payload))

    async def test_random_command_opens_card(self):
        add_new_movie("Дюна")
        with patch("handlers.users.viewer_features.check_subscription", AsyncMock(return_value=True)), \
             patch("handlers.users.find_movie.check_subscription", AsyncMock(return_value=True)):
            await self.send(123, text="/random")
        self.mocks["send_message"].assert_awaited_once()
        card_text = self.mocks["send_message"].call_args.args[1]
        self.assertIn("Дюна", card_text)

    async def test_random_requires_subscription(self):
        add_new_movie("Дюна")
        with patch("handlers.users.viewer_features.check_subscription", AsyncMock(return_value=False)):
            await self.send(123, text="/random")
        self.mocks["send_photo"].assert_not_awaited()
        self.mocks["send_message"].assert_awaited_once()

    async def test_new_command_lists_desc_and_persists_state(self):
        add_new_movie("Старый фильм")
        newest = add_new_movie("Свежий фильм")
        with patch("handlers.users.viewer_features.check_subscription", AsyncMock(return_value=True)), \
             patch("handlers.users.find_movie.check_subscription", AsyncMock(return_value=True)):
            await self.send(123, text="/new")
            list_calls = [
                c for c in self.mocks["send_message"].call_args_list
                if c.kwargs.get("reply_markup") is not None
                and any(b.callback_data and b.callback_data.startswith("moviepick_")
                        for row in c.kwargs["reply_markup"].inline_keyboard for b in row)
            ]
            self.assertTrue(list_calls)
            data = [b.callback_data for row in list_calls[0].kwargs["reply_markup"].inline_keyboard
                    for b in row]
            self.assertIn(f"moviepick_{newest}", data)
            self.assertIn("moviepick_1", data)
            # после списка стейт поиска установлен: moviepick откроет карточку
            self.mocks["send_message"].reset_mock()
            await self.send(123, callback=f"moviepick_{newest}")
        texts = [str(c.args[1]) for c in self.mocks["send_message"].call_args_list if len(c.args) > 1]
        self.assertTrue(any("Свежий фильм" in x for x in texts), texts)

    async def test_wish_toggle_roundtrip(self):
        number = add_new_movie("Дюна")
        from states.user_states import Users_
        await self.dp.storage.set_state(chat=123, user=123, state=Users_.find_movie.state)
        with patch("handlers.users.find_movie.check_subscription", AsyncMock(return_value=True)):
            await self.send(123, callback=f"moviepick_{number}")
        # кнопка «В желаемое» на карточке (без постера карточка текстовая);
        # карточка — первый send_message, «Искать ещё?» — последний
        card_data = self._card_button_data(number)
        self.assertIn(f"vf:wish:{number}:1", card_data)
        await self.send(123, callback=f"vf:wish:{number}:1")
        self.assertTrue(wishlist.has(123, number))
        self.mocks["answer_callback_query"].reset_mock()
        await self.send(123, callback=f"vf:wish:{number}:0")
        self.assertFalse(wishlist.has(123, number))

    async def test_feedback_toggle_roundtrip(self):
        number = add_new_movie("Прибытие")
        from states.user_states import Users_
        await self.dp.storage.set_state(chat=123, user=123, state=Users_.find_movie.state)
        with patch("handlers.users.find_movie.check_subscription", AsyncMock(return_value=True)):
            await self.send(123, callback=f"moviepick_{number}")
            await self.send(123, callback=f"vf:fb:{number}:disliked")
        self.assertEqual(wishlist.feedback_state(123, number), "disliked")
        await self.send(123, callback=f"vf:fb:{number}:liked")
        self.assertEqual(wishlist.feedback_state(123, number), "liked")
        card_data = self._card_button_data(number)
        self.assertIn(f"vf:fb:{number}:none", card_data)
        await self.send(123, callback=f"vf:fb:{number}:none")
        self.assertIsNone(wishlist.feedback_state(123, number))

    async def test_foryou_empty_catalog(self):
        with patch("handlers.users.viewer_features.check_subscription", AsyncMock(return_value=True)):
            await self.send(123, callback="vf:foryou")
        texts = [str(c.args[1]) for c in self.mocks["send_message"].call_args_list if len(c.args) > 1]
        self.assertTrue(any("Лента пока пуста" in t for t in texts))


if __name__ == "__main__":
    unittest.main()
