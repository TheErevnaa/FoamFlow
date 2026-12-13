# -*- coding: utf-8 -*-
"""The signed client handshake routes (an extension of ``routes_v1``).

* ``GET  /v1/handshake`` (pairing token) -- a challenge: ``{challenge,
  expires_in, key_ids, algorithm, signs}``; lives ``CHALLENGE_SECONDS`` and can
  be answered once.
* ``POST /v1/handshake`` (pairing token) body ``{challenge, key_id,
  signature}`` -- the signature is Ed25519, base64, over
  ``foamflow-local-api-handshake-v1\\n<challenge>``. Success:
  ``{session_token, idle_timeout_s}``; send ``Authorization: Bearer
  <session_token>`` on every other route. Failure: 403
  ``client_not_trusted`` (``details.reason``: ``unknown_challenge``,
  ``unknown_key``, ``bad_signature``, ``bad_request``), or 429
  ``too_many_attempts`` while the failed-answer cool-down runs.
* ``DELETE /v1/handshake`` (session token) -- ends that session.

Imported only when the local API is switched on (it loads fastapi).
"""
from __future__ import annotations

import logging

# Module level on purpose: FastAPI resolves the annotations from this module's globals.
from fastapi import Depends, Request

from . import envelope
from .routes_v1 import ApiContext, ApiRefusal, _json_object, bearer, require_pairing_token, \
    require_trusted_client, respond

logger = logging.getLogger(__name__)


def extend(app, ctx: ApiContext) -> None:
    """Add the handshake routes; makes ``ctx.trust`` (the shipped keys) when
    the launch gave none."""
    if ctx.trust is None:
        from .client_trust import ClientTrust
        ctx.trust = ClientTrust.shipped()

    @app.get('/v1/handshake', dependencies=[Depends(require_pairing_token)])
    async def handshake_challenge():
        return respond(envelope.ok('handshake', ctx.trust.challenge()), 200)

    @app.post('/v1/handshake', dependencies=[Depends(require_pairing_token)])
    async def handshake_answer(request: Request):
        body = await _json_object(request, 'handshake')
        session, reason = ctx.trust.answer(body.get('challenge'), body.get('key_id'), body.get('signature'))
        if session is None:
            ctx.stats['refused'] += 1
            if reason == 'rate_limited':
                wait = max(1, int(ctx.trust.blocked_for() + 0.999))
                status, err = envelope.transport_error('too_many_attempts', details={'retry_after_s': wait},
                                                       op='handshake')
                raise ApiRefusal(status, err, {'Retry-After': str(wait)})
            logger.info('Local API: a handshake was refused (%s)', reason)
            status, err = envelope.transport_error(
                'client_not_trusted', "the signature is not a trusted key's, or the challenge expired or was "
                'spent; ask for a new one', {'reason': reason}, op='handshake')
            raise ApiRefusal(status, err)
        logger.info('Local API: a trusted client completed the handshake')
        return respond(envelope.ok('handshake', {'session_token': session,
                                                 'idle_timeout_s': ctx.trust.idle_timeout}), 200)

    @app.delete('/v1/handshake', dependencies=[Depends(require_trusted_client)])
    async def handshake_end(request: Request):
        ctx.trust.end_session(bearer(request) or '')
        return respond(envelope.ok('handshake', {'ended': True}), 200)


__all__ = ['extend']
