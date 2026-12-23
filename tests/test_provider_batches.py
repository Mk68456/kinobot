import contextlib
import io
import unittest
from types import SimpleNamespace as Obj

from database.connection import database
from database.migrations import migrate
from database import provider_batches as batches, instant_jobs
from services import provider_catalog as catalog
from tools.yougen_worker import manifest
from webpanel import imports, repository


def payload(**changes):
    return {'title': 'Ричер', 'query': 'Ричер', 'year': '2022', 'content_type': 'series', **changes}


def variant(**changes):
    return {**payload(), 'season': 1, 'episode': 1, 'voice': 'LostFilm', 'quality': '480p', **changes}


class ProviderBatchTests(unittest.TestCase):
    def setUp(self):
        database.open(':memory:')
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()

    def tearDown(self):
        database.close()

    def ready(self, p, source=1):
        spec = manifest(p, {'message_id': source, 'size': 100_000_000})
        draft, _ = catalog.prepare(99, spec, 'test-provider-instance', p)
        asset = draft['body']['items'][0]['asset_id']
        imports.receive(99, Obj(caption='KTFILE:' + asset, document=None, video=Obj(file_size=100_000_000,
                        file_id='file-' + str(source)), chat=Obj(id=99), message_id=source))
        return draft

    def test_voice_filter_is_stored_and_enforced_in_plan(self):
        batch = batches.create(99, payload(voice='Кубик в Кубе'))
        self.assertEqual(batch['payload']['voice'], 'Кубик в Кубе')
        with self.assertRaises(ValueError):
            batches.create(99, payload(voice='A/B:недопустимо'))
        with self.assertRaises(ValueError):
            batches.create(99, payload(voice='  '))
        # plan() требует аренду агента; здесь проверяется нормализация сравнения озвучек,
        # которой plan() отбраковывает чужие студии.
        from tools.provider_identity import same_voice
        self.assertTrue(same_voice('Кубик в Кубе | Kubik³', 'Кубик в Кубе'))
        self.assertTrue(same_voice('КУБИК В КУБЕ', 'Кубик в Кубе | Kubik³'))
        self.assertFalse(same_voice('LostFilm', 'Кубик в Кубе'))

    def test_publication_merges_seasons_episodes_voices_and_qualities(self):
        catalog.set_policy(True, '18+')
        numbers = []
        for n, changes in enumerate(({}, {'quality': '720p'}, {'voice': 'TVShows'}, {'episode': 2}, {'season': 2}), 1):
            draft = self.ready(variant(**changes), n)
            numbers.append(catalog.publish(draft['id'], 99, automatic=True))
        self.assertEqual(len(set(numbers)), 1)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 1)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM MovieCategories').fetchone()[0], 2)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM MovieSubcategories').fetchone()[0], 3)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM EpisodeVariants').fetchone()[0], 5)
        self.assertEqual(database.execute('SELECT movie_title FROM Movies').fetchone()[0], 'Ричер (2022)')

    def test_review_default_and_same_variant_reuses_asset(self):
        first = self.ready(variant())
        again, _ = catalog.prepare(99, manifest(variant(), {'message_id': 2, 'size': 100_000_000}),
                                   'test-provider-instance', variant())
        self.assertEqual(first['id'], again['id'])
        self.assertIsNone(catalog.publish(first['id'], 99, automatic=True))
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 0)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM WebAssets').fetchone()[0], 1)

    def test_movie_quality_folders_and_remakes_stay_separate(self):
        catalog.set_policy(True, '16+')
        for n, (year, quality) in enumerate((('2012', '480p'), ('2012', '720p'), ('2022', '480p')), 1):
            p = variant(content_type='movie', season=0, episode=0, title='Фильм', query='Фильм', year=year,
                        voice='Перевод', quality=quality)
            current = self.ready(p, n)
            catalog.publish(current['id'], 99, automatic=True)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 2)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM MovieSubcategories').fetchone()[0], 3)

    def test_existing_movie_quality_first_layout_is_retained(self):
        from database.movies import add_new_movie
        from database.categories import add_movie_category, add_movie_subcategory
        number = add_new_movie('Фильм (2012)', content_type='movie')
        folder = add_movie_category(number, '480p')
        add_movie_subcategory(folder, 'Перевод', 'legacy-file', 'video')
        p = variant(content_type='movie', title='Фильм', query='Фильм', year='2012',
                    season=0, episode=0, voice='Перевод', quality='720p')
        current = self.ready(p)
        self.assertEqual(current['body']['items'][0]['category'], '720p')
        self.assertEqual(current['body']['items'][0]['name'], 'Перевод')
        catalog.set_policy(True, '18+')
        self.assertEqual(catalog.publish(current['id'], 99, automatic=True), number)
        folders = {r[0] for r in database.execute('SELECT name FROM MovieCategories WHERE movie_number=?', (number,))}
        self.assertEqual(folders, {'480p', '720p'})
        self.assertTrue(catalog.variant_exists({**p, 'quality': '480p'}))

    def test_plan_lease_pause_resume_cancel_and_no_duplicate_completion(self):
        batch = batches.create(99, payload())
        with self.assertRaises(ValueError):
            batches.control(batch['id'], 123, 'start')
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent')
        with self.assertRaises(ValueError):
            batches.plan(batch['id'], 'other-agent', claim['lease'], [variant()])
        batches.plan(batch['id'], 'agent', claim['lease'], [variant(), variant(), variant(quality='720p')])
        batches.plan(batch['id'], 'agent', claim['lease'], [variant()])
        self.assertEqual(batches.get(batch['id'])['counts'], {'queued': 2})
        batches.control(batch['id'], 99, 'pause')
        self.assertIsNone(instant_jobs.claim('worker'))
        batches.control(batch['id'], 99, 'resume')
        self.assertIsNotNone(instant_jobs.claim('worker'))
        batches.control(batch['id'], 99, 'cancel')
        self.assertEqual(batches.get(batch['id'])['counts']['cancelled'], 1)

    def test_preview_queues_only_selected_voice_quality_pair(self):
        batch = batches.create(99, payload(select_variants=True))
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent', 99)
        self.assertNotIn('select_variants', claim['payload'])
        items = [variant(), variant(season=2, episode=2), variant(quality='720p'), variant(voice='Другой перевод')]
        discovered = batches.plan(batch['id'], 'agent', claim['lease'], items)
        self.assertEqual(discovered['status'], 'selecting')
        self.assertEqual(discovered['counts'], {})
        self.assertIsNone(instant_jobs.claim('worker', 99))
        self.assertIn({'voice': 'LostFilm', 'quality': '480p', 'count': 2, 'episodes': ['1:1', '2:2']},
                      batches.variant_choices(discovered))
        with self.assertRaises(ValueError):
            batches.confirm_selection(batch['id'], 99, [{'voice': 'Другой перевод', 'quality': '720p'}])
        with self.assertRaises(ValueError):
            batches.confirm_selection(batch['id'], 100, [{'voice': 'LostFilm', 'quality': '480p'}])
        queued = batches.confirm_selection(batch['id'], 99, [{'voice': 'LostFilm', 'quality': '480p'}])
        self.assertEqual(queued['counts'], {'queued': 2})
        again = batches.plan(batch['id'], 'agent', claim['lease'], items)
        self.assertEqual(again['counts'], {'queued': 2})
        import json
        jobs = [json.loads(row[0]) for row in database.execute('SELECT payload FROM InstantJobs')]
        self.assertEqual({(item['voice'], item['quality'], item['season'], item['episode']) for item in jobs},
                         {('LostFilm', '480p', 1, 1), ('LostFilm', '480p', 2, 2)})

    def test_batch_fills_selected_legacy_card_without_changing_worker_format(self):
        from database.categories import add_movie_category
        from database.episode_variants import add_series_file
        from database.movies import add_new_movie

        number = add_new_movie('Ричер', content_type='series')
        category = add_movie_category(number, 'Сезон 1', 1)
        add_series_file(category, {'name': 'Серия 1', 'quality': '480p', 'voice': 'LostFilm'},
                        {'file_id': 'already-in-catalog', 'file_type': 'video'})
        batch = batches.create(99, payload(select_variants=True, catalog_number=number))
        batches.control(batch['id'], 99, 'start')
        claimed = batches.claim('agent', 99)
        self.assertEqual(claimed['payload'], payload())
        batches.plan(batch['id'], 'agent', claimed['lease'], [variant(), variant(season=2)])
        result = batches.confirm_selection(batch['id'], 99, [{'voice': 'LostFilm', 'quality': '480p'}])
        self.assertEqual((result['counts'], result['skipped']), ({'queued': 1}, 1))
        job = instant_jobs.claim('agent', 99)
        self.assertEqual(job['payload'], variant(season=2))
        internal = instant_jobs.get(job['id'])['payload']
        self.assertEqual(internal['catalog_number'], number)
        self.assertIsNone(database.execute('SELECT movie_number FROM ProviderTitles').fetchone())
        draft = self.ready(internal)
        self.assertEqual(catalog.publish(draft['id'], 99), number)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 1)
        self.assertEqual(database.execute(
            'SELECT season_number FROM MovieCategories WHERE movie_number=? ORDER BY season_number', (number,),
        ).fetchall(), [(1,), (2,)])

    def test_other_admin_cannot_claim_batch_or_its_files(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        self.assertIsNone(batches.claim('other-agent', 100))
        claim = batches.claim('agent', 99)
        batches.plan(batch['id'], 'agent', claim['lease'], [variant()])
        self.assertIsNone(instant_jobs.claim('other-agent', 100))
        self.assertIsNotNone(instant_jobs.claim('agent', 99))

    def test_authenticated_plan_accepts_new_studio_without_server_enum(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent', 99)
        result = batches.plan(batch['id'], 'agent', claim['lease'], [variant(voice='Новая студия перевода')])
        self.assertEqual(result['counts'], {'queued': 1})

    def test_voice_path_injection_is_rejected(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent', 99)
        for voice in ('../folder', 'studio\\folder', 'studio\ncommand', '', 'a'*81):
            with self.assertRaises(ValueError):
                batches.plan(batch['id'], 'agent', claim['lease'], [variant(voice=voice)])
        self.assertEqual(batches.get(batch['id'])['counts'], {})

    def test_explicit_discovery_retry_clears_previous_failure_reason(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent', 99)
        batches.plan(batch['id'], 'agent', claim['lease'], None, error='Previous title failure')
        retried = batches.control(batch['id'], 99, 'retry')
        self.assertEqual(retried['status'], 'queued')
        self.assertIsNone(retried['error'])

    def test_ambiguous_plan_rolls_back_and_keeps_project(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent')
        with self.assertRaises(ValueError):
            batches.plan(batch['id'], 'agent', claim['lease'], [variant(), variant(year='1990')])
        self.assertEqual(database.execute('SELECT COUNT(*) FROM InstantJobs').fetchone()[0], 0)
        self.assertEqual(batches.get(batch['id'])['status'], 'discovering')

    def test_missing_age_keeps_new_card_in_review(self):
        catalog.set_policy(True)
        current = self.ready(variant())
        with self.assertRaises(ValueError):
            catalog.publish(current['id'], 99, automatic=True)
        self.assertEqual(repository.draft(current['id'], 99)['status'], 'draft')

    def test_card_metadata_is_preserved_and_legacy_link_rejects_other_year(self):
        p = variant(metadata={'description': 'Описание карточки', 'poster_url': 'https://example.org/poster.jpg'})
        current = self.ready(p)
        self.assertEqual(current['body']['description'], 'Описание карточки')
        self.assertEqual(current['body']['poster_url'], 'https://example.org/poster.jpg')
        catalog.set_policy(True, '18+')
        number = catalog.publish(current['id'], 99, automatic=True)
        with self.assertRaises(ValueError):
            catalog.link(number, payload(year='2020'))

    def test_legacy_binding_preserves_episode_name_and_skips_existing_variant(self):
        from database.movies import add_new_movie
        from database.categories import add_movie_category, add_movie_subcategory
        from database.episode_variants import add_series_file
        number = add_new_movie('Ричер', content_type='series')
        with self.assertRaises(ValueError):
            catalog.title_number(variant())
        catalog.link(number, payload())
        season = add_movie_category(number, 'Мой первый сезон', 1)
        add_movie_subcategory(season, 'Серия 1 — Начало', 'legacy-file', 'video')
        current = self.ready(variant(), 15)
        self.assertEqual(current['body']['items'][0]['name'], 'Серия 1 — Начало')
        catalog.set_policy(True, '18+')
        catalog.publish(current['id'], 99, automatic=True)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM MovieSubcategories').fetchone()[0], 1)
        self.assertTrue(catalog.variant_exists(variant()))
        add_series_file(season, {'name': 'Серия 2', 'quality': '720p', 'voice': 'TVShows'},
                        {'file_id': 'other-file', 'file_type': 'video'})
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claim = batches.claim('agent')
        result = batches.plan(batch['id'], 'agent', claim['lease'], [variant(episode=2, quality='720p', voice='TVShows')])
        self.assertEqual(result['skipped'], 1)
        self.assertEqual(result['status'], 'complete')

    def test_manual_publication_of_prepared_variants_relinks_to_one_card(self):
        first = self.ready(variant(), 1)
        second = self.ready(variant(quality='720p'), 2)
        for current in (first, second):
            repository.save_draft(99, {**current['body'], 'age_rating': '18+'}, current['id'])
        first_number = repository.publish(first['id'], 99)
        self.assertEqual(repository.publish(second['id'], 99), first_number)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 1)

    def test_upgrade_adopts_confirmed_receipts_without_new_media_or_publication(self):
        current = self.ready(variant())
        instant_jobs.claim('test')
        job = instant_jobs.create(99, variant(), None)
        instant_jobs.update(job['id'], status='sent', draft_id=current['id'],
                            asset_id=current['body']['items'][0]['asset_id'], file_id='file-1')
        for name in ('ProviderBatchItems', 'ProviderBatches', 'ProviderFiles', 'ProviderTitles', 'ProviderPolicy'):
            database.execute('DROP TABLE ' + name)
        database.execute('PRAGMA user_version=25')
        database.commit()
        migrate()
        self.assertEqual(database.execute('SELECT COUNT(*) FROM ProviderFiles').fetchone()[0], 1)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM WebAssets').fetchone()[0], 1)
        self.assertEqual(database.execute('SELECT COUNT(*) FROM Movies').fetchone()[0], 0)

    def test_discovery_heartbeat_stops_after_pause_and_resumes_explicitly(self):
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claimed = batches.claim('agent')
        self.assertTrue(batches.heartbeat(batch['id'], 'agent', claimed['lease']))
        batches.control(batch['id'], 99, 'pause')
        self.assertFalse(batches.heartbeat(batch['id'], 'agent', claimed['lease']))
        batches.control(batch['id'], 99, 'resume')
        self.assertEqual(batches.get(batch['id'])['status'], 'queued')

    def test_user_requests_take_priority_and_confirmed_bulk_receipt_recovers(self):
        from services.instant import recover
        batch = batches.create(99, payload())
        batches.control(batch['id'], 99, 'start')
        claimed = batches.claim('agent')
        batches.plan(batch['id'], 'agent', claimed['lease'], [variant()])
        instant_jobs.claim('heartbeat')
        database.execute("UPDATE InstantJobs SET status='queued',owner=NULL WHERE user_id=99")
        database.commit()
        user = instant_jobs.create(123, variant(episode=3), None)
        self.assertEqual(instant_jobs.claim('agent')['id'], user['id'])
        database.execute("UPDATE InstantJobs SET status='ready' WHERE user_id=99")
        database.commit()
        recover()
        self.assertEqual(batches.get(batch['id'])['counts']['queued'], 1)
