import contextlib
import io
import unittest

from database.connection import database
from database.migrations import migrate, _movies_unique_key
from database.categories import add_movie_category, add_movie_subcategory
from database.movies import add_new_movie, delete_movie_by_numb
from database import viewer_feed, wishlist


def migrate_quiet():
    with contextlib.redirect_stdout(io.StringIO()):
        migrate()


class WishlistTests(unittest.TestCase):
    def setUp(self):
        database.open(":memory:")
        migrate_quiet()
        self.movie = add_new_movie("Дюна")
        self.other = add_new_movie("Оппенгеймер")

    def tearDown(self):
        database.close()

    def test_add_is_idempotent_and_remove_reverts(self):
        self.assertTrue(wishlist.add(1, self.movie))
        self.assertFalse(wishlist.add(1, self.movie))
        self.assertTrue(wishlist.has(1, self.movie))
        self.assertFalse(wishlist.has(2, self.movie))
        self.assertTrue(wishlist.remove(1, self.movie))
        self.assertFalse(wishlist.remove(1, self.movie))
        self.assertEqual(wishlist.movie_ids(1), [])

    def test_movie_ids_are_ordered_fresh_first(self):
        wishlist.add(1, self.movie)
        wishlist.add(1, self.other)
        self.assertEqual(wishlist.movie_ids(1)[0], self.other)
        self.assertEqual(wishlist.movie_ids(1, limit=1), [self.other])

    def test_delete_movie_clears_wishlist_and_feedback(self):
        wishlist.add(1, self.movie)
        wishlist.set_feedback(1, self.movie, "disliked")
        delete_movie_by_numb(self.movie)
        self.assertEqual(wishlist.movie_ids(1), [])
        self.assertEqual(wishlist.disliked_ids(1), set())
        self.assertEqual(wishlist.feedback_summary(self.movie), 0)


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        database.open(":memory:")
        migrate_quiet()
        self.movie = add_new_movie("Прибытие")

    def tearDown(self):
        database.close()

    def test_dislike_and_clear(self):
        self.assertIsNone(wishlist.feedback_state(1, self.movie))
        self.assertEqual(wishlist.set_feedback(1, self.movie, "disliked"), "disliked")
        self.assertEqual(wishlist.feedback_state(1, self.movie), "disliked")
        self.assertEqual(wishlist.feedback_summary(self.movie), 1)
        self.assertEqual(wishlist.disliked_ids(1), {self.movie})
        wishlist.set_feedback(1, self.movie, None)
        self.assertIsNone(wishlist.feedback_state(1, self.movie))
        self.assertEqual(wishlist.disliked_ids(1), set())

    def test_state_replacement_is_idempotent(self):
        wishlist.set_feedback(1, self.movie, "disliked")
        wishlist.set_feedback(1, self.movie, "disliked")
        self.assertEqual(wishlist.feedback_summary(self.movie), 1)
        #liked вытесняет disliked: одна реакция на карточку
        self.assertEqual(wishlist.set_feedback(1, self.movie, "liked"), "liked")
        self.assertEqual(wishlist.feedback_state(1, self.movie), "liked")
        self.assertEqual(wishlist.disliked_ids(1), set())
        self.assertEqual(wishlist.liked_ids(1), {self.movie})
        self.assertEqual(wishlist.reaction_counts(1), {"liked": 1, "disliked": 0})
        self.assertEqual(wishlist.feedback_summary(self.movie, "liked"), 1)
        self.assertEqual(wishlist.feedback_summary(self.movie, "disliked"), 0)
        with self.assertRaises(ValueError):
            wishlist.set_feedback(1, self.movie, "maybe")

    def test_feedback_is_personal(self):
        wishlist.set_feedback(1, self.movie, "disliked")
        self.assertEqual(wishlist.feedback_summary(self.movie), 1)
        self.assertEqual(wishlist.disliked_ids(2), set())


