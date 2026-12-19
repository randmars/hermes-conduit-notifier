"""Authenticated Decision Desk taps, executed by the native Conduit owner."""
import asyncio
from contextlib import contextmanager, closing, ExitStack
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time

OP = re.compile(r'[a-zA-Z0-9_-]{43}')
SESSION = re.compile(r'local-[a-f0-9]{64}|[0-9]{8}_[0-9]{6}_[a-f0-9]{6}')
PATH = re.compile(r'(?:/p/([^/]+))?/v1/desk/interruptions(?:/([a-zA-Z0-9_-]{43}))?')
DESK = Path.home() / 'stud-jobs/desk/data/desk.db'


def authorized(raw, operation):
    # A profile API key alone cannot authorize a click. The signed-in Desk
    # handler records an exact request digest only while the tap is in flight.
    with closing(sqlite3.connect(DESK.as_uri()+'?mode=ro', uri=True, timeout=1)) as db:
        row = db.execute('SELECT value FROM meta WHERE key=?', ('desk-interrupt:'+operation,)).fetchone()
    proof = json.loads(row[0]) if row else {}
    return proof.get('expires', 0) > time.time()*1000 and proof.get('hash') == hashlib.sha256(raw).hexdigest()


def valid(b, profile):
    if not isinstance(b, dict) or b.get('profile') != profile or b.get('expectedStatus') != 'interrupted':
        return False
    fields = {'operationId','profile','ref','session','expectedStatus','updatedAt','command'}
    if b.get('command') == 'send':
        fields.add('text')
        if not isinstance(b.get('text'), str) or not b['text'].strip() or len(b['text']) > 16000:
            return False
    elif b.get('command') not in ('continue','stop'):
        return False
    return (set(b) == fields and isinstance(b['operationId'], str) and OP.fullmatch(b['operationId'])
            and isinstance(b['ref'],str) and re.fullmatch(r'W[0-9]{1,18}', b['ref'])
            and isinstance(b['session'],str) and SESSION.fullmatch(b['session'])
            and type(b['updatedAt']) in (int,float) and 0 < b['updatedAt'] < 1e12)


def receipt(store, op):
    return {'operationId':op, 'state':store.get_meta('desk-op:'+op, 'unknown')}


def execute(owner, home, b, raw):
    op = b['operationId']
    refused = {'operationId':op,'state':'refused'}
    if not valid(b, owner.work_broker.profile_of(home)) or not authorized(raw, op):
        return refused
    key = 'desk-op:'+op

    class Admission(owner.work_store.Store):
        # Share the native BEGIN IMMEDIATE through the interruption check,
        # outbox insertion and slot reservation. Release before broker I/O.
        connection = None

        @contextmanager
        def _db(self, write=True):
            if self.connection is not None:
                yield self.connection
            else:
                with super()._db(write) as db:
                    yield db

        def reopen(self, *args, **kwargs):
            result = super().reopen(*args, **kwargs)
            self.connection = None
            admission.close()
            return result

        def update(self, *args, **kwargs):
            result = super().update(*args, **kwargs)
            if self.connection is not None and kwargs.get('status') == 'stopped':
                if result:
                    self.set_meta(key, 'settled')
                self.connection = None
                admission.close()
            return result

    store = Admission(home)
    with owner._app_lock:
        with ExitStack() as admission:
            store.connection = admission.enter_context(store._transaction(True))
            if store.get_meta(key):
                return receipt(store, op)
            row = store.get(b['ref'])
            if (not row or row.kind != 'workstream' or row.closed_at or row.status != 'interrupted'
                    or row.session_id != b['session'] or row.updated_at != b['updatedAt']
                    or not authorized(raw, op) or owner.work_broker.unavailable_reason()):
                return refused
            store.set_meta(key, 'unknown')
            body = {'interrupt_revision':row.updated_at}
            if b['command'] == 'send':
                body['text'] = b['text']
            result = owner._app_act(store, owner.work_broker.Broker(home), row.ref, b['command'], body)
            if result.get('ok'):
                state = 'settled'
            elif result.get('error') in ('busy','not_now','missing','too_long','no_such_work'):
                state = 'refused'
            else:
                state = 'unknown'
            store.set_meta(key, state)
            return receipt(store, op)


def wire(app, adapter):
    from aiohttp import web
    from hermes_constants import get_hermes_home
    from . import work_tool

    @web.middleware
    async def route(request, handler):
        match = PATH.fullmatch(request.path)
        if not match:
            return await handler(request)
        if request.remote not in ('127.0.0.1','::1') or not adapter._expected_api_key():
            raise web.HTTPForbidden()
        error = adapter._check_auth(request)
        if error is not None:
            return error
        home = Path(get_hermes_home())
        profile = work_tool.work_broker.profile_of(home)
        if (match[1] or 'default') != profile or request.query_string:
            raise web.HTTPBadRequest()
        owner = work_tool.copy_for(home) or work_tool
        op = match[2]
        if request.method == 'GET' and not op:
            return web.json_response({'profile':profile,'version':1,'available':
                not owner.work_broker.unavailable_reason() and DESK.is_file()})
        if request.method == 'GET' and op:
            return web.json_response(await asyncio.to_thread(receipt, owner.work_store.Store(home), op))
        if request.method != 'POST' or op or request.content_type != 'application/json':
            raise web.HTTPBadRequest()
        raw = await request.read()
        if len(raw)>100000:
            raise web.HTTPBadRequest()
        try:
            b = json.loads(raw)
        except ValueError:
            raise web.HTTPBadRequest()
        if not valid(b, profile):
            raise web.HTTPBadRequest()
        return web.json_response(await asyncio.to_thread(execute, owner, home, b, raw))

    # Last middleware is inside Hermes' authenticated profile scope, before
    # the platform's wildcard ingress handler for secondary profiles.
    app.middlewares.append(route)
