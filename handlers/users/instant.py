import asyncio
import re
import secrets
import time

from aiogram import types
from loader import dp
from database import instant_jobs as jobs, content_requests as requests
from database.age_access import preferences
from database.connection import database
from services import instant
from services.subscriptions import check_subscription


@dp.message_handler(commands=['instant_mode'], state='*')
async def mode_command(message):
    from services.access import is_admin
    from database import instant_settings
    if not is_admin(message.from_user.id) or message.chat.type != 'private':
        return
    argument = message.get_args().strip().lower()
    if argument:
        if argument not in {'pilot', 'public', 'off', 'env'}:
            await message.answer('Режимы: /instant_mode pilot — только администраторы; '
                                 '/instant_mode public — все допущенные пользователи; '
                                 '/instant_mode off — выключить; /instant_mode env — настройки окружения.')
            return
        instant_settings.set_mode(argument, message.from_user.id)
    active, public = instant_settings.effective()
    description = 'выключена' if not active else 'для всех допущенных пользователей' if public else 'только для администраторов'
    worker = 'на связи' if jobs.online() else 'пока не на связи'
    await message.answer(f'Моментальная выдача: {description}.\n'
                         f'Режим: {instant_settings.mode()}. Обработчик: {worker}.\n'
                         'Для пользователей: /instant_mode public\n'
                         'Пробное включение: /instant_mode pilot\nВыключение: /instant_mode off')


async def allowed(user_id):
    return instant.enabled(user_id) and preferences(user_id)['max_age'] == 18 and await check_subscription(user_id)


def lookup_payload(data):
    selected = data['request_selected']
    match = re.search(r'\(((?:19|20)\d{2})\)\s*$', selected['title'])
    title = re.sub(r'\s*\((?:19|20)\d{2}\)\s*$', '', selected['title']).strip()
    return dict(query=title, title=title, year=str(selected.get('year') or (match[1] if match else '')),
                content_type=data['request_kind'], season=data.get('request_season', 0),
                episode=data.get('request_episode', 0), voice=data.get('instant_voice', ''),
                identity={'tmdb_id': selected.get('tmdb_id'), 'original_title': selected.get('original_title', ''),
                          'countries': selected.get('countries', [])},
                provider_binding=data.get('instant_binding'))


async def options(message, state):
    from database import provider_options
    data = await state.get_data()
    nonce = data['instant_nonce']
    if not await allowed(data['instant_user']):
        return
    from database import provider_queue
    from services.instant_display import edit_status
    progress = await message.answer('Проверяю доступные варианты у источника…')
    previous = None
    try:
        lookup = provider_options.create(data['instant_user'], lookup_payload(data))
    except ValueError as error:
        await message.answer(str(error), parse_mode='')
        return
    for tick in range(86400):
        latest = await state.get_data()
        if await state.get_state() != 'Instant:options':
            database.execute("UPDATE ProviderOptions SET status='error' WHERE id=? AND user_id=? AND status='queued'",
                             (lookup['id'], data['instant_user']))
            database.commit()
            await edit_status(progress, 'Проверка отменена.')
            return
        if latest.get('instant_nonce') != nonce or latest.get('instant_voice', '') != data.get('instant_voice', ''):
            return
        lookup = provider_options.get(lookup['id'], data['instant_user'])
        if tick % 30 == 0:
            text = provider_queue.status('options', lookup['id'])
            if text != previous:
                await edit_status(progress, text)
                previous = text
        if lookup['status'] in {'ready', 'error', 'clarify'}:
            break
        await asyncio.sleep(1)
    if lookup['status'] == 'clarify':
        keyboard = types.InlineKeyboardMarkup(row_width=1)
        lines = ['Уточните, какое произведение вы искали. Найдены варианты у источника:']
        for i, candidate in enumerate(lookup['candidates']):
            lines.append(f"{i+1}. {candidate['label']}")
            keyboard.add(types.InlineKeyboardButton(f"{i+1}. {candidate['binding']['title'][:55]}",
                                                   callback_data=f'instant:candidate:{nonce}:{i}'))
        keyboard.add(types.InlineKeyboardButton('Ничего не подходит / назад', callback_data='instant:back'))
        await state.update_data(instant_candidate_lookup=lookup['id'], instant_choices=[], instant_lookup=None)
        # Keep each Telegram message below its text limit; all candidates remain selectable.
        chunks=['']
        for line in lines:
            if len(chunks[-1])+len(line)>3500:
                chunks.append('')
            chunks[-1]+=line+'\n\n'
        for chunk in chunks[:-1]:
            await message.answer(chunk, parse_mode='')
        await message.answer(chunks[-1], parse_mode='', reply_markup=keyboard)
        return
    if lookup['status'] != 'ready' or not lookup['choices']:
        retry = types.InlineKeyboardMarkup().add(types.InlineKeyboardButton(
            'Повторить проверку', callback_data='instant:refresh'))
        retry.add(types.InlineKeyboardButton('Назад к заявке', callback_data='instant:back'))
        await message.answer('Не удалось проверить варианты у источника. Повторите проверку позже или отправьте обычную заявку.',
                             reply_markup=retry)
        return
    choices = lookup['choices']
    keyboard = types.InlineKeyboardMarkup(row_width=2)
    stage = 'quality' if data.get('instant_voice') else 'voice'
    for i, label in enumerate(choices):
        keyboard.insert(types.InlineKeyboardButton(label, callback_data=f'instant:{stage}:{nonce}:{i}'))
    await state.update_data(instant_choices=choices, instant_lookup=lookup['id'], instant_binding=lookup.get('binding'), instant_created=time.time())
    keyboard.add(types.InlineKeyboardButton('Назад к заявке', callback_data='instant:back'))
    from services.instant_display import banner
    await edit_status(progress, 'Варианты найдены.')
    await banner(message, data, 'Выберите доступную озвучку:' if stage == 'voice' else
                         'Выберите доступное качество. Готовый файл придёт автоматически, без одобрения.',
                         keyboard)