class FeedTests(unittest.TestCase):
    def setUp(self):
        database.open(":memory:")
        migrate_quiet()
        self.series = add_new_movie("Топ Гир", content_type="series")
        self.film = add_new_movie("Интерстеллар")
        database.execute("UPDATE Movies SET age_rating='12+'")
        self.season = add_movie_category(self.series, "Сезон 1", 1)
        self.episodes = [
            add_movie_subcategory(self.season, f"Серия {i + 1}", f"file{i}", "document")
            for i in range(4)
        ]

    def tearDown(self):
        database.close()

    def test_continue_watching_shows_partial_seasons_only(self):
        viewer_feed  # noqa
        progress = __import__("database.progress", fromlist=["progress"])
        progress.set_watched(7, "e", self.episodes[0], True)
        rows = viewer_feed.continue_watching(7)
        self.assertEqual([r[0] for r in rows], [self.series])
        progress.set_watched(7, "s", self.season, True)
        self.assertEqual(viewer_feed.continue_watching(7), [])
        self.assertEqual(viewer_feed.continue_watching(8), [])

    def test_new_releases_desc(self):
        newest = add_new_movie("Свежее кино")
        rows = viewer_feed.new_releases(limit=10)
        self.assertEqual(rows[0][0], newest)
        numbers = [r[0] for r in rows]
        self.assertEqual(numbers, sorted(numbers, reverse=True))

    def test_popular_orders_by_watch_count(self):
        from database.stats import log_watch
        for _ in range(3):
            log_watch(11, self.film, "Интерстеллар")
        log_watch(12, self.series, "Топ Гир")
        rows = viewer_feed.popular(limit=2)
        self.assertEqual(rows[0][0], self.film)

    def test_recent_returns_opened_cards(self):
        from database.stats import log_watch
        log_watch(21, self.film, "Интерстеллар")
        self.assertEqual([r[0] for r in viewer_feed.recent(21)], [self.film])
        self.assertEqual(viewer_feed.recent(22), [])

    def test_personal_interleaves_and_deduplicates(self):
        progress = __import__("database.progress", fromlist=["progress"])
        progress.set_watched(31, "e", self.episodes[0], True)
        wishlist.add(31, self.film)
        rows = viewer_feed.personal(31, limit=12)
        numbers = [r[0] for r in rows]
        self.assertIn(self.series, numbers)
        self.assertIn(self.film, numbers)
        self.assertEqual(len(numbers), len(set(numbers)))


if __name__ == "__main__":
    unittest.main()

class LegacySchemaTests(unittest.TestCase):
    """В существующих базах таблица Movies создана без PRIMARY KEY. Внешние ключи на
    movie_number (ProviderTitles) в такой схеме нерабочи, и без уникального индекса
    ломается даже добавление карточек. Миграция чинит индекс, если данные позволяют."""

    def setUp(self):
        database.open(":memory:")
        migrate_quiet()
        # пересоздаём Movies в боевой форме: колонки есть, PRIMARY KEY и UNIQUE нет
        columns = ", ".join(f'"{row[1]}"' for row in database.execute("PRAGMA table_info(Movies)"))
        database.execute("PRAGMA foreign_keys=OFF")
        database.execute(f"CREATE TABLE MoviesLegacy AS SELECT {columns} FROM Movies")
        database.execute("DROP TABLE Movies")
        database.execute(f"CREATE TABLE Movies ({columns})")
        database.execute(f"INSERT INTO Movies SELECT {columns} FROM MoviesLegacy")
        database.execute("DROP TABLE MoviesLegacy")
        database.execute("CREATE INDEX idx_Movies_movie_number ON Movies(movie_number)")
        self.movie = add_new_movie("Дюна: Часть вторая")
        database.execute("PRAGMA foreign_keys=ON")

    def tearDown(self):
        database.close()

    def unique_indexes(self):
        return [row for row in database.execute("PRAGMA index_list(Movies)").fetchall() if row[2]]

    def test_migration_repairs_index_without_touching_data(self):
        before = database.execute("SELECT COUNT(*) FROM Movies").fetchone()[0]
        _movies_unique_key()
        self.assertTrue(self.unique_indexes())
        self.assertEqual(database.execute("SELECT COUNT(*) FROM Movies").fetchone()[0], before)
        self.assertEqual(
            [info[2] for info in database.execute("PRAGMA index_info('idx_Movies_movie_number')").fetchall()],
            ["movie_number"])
        wishlist.add(1, self.movie)
        wishlist.set_feedback(1, self.movie, "disliked")
        self.assertEqual(wishlist.movie_ids(1), [self.movie])
        self.assertEqual(wishlist.disliked_ids(1), {self.movie})

    def test_viewer_tables_are_declared_without_foreign_keys(self):
        for _, sql in database.execute(
            "SELECT name, sql FROM sqlite_master"
            " WHERE type='table' AND name IN ('WishList','MovieFeedback')"
        ).fetchall():
            self.assertNotIn("REFERENCES", sql)

    def test_duplicates_are_reported_but_do_not_crash_migration(self):
        database.execute("PRAGMA foreign_keys=OFF")
        database.execute("INSERT INTO Movies(movie_title,movie_number) VALUES ('Дубль',?)", (self.movie,))
        database.execute("PRAGMA foreign_keys=ON")
        _movies_unique_key()
        self.assertEqual(self.unique_indexes(), [])