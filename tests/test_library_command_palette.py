from types import SimpleNamespace
import threading

from tradutor_pgn import command_palette


def make_library():
    calls = []
    names = ("focus_search", "clear_filters", "refresh", "previous_page", "next_page",
             "first_page_shortcut", "last_page_shortcut", "check_filtered_integrity", "inspect_staging_details",
             "verify_staging", "inspect_recent_staging", "inspect_recent_staging_details",
             "verify_recent_staging", "recover_staging", "quarantine_staging", "open_library_folder",
             "inspect_staging", "cancel_loading",
             "cancel_integrity", "cancel_review_progress", "clear_source_filter", "clear_target_filter",
             "clear_provider_filter")
    library = SimpleNamespace(
        loading=False, closed=False, verifying=False, _batch_verifying=False,
        loading_progress=False, page_index=1, page_count=3,
        _load_cancel=threading.Event(), _integrity_cancel=threading.Event(), _progress_cancel=threading.Event(),
        source_filter=SimpleNamespace(get=lambda: "Origem: Todos"),
        target_filter=SimpleNamespace(get=lambda: "Destino: Todos"),
        provider_filter=SimpleNamespace(get=lambda: "Motor: Todos"),
        _filtered_bundles=lambda: [object()],
        **{name: lambda name=name: calls.append(name) for name in names},
    )
    return library, calls


def test_library_palette_search_and_delegation():
    library, calls = make_library()
    commands = command_palette.library_commands(library)
    assert len(commands) == 23
    assert [item.id for item in command_palette.filter_commands(commands, "ctrl+f")] == ["search"]
    for command in commands[:16]:
        assert command_palette.run_library_command(library, command.id) is None
    assert calls == ["focus_search", "clear_filters", "refresh", "previous_page", "next_page",
                     "first_page_shortcut", "last_page_shortcut", "check_filtered_integrity", "inspect_staging_details",
                     "verify_staging", "inspect_recent_staging", "inspect_recent_staging_details",
                     "verify_recent_staging", "recover_staging", "quarantine_staging", "open_library_folder"]


def test_pagination_and_verification_are_rechecked_before_execution():
    library, calls = make_library()
    library.page_index = 0
    assert command_palette.run_library_command(library, "previous")
    assert command_palette.run_library_command(library, "first")
    library.loading = True
    assert command_palette.run_library_command(library, "refresh")
    assert command_palette.run_library_command(library, "next")
    assert command_palette.run_library_command(library, "verify")
    library.loading = False
    library._filtered_bundles = lambda: []
    assert command_palette.run_library_command(library, "verify")
    assert calls == []


def test_palette_cancellation_requires_current_active_operation():
    library, calls = make_library()
    for name in ("cancel_loading", "cancel_integrity", "cancel_progress"):
        assert command_palette.run_library_command(library, name)
    library.loading = True
    assert command_palette.run_library_command(library, "cancel_loading") is None
    library._load_cancel.set()
    assert command_palette.run_library_command(library, "cancel_loading")
    library.verifying = True
    assert command_palette.run_library_command(library, "cancel_integrity") is None
    library._integrity_cancel.set()
    assert command_palette.run_library_command(library, "cancel_integrity")
    library.loading_progress = True
    assert command_palette.run_library_command(library, "cancel_progress") is None
    library._progress_cancel.set()
    assert command_palette.run_library_command(library, "cancel_progress")
    assert calls == ["cancel_loading", "cancel_integrity", "cancel_review_progress"]


def test_palette_offers_old_staging_and_individual_filter_resets():
    library, calls = make_library()
    assert command_palette.run_library_command(library, "staging") is None
    for command, field in (("clear_source", "source_filter"), ("clear_target", "target_filter"),
                           ("clear_provider", "provider_filter")):
        assert command_palette.run_library_command(library, command)
        setattr(library, field, SimpleNamespace(get=lambda: "selecionado"))
        assert command_palette.run_library_command(library, command) is None
    assert calls == ["inspect_staging", "clear_source_filter", "clear_target_filter", "clear_provider_filter"]


def test_library_reasons_follow_loading_paging_and_busy_state():
    library, calls = make_library()

    def reasons():
        return {item.id: item.reason for item in command_palette.library_commands(library) if item.reason}

    idle = {
        "cancel_loading": "Nenhuma leitura ativa para cancelar.",
        "cancel_integrity": "Nenhuma verificação individual ativa para cancelar.",
        "cancel_progress": "Nenhuma consulta de progresso ativa para cancelar.",
        "clear_source": "O filtro de origem já inclui todos.",
        "clear_target": "O filtro de destino já inclui todos.",
        "clear_provider": "O filtro de motor já inclui todos.",
    }
    assert reasons() == idle
    library.page_index = 2
    assert reasons() == {**idle, "next": "Já está na última página.", "last": "Já está na última página."}
    library.page_index, library.page_count = 0, 1
    edge = {"previous": "Já está na primeira página.", "first": "Já está na primeira página.",
            "next": "Já está na última página.", "last": "Já está na última página."}
    assert reasons() == {**idle, **edge}
    busy = "Aguarde a operação em andamento."
    for flag in ("verifying", "_batch_verifying", "loading_progress"):
        setattr(library, flag, True)
        expected = {**idle, **edge, "verify": busy, "staging_recover": busy, "staging_quarantine": busy}
        if flag == "verifying":
            del expected["cancel_integrity"]
        if flag == "loading_progress":
            del expected["cancel_progress"]
        assert reasons() == expected
        setattr(library, flag, False)
    library.loading = True
    waiting = "Aguarde a leitura da biblioteca."
    expected = {**idle, "refresh": waiting, "previous": waiting, "next": waiting, "first": waiting,
                "last": waiting, "verify": busy, "staging_recover": busy, "staging_quarantine": busy}
    del expected["cancel_loading"]
    assert reasons() == expected
    library.loading = False
    library._filtered_bundles = lambda: []
    assert reasons()["verify"] == "Nenhum pacote corresponde aos filtros."
    assert calls == []