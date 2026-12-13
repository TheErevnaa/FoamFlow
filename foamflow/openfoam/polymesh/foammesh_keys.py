# -*- coding: utf-8 -*-
"""The content keys of ``.foammesh`` files, keyed by the header's ``keyId``.

FoamMesh encrypts the hand-over file with one of these keys
(FoamMesh's hand-off format note, G1). The table holds
the same bytes as FoamMesh's own table for the kind ``foammesh``.

Rules:

* Never print, log or write a key anywhere: not into a project, a log, a test
  report, evidence or a commit message.
* Rotation works as in FoamMesh: add the new key under a new id, ship, and
  only then does FoamMesh stop writing the old one. Old ids stay readable.
* FoamFlow is open source, so the key can be read from this file. The
  container stops ordinary users and other programs and refuses a changed
  file; the reader still checks every file it opens.
"""

CONTENT_KEYS: dict = {
    1: bytes.fromhex('7476ad065f6bb0db41f1521b4036ffb3361c42f0cb97c6e6793560aad4a1aff1'),
}
