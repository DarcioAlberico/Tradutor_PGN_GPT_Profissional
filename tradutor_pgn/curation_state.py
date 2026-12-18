"""Estado local das decisões de curadoria."""

import hashlib
import json
import os
import re
from contextlib import contextmanager

from . import settings as settings_store

_SECTION = "curation_ignored_v1"
_DEFERRED_SECTION = "curation_deferred_v1"
_REVISION = "curation_revision_v1"
_HASH = re.compile(r"[0-9a-f]{64}\Z")


class CandidateIgnored(Exception):
    """Uma decisão anterior impede a criação da regra."""


class CandidateDeferred(Exception):
    """A troca foi adiada e deve ser retomada antes da criação de regra."""


class DecisionChanged(Exception):
    """A decisão apresentada mudou desde que a janela foi carregada."""


def candidate_key(source_file, source_language, target_language, old, new):
    if not source_file or not target_language or not old or not new:
        raise ValueError("Obra, destino e os dois textos são obrigatórios")
    value = [os.path.normcase(os.path.abspath(os.fspath(source_file))),
             source_language or "", target_language, old, new]
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def _read_keys(settings, section=_SECTION):
    value = settings.get(section, [])
    if not isinstance(value, list) or any(not isinstance(k, str) or not _HASH.fullmatch(k) for k in value):
        raise ValueError("A lista de decisões de curadoria está inválida")
    return set(value)


def _load_strict(path):
    return settings_store.read_settings_strict(path)


def ignored_keys(path=None):
    return _read_keys(_load_strict(path or settings_store.default_settings_path()))


def deferred_keys(path=None):
    return _read_keys(_load_strict(path or settings_store.default_settings_path()), _DEFERRED_SECTION)


def decision_keys(path=None):
    ignored, deferred, _revision = decision_snapshot(path)
    return ignored, deferred


def decision_snapshot(path=None):
    data = _load_strict(path or settings_store.default_settings_path())
    ignored, deferred = _read_keys(data), _read_keys(data, _DEFERRED_SECTION)
    if ignored & deferred:
        raise ValueError("Uma troca está simultaneamente ignorada e adiada")
    return ignored, deferred, _stored_revision(data)


def _stored_revision(settings):
    revision = settings.get(_REVISION, 0)
    if type(revision) is not int or not 0 <= revision < 2**63 - 1:
        raise ValueError("Revisão de curadoria inválida")
    return revision


@contextmanager
def available_candidate(key, *, path=None):
    """Impede uma decisão simultânea até a gravação da regra terminar."""
    if not isinstance(key, str) or not _HASH.fullmatch(key):
        raise ValueError("Candidato inválido")
    path = path or settings_store.default_settings_path()
    with settings_store._UPDATE_LOCK, settings_store._settings_process_lock(path):
        ignored, deferred = decision_keys(path)
        if key in ignored:
            raise CandidateIgnored()
        if key in deferred:
            raise CandidateDeferred()
        yield


def set_ignored(key, ignored, *, path=None, expected=None):
    _change_decisions([key], ignored, _SECTION, _DEFERRED_SECTION, path=path, expected=expected)


def restore_ignored(keys, *, path=None, expected_revision=None):
    """Restaura apenas as decisões identificadas, em uma atualização atômica."""
    _change_decisions(keys, False, _SECTION, _DEFERRED_SECTION, path=path, expected_revision=expected_revision)


def set_deferred(key, deferred, *, path=None, expected=None):
    _change_decisions([key], deferred, _DEFERRED_SECTION, _SECTION, path=path, expected=expected)


def restore_deferred(keys, *, path=None, expected_revision=None):
    _change_decisions(keys, False, _DEFERRED_SECTION, _SECTION, path=path, expected_revision=expected_revision)


def _valid_keys(keys):
    return all(isinstance(k, str) and _HASH.fullmatch(k) for k in keys)


def _valid_expected(keys, expected):
    """`expected` e o par (ignorada, adiada) que a janela viu, e so vale para uma troca."""
    return (len(keys) == 1 and isinstance(expected, tuple) and len(expected) == 2
            and all(type(value) is bool for value in expected))


def _check_request(keys, enabled, expected):
    if not isinstance(enabled, bool) or not _valid_keys(keys):
        raise ValueError("Decisão de curadoria inválida")
    if expected is not None and not _valid_expected(keys, expected):
        raise ValueError("Estado esperado inválido")


def _check_revision(revision, expected_revision):
    if expected_revision is not None and (type(expected_revision) is not int or revision != expected_revision):
        raise DecisionChanged()


def _check_expected_state(key, stored, other, section, expected):
    """A janela decidiu sobre (ignorada, adiada) = expected; outra janela pode ter mudado isso."""
    ignored = stored if section == _SECTION else other
    deferred = stored if section == _DEFERRED_SECTION else other
    if (key in ignored, key in deferred) != expected:
        raise DecisionChanged()


def _change_decisions(keys, enabled, section, other_section, *, path=None, expected=None, expected_revision=None):
    keys = list(keys)
    _check_request(keys, enabled, expected)

    path = path or settings_store.default_settings_path()
    with settings_store._UPDATE_LOCK, settings_store._settings_process_lock(path):
        settings = _load_strict(path)
        stored = _read_keys(settings, section)
        other = _read_keys(settings, other_section)
        if stored & other:
            raise ValueError("Uma troca está simultaneamente ignorada e adiada")
        revision = _stored_revision(settings)
        _check_revision(revision, expected_revision)
        if expected is not None:
            _check_expected_state(keys[0], stored, other, section, expected)
        if enabled:
            stored.update(keys)
            other.difference_update(keys)
        else:
            stored.difference_update(keys)
        settings[section] = sorted(stored)
        if enabled:
            settings[other_section] = sorted(other)
        settings[_REVISION] = revision + 1
        settings_store.save_settings(settings, path)
