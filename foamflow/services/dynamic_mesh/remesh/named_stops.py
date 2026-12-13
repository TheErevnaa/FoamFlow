"""What a named stop of a moving-body remesh run means and which setting to change (WP8.4).

A named stop is a controlled end of the run, not a crash: the case is left at the last accepted event, and the next
Run continues from there once the cause is dealt with. The driver names five stops (``driver.NAMED_STOPS``); a run
that fails for any other reason is a plain failure and gets no entry here.

``explain`` turns the stop's reason text (``contact: wall - body 'b' is ...``) into a ``StopExplanation`` the
Run page and the Results event timeline show: a title, what happened, the setting(s) to change (GUI labels as
they appear on the Moving-Body Remeshing panel, tab named) and what the next Run does.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from foamflow.services.dynamic_mesh.remesh.driver import NAMED_STOPS, named_stop_kind


@dataclass
class StopExplanation:
    kind: str                                  # contact | boundary | disk | budget | drift
    title: str
    reason: str                                # the stop's own text, as the driver wrote it
    meaning: str
    settings: list = field(default_factory=list)   # [(GUI label, tab, advice)]
    after: str = 'The case is at the last accepted event. Change the setting, then Run again to continue.'

    def text(self) -> str:
        lines = [self.title, self.reason, '', self.meaning]
        if self.settings:
            lines.append('')
            lines.append('Setting to change:')
            lines.extend(f'  - {label} ({tab} tab): {advice}' for label, tab, advice in self.settings)
        lines += ['', self.after]
        return '\n'.join(lines)

    def short(self) -> str:
        """One line for a status row: the title and the first setting to change."""
        first = f' Change: {self.settings[0][0]}.' if self.settings else ''
        return f'{self.title}: {self.reason}{first}'


# kind -> (title, meaning, settings)
_TABLE = {
    'contact': (
        'Stopped: bodies too close to a wall or to each other',
        'The gap between a moving body and a wall (or another body) fell below what the remesher can resolve '
        'with the cells it keeps there, so no valid window can be built. The mesh is not allowed to collapse '
        'the gap, so the run stops here instead of producing a bad mesh.',
        [('Contact gap (cell sizes)', 'Layers & Contact',
          'lower it to let the bodies come closer before stopping (the cells across the gap must still hold)'),
         ('Cells across a gap', 'Remeshing',
          'raise it for a finer mesh in the gap, which lets a narrower gap be resolved'),
         ('Minimum buffer cells (floor)', 'Layers & Contact', 'lower it so adaptive narrowing may thin the buffer more'),
         ('Body motion', 'Dynamic Mesh', 'a motion that really closes the gap needs a contact treatment of its own')]),
    'boundary': (
        'Stopped: body reached an open boundary',
        'A body came so close to an open boundary patch (inlet, outlet, far field) that the window around it '
        'would have to cross the boundary. A body crossing an open boundary is not supported.',
        [('Domain size', 'Mesh',
          'the domain must leave room for the whole motion: enlarge it or shorten the simulated motion'),
         ('Contact gap (cell sizes)', 'Layers & Contact', 'lower it only if the body stays inside the domain')]),
    'disk': (
        'Stopped: out of disk space',
        'The next chunk or event would take the case folder over its disk budget, or would leave less free '
        'space than the floor on the run drive. The run stopped before writing so no data is lost.',
        [('Disk budget for the case (GB)', 'General (Storage)', 'raise it, or 0 for no budget'),
         ('Free space to keep (GB)', 'General (Storage)', 'lower the floor, or free space on the drive'),
         ('Old time directories', 'General (Storage)',
          'compress, move to another drive, or delete the old time directories to free space'),
         ('Time directories kept', 'General (Run mode)', 'keep fewer time directories')]),
    'budget': (
        'Stopped: total cell limit reached',
        'The remeshed mesh would hold more cells than the total-cell limit. The window grows as the body '
        'travels and the trail of fine cells behind it is not released fast enough.',
        [('Total cell limit (0 = off)', 'General (Run mode)', 'raise the limit'),
         ('Release trail beyond (outerDistances, 0 = off)', 'Remeshing',
          'set a distance (3 is a start) so fine cells far behind the body return to the background size'),
         ('Background cell size (m, 0 = automatic)', 'Remeshing', 'a coarser background gives a smaller mesh')]),
}

_TABLE['drift'] = (
    'Stopped: cumulative conservation drift over the limit',
    'Every accepted event changes the volume of the replaced region by a small amount, and with the "preserve constants" '
    'policy the window integral of mass, momentum and energy follows it. The amounts of the events add up; their '
    'sum went over the limit set on the Acceptance tab, so the run stops after the last accepted event instead of '
    'drifting on silently.',
    [('Max cumulative drift (%, 0 = off)', 'Acceptance', 'raise it only if the drift is acceptable for the study'),
     ('Volume mismatch policy', 'Transfer', 'conserve the integral keeps the integrals exact and shifts uniform fields'),
     ('Volume tolerance (%)', 'Acceptance', 'a smaller per-event tolerance rejects the worse rebuilds')])
assert set(_TABLE) == set(NAMED_STOPS), 'a named stop was added to the driver without an explanation'


def explain(reason: str, kind: str = '') -> 'StopExplanation | None':
    """The explanation of the named stop in ``reason`` (``kind`` when the record already carries it), else None."""
    kind = kind or named_stop_kind(reason)
    if kind not in _TABLE:
        return None
    title, meaning, settings = _TABLE[kind]
    return StopExplanation(kind=kind, title=title, reason=(reason or '').strip(), meaning=meaning,
                           settings=list(settings))


def explain_status(status: dict) -> 'StopExplanation | None':
    """The explanation for a ``RUN_STATUS.json`` dict when it records a named stop, else None."""
    if not status or status.get('state') != 'named_stop':
        return None
    return explain(status.get('message') or '')


#: one plain sentence per stop for the legend ("what the stop means / what to change"), in the order the driver names them
PLAIN = {
    'contact': "A body got closer to a wall or another body than the mesh can resolve.",
    'boundary': "A body reached an open boundary (inlet, outlet, far field).",
    'disk': "The next step would not fit in the disk budget or the free space to keep.",
    'budget': "The remeshed mesh would hold more cells than the total cell limit.",
    'drift': "The volume changes of all accepted events added up past the cumulative drift limit.",
}
assert set(PLAIN) == set(_TABLE)


def catalogue() -> list:
    """[(kind, title, plain sentence, 'Label (tab tab)' of the first setting to change)] for every named stop."""
    out = []
    for kind in NAMED_STOPS:
        title, _meaning, settings = _TABLE[kind]
        first = f'{settings[0][0]} ({settings[0][1]} tab)' if settings else ''
        out.append((kind, title, PLAIN[kind], first))
    return out
