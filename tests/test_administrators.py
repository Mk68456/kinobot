import unittest
from unittest.mock import patch
from database.connection import database
from database import administrators
from services.access import is_admin


class AdministratorTests(unittest.TestCase):
    def setUp(self):
        database.open(':memory:')
        self.patcher = patch('data.config.ADMIN', [99])
        self.patcher.start()

    def tearDown(self):
        self.patcher.stop()
        database.close()

    def test_access_changes_immediately(self):
        self.assertTrue(is_admin(99))
        self.assertFalse(is_admin(100))
        administrators.change(99, 100, add=True)
        self.assertTrue(is_admin(100))
        administrators.change(99, 100, add=False)
        self.assertFalse(is_admin(100))

    def test_only_owner_can_manage_and_owner_cannot_be_removed(self):
        administrators.change(99, 100, add=True)
        with self.assertRaises(ValueError):
            administrators.change(100, 101, add=True)
        with self.assertRaises(ValueError):
            administrators.change(99, 99, add=False)
        self.assertTrue(is_admin(99))
