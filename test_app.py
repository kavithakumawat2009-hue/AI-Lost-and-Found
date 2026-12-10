import io
import os
import tempfile
import unittest
from PIL import Image

import database
from app import app
from ai_matcher import (
    compute_image_similarity,
    compute_location_similarity,
    compute_text_similarity,
    compute_time_similarity,
    evaluate_match,
    extract_image_signature,
)


class TestAIMatcher(unittest.TestCase):
    def test_text_and_location_similarity(self):
        self.assertGreater(
            compute_text_similarity("Blue steel water bottle", "Blue insulated water bottle"),
            0.5,
        )
        self.assertEqual(compute_location_similarity("Main Library", "Main Library"), 1.0)
        self.assertGreater(
            compute_location_similarity("Main Library 2nd Floor", "Main Library"),
            0.5,
        )

    def test_time_similarity(self):
        self.assertEqual(compute_time_similarity("2026-12-10T10:00", "2026-12-10T12:00"), 1.0)
        self.assertEqual(compute_time_similarity("2026-12-10T10:00", "2026-12-01T10:00"), 0.1)

    def test_image_signature_and_similarity(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            img1_path = os.path.join(tmpdir, "green1.png")
            img2_path = os.path.join(tmpdir, "green2.png")
            img3_path = os.path.join(tmpdir, "red.png")

            Image.new("RGB", (64, 64), (30, 180, 60)).save(img1_path)
            Image.new("RGB", (64, 64), (35, 175, 65)).save(img2_path)
            Image.new("RGB", (64, 64), (240, 20, 20)).save(img3_path)

            sig1 = extract_image_signature(img1_path)
            sig2 = extract_image_signature(img2_path)
            sig3 = extract_image_signature(img3_path)

            self.assertIsNotNone(sig1)
            self.assertGreater(compute_image_similarity(sig1, sig2), 0.9)
            self.assertLess(compute_image_similarity(sig1, sig3), 0.6)

    def test_evaluate_match_high_score(self):
        lost = {
            "category": "Electronics",
            "title": "Black Wireless Earbuds",
            "description": "Black Sony earbuds in charging case",
            "location": "Cafeteria",
            "event_time": "2026-12-10T11:00",
            "ai_color_signature": "20.0,20.0,20.0,20.0,20.0,20.0",
        }
        found = {
            "category": "Electronics",
            "title": "Sony Wireless Earbuds",
            "description": "Found black earbuds charging case",
            "location": "Main Cafeteria",
            "event_time": "2026-12-10T13:00",
            "ai_color_signature": "22.0,22.0,22.0,22.0,22.0,22.0",
        }
        score, reasons = evaluate_match(lost, found)
        self.assertGreaterEqual(score, 70.0)
        self.assertIn("Same category", reasons)


class TestLostAndFoundApp(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.orig_db = database.DB_NAME
        self.orig_upload = app.config["UPLOAD_FOLDER"]

        database.DB_NAME = os.path.join(self.tmpdir.name, "test_app.db")
        app.config["TESTING"] = True
        app.config["UPLOAD_FOLDER"] = self.tmpdir.name
        database.init_db()
        self.client = app.test_client()

    def tearDown(self):
        database.DB_NAME = self.orig_db
        app.config["UPLOAD_FOLDER"] = self.orig_upload
        self.tmpdir.cleanup()

    def _make_image_bytes(self, color=(40, 160, 70)):
        buf = io.BytesIO()
        Image.new("RGB", (64, 64), color).save(buf, format="PNG")
        buf.seek(0)
        return buf

    def test_auth_protection_and_registration(self):
        resp = self.client.get("/dashboard", follow_redirects=False)
        self.assertEqual(resp.status_code, 302)

        resp = self.client.post("/register", data={
            "full_name": "Alice Owner",
            "email": "alice@example.com",
            "phone": "9999999999",
            "password": "password123",
        }, follow_redirects=True)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"Alice Owner", resp.data)

    def test_full_lost_found_verify_recover_workflow(self):
        # 1. Owner registers and reports a lost water bottle
        self.client.post("/register", data={
            "full_name": "Alice Owner",
            "email": "alice@example.com",
            "phone": "9999999999",
            "password": "password123",
        })
        self.client.post("/report/lost", data={
            "title": "Green Water Bottle",
            "category": "Other",
            "description": "Green insulated steel water bottle",
            "location": "Main Library",
            "event_time": "2026-12-10T10:00",
            "image": (self._make_image_bytes((35, 170, 60)), "bottle1.png"),
        }, content_type="multipart/form-data", follow_redirects=True)
        self.client.get("/logout")

        # 2. Finder registers and reports a matching found water bottle
        self.client.post("/register", data={
            "full_name": "Bob Finder",
            "email": "bob@example.com",
            "phone": "8888888888",
            "password": "password123",
        })
        resp = self.client.post("/report/found", data={
            "title": "Green Water Bottle",
            "category": "Other",
            "description": "Green steel water bottle found near library",
            "location": "Main Library",
            "event_time": "2026-12-10T12:00",
            "verification_question": "What sticker is on the bottom?",
            "verification_answer": "Star sticker",
            "image": (self._make_image_bytes((38, 165, 62)), "bottle2.png"),
        }, content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Green Water Bottle", resp.data)
        self.client.get("/logout")

        # 3. Owner logs back in, verifies ownership, and marks as recovered
        self.client.post("/login", data={"email": "alice@example.com", "password": "password123"})
        conn = database.get_db_connection()
        match_id = conn.execute("SELECT id FROM matches").fetchone()["id"]
        conn.close()

        # Wrong answer fails
        bad_resp = self.client.post(f"/verify_match/{match_id}", data={
            "claimant_answer": "Circle sticker"
        }, follow_redirects=True)
        self.assertIn(b"did not match", bad_resp.data)

        # Correct answer unlocks contact details
        ok_resp = self.client.post(f"/verify_match/{match_id}", data={
            "claimant_answer": "Star sticker"
        }, follow_redirects=True)
        self.assertIn(b"Ownership verified", ok_resp.data)

        # Mark recovered
        rec_resp = self.client.post(f"/mark_recovered/{match_id}", follow_redirects=True)
        self.assertIn(b"Recovered", rec_resp.data)

    def test_browse_page_loads_and_filters(self):
        resp = self.client.get("/browse?type=lost&q=bottle")
        self.assertEqual(resp.status_code, 200)


if __name__ == "__main__":
    unittest.main()