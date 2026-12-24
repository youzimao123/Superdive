import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from superdive.config import (
    DEFAULT_REALTIME_MODEL,
    DEFAULT_REALTIME_REGION,
    RealtimeConfig,
    env_text,
    load_dotenv,
    update_dotenv,
)


class RealtimeConfigTests(unittest.TestCase):
    def test_from_env_strips_values(self):
        env = {
            "SUPERDIVE_REALTIME_MODEL": "  custom-model  ",
            "SUPERDIVE_REALTIME_WORKSPACE": " ws-1 ",
            "SUPERDIVE_REALTIME_REGION": " ap-southeast-1 ",
            "SUPERDIVE_REALTIME_API_KEY": " sk-test ",
        }
        with patch.dict(os.environ, env, clear=True):
            config = RealtimeConfig.from_env()
        self.assertEqual(config.model, "custom-model")
        self.assertEqual(config.workspace, "ws-1")
        self.assertEqual(config.region, "ap-southeast-1")
        self.assertEqual(config.api_key, "sk-test")
        self.assertTrue(config.configured)

    def test_from_env_falls_back_for_empty_model_region_and_missing_key(self):
        env = {
            "SUPERDIVE_REALTIME_MODEL": "   ",
            "SUPERDIVE_REALTIME_REGION": "",
            "SUPERDIVE_REALTIME_WORKSPACE": "  ",
        }
        with patch.dict(os.environ, env, clear=True):
            config = RealtimeConfig.from_env()
        self.assertEqual(config.model, DEFAULT_REALTIME_MODEL)
        self.assertEqual(config.region, DEFAULT_REALTIME_REGION)
        self.assertEqual(config.workspace, "")
        self.assertEqual(config.api_key, "")
        self.assertFalse(config.configured)

    def test_env_text_returns_default_for_empty(self):
        with patch.dict(os.environ, {"SUPERDIVE_TEST_VALUE": "  "}, clear=True):
            self.assertEqual(env_text("SUPERDIVE_TEST_VALUE", "fallback"), "fallback")
            self.assertEqual(env_text("SUPERDIVE_MISSING_VALUE", "fallback"), "fallback")


class DotenvTests(unittest.TestCase):
    def test_load_keeps_existing_environment_and_parses_quotes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / ".env"
            path.write_text(
                "# comment\nFIRST=one\nQUOTED=\"two words\"\nEXPORTED='three'\n",
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"FIRST": "already-set"}, clear=True):
                load_dotenv(path)
                self.assertEqual(os.environ["FIRST"], "already-set")
                self.assertEqual(os.environ["QUOTED"], "two words")
                self.assertEqual(os.environ["EXPORTED"], "three")

    def test_update_preserves_comments_and_other_keys(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / ".env"
            path.write_text("# keep me\nA=old\nB=keep\n", encoding="utf-8")
            update_dotenv(path, {"A": "new value", "C": "added"})
            text = path.read_text(encoding="utf-8")
        self.assertIn("# keep me", text)
        self.assertIn('A="new value"', text)
        self.assertIn("B=keep", text)
        self.assertIn("C=added", text)


if __name__ == "__main__":
    unittest.main()
