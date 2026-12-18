from types import SimpleNamespace
from threading import Event

from tradutor_pgn.command_palette import commands_for, filter_commands, run_command


def fake_app(path='', busy=False):
    calls = []
    app = SimpleNamespace(source_path=SimpleNamespace(get=lambda: path), is_processing=busy)
    app.pause_flag = Event()
    app.cancel_flag = Event()
    app.retry_button = SimpleNamespace(cget=lambda _: 'disabled')
    for name in ('select_file', 'select_directory', 'start_translation', 'open_translation_library',
                 'open_glossary_window', 'open_settings_window', 'review_last_run', 'export_tmx', 'verify_user_data',
                 'open_edit_window', 'retry_failed_translation', 'pause_translation', 'resume_translation', 'cancel_translation'):
        setattr(app, name, lambda name=name: calls.append(name))
    return app, calls


def test_palette_offers_frequent_actions_and_metrics_export():
    app, _ = fake_app()
    assert {item.id for item in commands_for(app)} == {'file', 'start', 'library', 'glossary', 'settings',
                                                        'directory', 'review', 'new_rule', 'export_tmx', 'verify_data',
                                                        'edit_translations', 'retry', 'pause', 'resume', 'cancel', 'export_metrics'}


def test_search_accepts_accents_case_and_multiple_terms():
    app, _ = fake_app()
    assert [c.id for c in filter_commands(commands_for(app), 'ABRIR GLOSSARIO')] == ['glossary']
    assert [c.id for c in filter_commands(commands_for(app), 'traducao iniciar')] == ['start']
    assert not filter_commands(commands_for(app), 'nao existe')


def test_start_explains_missing_path_and_does_not_execute():
    app, calls = fake_app()
    start = next(c for c in commands_for(app) if c.id == 'start')
    assert 'arquivo' in start.reason.lower()
    assert run_command(app, 'start') == start.reason
    assert calls == []


def test_running_state_is_checked_again_when_command_is_executed(tmp_path):
    source = tmp_path / 'partida.pgn'
    source.write_text('x')
    app, calls = fake_app(str(source))
    assert next(c for c in commands_for(app) if c.id == 'start').reason is None
    app.is_processing = True
    assert 'andamento' in run_command(app, 'start').lower()
    assert calls == []
    app.is_processing = False
    assert run_command(app, 'start') is None
    assert calls == ['start_translation']


def test_each_action_delegates_to_existing_application_command():
    app, calls = fake_app()
    for command_id in ('file', 'library', 'glossary', 'settings'):
        assert run_command(app, command_id) is None
    assert calls == ['select_file', 'open_translation_library', 'open_glossary_window', 'open_settings_window']


def test_directory_and_export_delegate_to_existing_actions():
    app, calls = fake_app()
    assert run_command(app, 'directory') is None
    assert run_command(app, 'export_tmx') is None
    assert calls == ['select_directory', 'export_tmx']


def test_review_requires_a_last_run_and_rechecks_before_execution():
    app, calls = fake_app()
    assert 'execução' in run_command(app, 'review')
    app.last_run = {'files': ['game.pgn']}
    assert next(c for c in commands_for(app) if c.id == 'review').reason is None
    app.last_run = None
    assert run_command(app, 'review')
    assert calls == []
    app.last_run = {'files': ['game.pgn']}
    assert run_command(app, 'review') is None
    assert calls == ['review_last_run']


def test_data_check_prevents_a_second_concurrent_verification():
    app, calls = fake_app()
    app._data_verification_active = True
    assert 'andamento' in run_command(app, 'verify_data')
    assert calls == []
    app._data_verification_active = False
    assert run_command(app, 'verify_data') is None
    assert calls == ['verify_user_data']


def test_new_rule_uses_editor_new_entry_flow(monkeypatch):
    from tradutor_pgn import command_palette
    app, _ = fake_app()
    calls = []
    editor = SimpleNamespace(new_entry=lambda: calls.append('new_entry'))
    monkeypatch.setattr(command_palette, '_open_glossary_editor', lambda actual: editor if actual is app else None)
    assert run_command(app, 'new_rule') is None
    assert calls == ['new_entry']


def test_edit_translations_opens_existing_editor():
    app, calls = fake_app()
    assert run_command(app, 'edit_translations') is None
    assert calls == ['open_edit_window']


