"""Случайная находка, новинки, желаемое, фидбек и ленты зрителя (viewer-features)."""

import re
from html import escape

from aiogram import types
from aiogram.dispatcher import FSMContext

from database.channels import get_all_channels_links
from database import age_access, viewer_feed, wishlist
from database.search import get_movie_from_numb
from keyboards.inline.sub_keyboard import sub_markup
from keyboards.users.keyboard import find_movie_markup
from loader import bot, dp
from services.subscriptions import check_subscription

FEED_PER_PAGE = 6


def _pick_rows(rows):
    """Кнопки moviepick по строкам лент; вне каталога-стейта они не работают,
    поэтому хендлеры переводят диалог в Users_.find_movie."""
    markup = types.InlineKeyboardMarkup(row_width=1)
    for numb, _title, _reason in rows:
        markup.add(types.InlineKeyboardButton(
            f"{numb} - {_title}", callback_data=f"moviepick_{numb}"))
    return markup


def _rows_to_lines(rows):
    return "\n".join(f"• <strong>{numb}</strong> - {escape(str(_t))}" for numb, _t, _r in rows)


async def _ensure_subscribed(call):
    """Паттерн contests: кнопка «Я подписался✅» повторяет исходный callback."""
    if await check_subscription(call.from_user.id):
        return True
    markup = sub_markup(get_all_channels_links(), check_callback=call.data)
    markup.add(types.InlineKeyboardButton("↩️ В главное меню", callback_data="catalog:home"))
    await call.answer("Для доступа подпишитесь на все каналы.", show_alert=True)
    await bot.send_message(
        call.message.chat.id,
        "Раздел откроется после подписки на каналы ниже. "
        "После подписки нажмите «Я подписался✅».",
        parse_mode="", reply_markup=markup,
    )
    return False


async def _send_random_card(chat_id, user_id):
    from handlers.users.find_movie import _send_movie_card

    rows = viewer_feed.new_releases(limit=1, user_id=user_id, random_order=True)
    if not rows:
        await bot.send_message(chat_id, "Подходящих карточек пока нет.", reply_markup=find_movie_markup())
        return
    number = rows[0][0]
    info = get_movie_from_numb(number)
    await _send_movie_card(
        chat_id, number, info, user_id=user_id,
        extra_buttons=[types.InlineKeyboardButton("🎲 Ещё одна находка", callback_data="vf:random")],
    )


@dp.message_handler(commands=["random"], state="*")
async def random_command(message: types.Message, state: FSMContext):
    await state.finish()
    if not await check_subscription(message.from_user.id):
        markup = sub_markup(get_all_channels_links(), check_callback="vf:random")
        await message.answer(
            "Раздел откроется после подписки на каналы ниже.",
            parse_mode="", reply_markup=markup,
        )
        return
    await _send_random_card(message.chat.id, message.from_user.id)


@dp.callback_query_handler(text="vf:random", state="*")
async def random_callback(call: types.CallbackQuery, state: FSMContext):
    if not await _ensure_subscribed(call):
        return
    await call.answer("Ищу интересную карточку…")
    await state.finish()
    await _send_random_card(call.message.chat.id, call.from_user.id)
    from handlers.users.find_movie import _remove_navigation_message
    await _remove_navigation_message(call.message)


@dp.message_handler(commands=["new"], state="*")
async def new_command(message: types.Message, state: FSMContext):
    await state.finish()
    if not await check_subscription(message.from_user.id):
        await message.answer(
            "Раздел откроется после подписки на каналы ниже.",
            reply_markup=sub_markup(get_all_channels_links(), check_callback="vf:new"),
        )
        return
    rows = viewer_feed.new_releases(limit=FEED_PER_PAGE, user_id=message.from_user.id)
    if not rows:
        await message.answer("Каталог пока пуст.", reply_markup=find_movie_markup())
        return
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("🆕 Обновить новинки", callback_data="vf:new"))
    markup.add(types.InlineKeyboardButton("🏠 Главное меню", callback_data="catalog:home"))
    await message.answer(
        "<strong>🆕 Новинки каталога</strong>\n\n" + _rows_to_lines(rows),
        reply_markup=markup,
    )
    await state.set_state("Users_:find_movie")


