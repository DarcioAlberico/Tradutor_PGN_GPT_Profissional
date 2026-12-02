"""RG-051: fora do Windows, a chave vai para o chaveiro do sistema quando ha um."""

import json
import os
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

from tradutor_pgn import api_keys, settings_window


class FakeKeyring:
    def __init__(self):
        self.store = {}
        self.fail_set = False

    def set_password(self, service, account, value):
        if self.fail_set:
            raise RuntimeError("chaveiro trancado")
        self.store[(service, account)] = value

    def get_password(self, service, account):
        return self.store.get((service, account))

    def delete_password(self, service, account):
        if (service, account) not in self.store:
            raise RuntimeError("ausente")
        del self.store[(service, account)]


class KeyringStorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, api_keys.KEYS_FILENAME)
        self.fake = FakeKeyring()
        for alvo, valor in (
            ("tradutor_pgn.api_keys.dpapi_available", False),
            ("tradutor_pgn.api_keys._keyring_module", self.fake),
        ):
            p = patch(alvo, return_value=valor)
            p.start()
            self.addCleanup(p.stop)

    def gravado(self):
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def test_the_secret_goes_to_the_keyring_and_not_to_the_file(self):
        api_keys.save_api_key("openai", "sk-segredo-1234", self.path)
        registro = self.gravado()["openai"]
        self.assertEqual(registro["cifra"], api_keys.CIFRA_KEYRING)
        self.assertEqual(registro["valor"], "")
        with open(self.path, encoding="utf-8") as handle:
            self.assertNotIn("segredo", handle.read())
        self.assertEqual(api_keys.load_api_key("openai", path=self.path), "sk-segredo-1234")
        self.assertEqual(api_keys.stored_key_state("openai", self.path), "ok")

    def test_two_data_folders_do_not_share_an_account(self):
        outro = os.path.join(self.tmp.name, "outra", api_keys.KEYS_FILENAME)
        api_keys.save_api_key("openai", "primeira", self.path)
        api_keys.save_api_key("openai", "segunda", outro)
        self.assertEqual(api_keys.load_api_key("openai", path=self.path), "primeira")
        self.assertEqual(api_keys.load_api_key("openai", path=outro), "segunda")

    def test_clearing_the_key_removes_it_from_the_keyring(self):
        api_keys.save_api_key("openai", "sk-1", self.path)
        api_keys.save_api_key("deepseek", "ds-1", self.path)
        api_keys.save_api_key("openai", "", self.path)
        self.assertEqual(len(self.fake.store), 1)
        self.assertIsNone(api_keys.load_api_key("openai", path=self.path))
        self.assertEqual(api_keys.load_api_key("deepseek", path=self.path), "ds-1")

    def test_a_missing_keyring_entry_reads_as_unreadable(self):
        api_keys.save_api_key("openai", "sk-1", self.path)
        self.fake.store.clear()
        self.assertEqual(api_keys.stored_key_state("openai", self.path), "ilegivel")
        self.assertIsNone(api_keys.load_api_key("openai", path=self.path))

    def test_a_locked_keyring_refuses_the_save_and_keeps_the_file(self):
        api_keys.save_api_key("deepseek", "ds-1", self.path)
        antes = self.gravado()
        self.fake.fail_set = True
        with self.assertRaises(OSError):
            api_keys.save_api_key("openai", "sk-1", self.path)
        self.assertEqual(self.gravado(), antes)

    def test_a_keyring_record_without_keyring_is_unreadable(self):
        api_keys.save_api_key("openai", "sk-1", self.path)
        with patch("tradutor_pgn.api_keys._keyring_module", return_value=None):
            self.assertEqual(api_keys.stored_key_state("openai", self.path), "ilegivel")

    def test_the_settings_window_names_the_keyring(self):
        texto = settings_window.key_storage_description()
        self.assertIn("chaveiro", texto)
        self.assertNotIn("sem criptografia", texto)


class NoKeyringTests(unittest.TestCase):
    def test_without_keyring_the_file_says_it_is_not_encrypted(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch("tradutor_pgn.api_keys.dpapi_available", return_value=False), \
                patch("tradutor_pgn.api_keys._keyring_module", return_value=None):
            path = os.path.join(tmp, api_keys.KEYS_FILENAME)
            api_keys.save_api_key("openai", "sk-1", path)
            with open(path, encoding="utf-8") as handle:
                self.assertEqual(json.load(handle)["openai"]["cifra"], api_keys.CIFRA_NENHUMA)
            self.assertEqual(api_keys.storage_kind(), api_keys.CIFRA_NENHUMA)
            if os.name == "posix":
                modo = stat.S_IMODE(os.stat(path).st_mode)
                self.assertEqual(modo, 0o600)

    def test_a_fail_backend_does_not_count_as_a_keyring(self):
        class Fail:
            priority = 0

        modulo = type(sys)("keyring")
        modulo.get_keyring = lambda: Fail()
        erros = type(sys)("keyring.errors")
        erros.KeyringError = Exception
        with patch.dict(sys.modules, {"keyring": modulo, "keyring.errors": erros}):
            self.assertIsNone(api_keys._keyring_module())


if __name__ == "__main__":
    unittest.main()