def test_retry_uses_the_existing_button_state_and_rechecks_before_execution():
    app, calls = fake_app()
    assert run_command(app, 'retry')
    app.retry_button = SimpleNamespace(cget=lambda _: 'normal')
    assert next(c for c in commands_for(app) if c.id == 'retry').reason is None
    app.is_processing = True
    assert 'andamento' in run_command(app, 'retry')
    app.is_processing = False
    assert run_command(app, 'retry') is None
    assert calls == ['retry_failed_translation']


def test_pause_and_resume_follow_processing_and_pause_state():
    app, calls = fake_app()
    assert run_command(app, 'pause') and run_command(app, 'resume')
    app.is_processing = True
    assert run_command(app, 'pause') is None
    assert run_command(app, 'resume')
    app.pause_flag.set()
    assert run_command(app, 'pause')
    assert run_command(app, 'resume') is None
    assert calls == ['pause_translation', 'resume_translation']


def test_cancel_requires_active_translation_and_refuses_repeat():
    app, calls = fake_app()
    assert run_command(app, 'cancel')
    app.is_processing = True
    assert run_command(app, 'cancel') is None
    app.cancel_flag.set()
    assert run_command(app, 'cancel')
    assert run_command(app, 'pause') and run_command(app, 'resume')
    assert calls == ['cancel_translation']


def _reasons(commands):
    return {item.id: item.reason for item in commands if item.reason is not None}


IDLE = 'Nenhuma tradução está em andamento.'
STOPPING = 'O cancelamento já foi solicitado.'
RUNNING = 'Há uma tradução em andamento.'


def test_main_reasons_follow_every_application_state(tmp_path):
    app, calls = fake_app()
    assert _reasons(commands_for(app)) == {
        'start': 'Selecione um arquivo ou pasta PGN.',
        'retry': 'Não há falhas disponíveis para reprocessar.',
        'pause': IDLE, 'resume': IDLE, 'cancel': IDLE,
        'review': 'Nenhuma execução registrou arquivos para revisão.',
        'export_metrics': 'Nenhuma execução nesta janela para exportar.',
    }
    app.source_path = SimpleNamespace(get=lambda: f'  {tmp_path / "falta.pgn"}  ')
    app.last_run = {'files': []}
    app._translation_metrics = {}
    app._data_verification_active = True
    app.retry_button = SimpleNamespace(cget=lambda _: 'normal')
    assert _reasons(commands_for(app)) == {
        'start': 'O arquivo ou pasta selecionado não existe.',
        'pause': IDLE, 'resume': IDLE, 'cancel': IDLE,
        'review': 'Nenhuma execução registrou arquivos para revisão.',
        'verify_data': 'A verificação de dados já está em andamento.',
    }
    app.source_path = SimpleNamespace(get=lambda: str(tmp_path))
    app.last_run = {'files': ['a.pgn']}
    app._data_verification_active = False
    app.is_processing = True
    assert _reasons(commands_for(app)) == {'start': RUNNING, 'retry': RUNNING,
                                           'resume': 'A tradução não está pausada.'}
    app.pause_flag.set()
    assert _reasons(commands_for(app)) == {'start': RUNNING, 'retry': RUNNING,
                                           'pause': 'A tradução já está pausada.'}
    app.cancel_flag.set()
    assert _reasons(commands_for(app)) == {'start': RUNNING, 'retry': RUNNING,
                                           'pause': STOPPING, 'resume': STOPPING, 'cancel': STOPPING}
    app.last_run = ['a.pgn']
    assert commands_for(app)[9].reason == 'Nenhuma execução registrou arquivos para revisão.'
    assert calls == []