@dp.callback_query_handler(text="vf:new", state="*")
async def new_callback(call: types.CallbackQuery, state: FSMContext):
    if not await _ensure_subscribed(call):
        return
    await call.answer()
    await state.finish()
    rows = viewer_feed.new_releases(limit=FEED_PER_PAGE, user_id=call.from_user.id)
    if not rows:
        await bot.send_message(call.message.chat.id, "Каталог пока пуст.", reply_markup=find_movie_markup())
        await _close_nav(call)
        return
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("🆕 Обновить новинки", callback_data="vf:new"))
    markup.add(types.InlineKeyboardButton("🏠 Главное меню", callback_data="catalog:home"))
    await bot.send_message(
        call.message.chat.id,
        "<strong>🆕 Новинки каталога</strong>\n\n" + _rows_to_lines(rows),
        reply_markup=markup,
    )
    await state.set_state("Users_:find_movie")
    await _close_nav(call)


@dp.callback_query_handler(text="vf:continue", state="*")
async def continue_callback(call: types.CallbackQuery, state: FSMContext):
    if not await _ensure_subscribed(call):
        return
    await call.answer()
    await state.finish()
    rows = viewer_feed.continue_watching(call.from_user.id, limit=FEED_PER_PAGE)
    if not rows:
        await bot.send_message(
            call.message.chat.id,
            "Незавершённых сериалов нет. Отметьте первую серию карточки — "
            "и сериал появится в «Продолжить просмотр».",
            reply_markup=find_movie_markup(),
        )
        await _close_nav(call)
        return
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="vf:continue"))
    markup.add(types.InlineKeyboardButton("🏠 Главное меню", callback_data="catalog:home"))
    await bot.send_message(
        call.message.chat.id,
        "<strong>➡️ Продолжить просмотр</strong>\n\n" + _rows_to_lines(rows),
        reply_markup=markup,
    )
    await state.set_state("Users_:find_movie")
    await _close_nav(call)


@dp.callback_query_handler(text="vf:foryou", state="*")
async def foryou_callback(call: types.CallbackQuery, state: FSMContext):
    if not await _ensure_subscribed(call):
        return
    await call.answer()
    await state.finish()
    rows = viewer_feed.personal(call.from_user.id, limit=FEED_PER_PAGE)
    if not rows:
        await bot.send_message(
            call.message.chat.id,
            "Лента пока пуста. Открывайте карточки и добавляйте в желаемое — "
            "подборка соберётся из ваших просмотров.",
            reply_markup=find_movie_markup(),
        )
        await _close_nav(call)
        return
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("✨ Обновить подборку", callback_data="vf:foryou"))
    markup.add(types.InlineKeyboardButton("🏠 Главное меню", callback_data="catalog:home"))
    await bot.send_message(
        call.message.chat.id,
        "<strong>✨ Подобрано по вашим просмотрам</strong>\n\n" + _rows_to_lines(rows),
        reply_markup=markup,
    )
    await state.set_state("Users_:find_movie")
    await _close_nav(call)


@dp.callback_query_handler(text="vf:wishlist", state="*")
async def wishlist_callback(call: types.CallbackQuery, state: FSMContext):
    if not await _ensure_subscribed(call):
        return
    await call.answer()
    await state.finish()
    rows = viewer_feed.from_wishlist(call.from_user.id, limit=FEED_PER_PAGE)
    if not rows:
        await bot.send_message(
            call.message.chat.id,
            "Желаемое пусто. Добавляйте карточки кнопкой «❤️ В желаемое».",
            reply_markup=find_movie_markup(),
        )
        await _close_nav(call)
        return
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("🔄 Обновить", callback_data="vf:wishlist"))
    markup.add(types.InlineKeyboardButton("🏠 Главное меню", callback_data="catalog:home"))
    await bot.send_message(call.message.chat.id, "<strong>❤️ Желаемое</strong>", reply_markup=markup)
    await state.set_state("Users_:find_movie")
    await _close_nav(call)


