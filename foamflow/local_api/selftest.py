# -*- coding: utf-8 -*-
"""The local API self-test, for a packaged build::

    python -m foamflow.local_api.selftest        (exit code 0 = every check passed)

or ``run()`` from the build's own entry point. It needs no window, no project
and no real key:

* a stand-in GUI loop in a thread and a small command registry (one echo
  operation) instead of the window's commands;
* a throwaway Ed25519 key pair made in memory, handed to the API over
  ``--api-trust-pipe`` exactly as a launching program would;
* a scratch settings folder, checked afterwards for discovery files.

One line per check, ``PASS`` or ``FAIL``, then ``SELFTEST PASS`` or
``SELFTEST FAIL``. Nothing secret is printed.
"""
from __future__ import annotations

import asyncio
import base64
import http.client
import json
import shutil
import socket
import sys
import tempfile
import threading
from pathlib import Path


class _Stop(Exception):
    pass


class _Loop:
    """An asyncio loop in a thread of its own, standing in for the window's GUI loop."""

    def __init__(self):
        self.loop = asyncio.new_event_loop() if sys.platform != 'win32' else asyncio.SelectorEventLoop()
        started = threading.Event()

        def run():
            asyncio.set_event_loop(self.loop)
            started.set()
            self.loop.run_forever()

        self.thread = threading.Thread(target=run, name='selftest-gui', daemon=True)
        self.thread.start()
        started.wait(5)

    def call(self, fn, timeout=60.0):
        async def wrapper():
            return fn()
        return asyncio.run_coroutine_threadsafe(wrapper(), self.loop).result(timeout)

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()


def _request(port, method, path, token=None, body=None):
    conn = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
    try:
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        data = None if body is None else json.dumps(body).encode()
        if data is not None:
            headers['Content-Type'] = 'application/json'
        conn.request(method, path, body=data, headers=headers)
        response = conn.getresponse()
        raw = response.read()
        return response.status, (json.loads(raw) if raw else None)
    finally:
        conn.close()


def _registry():
    from foamflow.commands.core import misc_ops
    from foamflow.commands.operations import Operation, Param
    from foamflow.commands.registry import Registry
    reg = Registry()
    reg.add_operation(Operation('selftest.echo', 'selftest', lambda value=None: {'value': value},
                                (Param('value', 'any', required=False),), result='object', needs_case=False))
    reg.add_operations(misc_ops.operations(reg))
    reg.families.append('selftest')
    return reg


def run(out=None) -> bool:
    """Run every check; True when all passed."""
    out = out or sys.stdout
    results = []

    def check(name, ok, note=''):
        results.append(bool(ok))
        out.write(f"{'PASS' if ok else 'FAIL'}  {name}{('  (' + note + ')') if note and not ok else ''}\n")
        out.flush()
        return ok

    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        from foamflow.commands.session import Session
        from foamflow.local_api import launch
        from foamflow.local_api.client_trust import LAUNCH_KEY_ID, signed_message
        from foamflow.local_api.trust_pipe import PipeParent
    except ImportError as error:
        check('the local API libraries import', False, f'missing {error.name}')
        out.write('SELFTEST FAIL\n')
        return False
    check('the local API libraries import', True)

    private = Ed25519PrivateKey.generate()
    public = base64.b64encode(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
    folder = Path(tempfile.mkdtemp(prefix='foamflow-selftest-'))
    gui = _Loop()
    parent = PipeParent()
    api = None
    try:
        parent.serve(public)
        request, _ = launch.parse_flags(['--api-trust-pipe', parent.name])
        check('--api-trust-pipe switches the API on', request.on and request.trust_pipe == parent.name)
        session = Session(registry=_registry())
        api = gui.call(lambda: launch.LocalApi(request, gui.loop, discovery_folder=folder,
                                               session=lambda: session))
        started = gui.call(api.start)
        if not check('the API starts', started, api.problem):
            raise _Stop()
        reply = parent.reply(30) or {}
        check('the endpoint and token come back over the pipe', reply.get('port') == api.port and reply.get('token'),
              parent.problem)
        port, pairing = api.port, reply.get('token')
        check('bound to 127.0.0.1 only', api._server._sock.getsockname()[0] == '127.0.0.1'
              and reply.get('host') == '127.0.0.1')
        check('pipe mode writes no discovery file', not any(folder.rglob('*.json')))

        status, _ = _request(port, 'GET', '/v1/health')
        check('GET /v1/health answers without a token', status == 200)
        status, _ = _request(port, 'POST', '/v1/ops/selftest.echo', body={})
        check('no token: 401', status == 401)
        status, body = _request(port, 'POST', '/v1/ops/selftest.echo', token=pairing, body={})
        check('the pairing token without a handshake: 403 client_not_trusted',
              status == 403 and (body or {}).get('error', {}).get('code') == 'client_not_trusted')

        status, body = _request(port, 'GET', '/v1/handshake', token=pairing)
        challenge = (body or {}).get('result', {}).get('challenge', '')
        forged = 'F' * 43
        status, _ = _request(port, 'POST', '/v1/handshake', token=pairing, body={
            'challenge': forged, 'key_id': LAUNCH_KEY_ID,
            'signature': base64.b64encode(private.sign(signed_message(forged))).decode()})
        check('a forged challenge: 403', status == 403)
        other = Ed25519PrivateKey.generate()
        status, _ = _request(port, 'POST', '/v1/handshake', token=pairing, body={
            'challenge': challenge, 'key_id': LAUNCH_KEY_ID,
            'signature': base64.b64encode(other.sign(signed_message(challenge))).decode()})
        check('a key not trusted: 403', status == 403)
        status, _ = _request(port, 'POST', '/v1/handshake', token=pairing, body={
            'challenge': challenge, 'key_id': LAUNCH_KEY_ID,
            'signature': base64.b64encode(private.sign(signed_message(challenge))).decode()})
        check('a spent challenge: 403', status == 403)

        status, body = _request(port, 'GET', '/v1/handshake', token=pairing)
        challenge = (body or {}).get('result', {}).get('challenge', '')
        status, body = _request(port, 'POST', '/v1/handshake', token=pairing, body={
            'challenge': challenge, 'key_id': LAUNCH_KEY_ID,
            'signature': base64.b64encode(private.sign(signed_message(challenge))).decode()})
        session_token = (body or {}).get('result', {}).get('session_token')
        check('a signed challenge wins a session', status == 200 and bool(session_token))
        status, body = _request(port, 'POST', '/v1/ops/selftest.echo', token=session_token, body={'value': 3})
        check('a signed session: 200', status == 200 and (body or {}).get('result', {}).get('value') == 3)

        record = gui.call(api.stop)
        check('the API stops gracefully', bool(record and record.get('graceful')))
        with socket.socket() as s:
            try:
                s.bind(('127.0.0.1', port))
                released = True
            except OSError:
                released = False
        check('the port is released', released)
        check('still no discovery file after the stop', not any(folder.rglob('*.json')))
    except _Stop:
        pass
    except Exception as error:                               # noqa: BLE001
        check('the self-test ran to its end', False, type(error).__name__)
    finally:
        if api is not None and api.active:
            try:
                gui.call(api.stop)
            except Exception:                                # noqa: BLE001
                pass
        parent.close()
        gui.close()
        shutil.rmtree(folder, ignore_errors=True)
    passed = all(results)
    out.write('SELFTEST PASS\n' if passed else 'SELFTEST FAIL\n')
    return passed


def main() -> int:
    return 0 if run() else 1


if __name__ == '__main__':
    sys.exit(main())
