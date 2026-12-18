"""RG-051: fora do Windows, a chave vai para o chaveiro do sistema quando ha um."""

import base64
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


class UnprotectTests(unittest.TestCase):
    """O que `unprotect` devolve para cada tipo de registro, inclusive os estragados."""

    def setUp(self):
        self.fake = FakeKeyring()
        for alvo, valor in (
            ("tradutor_pgn.api_keys.dpapi_available", False),
            ("tradutor_pgn.api_keys._keyring_module", self.fake),
        ):
            p = patch(alvo, return_value=valor)
            p.start()
            self.addCleanup(p.stop)

    @staticmethod
    def aberto(dados):
        return {"cifra": api_keys.CIFRA_NENHUMA, "valor": base64.b64encode(dados).decode("ascii")}

    def test_something_that_is_not_a_record_is_unreadable(self):
        for registro in (None, "c2stMQ==", ["nenhuma", "c2stMQ=="]):
            with self.subTest(registro=registro):
                self.assertIsNone(api_keys.unprotect(registro))

    def test_a_keyring_record_reads_only_a_filled_text(self):
        conta = {"cifra": api_keys.CIFRA_KEYRING, "valor": "", "conta": "openai@x"}
        for guardado, esperado in (("sk-1", "sk-1"), ("", None), (b"sk-1", None)):
            with self.subTest(guardado=guardado):
                self.fake.store[(api_keys.KEYRING_SERVICE, "openai@x")] = guardado
                self.assertEqual(api_keys.unprotect(conta), esperado)
        for ruim in ("", None, 3):
            with self.subTest(conta=ruim):
                self.assertIsNone(api_keys.unprotect({**conta, "conta": ruim}))

    def test_a_keyring_record_without_keyring_is_unreadable_even_with_a_value(self):
        registro = {"cifra": api_keys.CIFRA_KEYRING, "valor": "c2stMQ==", "conta": "openai@x"}
        with patch("tradutor_pgn.api_keys._keyring_module", return_value=None):
            self.assertIsNone(api_keys.unprotect(registro))

    def test_a_keyring_that_fails_to_read_is_unreadable(self):
        def trancado(service, account):
            raise RuntimeError("trancado")

        self.fake.get_password = trancado
        self.assertIsNone(api_keys.unprotect(
            {"cifra": api_keys.CIFRA_KEYRING, "valor": "c2stMQ==", "conta": "openai@x"}))

    def test_a_plain_record_decodes_the_base64(self):
        self.assertEqual(api_keys.unprotect(self.aberto(("sk-" + chr(0xE7)).encode())), "sk-" + chr(0xE7))
        self.assertEqual(api_keys.unprotect({"cifra": api_keys.CIFRA_NENHUMA}), "")

    def test_a_damaged_value_is_unreadable(self):
        for registro in (self.aberto(b"\xff\xfe"), {"cifra": api_keys.CIFRA_NENHUMA, "valor": "@@@@"},
                         {"cifra": api_keys.CIFRA_NENHUMA, "valor": 123}):
            with self.subTest(registro=registro):
                self.assertIsNone(api_keys.unprotect(registro))

    def test_an_unknown_cipher_is_unreadable(self):
        self.assertIsNone(api_keys.unprotect({**self.aberto(b"sk-1"), "cifra": "rot13"}))
        self.assertIsNone(api_keys.unprotect({"valor": base64.b64encode(b"sk-1").decode("ascii")}))

    def test_a_dpapi_record_is_only_deciphered_on_windows(self):
        registro = {**self.aberto(b"cifrado"), "cifra": api_keys.CIFRA_DPAPI}
        with patch("tradutor_pgn.api_keys._dpapi", side_effect=AssertionError("fora do Windows")):
            self.assertIsNone(api_keys.unprotect(registro))
        with patch("tradutor_pgn.api_keys.dpapi_available", return_value=True):
            for saida, esperado in ((b"sk-1", "sk-1"), (OSError(13, "outra conta"), None), (b"\xff", None)):
                with self.subTest(saida=saida), \
                        patch("tradutor_pgn.api_keys._dpapi", side_effect=[saida]) as dpapi:
                    self.assertEqual(api_keys.unprotect(registro), esperado)
                    dpapi.assert_called_once_with("CryptUnprotectData", b"cifrado")


if __name__ == "__main__":
    unittest.main()