def test_glossary_reasons_follow_editor_state():
    from tradutor_pgn.command_palette import glossary_commands
    assert _reasons(glossary_commands()) == {}
    no_import = 'Nenhuma importação concluída nesta janela.'
    empty_filter = 'Não há regras no filtro atual.'
    marked = 'Não há regras marcadas.'
    assert _reasons(glossary_commands(SimpleNamespace())) == {
        'mark_selected': 'Selecione uma regra para marcar.', 'mark_filtered': empty_filter,
        'clear_marked': marked, 'copy_marked_summary': marked, 'bulk_priority': marked,
        'bulk_scope': marked, 'bulk_type': marked, 'bulk_delete': marked,
        'copy_import_report': no_import, 'save_import_report': no_import,
    }
    state = SimpleNamespace(filtered_indices=[], selected_index=None, selected_id=None, marked_ids=())
    editor = SimpleNamespace(state=state, buttons={'Salvar': SimpleNamespace(cget=lambda _: 'disabled')},
                             last_import_result=object())
    assert _reasons(glossary_commands(editor)) == {
        'save': 'Salvar está indisponível no estado atual do glossário.',
        'previous': empty_filter, 'next': empty_filter,
        'mark_selected': 'Selecione uma regra para marcar.', 'mark_filtered': empty_filter,
        'clear_marked': marked, 'copy_marked_summary': marked, 'bulk_priority': marked,
        'bulk_scope': marked, 'bulk_type': marked, 'bulk_delete': marked,
    }
    editor.buttons = {'Salvar': SimpleNamespace(cget=lambda _: 'normal')}
    state.filtered_indices, state.selected_index, state.selected_id, state.marked_ids = [2, 5, 7], 5, 9, (9,)
    assert _reasons(glossary_commands(editor)) == {}
    state.selected_index = 2
    assert _reasons(glossary_commands(editor)) == {'previous': 'Esta é a primeira regra do filtro.'}
    state.selected_index = 7
    assert _reasons(glossary_commands(editor)) == {'next': 'Esta é a última regra do filtro.'}
    state.selected_index = 4
    assert _reasons(glossary_commands(editor)) == {}
    state.filtered_indices, state.selected_index = [3], 3
    assert _reasons(glossary_commands(editor)) == {'previous': 'Esta é a primeira regra do filtro.',
                                                   'next': 'Esta é a última regra do filtro.'}


def test_review_reasons_follow_editor_state():
    from tradutor_pgn.command_palette import review_commands
    assert _reasons(review_commands()) == {}
    row = 'Selecione uma tradução para usar este comando.'
    row_ids = ('save', 'verify', 'history', 'previous', 'next', 'verify_next', 'context_comparison',
               'pending', 'copy_original', 'restore', 'select_row', 'bookmark_save', 'apply_suggestion',
               'preview_suggestions', 'review_reject', 'review_doubt', 'review_clear_status',
               'review_reject_next', 'review_doubt_next', 'review_save_note', 'review_find_next')
    no_page = 'Não há traduções na página atual.'
    no_marked = 'Não há traduções marcadas.'
    editor = SimpleNamespace(current={'id': None})
    assert _reasons(review_commands(editor)) == {
        **{command_id: row for command_id in row_ids},
        'back': 'Não há ponto anterior para retornar.',
        'board': 'Não há posição disponível para esta linha.',
        'occurrences': 'Esta tradução não possui múltiplas posições disponíveis.',
        'repeated': 'Escolha um arquivo no filtro Arquivo.',
        'select_page': no_page, 'select_filtered': no_page,
        'clear_selection': no_marked, 'verify_selection': no_marked, 'export_selection': no_marked,
    }
    state = SimpleNamespace(history_stack=[1], rows=[1], selected_ids={1}, selected_suggestion=1)
    editor = SimpleNamespace(current={'id': 4}, state=state, board_fen='fen', origin_occurrences=2,
                             selected_source_file=lambda: 'livro.pgn', current_suggestions=('a', 'b'))
    assert _reasons(review_commands(editor)) == {}
    editor.origin_occurrences = 1
    state.selected_suggestion = 2
    assert _reasons(review_commands(editor)) == {
        'occurrences': 'Esta tradução não possui múltiplas posições disponíveis.',
        'apply_suggestion': 'Selecione uma sugestão disponível.',
    }
    state.selected_suggestion = '1'
    assert _reasons(review_commands(editor))['apply_suggestion'] == 'Selecione uma sugestão disponível.'
    state.selected_suggestion = 0
    editor.current_suggestions = ()
    assert _reasons(review_commands(editor)) == {
        'occurrences': 'Esta tradução não possui múltiplas posições disponíveis.',
        'apply_suggestion': 'Selecione uma sugestão disponível.',
        'preview_suggestions': 'Não há sugestões disponíveis.',
    }