@dp.callback_query_handler(text='instant:start', state='Request:confirm')
async def begin(call, state):
    await call.answer()
    if not await allowed(call.from_user.id):
        await call.message.answer('Быстрая выдача сейчас недоступна. Проверьте подписку и возрастные настройки либо отправьте обычную заявку.')
        return
    data = await state.get_data()
    selected = data['request_selected']
    if selected.get('tmdb_id') and not selected.get('original_title'):
        from services.tmdb import details
        card = await details(selected['tmdb_id'], data['request_kind'])
        if card:
            await state.update_data(request_selected={**selected, 'original_title': card.get('original_title', ''),
                                                      'countries': card.get('countries', [])})
    if data['request_kind'] == 'series' and not (data.get('request_season') and data.get('request_episode')):
        await call.message.answer('Для быстрой выдачи укажите одну серию. Весь сезон можно запросить обычной заявкой.')
        return
    await state.update_data(instant_nonce=secrets.token_hex(4), instant_created=time.time(), instant_voice='', instant_user=call.from_user.id, instant_binding=None)
    await state.set_state('Instant:options')
    await options(call.message, state)


@dp.callback_query_handler(text='instant:back', state='Instant:options')
async def back(call, state):
    await call.answer()
    from handlers.users.content_requests import confirmation
    await confirmation(call.message, state)


@dp.callback_query_handler(text='instant:refresh', state='Instant:options')
async def refresh_options(call, state):
    await call.answer()
    if not await allowed(call.from_user.id):
        return
    await state.update_data(instant_nonce=secrets.token_hex(4), instant_created=time.time())
    await options(call.message, state)


@dp.callback_query_handler(lambda c: c.data.startswith('instant:candidate:'), state='Instant:options')
async def candidate_selection(call, state):
    await call.answer()
    if not await allowed(call.from_user.id):
        return
    data=await state.get_data()
    parts=call.data.split(':')
    if (len(parts)!=4 or parts[2]!=data.get('instant_nonce') or not parts[3].isdigit()
            or data.get('instant_user')!=call.from_user.id):
        await call.message.answer('Выбор устарел. Повторите проверку произведения.')
        return
    from database.provider_options import select_candidate
    try:
        binding=select_candidate(data.get('instant_candidate_lookup',''),call.from_user.id,int(parts[3]))
    except ValueError as error:
        await call.message.answer(str(error),parse_mode='')
        return
    # Invalidate previous buttons before beginning the next provider lookup.
    await state.update_data(instant_binding=binding, instant_voice='', instant_choices=[],
                            instant_candidate_lookup=None, instant_lookup=None,
                            instant_nonce=secrets.token_hex(4), instant_created=time.time())
    await call.message.answer('Выбрано: '+binding['title']+'. Проверяю озвучки…',parse_mode='')
    await options(call.message,state)


