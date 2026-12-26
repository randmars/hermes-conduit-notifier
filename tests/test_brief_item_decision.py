from uuid import uuid4

import pytest

from test_work import home, hermes, on, work  # noqa: F401

TASK = 't_abcdef01'
SCOPE = {'item': f'kanban:{TASK}', 'action': 'record-test-choice',
         'target': 'owned-test-artifact', 'artifact_revision': 'test-artifact-v1'}


@pytest.mark.parametrize('profile', ['default', 'brief-test'])
def test_brief_reads_same_native_event_without_choice_or_execution(on, tmp_path, monkeypatch, profile):
    from conduit_push import brief_item_decision as brief, item_decisions as native

    store = on if profile == 'default' else type(on)(tmp_path / 'profiles' / profile)
    store.set_meta('item_decisions_v1', '1')  # Temporary test store only.
    bound = {'profile': profile, 'scope': SCOPE}

    def reject_effect(*args, **kwargs):
        pytest.fail('brief reader tried to dispatch')

    monkeypatch.setattr(work, 'app_act', reject_effect)
    monkeypatch.setattr(work, '_queue_wake', reject_effect)
    pending = native.propose(store, SCOPE, 'Disposable record only', ['One', 'Two'], '',
                             before_create=lambda: None, max_open=2)
    proposal = pending['id']
    assert brief.read(store, profile=profile, scope=SCOPE) == {
        'status': 'pending', 'id': proposal, 'authorizes_execution': False}
    envelope = {**bound, 'event_id': str(uuid4()), 'choice': 'One',
                'binding': store.proposal(proposal)['decision_binding']}
    initial = native.record(store, proposal, envelope, actor='isolated-test-operator')
    assert native.record(store, proposal, envelope, actor='isolated-test-operator') == initial

    def expected(receipt):
        return {'status': 'recorded', 'id': proposal, 'event_id': receipt['event_id'],
                'current': True, 'authorizes_execution': False}

    assert brief.read(store, **bound) == expected(initial)
    assert brief.read(store, profile='other', scope=SCOPE) == {
        'status': 'unavailable', 'authorizes_execution': False}
    assert brief.read(store, profile=profile, scope={**SCOPE, 'artifact_revision': 'rev-2'}) == {
        'status': 'missing', 'authorizes_execution': False}
    assert brief.read(store, profile=profile, scope={**SCOPE, 'item': TASK}) == {
        'status': 'unavailable', 'authorizes_execution': False}
    replacement = {**envelope, 'event_id': str(uuid4()), 'choice': 'Two',
                   'replaces_event_id': initial['event_id']}
    current = native.record(store, proposal, replacement, actor='isolated-test-operator')
    assert native.record(store, proposal, envelope, actor='isolated-test-operator')['current'] is False
    assert brief.read(store, **bound) == expected(current)
    assert len(native.history(store, SCOPE)) == 2


def test_brief_missing_store_is_not_initialized(on, tmp_path):
    from conduit_push import brief_item_decision as brief

    blank = type(on)(tmp_path / 'unused')
    assert brief.read(blank, profile='default', scope=SCOPE) == {
        'status': 'unavailable', 'authorizes_execution': False}
    assert not blank.path.exists()
