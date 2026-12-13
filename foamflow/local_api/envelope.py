# -*- coding: utf-8 -*-
"""The JSON envelope of every answer, and the error-code to HTTP-status table.

Success (the command layer's own ``execute`` form)::

    {"ok": true, "op": "<operation id>", "result": <JSON>}

Failure::

    {"ok": false, "op": "<operation id or null>",
     "error": {"code": "<stable code>", "message": "...", "details": {...}, "field": "..."}}

The command layer's codes (``foamflow.commands.errors.CODES``) keep their
names; the HTTP status is chosen from ``STATUS``. The transport adds a few
codes of its own (``TRANSPORT_CODES``) for refusals made before a command
runs. Imports no web library.
"""
from __future__ import annotations

from typing import Optional

# command-layer code -> HTTP status
STATUS = {
    'validation_failed': 422,
    'not_found': 404,
    'conflict': 409,
    'precondition_failed': 412,
    'not_applicable': 422,
    'no_case': 409,
    'busy': 409,
    'confirm_required': 428,
    'persistence_failed': 500,
    'cancelled': 409,
    'execution_failed': 500,
    'not_ready': 503,
    'internal_error': 500,
    'timeout': 504,                 # raised by the transport when the window does not answer in time
}

# transport code -> (HTTP status, meaning)
TRANSPORT_CODES = {
    'bad_request': (400, 'the body is not a JSON object'),
    'unauthorized': (401, 'the bearer token is missing or wrong'),
    'client_not_trusted': (403, 'this window answers only trusted clients: GET /v1/handshake with the '
                                'pairing token, sign the challenge, POST it back and use the session token'),
    'too_many_attempts': (429, 'too many failed handshakes; wait and ask for a new challenge'),
    'host_not_allowed': (421, 'the Host header is not 127.0.0.1 or localhost'),
    'origin_not_allowed': (403, 'a request from a web page of another origin'),
    'path_not_allowed': (403, 'a path parameter lies outside the folders the local API may use'),
    'route_not_found': (404, 'no such route'),
    'method_not_allowed': (405, 'the route does not take this method'),
    'payload_too_large': (413, 'the request body is larger than the limit'),
}

ACCEPTED = 202          # a long-running operation answered with a job


def ok(op: Optional[str], result) -> dict:
    return {'ok': True, 'op': op, 'result': result}


def error(op: Optional[str], code: str, message: str, details: Optional[dict] = None,
          field: Optional[str] = None) -> dict:
    err = {'code': code, 'message': message, 'details': dict(details or {})}
    if field is not None:
        err['field'] = field
    return {'ok': False, 'op': op, 'error': err}


def transport_error(code: str, message: str = '', details: Optional[dict] = None, op: Optional[str] = None):
    """``(status, body)`` for a refusal the transport makes itself: a
    ``TRANSPORT_CODES`` code, or a command-layer code it raises before or
    instead of a command (``timeout``, ``not_ready``)."""
    if code in TRANSPORT_CODES:
        status, meaning = TRANSPORT_CODES[code]
    else:
        from foamflow.commands.errors import CODES
        status, meaning = STATUS[code], CODES[code]
    return status, error(op, code, message or meaning, details)


def status_of(body: dict, *, accepted: bool = False) -> int:
    """The HTTP status for an envelope."""
    if body.get('ok'):
        return ACCEPTED if accepted else 200
    code = (body.get('error') or {}).get('code', 'internal_error')
    if code in STATUS:
        return STATUS[code]
    if code in TRANSPORT_CODES:
        return TRANSPORT_CODES[code][0]
    return 500


__all__ = ['STATUS', 'TRANSPORT_CODES', 'ACCEPTED', 'ok', 'error', 'transport_error', 'status_of']
