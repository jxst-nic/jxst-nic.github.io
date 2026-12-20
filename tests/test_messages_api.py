import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app

class MessagesApiTests(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory()
        self.addCleanup(data.cleanup)
        base = Path(data.name)
        paths = patch.multiple(app, BASE_DIR=base, DATA_DIR=base,
            UPLOAD_DIR=base / "uploads", MESSAGES_FILE=base / "messages.jsonl",
            MUSIC_DIR=base / "music", BACKGROUND_VIDEO_DIR=base / "videos")
        paths.start()
        self.addCleanup(paths.stop)
        self.client = app.app.test_client()

    def test_post_and_get_messages(self):
        response = self.client.post("/api/contact", data={
            "name": "Nic", "message": "Hello from tests",
            "files": (io.BytesIO(b"example"), "sample.txt")
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json["ok"])
        self.assertEqual(self.client.get("/api/messages").status_code, 403)
        with patch.object(app, "admin_ok", return_value=True):
            messages = self.client.get("/api/messages").json["messages"]
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["name"], "Nic")
        self.assertEqual(messages[0]["message"], "Hello from tests")
        saved = app.BASE_DIR / messages[0]["files"][0]["saved_as"]
        self.assertEqual(saved.read_bytes(), b"example")

    def test_reject_empty_message(self):
        response = self.client.post("/api/contact", data={"name":"Nic","message":"  "})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(app.MESSAGES_FILE.exists())

if __name__ == "__main__":
    unittest.main()
