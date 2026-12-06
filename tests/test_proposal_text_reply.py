import importlib.util

import pytest

from test_work import ROOT
from test_work_coord import BOT_CHAT, OTHER_CHAT, _chat_db, asked, call, hermes, home, on, work


@pytest.mark.parametrize(('choices', 'text'), [(['Yes', 'No'], 'Wait, then ask me again.\nKeep  this spacing.'), (['Yes', 'No'], 'Yes'), (['Go', 'Stop'], 'approved'), (['Go', 'Stop'], 'declined')])
def test_card_text_reply_closes_only_that_proposal_and_wakes_its_chat(on, hermes, home, monkeypatch, choices, text):
    monkeypatch.setattr(work, 'WAKE_BATCH_S', 3600.0)
    asked(home)
    _chat_db(home, [(OTHER_CHAT, 'user', 'Ask me later', None)])
    card_id = call('work_propose', {'text': 'When should this run?', 'choices': choices}, session_id=OTHER_CHAT)['id']
    other_id = call('work_propose', {'text': 'Which timezone?'}, session_id=OTHER_CHAT)['id']
    shown = work.app_list(on.home)
    assert shown['counts']['questions'] == 2
    card = next(item for item in shown['coordination']['items'] if item['id'] == card_id)
    assert 'reply_text' in card['actions']
    assert work.app_act(on.home, card_id, 'reply_text', {'text': text, 'at': card['at'] + 1})['error'] == 'not_now'
    assert work.app_act(on.home, card_id, 'reply_text', {'text': '  ', 'at': card['at']})['error'] == 'missing'
    assert work.app_act(on.home, card_id, 'reply_text', {'text': text * 4000, 'at': card['at']})['error'] == 'too_long'
    body = {'text': text, 'at': card['at']}
    assert work.app_act(on.home, card_id, 'reply_text', body) == {'ok': True, 'id': card_id, 'status': 'answered', 'answer': text}
    assert work.app_act(on.home, card_id, 'reply_text', body)['error'] == 'not_now'
    assert work.app_list(on.home)['counts']['questions'] == 1
    assert on.proposal(other_id)['status'] == 'open'
    kept, = on.outbox_rows('', 'line_answer')
    assert kept['target'] == OTHER_CHAT
    assert text in kept['text'] and 'not an approval' in kept['text']
    work._send_wake(on.home, OTHER_CHAT)
    wake = on.outbox_rows('', 'wake')[-1]
    assert wake['target'] == OTHER_CHAT and text in wake['text'] and 'not an approval' in wake['text']


@pytest.mark.parametrize('asking_chat', [OTHER_CHAT, BOT_CHAT])
def test_chat_can_record_a_reply_outside_choices(on, hermes, home, monkeypatch, asking_chat):
    monkeypatch.setattr(work, 'WAKE_BATCH_S', 3600.0)
    monkeypatch.setattr(work, '_bot_chat_of', lambda _: BOT_CHAT)
    asked(home)
    text = 'Use  the overnight window.\nNot today.'
    _chat_db(home, [(OTHER_CHAT, 'user', text, None)])
    card_id = call('work_propose', {'text': 'Which time?', 'choices': ['Morning', 'Noon']}, session_id=asking_chat)['id']
    reply = call('work_propose', {'id': card_id, 'answer': text}, session_id=OTHER_CHAT)
    assert reply['status'] == 'answered'
    assert on.proposal(card_id)['answer'] == text


def test_explicit_in_chat_text_mode_never_coerces_approval_words():
    row = {'status': 'open'}
    assert work.work_coord.answer_given(row, 'approved', as_text=True) == ('answered', 'approved')
    assert work.work_coord.answer_given(row, 'approved') == ('approved', '')


def test_conduit_http_reply_is_recorded_and_reaches_asking_chat(on, hermes, home, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(work, 'WAKE_BATCH_S', 3600.0)
    asked(home)
    _chat_db(home, [(OTHER_CHAT, 'user', 'Ask my preference', None)])
    card_id = call('work_propose', {'text': 'When?', 'choices': ['Now', 'Tomorrow']}, session_id=OTHER_CHAT)['id']
    spec = importlib.util.spec_from_file_location('conduit_plugin_api_text_reply', ROOT / 'dashboard' / 'plugin_api.py')
    assert spec is not None and spec.loader is not None
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    monkeypatch.setattr(api.workstreams, '_work_tool', lambda: work)
    monkeypatch.setattr(api.core, '_calls_home', lambda: on.home)
    app = FastAPI()
    app.include_router(api.router, prefix='/api/plugins/conduit_push')
    with TestClient(app) as client:
        base = '/api/plugins/conduit_push/workstreams'
        payload = client.get(base).json()
        card = next(row for row in payload['coordination']['items'] if row['id'] == card_id)
        body = {'text': 'Next Friday after 4 ET.', 'at': card['at']}
        assert 'reply_text' in card['actions']
        path = f'{base}/{card_id}/reply_text'
        assert client.post(path, json={'text': body['text'], 'at': card['at'] - 5}).status_code == 409
        answer = client.post(path, json=body)
        assert answer.status_code == 200 and answer.json()['status'] == 'answered'
        assert client.get(base).json()['counts']['questions'] == 0
        assert client.post(path, json=body).status_code == 409
    work._send_wake(on.home, OTHER_CHAT)
    wake = on.outbox_rows('', 'wake')[-1]
    assert wake['target'] == OTHER_CHAT and body['text'] in wake['text'] and 'not an approval' in wake['text']
