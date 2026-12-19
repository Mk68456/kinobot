import contextlib
import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from database.connection import database
from database.migrations import migrate, MIGRATIONS, _users_unique_key
from database import roles
from database.people import add_user
from database.movies import add_new_movie, delete_movie_by_numb
from database.categories import add_movie_category, add_movie_subcategory
from database.torrents import add_movie_torrent
from database.movie_queries import get_movies_page
from services.catalog import save_movie_draft


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        database.open(":memory:")
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()

    def tearDown(self):
        database.close()

    def test_empty_database_and_repeat_migration(self):
        migrate()
        names = {r[0] for r in database.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertTrue(
            {
                "Users",
                "Movies",
                "channels_info",
                "Roles",
                "UserRoles",
                "BroadcastJobs",
                "MovieCategories",
                "MovieTorrents",
            }
            <= names
        )
        self.assertEqual(database.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))

    def test_upgrade_legacy_database_keeps_data_and_backs_up(self):
        database.close()
        with tempfile.TemporaryDirectory() as folder:
            database.open(Path(folder) / "legacy.sqlite")
            database.execute("CREATE TABLE Users(id INTEGER)")
            database.execute("CREATE TABLE Movies(movie_title INTEGER,movie_number INTEGER)")
            database.execute("CREATE TABLE channels_info(title TEXT,link TEXT,cod INTEGER)")
            database.execute("INSERT INTO Users VALUES (123)")
            database.execute("INSERT INTO Movies VALUES ('Старый фильм',42)")
            database.commit()
            backup_dir = Path(folder) / "backups"
            with contextlib.redirect_stdout(io.StringIO()):
                migrate(backup_dir)
            self.assertEqual(database.execute("SELECT id,is_active FROM Users").fetchone(), (123, 1))
            self.assertIn(
                ["id"],
                [[info[2] for info in database.execute("PRAGMA index_info('%s')" % row[1]).fetchall()]
                 for row in database.execute("PRAGMA index_list(Users)").fetchall() if row[2]],
                "миграция legacy-базы должна починить уникальность Users.id",
            )
            with self.assertRaises(sqlite3.IntegrityError):
                database.execute("INSERT INTO Users(id) VALUES (123)")
            self.assertEqual(add_new_movie("Новый"), 43)
            backups = list(backup_dir.glob("*.sqlite"))
            self.assertEqual(len(backups), 1)
            with contextlib.closing(sqlite3.connect(backups[0])) as original:
                self.assertEqual(original.execute("SELECT * FROM Movies").fetchone(), ("Старый фильм", 42))
            database.close()

    def test_role_lifecycle_immediately_changes_access(self):
        add_user(123)
        role = roles.save_role("VIP")
        roles.assign_role(123, role)
        self.assertFalse(roles.bypasses_subscription(123))
        roles.set_bypass(role, True)
        self.assertTrue(roles.bypasses_subscription(123))
        roles.save_role("Премиум", role)
        self.assertEqual(roles.user_role(123)[1], "Премиум")
        roles.assign_role(123, None)
        self.assertFalse(roles.bypasses_subscription(123))
        roles.assign_role(123, role)
        roles.delete_role(role)
        self.assertIsNone(roles.user_role(123))
        self.assertFalse(roles.bypasses_subscription(123))

    def test_role_validation_and_foreign_key(self):
        role = roles.save_role("VIP")
        with self.assertRaises(sqlite3.IntegrityError):
            roles.save_role("VIP")
        with self.assertRaises(ValueError):
            roles.save_role(" ")
        with self.assertRaises(ValueError):
            roles.assign_role(999, role)
        add_user(123)
        with self.assertRaises(ValueError):
            roles.assign_role(123, 999)

    def test_movie_delete_is_complete_and_code_not_reused(self):
        movie = add_new_movie("Фильм")
        category = add_movie_category(movie, "Озвучка")
        add_movie_subcategory(category, "1080p", "fake", "document")
        add_movie_torrent(movie, "torrent", "fake")
        delete_movie_by_numb(movie)
        for table in ("Movies", "MovieCategories", "MovieSubcategories", "MovieTorrents"):
            self.assertEqual(database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        self.assertGreater(add_new_movie("Другой"), movie)

    def test_movie_delete_rolls_back_all_children_on_failure(self):
        movie = add_new_movie("Фильм")
        category = add_movie_category(movie, "Озвучка")
        add_movie_subcategory(category, "1080p", "fake", "document")
        add_movie_torrent(movie, "torrent", "fake")
        database.execute(
            "CREATE TRIGGER reject_delete BEFORE DELETE ON Movies BEGIN SELECT RAISE(ABORT,'test'); END"
        )
        database.commit()
        with self.assertRaises(sqlite3.IntegrityError):
            delete_movie_by_numb(movie)
        for table in ("Movies", "MovieCategories", "MovieSubcategories", "MovieTorrents"):
            self.assertEqual(database.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 1)

    def test_movie_draft_is_atomic(self):
        draft = {
            "movie_title": "Фильм",
            "categories": [
                {
                    "name": "Сезон 1",
                    "subcategories": [{"name": "Серия 1", "file_id": "fake", "file_type": "video"}],
                }
            ],
        }
        with patch("services.catalog.add_movie_subcategory", side_effect=RuntimeError("test")):
            with self.assertRaises(RuntimeError):
                save_movie_draft(draft)
        self.assertEqual(database.execute("SELECT COUNT(*) FROM Movies").fetchone()[0], 0)
        self.assertEqual(database.execute("SELECT COUNT(*) FROM MovieCategories").fetchone()[0], 0)

    def test_catalog_pagination_filters_before_limiting(self):
        for i in range(13):
            add_new_movie(str(i), content_type="series" if i % 2 else "movie")
        first, more = get_movies_page(0, "movie")
        second, last_more = get_movies_page(1, "movie")
        self.assertEqual(len(first), 5)
        self.assertEqual(len(second), 2)
        self.assertTrue(more)
        self.assertFalse(last_more)
        self.assertFalse(set(first) & set(second))

    def test_user_reactivation_preserves_role(self):
        add_user(123, "old")
        role = roles.save_role("VIP")
        roles.assign_role(123, role)
        database.execute("UPDATE Users SET is_active=0 WHERE id=123")
        database.commit()
        add_user(123, "new")
        self.assertEqual(
            database.execute("SELECT username,is_active FROM Users WHERE id=123").fetchone(), ("new", 1)
        )
        self.assertEqual(roles.user_role(123)[0], role)


class UsersUniqueKeyTests(unittest.TestCase):
    """В боевой базе таблицу зрителей создали без PRIMARY KEY: id мог повториться, а внешние
    ключи на Users(id) в такой схеме нерабочи. Миграция чинит индекс, если данные позволяют."""

    def setUp(self):
        database.open(":memory:")
        with contextlib.redirect_stdout(io.StringIO()):
            migrate()
        # пересоздаём Users в боевой форме: колонки есть, PRIMARY KEY и UNIQUE нет
        columns = [row[1] for row in database.execute("PRAGMA table_info(Users)")]
        quoted = ", ".join('"%s"' % name for name in columns)
        database.execute("PRAGMA foreign_keys=OFF")
        database.execute("CREATE TABLE UsersLegacy AS SELECT %s FROM Users" % quoted)
        database.execute("DROP TABLE Users")
        database.execute("CREATE TABLE Users(%s)" % ", ".join('"%s"' % name for name in columns))
        database.execute("INSERT INTO Users SELECT %s FROM UsersLegacy" % quoted)
        database.execute("DROP TABLE UsersLegacy")

    def tearDown(self):
        database.close()

    def unique_indexes(self):
        return [row for row in database.execute("PRAGMA index_list(Users)").fetchall() if row[2]]

    def test_migration_repairs_index_without_touching_data(self):
        add_user(123, "first")
        add_user(456)
        before = database.execute("SELECT COUNT(*) FROM Users").fetchone()[0]
        _users_unique_key()
        self.assertEqual(
            [info[2] for info in database.execute("PRAGMA index_info('idx_Users_id')").fetchall()],
            ["id"])
        self.assertEqual(database.execute("SELECT COUNT(*) FROM Users").fetchone()[0], before)
        with self.assertRaises(sqlite3.IntegrityError):
            database.execute("INSERT INTO Users(id) VALUES (123)")

    def test_migration_is_idempotent_and_skips_schemas_with_primary_key(self):
        _users_unique_key()
        _users_unique_key()
        self.assertEqual(len(self.unique_indexes()), 1)

    def test_duplicate_ids_are_reported_but_do_not_crash_migration(self):
        add_user(123, "first")
        database.execute("INSERT INTO Users(id, is_active) VALUES (123, 0)")
        database.commit()
        _users_unique_key()
        self.assertEqual(self.unique_indexes(), [])
        self.assertEqual(database.execute("SELECT COUNT(*) FROM Users WHERE id=123").fetchone()[0], 2)

    def test_add_user_twice_does_not_break_under_unique_index(self):
        self.assertTrue(add_user(321, "nik"))
        self.assertFalse(add_user(321, "nik2"))
        self.assertEqual(database.execute("SELECT COUNT(*) FROM Users WHERE id=321").fetchone()[0], 1)
        self.assertEqual(database.execute("SELECT username FROM Users WHERE id=321").fetchone()[0], "nik2")

    def test_project_codes_do_not_collide(self):
        add_user(11)
        add_user(22)
        codes = [row[0] for row in database.execute("SELECT project_code FROM Users ORDER BY rowid")]
        self.assertEqual(len(set(codes)), 2)
        for code in codes:
            self.assertRegex(code, r"^KT_[0-9]{5}$")
