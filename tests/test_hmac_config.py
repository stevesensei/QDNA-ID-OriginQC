"""Offline HMAC configuration and interoperability checks; no cloud access."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import crypto
from verification import _verify_hmac


class HMACConfigurationTests(unittest.TestCase):
    def test_project_file_and_environment_precedence(self):
        with tempfile.TemporaryDirectory() as folder:
            key_file = Path(folder) / "hmac.key"
            key_file.write_text("a" * 64 + "\n", encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), \
                 patch.object(crypto, "DEFAULT_HMAC_KEY_FILE", key_file):
                self.assertEqual(crypto.load_hmac_key(), b"a" * 64)
                os.environ["QDNA_HMAC_KEY_FILE"] = str(Path(folder) / "explicit.key")
                Path(os.environ["QDNA_HMAC_KEY_FILE"]).write_text("file-override", encoding="utf-8")
                self.assertEqual(crypto.load_hmac_key(), b"file-override")
                os.environ["QDNA_HMAC_KEY"] = "environment-override"
                self.assertEqual(crypto.load_hmac_key(), b"environment-override")

    def test_missing_and_invalid_files(self):
        with tempfile.TemporaryDirectory() as folder:
            key_file = Path(folder) / "missing.key"
            with patch.dict(os.environ, {}, clear=True), \
                 patch.object(crypto, "DEFAULT_HMAC_KEY_FILE", key_file):
                self.assertIsNone(crypto.load_hmac_key())
                self.assertIsNone(crypto.load_hmac_key("CUSTOM_HMAC_KEY"))
                os.environ["QDNA_HMAC_KEY_FILE"] = str(key_file)
                with self.assertRaises(RuntimeError):
                    crypto.load_hmac_key()
                key_file.write_text("\n", encoding="utf-8")
                with self.assertRaises(RuntimeError):
                    crypto.load_hmac_key()

    def test_file_signatures_validate_and_reject_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            key_file = Path(folder) / "hmac.key"
            key_file.write_text("b" * 64, encoding="utf-8")
            with patch.dict(os.environ, {}, clear=True), \
                 patch.object(crypto, "DEFAULT_HMAC_KEY_FILE", key_file):
                message = b"configuration-check"
                signature = {"hmac_sha256": crypto.hmac_sha256(crypto.load_hmac_key(), message).hex()}
                self.assertTrue(_verify_hmac(signature, message, "QDNA_HMAC_KEY"))
                self.assertFalse(_verify_hmac(signature, b"changed-message", "QDNA_HMAC_KEY"))
                key_file.write_text("c" * 64, encoding="utf-8")
                self.assertFalse(_verify_hmac(signature, message, "QDNA_HMAC_KEY"))


if __name__ == "__main__":
    unittest.main()
