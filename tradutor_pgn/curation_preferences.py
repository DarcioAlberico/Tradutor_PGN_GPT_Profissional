"""Preferências não textuais da fila de curadoria."""
from . import settings

SORT_OPTIONS = ("Frequência", "Menor frequência", "Mais comentários", "Menos comentários", "Ordem alfabética",
                "Depois A–Z")
FREQUENCY_OPTIONS = ("Todas as frequências", "Ao menos 5 ocorrências", "Ao menos 10 ocorrências",
                     "Ao menos 20 ocorrências")


def read_choices(data):
    section = data.get("curation_preferences") if isinstance(data, dict) else None
    section = section if isinstance(section, dict) else {}
    order, frequency = section.get("sort"), section.get("frequency")
    return (order if isinstance(order, str) and order in SORT_OPTIONS else SORT_OPTIONS[0],
            frequency if isinstance(frequency, str) and frequency in FREQUENCY_OPTIONS else FREQUENCY_OPTIONS[0])


def save_choice(name, value, *, path=None):
    valid = {"sort": SORT_OPTIONS, "frequency": FREQUENCY_OPTIONS}
    if name not in valid or not isinstance(value, str) or value not in valid[name]:
        raise ValueError("Preferência de curadoria inválida")
    path = settings.default_settings_path() if path is None else path
    with settings._UPDATE_LOCK, settings._settings_process_lock(path):
        data = settings.read_settings_strict(path)
        section = data.get("curation_preferences", {})
        if not isinstance(section, dict):
            raise ValueError("Preferências de curadoria inválidas")
        section[name] = value
        data["curation_preferences"] = section
        settings.save_settings(data, path)
