import json

import pytest

from tradutor_pgn import curation_preferences


def test_preferences_preserve_unrelated_data_and_do_not_store_candidate_text(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"unrelated": {"draft": "keep"}}), encoding="utf-8")
    curation_preferences.save_choice("sort", "Mais comentários", path=path)
    curation_preferences.save_choice("frequency", "Ao menos 10 ocorrências", path=path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["unrelated"] == {"draft": "keep"}
    assert curation_preferences.read_choices(data) == ("Mais comentários", "Ao menos 10 ocorrências")
    assert "troca privada" not in path.read_text(encoding="utf-8")


def test_preferences_ignore_invalid_values_and_refuse_to_overwrite_corruption(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text("{corrompido", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(ValueError):
        curation_preferences.save_choice("sort", "Frequência", path=path)
    assert path.read_bytes() == before
    assert curation_preferences.read_choices({"curation_preferences": {"sort": [], "frequency": "qualquer"}}) == (
        "Frequência", "Todas as frequências")