@dp.callback_query_handler(lambda c: c.data.startswith(('instant:voice:', 'instant:quality:')), state='Instant:options')
async def selection(call, state):
    await call.answer()
    if not await allowed(call.from_user.id):
        return
    data = await state.get_data()
    parts = call.data.split(':')
    if (len(parts) != 4 or parts[2] != data.get('instant_nonce')
            or time.time() - data.get('instant_created', 0) > 900 or not parts[3].isdigit()):
        await call.message.answer('Выбор устарел. Откройте заявку заново.')
        return
    index = int(parts[3])
    if parts[1] == 'voice':
        voices = data.get('instant_choices', [])
        if index >= len(voices):
            return
        await state.update_data(instant_voice=voices[index], instant_nonce=secrets.token_hex(4))
        await options(call.message, state)
        return
    qualities = data.get('instant_choices', [])
    if index >= len(qualities) or not data.get('instant_voice'):
        return
    selected = data['request_selected']
    year_suffix = re.search(r'\(((?:19|20)\d{2})\)\s*$', selected['title'])
    title = re.sub(r'\s*\((?:19|20)\d{2}\)\s*$', '', selected['title']).strip()
    payload = {'query': title, 'title': title, 'content_type': data['request_kind'],
               'year': str(selected.get('year') or (year_suffix[1] if year_suffix else '')),
               'voice': data['instant_voice'],
               'quality': qualities[index], 'options_id': data.get('instant_lookup'), 'season': data.get('request_season', 0),
               'episode': data.get('request_episode', 0),
               'metadata': {'description': str(selected.get('overview') or '')[:2500],
                            'poster_url': str(selected.get('poster_url') or '')[:1000]}}
    from database.provider_options import permits
    identity = lookup_payload(data)
    payload.update(identity=identity['identity'], provider_binding=data.get('instant_binding'))
    if not permits(call.from_user.id, payload):
        await call.message.answer('Список вариантов устарел. Откройте «Получить сразу» заново.')
        return
    try:
        # Use the same request/vote identity; a private file does not publish the catalogue.
        with database.transaction():
            from services.project_ratings import remember
            remember(payload['content_type'], selected)
            request = requests.vote(call.from_user.id, selected['title'], payload['content_type'],
                                    payload['season'], selected.get('tmdb_id'), year=payload['year'],
                                    overview=selected.get('overview'), poster_url=selected.get('poster_url'),
                                    episode=payload['episode'], voice=payload['voice'])
            job = jobs.create(call.from_user.id, payload, request['id'])
    except ValueError as error:
        await call.message.answer(str(error), parse_mode='')
        return
    await state.finish()
    from services.instant_display import watch_job
    progress = await call.message.answer(instant.label(job) + '\nСтатус: /instant_status', parse_mode='', reply_markup=instant.markup(job))
    await watch_job(progress, job['id'], call.from_user.id)


@dp.message_handler(commands=['instant_status'], state='*')
async def status_command(message):
    records = jobs.recent(message.from_user.id)
    if not records:
        await message.answer('Быстрых запросов пока нет. Начните с поиска или заявки на произведение.')
    for job in records:
        await message.answer(instant.label(job), parse_mode='', reply_markup=instant.markup(job))


@dp.callback_query_handler(lambda c: c.data.startswith(('instant:get:', 'instant:status:')), state='*')
async def status_callback(call):
    parts = call.data.split(':')
    if len(parts) not in (3, 4) or parts[1] == 'get' and (len(parts) != 4 or not parts[3].isdigit()):
        await call.answer('Кнопка устарела.', show_alert=True)
        return
    job = jobs.get(parts[2], call.from_user.id)
    if not job:
        await call.answer('Задание недоступно.', show_alert=True)
        return
    await call.answer()
    if parts[1] == 'get':
        if not await instant.deliver(call.bot, job['id'], call.from_user.id, repeat=True,
                                     expected_generation=int(parts[3])):
            await call.message.answer('Файл ещё не готов или доступ ограничен. Проверьте возрастные настройки и подписку.')
        job = jobs.get(job['id'], call.from_user.id)
    await call.message.answer(instant.label(job), parse_mode='', reply_markup=instant.markup(job))


@dp.message_handler(commands=['instant_queue'], state='*')
async def queue_command(message):
    from services.access import is_admin
    from database import provider_queue
    if not is_admin(message.from_user.id) or message.chat.type != 'private':
        return
    argument = message.get_args().strip().lower()
    if argument == 'resume':
        provider_queue.resume()
    elif argument:
        await message.answer('После ручной проверки у поставщика: /instant_queue resume')
        return
    value = provider_queue.control()
    description = ('Нужна ручная проверка у поставщика.' if value['manual'] else
                   'Действует временное ограничение Telegram.' if value['until'] > time.time() else 'Очередь работает.')
    await message.answer(description + f' Ожидают: {len(provider_queue.waiting())}.\n'
                         'После прохождения проверки у поставщика: /instant_queue resume. '
                         'Срок ограничения Telegram эта команда не сокращает.')
