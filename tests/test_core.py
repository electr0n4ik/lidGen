import json
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from lidgen.adapters import normalize, normalize_phone  # noqa: E402
from lidgen.db import DB, init_db  # noqa: E402


class TestPhone(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize_phone("+7 (912) 345-67-89"), "79123456789")
        self.assertEqual(normalize_phone("8 912 345 67 89"), "79123456789")
        self.assertEqual(normalize_phone("9123456789"), "79123456789")
        self.assertEqual(normalize_phone("123"), "")
        self.assertEqual(normalize_phone(""), "")


class TestAdapters(unittest.TestCase):
    def test_tilda(self):
        lead, ext = normalize("tilda", {
            "tranid": "123", "phone": "+7 912 345-67-89", "name": "Иван",
            "email": "i@x.ru", "utm_source": "google"})
        self.assertEqual(ext, "123")
        self.assertEqual(lead["phone"], "79123456789")
        self.assertEqual(lead["source"], "tilda")
        self.assertIn("utm_source", lead["utm"])

    def test_jivo(self):
        lead, ext = normalize("jivo", {
            "event_name": "chat_finished", "chat_id": "c1",
            "visitor": {"phone": "89123456789", "name": "Олег"}})
        self.assertEqual(ext, "c1:chat_finished")
        self.assertEqual(lead["phone"], "79123456789")

    def test_vk(self):
        lead, ext = normalize("vk", {"lead_id": "L9", "phone": "9123456789",
                                     "first_name": "Анна", "last_name": "К"})
        self.assertEqual(ext, "L9")
        self.assertEqual(lead["name"], "Анна К")

    def test_direct(self):
        lead, ext = normalize("direct", {"lead_id": "D5", "answers": {"phone": "9123456789",
                                                                       "name": "Максим"}})
        self.assertEqual(ext, "D5")
        self.assertEqual(lead["phone"], "79123456789")

    def test_unknown_source(self):
        with self.assertRaises(ValueError):
            normalize("nonexistent", {})


class TestDB(unittest.TestCase):
    def setUp(self):
        self.path = "/tmp/lidgen_test.db"
        if os.path.exists(self.path):
            os.remove(self.path)
        init_db(self.path)
        self.db = DB(self.path)
        self.db.execute(
            "INSERT INTO clients(client_key, name, b24_webhook, created_at) VALUES('ck1','Тест','wh',1)")
        self.cl = self.db.get_client_by_key("ck1")
        self.db.execute(
            "INSERT INTO sources(client_id, source_type, token) VALUES(?, 'tilda', 'tok1')", (self.cl["id"],))
        self.src = self.db.get_source(self.cl["id"], "tilda", "tok1")

    def tearDown(self):
        self.db.close()
        if os.path.exists(self.path):
            os.remove(self.path)

    def test_client_and_source(self):
        self.assertIsNotNone(self.cl)
        self.assertIsNotNone(self.src)

    def test_enqueue_idempotent(self):
        ok1, id1 = self.db.enqueue(self.src["id"], self.cl["id"], "tran1", "{}", int(time.time()))
        ok2, id2 = self.db.enqueue(self.src["id"], self.cl["id"], "tran1", "{}", int(time.time()))
        self.assertTrue(ok1)
        self.assertFalse(ok2)  # дубль tran1 не вставлен повторно
        self.assertEqual(id1, id2)
        rows = self.db.query("SELECT * FROM queue WHERE source_id=?", (self.src["id"],))
        self.assertEqual(len(rows), 1)

    def test_status_flow(self):
        _, qid = self.db.enqueue(self.src["id"], self.cl["id"], "t2", "{}", int(time.time()))
        self.db.set_status(qid, "normalized", norm_json='{"phone":"7912"}')
        row = self.db.query_one("SELECT * FROM queue WHERE id=?", (qid,))
        self.assertEqual(row["status"], "normalized")
        self.assertEqual(row["norm_json"], '{"phone":"7912"}')

    def test_leads_log(self):
        self.db.log_lead(self.cl["id"], self.src["id"], "tilda", "delivered", "h1", "b24_lead_id=5")
        row = self.db.query_one("SELECT * FROM leads_log WHERE client_id=?", (self.cl["id"],))
        self.assertEqual(row["action"], "delivered")
        self.assertEqual(row["details"], "b24_lead_id=5")

    def test_events_log(self):
        self.db.log_event(self.cl["id"], "ONCRMLEADUPDATE", "100", '{"x":1}')
        row = self.db.query_one("SELECT * FROM events_log WHERE client_id=?", (self.cl["id"],))
        self.assertEqual(row["event"], "ONCRMLEADUPDATE")


if __name__ == "__main__":
    unittest.main()
