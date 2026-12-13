# -*- coding: utf-8 -*-
"""The Surfaces function object's own controls (R2-fix3 T GG-320, GG-416)."""


class SurfaceOptionsError(ValueError):
    """The chosen controls cannot be written."""


# ---------------------------------------------------------- R2-fix3 T GG-320/GG-416
# The Surfaces function object's own controls: output format, which fields, and
# the write cadence. v13 surfaceWriter table: ensight foam raw vtk; setWriter
# table: csv ensight gnuplot raw vtk (registry_snapshot.json). Default (no
# options) is what was written before: vtk/raw at every write time, case fields.
SURFACE_FORMATS = ('vtk', 'raw', 'ensight', 'foam')
SET_FORMATS = ('raw', 'csv', 'vtk', 'gnuplot', 'ensight')


def surfaceOptionsRefusal(options, isSet=False) -> str:
    """Why `options` cannot be written, or ''."""
    options = options or {}
    fmt = options.get('format')
    if fmt and fmt not in (SET_FORMATS if isSet else SURFACE_FORMATS):
        return f'format {fmt!r} is not one of {SET_FORMATS if isSet else SURFACE_FORMATS}'
    if options.get('writeControl', 'writeTime') not in ('writeTime', 'timeStep'):
        return f"write control {options.get('writeControl')!r} is not writeTime or timeStep"
    if options.get('writeControl') == 'timeStep':
        try:
            if int(options.get('writeInterval', 0)) < 1:
                return 'the write interval must be a whole number of time steps, at least 1'
        except (TypeError, ValueError):
            return 'the write interval must be a whole number of time steps, at least 1'
    return ''


#: GW.7 r3: the point (probes) and region (volFieldValue) function objects take the same write
#: cadence and fields; they have no output format of their own (probes.C, volFieldValue.C).
NO_FORMAT_TYPES = ('probes', 'volFieldValue')


def _applyPointRegionOptions(functions: dict, options) -> None:
    from foamflow.openfoam.function_objects.point_region_sampling import VOL_OPERATIONS
    options = options or {}
    for fo in functions.values():
        if not isinstance(fo, dict) or fo.get('type') not in NO_FORMAT_TYPES:
            continue
        if fo['type'] == 'volFieldValue':
            operation = options.get('operation') or ''
            if operation not in VOL_OPERATIONS:
                raise SurfaceOptionsError(
                    'Choose the operation over the cells (v13 volFieldValue has no default): '
                    + ', '.join(VOL_OPERATIONS) if not operation else
                    f'operation {operation!r} is not one of {VOL_OPERATIONS}')
            fo['operation'] = operation
        if refusal := surfaceOptionsRefusal(dict(options, format=None)):
            raise SurfaceOptionsError(refusal)
        if options.get('fields'):
            fo['fields'] = list(options['fields'])
        if options.get('writeControl') == 'timeStep':
            fo['writeControl'] = 'timeStep'
            fo['writeInterval'] = int(options['writeInterval'])


def applySurfaceOptions(functions: dict, options) -> dict:
    """Apply the dialog's choices to the `surfaces`/`sets` function object in `functions`
    (and, GW.7 r3, to the `probes` / `volFieldValue` one of a point / region surface)."""
    _applyPointRegionOptions(functions, options)
    if not options:
        return functions
    for fo in functions.values():
        if not isinstance(fo, dict) or fo.get('type') not in ('surfaces', 'sets'):
            continue
        isSet = fo['type'] == 'sets'
        if refusal := surfaceOptionsRefusal(options, isSet):
            raise SurfaceOptionsError(refusal)
        if options.get('format'):
            fo['setFormat' if isSet else 'surfaceFormat'] = options['format']
        if options.get('fields'):
            fo['fields'] = list(options['fields'])
        if options.get('writeControl') == 'timeStep':
            fo['writeControl'] = 'timeStep'
            fo['writeInterval'] = int(options['writeInterval'])
    if options.get('writeControl') == 'timeStep':
        # FA-A59-5: the mag/components companion an iso-surface or iso-clip reads
        # runs at the steps the surface is sampled, not only at write times
        # (timeControlFunctionObject.C:85-99)
        for fo in functions.values():
            if isinstance(fo, dict) and fo.get('type') in ('mag', 'components')                     and fo.get('executeControl') == 'writeTime':
                fo['executeControl'] = 'timeStep'
                fo['executeInterval'] = int(options['writeInterval'])
    return functions
