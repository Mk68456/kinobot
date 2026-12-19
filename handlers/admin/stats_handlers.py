from html import escape
from database import progress
from keyboards.admin.roles import buttons
from aiogram import types
from loader import dp, bot
from aiogram.dispatcher import FSMContext
from database.people import get_all_bot_users
from database.stats import (
    get_users_list,
    get_users_total_count,
    get_top_watched_movies,
    get_top_searches,
    get_user_watch_history,
    get_user_search_history,
    get_new_users_count,
    get_watches_count,
    get_searches_count,
    find_user_by_code,
)
from keyboards.admin.keyboard import stats_menu_markup, stats_back_markup, users_page_markup
from states.admin_states import Admin_

USERS_PER_PAGE = 15


async def _render_stats_menu(chat_id: int):
    total = get_users_total_count() or len(get_all_bot_users())
    new_week = get_new_users_count(7)
    watched_week = get_watches_count(7)
    searched_week = get_searches_count(7)
    marked_films, marked_episodes = progress.totals()
    text = (
        "<strong>📊 Статистика</strong>\n\n"
        f"Всего пользователей : {total}\n"
        f"Новых за неделю : {new_week}\n"
        f"Просмотров карточек за неделю : {watched_week}\n"
        f"Поисковых запросов за неделю : {searched_week}\n"
        f"Отмечено просмотренных фильмов: {marked_films}\n"
        f"Отмечено просмотренных серий: {marked_episodes}"
    )
    await bot.send_message(chat_id, text, reply_markup=stats_menu_markup())


@dp.callback_query_handler(lambda call: call.data == "stat_menu_back")
async def stat_menu_back_handler(call: types.CallbackQuery, state: FSMContext):
    await state.finish()
    await call.message.delete()
    await _render_stats_menu(call.message.chat.id)


@dp.callback_query_handler(lambda call: call.data == "stat_users")
async def stat_users_handler(call: types.CallbackQuery):
    await call.message.delete()
    await _render_users_page(call.message.chat.id, 0)


@dp.callback_query_handler(lambda call: call.data.startswith("statusers_"))
async def stat_users_page_handler(call: types.CallbackQuery):
    page = int(call.data.split("_", 1)[1])
    await call.message.delete()
    await _render_users_page(call.message.chat.id, page)


async def _render_users_page(chat_id: int, page: int):
    users = get_users_list(limit=USERS_PER_PAGE, offset=page * USERS_PER_PAGE)
    if not users and page == 0:
        await bot.send_message(chat_id, "Пока нет ни одного пользователя.", reply_markup=stats_back_markup())
        return
    lines = []
    for user_id, username, joined_at, project_code in users:
        uname = f"@{escape(username)}" if username else "без username"
        joined = escape(joined_at.split("T")[0]) if joined_at else "—"
        code = escape(project_code or "—")
        lines.append(f"<code>{code}</code> · <code>{user_id}</code> — {uname} (с {joined})")
    has_more = len(users) == USERS_PER_PAGE
    await bot.send_message(
        chat_id,
        f"<strong>Пользователи (стр. {page + 1}) :</strong>\n\n" + "\n".join(lines),
        reply_markup=users_page_markup(page, has_more),
    )


@dp.callback_query_handler(lambda call: call.data == "stat_top_watched")
async def stat_top_watched_handler(call: types.CallbackQuery):
    await call.message.delete()
    top = get_top_watched_movies(7, 10)
    if not top:
        text = "За последние 7 дней ещё не было ни одного просмотра."
    else:
        lines = [f"{i + 1}. {title} (код {numb}) — {cnt}" for i, (title, numb, cnt) in enumerate(top)]
        text = "<strong>🎬 Топ просмотров за 7 дней :</strong>\n\n" + "\n".join(lines)
    await bot.send_message(call.message.chat.id, text, reply_markup=stats_back_markup())


@dp.callback_query_handler(lambda call: call.data == "stat_top_searches")
async def stat_top_searches_handler(call: types.CallbackQuery):
    await call.message.delete()
    top = get_top_searches(7, 15)
    if not top:
        text = "За последние 7 дней ещё не было поисковых запросов."
    else:
        lines = [f"{i + 1}. «{query}» — {cnt}" for i, (query, cnt) in enumerate(top)]
        text = "<strong>🔍 Топ запросов за 7 дней :</strong>\n\n" + "\n".join(lines)
    await bot.send_message(call.message.chat.id, text, reply_markup=stats_back_markup())


@dp.callback_query_handler(lambda call: call.data == "stat_user_lookup")
async def stat_user_lookup_handler(call: types.CallbackQuery, state: FSMContext):
    await call.message.delete()
    await bot.send_message(
        call.message.chat.id,
        "<strong>Отправьте id пользователя (числовой или KT_XXXXX):</strong>",
        reply_markup=stats_back_markup(),
    )
    await Admin_.stats_user_lookup.set()


def _lookup_id(raw: str):
    """Resolve a numeric tg id or a KT_xxxxx project code to the real user id."""
    raw = raw.strip()
    if raw.upper().startswith("KT_"):
        return find_user_by_code(raw)
    if len(raw) <= 19 and raw.isascii() and raw.isdecimal():
        user_id = int(raw)
        if 0 < user_id < 2**63:
            return user_id
    return None


@dp.message_handler(state=Admin_.stats_user_lookup, content_types=types.ContentTypes.TEXT)
async def stat_user_lookup_input_handler(message: types.Message, state: FSMContext):
    user_id = _lookup_id(message.text)
    if user_id is None:
        await bot.send_message(message.chat.id, "Нужно отправить числовой id или код KT_XXXXX.")
        return
    watches = get_user_watch_history(user_id, 15)
    searches = get_user_search_history(user_id, 15)
    await state.finish()

    from database.people import profile as _prof
    prof_data = _prof(user_id) or {}
    code_tag = prof_data.get("project_code") or "—"
    uname_tag = prof_data.get("username")
    display = f"{uname_tag} ({code_tag})" if uname_tag else code_tag
    lines = [f"<strong>История пользователя {user_id} — {escape(display)}</strong>\n"]
    films, episodes = progress.totals(user_id)
    lines.append(f"Личные отметки: {episodes} серий, {films} фильмов.\n")
    lines.append("<strong>Открытые карточки фильмов/сериалов :</strong>")
    if watches:
        for title, numb, created_at in watches:
            lines.append(f"• {escape(str(title)[:120])} (код {numb}) — {created_at.split('T')[0]}")
    else:
        lines.append("нет данных")
    lines.append("\n<strong>Поисковые запросы :</strong>")
    if searches:
        for query, created_at in searches:
            lines.append(f"• «{escape(str(query)[:120])}» — {created_at.split('T')[0]}")
    else:
        lines.append("нет данных")

    await bot.send_message(
        message.chat.id,
        "\n".join(lines),
        reply_markup=buttons(
            [
                ("✅ Какие серии и фильмы просмотрены", f"watchstats:user:{user_id}:0"),
                ("К статистике", "stat_menu_back"),
            ]
        ),
    )