WISH_RE = re.compile(r"vf:wish:([1-9][0-9]{0,14}):([01])")
FB_RE = re.compile(r"vf:fb:([1-9][0-9]{0,14}):(liked|disliked|none)")


@dp.callback_query_handler(lambda call: WISH_RE.fullmatch(call.data or ""), state="*")
async def wish_toggle_handler(call: types.CallbackQuery):
    match = WISH_RE.fullmatch(call.data or "")
    if not match:
        await call.answer("Кнопка недействительна.", show_alert=True)
        return
    code, enabled = int(match[1]), match[2] == "1"
    info = get_movie_from_numb(code)
    if info is None:
        await call.answer("Проект удалён.", show_alert=True)
        return
    if enabled:
        added = wishlist.add(call.from_user.id, code)
        await call.answer("Добавлено в желаемое ❤️" if added else "Уже в желаемом")
    else:
        removed = wishlist.remove(call.from_user.id, code)
        await call.answer("Убрано из желаемого" if removed else "В желаемом не было")
    await _refresh_card_markup(call, code)


@dp.callback_query_handler(lambda call: FB_RE.fullmatch(call.data or ""), state="*")
async def feedback_toggle_handler(call: types.CallbackQuery):
    match = FB_RE.fullmatch(call.data or "")
    if not match:
        await call.answer("Кнопка недействительна.", show_alert=True)
        return
    code, action = int(match[1]), match[2]
    info = get_movie_from_numb(code)
    if info is None:
        await call.answer("Проект удалён.", show_alert=True)
        return
    state_value = wishlist.set_feedback(call.from_user.id, code, None if action == "none" else action)
    await call.answer("Учтём в рекомендациях" if state_value else "Отметка удалена")
    await _refresh_card_markup(call, code)


@dp.callback_query_handler(lambda call: (call.data or "").startswith("vf:similar:"), state="*")
async def similar_handler(call: types.CallbackQuery, state: FSMContext):
    raw = (call.data or "").split(":", 2)[2]
    if not raw.isdigit():
        await call.answer("Кнопка недействительна.", show_alert=True)
        return
    code = int(raw)
    if get_movie_from_numb(code) is None:
        await call.answer("Проект удалён.", show_alert=True)
        return
    if not await _ensure_subscribed(call):
        return
    if not age_access.allowed(call.from_user.id, get_movie_from_numb(code)):
        await call.answer("Недоступно при текущих возрастных настройках.", show_alert=True)
        return
    rows = viewer_feed.similar(code, limit=FEED_PER_PAGE, user_id=call.from_user.id)
    if not rows:
        await call.answer("Пока нечего посоветовать: мало просмотров этой карточки.", show_alert=True)
        return
    await call.answer()
    await state.finish()
    markup = _pick_rows(rows)
    markup.add(types.InlineKeyboardButton("↩️ Назад к карточке", callback_data=f"moviepick_{code}"))
    await bot.send_message(
        call.message.chat.id,
        "<strong>🧭 Похожее смотрят те же зрители</strong>\n\n" + _rows_to_lines(rows),
        reply_markup=markup,
    )
    await state.set_state("Users_:find_movie")


async def _refresh_card_markup(call, code):
    """Перерисовать кнопки карточки после переключения wish/feedback."""
    from handlers.users.find_movie import _build_pick_markup

    info = get_movie_from_numb(code)
    if info is None or call.message is None:
        return
    try:
        markup = _build_pick_markup(code, info, call.from_user.id)
        await call.message.edit_reply_markup(reply_markup=markup)
    except Exception:
        import logging
        logging.getLogger(__name__).exception(
            "Не удалось обновить кнопки карточки %s", code)


async def _close_nav(call):
    from handlers.users.find_movie import _remove_navigation_message
    await _remove_navigation_message(call.message)


async def open_shared_feed(message, state, view):
    if view == "new":
        await new_command(message, state)
    else:
        await random_command(message, state)
