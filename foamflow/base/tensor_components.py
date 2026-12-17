# -*- coding: utf-8 -*-
"""Symmetric-tensor fields offered in Results as scalar components (R11.14 lane E, FF-1114h).

A Results picker draws scalars and vectors only.  A volSymmTensorField that v13 writes (for example ``sigma`` of
solidDisplacement, solidDisplacement.C:249-285) is offered as seven scalars: its six components and its magnitude.

Names follow v13's own function objects, so one name serves the graphics and the reports:

* component ``c`` of tensor ``T`` is ``Tc`` (``components`` function object, componentsTemplates.C:42 with
  symmTensor::componentNames ``xx xy xz yy yz zz``, symmTensor.C:34-39), e.g. ``sigmaxx``;
* the magnitude is ``mag(T)`` (``mag`` function object, fieldExpression result name), the Frobenius norm
  sqrt(xx² + yy² + zz² + 2 (xy² + yz² + xz²)) (magSqr of a symmTensor, SymmTensorI.H).

Graphics: the reader output gets these arrays next to the tensor (``addComponentArrays``, called after every reader
Update), in cell and point data.  vtkOpenFOAMReader hands a symmTensor over in VTK's order XX YY ZZ XY YZ XZ
(``VTK_ORDER``; checked by tests/test_r1114e_symm_tensor_components.py on a known field).

Reports run ``foamPostProcess`` on the written times: it reads the tensor from its file (foamPostProcess.C:146
ReadFields(volSymmTensorField)) and the ``components`` / ``mag`` function object makes the same names.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

#: component order of a 6-component array from vtkOpenFOAMReader
VTK_ORDER = ('xx', 'yy', 'zz', 'xy', 'yz', 'xz')
#: the order components are offered in (the diagonal first, as VTK_ORDER)
COMPONENTS = VTK_ORDER
MAGNITUDE = 'mag'

_registered: dict = {}


def register(tensorName: str) -> None:
    """Offer the components of the v13 symmTensor field ``tensorName``."""
    _registered.setdefault(str(tensorName), None)


def registered() -> tuple:
    return tuple(_registered)


def componentName(tensorName: str, component: str) -> str:
    """The v13 name of ``component`` ('xx'.. or 'mag') of ``tensorName``."""
    if component == MAGNITUDE:
        return f'mag({tensorName})'
    if component not in VTK_ORDER:
        raise ValueError(f'{component!r} is not a symmTensor component')
    return f'{tensorName}{component}'


def componentNames(tensorName: str) -> list:
    return [componentName(tensorName, c) for c in COMPONENTS + (MAGNITUDE,)]


def tensorOf(name: str):
    """(tensor, component) when ``name`` is a component name of a registered tensor, else None."""
    name = str(name or '')
    for tensor in _registered:
        if name == f'mag({tensor})':
            return tensor, MAGNITUDE
        if name.startswith(tensor) and name[len(tensor):] in VTK_ORDER:
            return tensor, name[len(tensor):]
    return None


def magnitude(values):
    """|T| of an (n, 6) array in VTK order."""
    import numpy as np
    v = np.asarray(values, dtype=float)
    return np.sqrt((v[:, :3] ** 2).sum(axis=1) + 2.0 * (v[:, 3:] ** 2).sum(axis=1))


def _leaves(dataObject) -> list:
    if dataObject is None:
        return []
    if not hasattr(dataObject, 'NewIterator'):
        return [dataObject]
    out = []
    iterator = dataObject.NewIterator()
    iterator.SkipEmptyNodesOn()
    iterator.InitTraversal()
    while not iterator.IsDoneWithTraversal():
        out.append(iterator.GetCurrentDataObject())
        iterator.GoToNextItem()
    return out


def _addTo(data) -> int:
    """Replace the component arrays of every registered tensor in ``data`` (cell or point data)."""
    import numpy as np
    from vtkmodules.util.numpy_support import numpy_to_vtk, vtk_to_numpy
    added = 0
    for tensor in _registered:
        for name in componentNames(tensor):      # a reused leaf may still hold another time's values
            if data.GetArray(name) is not None:
                data.RemoveArray(name)
        array = data.GetArray(tensor)
        if array is None or array.GetNumberOfComponents() != 6:
            continue
        values = vtk_to_numpy(array).reshape(-1, 6)
        dtype = values.dtype
        for index, component in enumerate(VTK_ORDER):
            column = numpy_to_vtk(np.ascontiguousarray(values[:, index], dtype=dtype), deep=True)
            column.SetName(componentName(tensor, component))
            data.AddArray(column)
            added += 1
        column = numpy_to_vtk(np.ascontiguousarray(magnitude(values), dtype=dtype), deep=True)
        column.SetName(componentName(tensor, MAGNITUDE))
        data.AddArray(column)
        added += 1
    return added


def addComponentArrays(dataObject) -> int:
    """Add the component and magnitude arrays of every registered symmTensor found in ``dataObject`` (a
    dataset or a composite).  Returns the number of arrays added."""
    if not _registered:
        return 0
    added = 0
    for leaf in _leaves(dataObject):
        for getter in ('GetCellData', 'GetPointData'):
            data = getattr(leaf, getter, None)
            data = data() if data is not None else None
            if data is not None:
                added += _addTo(data)
    return added
