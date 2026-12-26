import asyncio
import contextlib
import hashlib
import hmac
import io
import json
import time
import unittest
from types import SimpleNamespace as Obj
from unittest.mock import AsyncMock, patch
from urllib.parse import quote

from aiohttp import ClientSession
from data import settings
from database.connection import database
from database.migrations import migrate
from database.movies import add_new_movie
from webpanel.server import start


def sign_init_data(token, user_id=123, auth_date=None):
    auth_date = auth_date or int(time.time())
    pairs = [
        ('auth_date', str(auth_date)),
        ('user', json.dumps({'id': user_id, 'first_name': 'T'}, separators=(',', ':'))),
    ]
    check_string = chr(10).join(f'{key}={value}' for key, value in pairs)
    secret = hmac.new(b'WebAppData', token.encode(), hashlib.sha256).digest()
    signature = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
    return '&'.join(f'{key}={quote(value, safe="")}' for key, value in pairs) + f'&hash={signature}'


class TmaApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        database.open(':memory:')
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()
        self.stack = contextlib.ExitStack()
        for name, value in [('WEB_HOST', '127.0.0.1'), ('WEB_PORT', 0),
                            ('WEB_PUBLIC_URL', 'http://127.0.0.1'), ('TMA_ENABLED', True)]:
            self.stack.enter_context(patch.object(settings, name, value))
        self.token = '123456:TEST_TOKEN_FOR_TMA'
        self.bot = Obj(get_chat_member=AsyncMock(return_value=Obj(status='member')),
                       get_file=AsyncMock(return_value=Obj(file_path='photos/poster.jpeg', file_size=6)),
                       download_file=AsyncMock(return_value=io.BytesIO(b'poster')))
        self.bot.me = asyncio.get_running_loop().create_future()
        self.bot.me.set_result(Obj(username='kinomobi_bot'))
        with patch('webpanel.tma_api.bot_token', return_value=self.token):
            self.runner = await start(self.bot)
        port = next(iter(self.runner.sites))._server.sockets[0].getsockname()[1]
        self.url = f'http://127.0.0.1:{port}'
        self.client = ClientSession()

    async def asyncTearDown(self):
        await self.client.close()
        await self.runner.cleanup()
        self.stack.close()
        database.close()

    def headers(self, user_id=123, auth_date=None):
        return {'Authorization': 'tma ' + sign_init_data(self.token, user_id, auth_date)}

    async def get(self, path, headers=None):
        async with self.client.get(self.url + path, headers=headers or {}) as response:
            return response.status, await response.json()

    async def post(self, path, payload, headers=None):
        headers = dict(headers or {})
        headers.setdefault('Origin', 'http://127.0.0.1')
        async with self.client.post(self.url + path, json=payload, headers=headers) as response:
            return response.status, await response.json()

    def _rate(self, number, rating):
        database.execute('UPDATE Movies SET age_rating=? WHERE movie_number=?', (rating, number))

    def watch_count(self):
        return database.execute(
            'SELECT COUNT(*) FROM WatchEvents WHERE user_id=123'
        ).fetchone()[0]

    def _ensure_movie(self):
        if not hasattr(self, '_movie_num'):
            self._movie_num = add_new_movie('Тестовый фильм')
        return self._movie_num

    async def test_home_requires_signed_init_data(self):
        code, value = await self.get('/tma/api/home')
        self.assertEqual(code, 401)
        code, value = await self.get('/tma/api/home', headers=self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(value['user_id'], 123)
        self.assertEqual(value['bot_username'], 'kinomobi_bot')
        self.assertIn('prefs', value)

    async def test_stale_or_tampered_data_rejected(self):
        stale = int(time.time()) - 25 * 60 * 60
        code, _ = await self.get('/tma/api/home', headers=self.headers(auth_date=stale))
        self.assertEqual(code, 401)
        header = 'tma ' + sign_init_data(self.token)
        code, _ = await self.get('/tma/api/home', headers={'Authorization': header + 'x'})
        self.assertEqual(code, 401)

    async def test_catalog_age_filter_and_pagination(self):
        for index in range(30):
            number = add_new_movie(f'Фильм {index:02d}')
            self._rate(number, '12+')
        adult = add_new_movie('Только для взрослых')
        self._rate(adult, '18+')
        code, page = await self.get('/tma/api/catalog?section=all&type=all&page=0', headers=self.headers())
        self.assertEqual(code, 200)
        self.assertTrue(page['has_more'])
        self.assertEqual(len(page['items']), 24)
        code, page = await self.get('/tma/api/catalog?section=all&type=all&page=1', headers=self.headers())
        self.assertFalse(page['has_more'])
        self.assertEqual(len(page['items']), 6)
        numbers = {item['number'] for item in page['items']}
        self.assertNotIn(adult, numbers)
        code, page = await self.get('/tma/api/catalog?section=movies&page=0', headers=self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(len(page['items']), 24)

    async def test_movie_card_wishlist_feedback_age(self):
        number = add_new_movie('Дюна')
        self._rate(number, '18+')
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertEqual(code, 200)
        self.assertFalse(card['age_allowed'])
        self.assertFalse(card['wishlist'])
        self.assertIsNone(card['feedback'])
        self.assertEqual(card['groups'], [])
        code, value = await self.post('/tma/api/wishlist', {'number': number, 'on': True}, headers=self.headers())
        self.assertEqual((code, value['wishlist']), (200, True))
        code, value = await self.post('/tma/api/feedback', {'number': number, 'state': 'disliked'},
                                      headers=self.headers())
        self.assertEqual((code, value['feedback']), (200, 'disliked'))
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertTrue(card['wishlist'])
        self.assertEqual(card['feedback'], 'disliked')
        code, page = await self.get('/tma/api/wishlist', headers=self.headers())
        self.assertEqual([item['number'] for item in page['items']], [number])
        code, value = await self.post('/tma/api/feedback', {'number': number, 'state': 'nope'},
                                      headers=self.headers())
        self.assertEqual(code, 400)

    async def test_watched_marks_roundtrip(self):
        number = add_new_movie('Титаник')
        self._rate(number, '12+')
        code, value = await self.post('/tma/api/watched', {'kind': 'f', 'id': number, 'enabled': True},
                                      headers=self.headers())
        self.assertEqual(code, 200)
        from database import progress
        self.assertTrue(progress.is_watched(123, number, 'movie'))
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertTrue(card['watched'])
        await self.post('/tma/api/watched', {'kind': 'f', 'id': number, 'enabled': False},
                        headers=self.headers())
        self.assertFalse(progress.is_watched(123, number, 'movie'))
        code, _ = await self.post('/tma/api/watched', {'kind': 'zz', 'id': number, 'enabled': True},
                                  headers=self.headers())
        self.assertEqual(code, 400)

    async def test_tma_pages_allow_telegram_framing(self):
        async with self.client.get(self.url + '/tma/') as response:
            csp = response.headers["Content-Security-Policy"]
            self.assertIn("https://web.telegram.org", csp)
            self.assertIn("frame-ancestors", csp)
            self.assertNotIn("X-Frame-Options", response.headers)
        async with self.client.get(self.url + "/api/nothing-here") as response:
            self.assertEqual(response.headers["Content-Security-Policy"].count("frame-ancestors 'none'"), 1)
            self.assertEqual(response.headers.get("X-Frame-Options"), "DENY")
    async def test_profile_shows_project_code_and_lists(self):
        h = self.headers()
        code, profile = await self.get('/tma/api/profile', headers=h)
        self.assertEqual(code, 200)
        self.assertRegex(profile["code"], r"^KT_[0-9]{5}$")
        self.assertEqual(profile["display_name"], profile["nickname"] or profile["username"] or
                         "Зритель 123")
        self.assertIn("wishlist", profile["counts"])
        self.assertIn("liked", profile["counts"])
        self.assertIn("max_age", profile["age"])

        code, renamed = await self.post('/tma/api/profile', {"nickname": "Киноман"}, headers=h)
        self.assertEqual(code, 200)
        self.assertEqual(renamed["nickname"], "Киноман")
        self.assertEqual(renamed["display_name"], "Киноман")
        self.assertEqual(renamed["code"], profile["code"])

        code, too_long = await self.post('/tma/api/profile', {"nickname": "x" * 40}, headers=h)
        self.assertEqual(code, 400)
        code, cleared = await self.post('/tma/api/profile', {"nickname": None}, headers=h)
        self.assertEqual(code, 200)
        self.assertIsNone(cleared["nickname"])

        for kind in ("wishlist", "liked", "disliked", "films", "series"):
            code, value = await self.get('/tma/api/lists?kind=' + kind, headers=h)
            self.assertEqual(code, 200, kind)
            self.assertEqual(value["kind"], kind)
            self.assertIsInstance(value["items"], list)
        code, unknown = await self.get('/tma/api/lists?kind=password', headers=h)
        self.assertEqual(code, 400)

    async def test_like_and_dislike_replace_each_other(self):
        number = self._ensure_movie()
        h = self.headers()
        code, liked = await self.post('/tma/api/feedback', {"number": number, "state": "liked"}, headers=h)
        self.assertEqual(code, 200)
        self.assertEqual(liked["feedback"], "liked")
        code, swapped = await self.post('/tma/api/feedback', {"number": number, "state": "disliked"}, headers=h)
        self.assertEqual(swapped["feedback"], "disliked")
        code, home = await self.get('/tma/api/home', headers=h)
        self.assertTrue(all(item["number"] != number for item in home["foryou"]))
        code, lists = await self.get('/tma/api/lists?kind=disliked', headers=h)
        self.assertIn(number, [item["number"] for item in lists["items"]])
        code, cleared = await self.post('/tma/api/feedback', {"number": number, "state": None}, headers=h)
        self.assertEqual(cleared["feedback"], None)
        code, bad = await self.post('/tma/api/feedback', {"number": number, "state": "maybe"}, headers=h)
        self.assertEqual(code, 400)

    async def test_opening_a_card_logs_a_view(self):
        number = self._ensure_movie()
        self._rate(number, '12+')
        before = self.watch_count()
        code, _card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertEqual(code, 200)
        self.assertGreater(self.watch_count(), before)
    async def test_static_routes_are_whitelisted(self):
        async with self.client.get(self.url + '/tma/') as response:
            # сборка лежит в репозитории — иначе 404 с подсказкой про npm run build
            self.assertIn(response.status, (200, 404))
            body = await response.text()
        if response.status == 200:
            self.assertIn('<div id="root">', body)
            self.assertIn('/tma/static/telegram-web-app.js', body)
            for name in ('telegram-web-app.js', 'tma.js', 'index.css'):
                async with self.client.get(self.url + '/tma/static/' + name) as asset:
                    self.assertEqual(asset.status, 200, name)
                    self.assertTrue(asset.content_type.startswith(('text/javascript', 'application/javascript', 'text/css')))
        for name in ('..%2F..%2Fserver.py', 'app.js', 'style.css'):
            code, value = await self.get('/tma/static/' + name)
            self.assertEqual(code, 404, name)

    async def test_search_respects_age(self):
        number = add_new_movie('Интерстеллар')
        self._rate(number, '18+')
        code, value = await self.get('/tma/api/search?q=' + quote('Интер'), headers=self.headers())
        self.assertEqual(code, 200)
        self.assertEqual(value['items'], [])
        from database import age_access
        age_access.confirm_adult(123)
        code, value = await self.get('/tma/api/search?q=' + quote('Интер'), headers=self.headers())
        self.assertEqual([item['number'] for item in value['items']], [number])
        code, value = await self.get('/tma/api/search?q=x', headers=self.headers())
        self.assertEqual(value['items'], [])

    async def test_age_settings_roundtrip(self):
        code, value = await self.get('/tma/api/age', headers=self.headers())
        self.assertEqual(value['max_age'], 16)
        code, value = await self.post('/tma/api/age', {'max_age': 18}, headers=self.headers())
        self.assertEqual(value['max_age'], 18)
        code, value = await self.post('/tma/api/age', {'limit': 12, 'pin2': '654321'}, headers=self.headers())
        self.assertEqual(value['max_age'], 12)
        self.assertTrue(value['parental'])
        code, value = await self.post('/tma/api/age', {'pin': '000000', 'limit': 6}, headers=self.headers())
        self.assertEqual(code, 400)
        code, value = await self.post('/tma/api/age', {'pin': '654321', 'limit': 6}, headers=self.headers())
        self.assertEqual((code, value['max_age']), (200, 6))
        code, value = await self.post('/tma/api/age', {'pin': '654321', 'disable': True}, headers=self.headers())
        self.assertFalse(value['parental'])
        self.assertEqual(value['max_age'], 16)

    async def test_series_card_groups_and_season_watching(self):
        from database import categories
        number = add_new_movie('Офис')
        self._rate(number, '12+')
        database.execute("UPDATE Movies SET content_type='series' WHERE movie_number=?", (number,))
        season_id = categories.add_movie_category(number, 'Сезон 1', season_number=1)
        episode_id = categories.add_movie_subcategory(season_id, 'Серия 1', 'FILEID1', 'video')
        categories.add_movie_subcategory(season_id, 'Серия 2', 'FILEID2', 'video')
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertEqual(code, 200)
        group = card['groups'][0]
        self.assertEqual(group['name'], 'Сезон 1')
        self.assertEqual((group['watched_count'], group['total']), (0, 2))
        self.assertFalse(group['episodes'][0]['watched'])
        await self.post('/tma/api/watched', {'kind': 's', 'id': season_id, 'enabled': True},
                        headers=self.headers())
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertTrue(card['watched'])
        self.assertTrue(all(episode['watched'] for episode in card['groups'][0]['episodes']))
        await self.post('/tma/api/watched', {'kind': 'e', 'id': episode_id, 'enabled': False},
                        headers=self.headers())
        code, card = await self.get(f'/tma/api/movie/{number}', headers=self.headers())
        self.assertEqual(card['groups'][0]['watched_count'], 1)


    async def test_subscription_precedes_catalog_and_personal_writes(self):
        from database import people, roles
        people.add_user(123)
        database.execute("INSERT INTO channels_info VALUES ('test','https://t.me/test',-100123)")
        self.bot.get_chat_member.return_value = Obj(status='left')
        headers = self.headers()
        number = self._ensure_movie()
        self.assertEqual((await self.get('/tma/api/catalog', headers))[0], 403)
        self.assertEqual((await self.post('/tma/api/wishlist', {'number': number, 'on': True}, headers))[0], 403)
        role = roles.save_role('VIP')
        roles.set_bypass(role, True)
        roles.assign_role(123, role)
        self.assertEqual((await self.get('/tma/api/catalog', headers))[0], 200)

    async def test_age_limit_applies_to_home_and_episode_progress(self):
        from database import categories, progress, wishlist
        safe = add_new_movie('Семейный фильм')
        self._rate(safe, '6+')
        adult = add_new_movie('Взрослый сериал', content_type='series')
        self._rate(adult, '18+')
        season = categories.add_movie_category(adult, 'Сезон 1', season_number=1)
        episode = categories.add_movie_subcategory(season, 'Серия 1', 'FILEID1', 'video')
        wishlist.set_feedback(123, adult, 'liked')
        headers = self.headers()
        _, home = await self.get('/tma/api/home', headers)
        self.assertEqual([item['number'] for item in home['new']], [safe])
        self.assertEqual(home['liked'], [])
        _, card = await self.get(f'/tma/api/movie/{adult}', headers)
        self.assertEqual(card['groups'], [])
        code, _ = await self.post('/tma/api/watched', {'kind': 'e', 'id': episode, 'enabled': True}, headers)
        self.assertEqual(code, 403)
        self.assertEqual(progress.episode_marks(123, season), set())

    async def test_only_catalog_posters_are_served_and_cached(self):
        add_new_movie('Каталог', poster_image='poster-id')
        self.assertEqual((await self.get('/tma/media/non-catalog-id'))[0], 404)
        self.bot.get_file.assert_not_awaited()
        for _ in range(2):
            async with self.client.get(self.url + '/tma/media/poster-id') as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.content_type, 'image/jpeg')
                self.assertEqual(await response.read(), b'poster')
                self.assertIn('max-age=600', response.headers['Cache-Control'])
        self.bot.get_file.assert_awaited_once_with('poster-id')

    async def test_tma_redirect_and_disabled_routes(self):
        async with self.client.get(self.url + '/tma', allow_redirects=False) as response:
            self.assertEqual(response.status, 302)
            self.assertEqual(response.headers['Location'], '/tma/')
        from webpanel.server import create_app
        with patch.object(settings, 'TMA_ENABLED', False):
            paths = {route.resource.canonical for route in create_app(self.bot).router.routes()}
        self.assertNotIn('/tma/', paths)
        self.assertNotIn('/tma/api/home', paths)


    async def test_poster_uses_https_url_or_telegram_media(self):
        external = add_new_movie('Постер по ссылке', poster_image='https://image.tmdb.org/t/p/w500/demo.jpg')
        telegram = add_new_movie('Постер из Telegram', poster_image='telegram-poster')
        for number in (external, telegram):
            self._rate(number, '12+')
        _, catalog = await self.get('/tma/api/catalog', self.headers())
        self.assertEqual([item['poster'] for item in catalog['items']], [
            'https://image.tmdb.org/t/p/w500/demo.jpg', '/tma/media/telegram-poster',
        ])

    async def test_external_search_and_project_card_respect_age_gate(self):
        from database.age_access import confirm_adult
        existing = add_new_movie('Уже есть (2022)')
        self._rate(existing, '12+')
        found = {'tmdb_id': 9, 'title': 'Нет в боте', 'year': '2022',
                 'poster_url': 'https://image.tmdb.org/t/p/w500/demo.jpg', 'overview': 'Описание',
                 'credits': {'cast': [{'name': 'Павел Ёлкин', 'character': 'Следователь',
                                       'profile_path': '/actor-1.jpg'}]},
                 'tmdb_rating': 8.2}
        headers = self.headers()
        path = '/tma/api/external?q=demo'
        with patch('services.tmdb.TMDB_API_KEY', 'test'), \
             patch('services.tmdb.search', AsyncMock(side_effect=[
                 [found, {'tmdb_id': 10, 'title': 'Уже есть', 'year': '2022'}], []
             ])) as lookup, patch('services.tmdb.details', AsyncMock(return_value=found)), \
             patch('services.instant.enabled', return_value=True):
            self.assertEqual((await self.get(path, headers))[0], 403)
            lookup.assert_not_awaited()
            confirm_adult(123)
            code, result = await self.get(path, headers)
            self.assertEqual(code, 200)
            self.assertEqual([item['number'] for item in result['items']], ['external:movie:9'])
            code, card = await self.get('/tma/api/external/movie/9', headers)
            self.assertEqual(code, 200)
            self.assertEqual(card['description'], 'Описание')
            self.assertTrue(card['instant_available'])
            self.assertEqual(card['cast'][0]['name'], 'Павел Ёлкин')
            self.assertEqual(card['cast'][0]['photo_url'], 'https://image.tmdb.org/t/p/w185/actor-1.jpg')
            self.assertEqual(card['tmdb_rating'], 8.2)

    async def test_actor_search_combines_cached_cast_and_filmography_without_leaking_age_restricted_cards(self):
        from database.age_access import confirm_adult

        cached = add_new_movie('Сохранённая карточка')
        linked = add_new_movie('Город (2022)')
        adult = add_new_movie('Поздний сеанс (2018)')
        for number, age in ((cached, '12+'), (linked, '16+'), (adult, '18+')):
            self._rate(number, age)
        database.execute('UPDATE Movies SET rating_source_id=91 WHERE movie_number=?', (cached,))
        database.execute('INSERT INTO RatingCache VALUES (?,?,?)', ('id:91', json.dumps([{
            'id': 91,
            'persons': [
                {'name': 'Павел Ёлкин', 'enName': 'Pavel Yolkin', 'enProfession': 'actor',
                 'photo': 'https://st.kp.yandex.net/images/actor_iphone/iphone360_91.jpg'},
                {'name': 'Мария Иванова', 'enProfession': 'director'},
            ],
        }]), 'test'))
        filmography = {'cast': [
            {'id': 5, 'media_type': 'movie', 'title': 'Город', 'release_date': '2022-01-01'},
            {'id': 6, 'media_type': 'movie', 'title': 'Поздний сеанс', 'release_date': '2018-01-01'},
            {'id': 7, 'media_type': 'tv', 'name': 'Новый сериал', 'first_air_date': '2024-01-01'},
        ], 'crew': [{'id': 8, 'media_type': 'movie', 'title': 'Только режиссёр'}]}
        actor_search = '/tma/api/search?by=actor&q=' + quote('Елкин Пав')
        with patch('services.tmdb.TMDB_API_KEY', 'test'), patch(
            'services.project_cast._fetch', AsyncMock(side_effect=[
                {'results': [{'id': 4321, 'name': 'Павел Ёлкин'}]}, filmography,
            ]),
        ) as fetch:
            code, response = await self.get(actor_search, self.headers())
            self.assertEqual(code, 200)
            self.assertEqual([item['number'] for item in response['items']], [cached, linked])
            self.assertEqual(response['external_items'], [])
            self.assertEqual(fetch.await_args_list[1].args, ('person/4321/combined_credits',))
            code, cast = await self.get(f'/tma/api/movie/{cached}/cast', self.headers())
            self.assertEqual((code, [item['name'] for item in cast['cast']]), (200, ['Павел Ёлкин']))
            self.assertEqual(cast['cast'][0]['photo_url'], 'https://st.kp.yandex.net/images/actor_iphone/iphone360_91.jpg')
            self.assertEqual((await self.get(f'/tma/api/movie/{adult}/cast', self.headers()))[0], 403)
            confirm_adult(123)
            _, response = await self.get(actor_search, self.headers())
            self.assertEqual([item['number'] for item in response['items']], [cached, linked, adult])
            self.assertEqual([item['number'] for item in response['external_items']], ['external:series:7'])
            self.assertEqual(fetch.await_count, 2)

    async def test_catalogue_cast_disambiguates_series_by_year(self):
        number = add_new_movie('Северный берег (2022)', content_type='series')
        self._rate(number, '12+')
        with patch('services.tmdb.TMDB_API_KEY', 'test'), patch('services.tmdb.search', AsyncMock(return_value=[
            {'tmdb_id': 4, 'title': 'Северный берег', 'year': '2014'},
            {'tmdb_id': 9, 'title': 'Северный берег', 'year': '2022'},
        ])), patch('services.project_cast._fetch', AsyncMock(return_value={
            'cast': [{'name': 'Анна Орлова', 'roles': [{'character': 'Адвокат'}], 'profile_path': '/ann.jpg'},
                     {'name': 'Анна Петрова', 'profile_path': None},
                     {'name': 'Пётр Орлов', 'profile_path': '//unknown.example/photo.jpg'}],
        })) as fetch:
            code, response = await self.get(f'/tma/api/movie/{number}/cast', self.headers())
            self.assertEqual(code, 200)
            self.assertEqual(response['cast'][0]['role'], 'Адвокат')
            self.assertEqual([actor['photo_url'] for actor in response['cast']],
                             ['https://image.tmdb.org/t/p/w185/ann.jpg', None, None])
            fetch.assert_awaited_once_with('tv/9/aggregate_credits')

    async def test_cached_cast_adds_only_unambiguous_portraits_in_local_order(self):
        number = add_new_movie('Тихая бухта (2024)')
        self._rate(number, '12+')
        people = [
            {'name': 'Стас Котов', 'enName': 'Stan Kotov', 'description': 'Врач'},
            {'name': 'Анна Ёлкина'},
            {'name': 'Ли', 'enName': 'Lee'},
            {'name': 'Кира', 'photo': 'https://unrelated.example/photo.jpg'},
        ]
        body = json.dumps([{'persons': [dict(person, enProfession='actor') for person in people]}])
        database.execute('UPDATE Movies SET rating_source_id=92 WHERE movie_number=?', (number,))
        database.execute('INSERT INTO RatingCache VALUES (?,?,?)', ('id:92', body, 'test'))
        credits = {'cast': [
            {'name': 'АННА ЕЛКИНА', 'profile_path': '/ann.jpg'},
            {'name': 'Станислав Котов', 'original_name': 'Stan Kotov', 'profile_path': '/stan.jpg'},
            {'name': 'Ли А', 'original_name': 'Lee', 'profile_path': '/one.jpg'},
            {'name': 'Ли Б', 'original_name': 'Lee', 'profile_path': '/two.jpg'},
        ]}
        path = f'/tma/api/movie/{number}/cast'
        with patch('services.tmdb.TMDB_API_KEY', 'test'), patch('services.tmdb.search', AsyncMock(return_value=[
            {'tmdb_id': 314, 'title': 'Тихая бухта', 'year': '2024'},
        ])) as lookup, patch('services.project_cast._fetch', AsyncMock(return_value=credits)) as fetch:
            code, result = await self.get(path, self.headers())
            self.assertEqual(code, 200)
            self.assertEqual([p['name'] for p in result['cast']], [p['name'] for p in people])
            self.assertEqual(result['cast'][0]['role'], 'Врач')
            self.assertEqual([p['photo_url'] for p in result['cast']], [
                'https://image.tmdb.org/t/p/w185/stan.jpg', 'https://image.tmdb.org/t/p/w185/ann.jpg', None, None,
            ])
            self.assertEqual(await self.get(path, self.headers()), (200, result))
            lookup.assert_awaited_once()
            fetch.assert_awaited_once_with('movie/314/credits')

    async def test_local_cast_survives_missing_key_and_portrait_timeout(self):
        from services import project_cast
        body = json.dumps([{'persons': [{'name': 'Алексей', 'enProfession': 'actor'}]}])
        with patch('services.project_cast.for_catalog', AsyncMock(side_effect=TimeoutError)) as remote:
            with patch('services.tmdb.TMDB_API_KEY', ''):
                cached = await project_cast.catalog_cast(body, 'Кино', 'movie')
                self.assertEqual(cached[0]['name'], 'Алексей')
                self.assertIsNone(cached[0]['photo_url'])
                remote.assert_not_awaited()
            with patch('services.tmdb.TMDB_API_KEY', 'test'):
                self.assertEqual(await project_cast.catalog_cast(body, 'Кино', 'movie'), cached)
                remote.assert_awaited_once()

    async def test_rating_replaces_the_viewers_score_and_preserves_other_votes(self):
        number = self._ensure_movie()
        self._rate(number, '12+')
        path = '/tma/api/rating'
        self.assertEqual((await self.post(path, {'number': number, 'score': 8}))[0], 401)
        for score in (0, 11, True, 4.5):
            self.assertEqual((await self.post(path, {'number': number, 'score': score}, self.headers()))[0], 400)
        for user, score in ((123, 8), (456, 6), (123, 10)):
            code, _ = await self.post(path, {'number': number, 'score': score}, self.headers(user))
            self.assertEqual(code, 200)
        _, card = await self.get(f'/tma/api/movie/{number}', self.headers(456))
        self.assertEqual(card['rating'], {'mine': 6, 'average': 8, 'count': 2})
        _, value = await self.post(path, {'number': number, 'score': None}, self.headers(123))
        self.assertEqual(value['rating'], {'mine': None, 'average': 6, 'count': 1})
        self._rate(number, '18+')
        self.assertEqual((await self.post(path, {'number': number, 'score': 8}, self.headers()))[0], 403)
        _, locked = await self.get(f'/tma/api/movie/{number}', self.headers(456))
        self.assertIsNone(locked['rating'])


    async def test_admin_requires_signed_identity_and_creator_requires_config_owner(self):
        from database import administrators, people

        people.add_user(222)
        people.add_user(123)
        people.add_user(333)
        self.assertEqual(people.project_code(123), 'KT_00002')
        self.assertEqual((await self.get('/tma/api/admin'))[0], 401)
        with patch('database.administrators.owners', return_value={222}):
            self.assertEqual((await self.get('/tma/api/admin', self.headers(123)))[0], 403)
        with patch('database.administrators.owners', return_value={123, 222}):
            administrators.change(123, 333, add=True)
            _, ordinary = await self.get('/tma/api/home', self.headers(333))
            self.assertEqual(ordinary['admin_role'], 'admin')
            self.assertEqual((await self.get('/tma/api/admin/settings', self.headers(222)))[0], 403)
            self.assertEqual((await self.get('/tma/api/admin/settings', self.headers(333)))[0], 403)
            code, creator = await self.get('/tma/api/admin', self.headers(123))
            self.assertEqual((code, creator['role']), (200, 'creator'))
            code, _ = await self.post('/tma/api/admin/settings', {
                'instant_mode': 'pilot', 'automatic': True, 'publication_age': '',
            }, self.headers(123))
            self.assertEqual(code, 400)
            code, result = await self.post('/tma/api/admin/settings', {
                'instant_mode': 'pilot', 'automatic': False, 'publication_age': '',
            }, self.headers(123))
            self.assertEqual((code, result['instant_mode']), (200, 'pilot'))
            code, batch = await self.post('/tma/api/admin/batches', {
                'title': 'Тестовый сериал', 'content_type': 'series', 'year': '2022',
            }, self.headers(333))
            self.assertEqual((code, batch['status']), (201, 'queued'))
            path = '/tma/api/admin/batches/' + batch['id']
            self.assertEqual((await self.get(path, self.headers(222)))[0], 404)
            self.assertEqual((await self.get(path, self.headers(123)))[0], 200)
            code, _ = await self.post('/tma/api/admin/administrators',
                                      {'code': 'KT_00003', 'add': False}, self.headers(123))
            self.assertEqual(code, 200)
            self.assertEqual((await self.get(path, self.headers(333)))[0], 403)

    async def test_catalogue_bulk_series_requires_admin_and_uses_selected_card(self):
        from database import instant_settings, provider_batches

        number = add_new_movie('Ричер (2022)', content_type='series')
        wrong_kind = add_new_movie('Фильм (2022)')
        path = '/tma/api/admin/batches'
        with patch('database.administrators.owners', return_value={123}):
            instant_settings.set_mode('pilot', 123)
            self.assertEqual((await self.post(path, {'catalog_number': number}))[0], 401)
            self.assertEqual((await self.post(path, {'catalog_number': number}, self.headers(456)))[0], 403)
            self.assertEqual((await self.post(path, {'catalog_number': wrong_kind}, self.headers()))[0], 404)
            self.assertEqual((await self.post(path, {'catalog_number': number, 'year': '2001'}, self.headers()))[0], 400)
            code, batch = await self.post(path, {
                'catalog_number': number, 'content_type': 'movie', 'title': 'Другое название', 'season': 1, 'episode': 2,
            }, self.headers())
            self.assertEqual((code, batch['status'], batch['title'], batch['year'], batch['content_type']),
                             (201, 'queued', 'Ричер', '2022', 'series'))
            claimed = provider_batches.claim('worker', 123)
            self.assertEqual(claimed['payload'],
                             {'title': 'Ричер', 'year': '2022', 'content_type': 'series', 'query': 'Ричер'})

    async def test_external_bulk_series_is_resolved_on_server(self):
        from database import instant_settings, provider_batches

        path = '/tma/api/admin/batches'
        lookup = AsyncMock(return_value={'title': 'Сериал из TMDB', 'year': '2024', 'overview': 'Описание'})
        with patch('database.administrators.owners', return_value={123}), patch('services.tmdb.details', lookup):
            instant_settings.set_mode('pilot', 123)
            self.assertEqual((await self.post(path, {'tmdb_id': 9}, self.headers(456)))[0], 403)
            lookup.assert_not_awaited()
            code, batch = await self.post(path, {'tmdb_id': 9, 'title': 'Чужое название', 'year': '2000'},
                                          self.headers())
            self.assertEqual((code, batch['title'], batch['year']), (201, 'Сериал из TMDB', '2024'))
            lookup.assert_awaited_once_with(9, 'series')
            self.assertEqual(provider_batches.get(batch['id'], 123)['payload']['metadata']['description'], 'Описание')


class WelcomeTmaButtonTests(unittest.TestCase):
    def test_button_appears_when_enabled(self):
        from services.welcome import send_welcome

        async def scenario():
            bot = Obj(send_message=AsyncMock(return_value=Obj()), send_photo=AsyncMock())
            with patch.object(settings, 'TMA_ENABLED', True), patch.object(settings, 'WEB_ENABLED', True), \
                 patch.object(settings, 'WEB_PUBLIC_URL', 'https://kino.example.com'):
                await send_welcome(bot, 123)
            markup = bot.send_message.call_args.kwargs['reply_markup']
            buttons = [button for row in markup.inline_keyboard for button in row]
            self.assertTrue(any(getattr(button, 'web_app', None) for button in buttons))
            self.assertFalse(any((button.callback_data or '').startswith('vf:') for button in buttons))
            self.assertIn('catalog:all', [button.callback_data for button in buttons])

        database.open(':memory:')
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()
        try:
            asyncio.run(scenario())
        finally:
            database.close()
