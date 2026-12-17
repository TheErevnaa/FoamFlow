#!/usr/bin/env python
# -*- coding: utf-8 -*-

from __future__ import annotations

import copy
import logging
from typing import Optional

from lxml import etree
from xml.sax import saxutils
import xmlschema
import h5py
from xmlschema.names import XSD_DOUBLE, XSD_MIN_INCLUSIVE, XSD_MAX_INCLUSIVE, XSD_MIN_EXCLUSIVE, XSD_MAX_EXCLUSIVE

# To use ".qrc" QT Resource files
# noinspection PyUnresolvedReferences
from foamflow.base.event_bus import EventBus

from resources import resource
from foamflow.coredb import migrate
from .libdb import nsmap, ns, DBError, ValueException, RefusedValue

_find_nsmap = {'': ns, 'x': ns}

__instance: Optional[_CoreDB] = None

logger = logging.getLogger(__name__)


class BatchParameterNotResolved(Exception):
    """A `$NAME` batch reference reached a site that needed its VALUE.

    FF-0114.  `getValue` on the EDITABLE singleton returns the literal
    `'$' + parameter` for a leaf the user has parameterised (see
    `_CoreDB.getValue` below), and that is correct: a setup page showing
    `$DT` in the field the user parameterised is showing the answer.  It is
    only wrong when something treats that literal as a number.  Twenty-four
    writer reads did, in four files, and the observed consequence was
    `ValueError: could not convert string to float: '$DT'` escaping an
    asyncSlot with no dialog.

    Deliberately NOT a subclass of `ValueError`.
    `combustion_properties_xi._optional` catches
    `(LookupError, ValueError, TypeError)` and falls back to a default, so a
    `ValueError` here would turn an unresolved parameter into a silently
    wrong number -- the worse of the two failures, and the one this entry
    says is worse.
    """


def requireResolved(value, xpath=''):
    """Return `value`, refusing an unresolved batch-parameter reference.

    Whichever database object the caller holds.  This is the half of the
    FF-0114 correction that survives a later edit re-binding a writer to the
    editable singleton: the receiver fix stops the literal being produced,
    this stops it being consumed.

    `${VAR}` is exempt.  OpenFOAM variable expansion is a literal value
    (`commsDir "${FOAM_CASE}/comms"`), and a batch parameter is always a bare
    identifier -- the same distinction `CoreDBReader.getValue` draws.
    """
    if isinstance(value, str) and value[:1] == '$' and not value.startswith('${'):
        raise BatchParameterNotResolved(
            'unresolved batch parameter %s%s; this value was read from the '
            'editable database and needs CoreDBReader to resolve it'
            % (value, (' at ' + xpath) if xpath else ''))
    return value


class Cancel(Exception):
    pass


import os
import sys
import functools
import threading
import traceback

_bypass_transaction_check = threading.local()

def no_transaction_required(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        if not hasattr(_bypass_transaction_check, 'active'):
            _bypass_transaction_check.active = 0
        _bypass_transaction_check.active += 1
        try:
            return func(*args, **kwargs)
        finally:
            _bypass_transaction_check.active -= 1
    return wrapper

# A2-01. The write guard is an explicit switch, not a guess from sys.modules
# (numpy.testing imports unittest in the real app, which turned it off there):
#   FOAMFLOW_TRANSACTION_GUARD = off | report | strict   (default report)
#   FOAMFLOW_STRICT_TRANSACTIONS=1                       (strict, whatever else)
#   setTransactionGuard(mode)                            (overrides the first)
# The test conftests set FOAMFLOW_TRANSACTION_GUARD=off. "report" logs an
# unwrapped write with its call stack, once per call site, and goes on, so a
# user never loses work to the guard; "strict" raises.
GUARD_ENV = 'FOAMFLOW_TRANSACTION_GUARD'
STRICT_ENV = 'FOAMFLOW_STRICT_TRANSACTIONS'
_GUARD_MODES = ('off', 'report', 'strict')
_guardOverride = None
_reportedWriteSites = set()


def setTransactionGuard(mode):
    """Set the guard mode for CoreDBs created from now on; None goes back to
    the environment."""
    global _guardOverride
    if mode is not None and mode not in _GUARD_MODES:
        raise ValueError(f'Unknown transaction guard mode {mode!r}')
    _guardOverride = mode


def transactionGuardMode() -> str:
    if os.environ.get(STRICT_ENV, '').strip() == '1':
        return 'strict'
    if _guardOverride is not None:
        return _guardOverride
    mode = os.environ.get(GUARD_ENV, 'report').strip().lower()
    return mode if mode in _GUARD_MODES else 'report'


def _reportUnwrappedWrite(name):
    stack = traceback.extract_stack()[:-2]     # drop this function and the wrapper
    site = (stack[-1].filename, stack[-1].lineno) if stack else ('?', 0)
    if site in _reportedWriteSites:
        return
    _reportedWriteSites.add(site)
    logger.error("Write operation '%s' ran outside a transaction (reported once per "
                 "call site; the write was kept):\n%s",
                 name, ''.join(traceback.format_list(stack)))


def require_transaction(func):
    @functools.wraps(func)
    def wrapper(self, *args, **kwargs):
        # False: off; 'report': log and go on; True (strict, or set by a test): raise.
        mode = getattr(self, '_require_transaction_enabled', True)
        if mode:
            if not getattr(_bypass_transaction_check, 'active', 0) > 0:
                if not hasattr(self, '_backupTree') or len(self._backupTree) == 0:
                    if mode == 'report':
                        _reportUnwrappedWrite(func.__name__)
                    else:
                        raise RuntimeError(f"Write operation '{func.__name__}' must be performed within a transaction.")
        return func(self, *args, **kwargs)
    return wrapper


def CoreDB():
    global __instance
    assert(__instance is not None)

    return __instance


def createDB():
    global __instance
    assert(__instance is None)

    __instance = _CoreDB()
    __instance.loadDefault()

    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        if hasattr(CoreDBReader, '_instance'):
            CoreDBReader().reloadCoreDB()
    except Exception:
        logger.exception('Failed to reload CoreDBReader after loading a new CoreDB'); raise  # STB-11

    return __instance


def loadDB(file):
    global __instance
    assert(__instance is None)

    __instance = _CoreDB()
    __instance.load(file)

    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        if hasattr(CoreDBReader, '_instance'):
            CoreDBReader().reloadCoreDB()
    except Exception:
        logger.exception('Failed to reload CoreDBReader after loading a new CoreDB'); raise  # STB-11

    return __instance


def loaded():
    global __instance
    return __instance is not None


def destroy():
    global __instance
    if __instance is not None and getattr(
            __instance, '_configChangedConnected', False):
        try:
            EventBus().onConfigChanged.disconnect(__instance._onConfigChanged)
        except AssertionError:
            logger.debug('CoreDB configuration-change callback was already disconnected')
    __instance = None


class _CoreDB(object):
    CONFIGURATION_ROOT = 'configurations'
    XSD_PATH = f'{CONFIGURATION_ROOT}/foamflow.cfg.xsd'
    XML_PATH = f'{CONFIGURATION_ROOT}/foamflow.cfg.xml'

    CELL_ZONE_PATH = f'{CONFIGURATION_ROOT}/cell_zone.xml'
    BOUNDARY_CONDITION_PATH = f'{CONFIGURATION_ROOT}/boundary_condition.xml'

    CELL_ZONE_MAX_INDEX = 1000
    BOUNDARY_CONDITION_MAX_INDEX = 10000

    def __init__(self):
        self._initialized = True

        self._configCount = 0
        self._configCountAtSave = self._configCount
        self._backupTree = []
        self._transactionStates = []
        self._transactionListeners = []
        self._require_transaction_enabled = {
            'off': False, 'report': 'report', 'strict': True}[transactionGuardMode()]

        from foamflow.base.material.database import materialsBase
        if materialsBase.getMaterials() is None:
            materialsBase.load(resource.file('materials.yaml'))
            materialsBase.loadThermos(resource.file('thermos.csv'))

        self._schema = _sharedXsdSchema(resource.file(self.XSD_PATH))  # P-A5D-4: compiled once per process

        xsdTree = etree.parse(resource.file(self.XSD_PATH))
        self._xmlSchema = etree.XMLSchema(etree=xsdTree)
        self._xmlParser = etree.XMLParser(schema=self._xmlSchema)

        self._xmlTree = None

        # GUI editors emit this application-level signal after changing model
        # state.  Production enables the write-transaction guard, so the event
        # boundary itself must own a transaction; otherwise a dialog can raise
        # before its accept() call and appear to ignore the OK button.
        self._configChangedConnected = False
        # CoreDBReader derives from _CoreDB to reuse read APIs, but it is
        # intentionally immutable and must never subscribe as a write target.
        if type(self) is _CoreDB:
            EventBus().onConfigChanged.connect(self._onConfigChanged, self)
            self._configChangedConnected = True

    def _onConfigChanged(self):
        if self._backupTree:
            self.increaseConfigCount()
            return
        with self:
            self.increaseConfigCount()

    def registerTransactionListener(self, listener):
        if listener not in self._transactionListeners:
            self._transactionListeners.append(listener)

    def unregisterTransactionListener(self, listener):
        if listener in self._transactionListeners:
            self._transactionListeners.remove(listener)

    @property
    def _lastError(self):
        if hasattr(self, '_transactionStates') and len(self._transactionStates) > 0:
            return self._transactionStates[-1]['lastError']
        return self.__dict__.get('_lastError_val', None)

    @_lastError.setter
    def _lastError(self, val):
        if hasattr(self, '_transactionStates') and len(self._transactionStates) > 0:
            self._transactionStates[-1]['lastError'] = val
        else:
            self.__dict__['_lastError_val'] = val

    @property
    def _lastNote(self):
        if hasattr(self, '_transactionStates') and len(self._transactionStates) > 0:
            return self._transactionStates[-1]['lastNote']
        return self.__dict__.get('_lastNote_val', None)

    @_lastNote.setter
    def _lastNote(self, val):
        if hasattr(self, '_transactionStates') and len(self._transactionStates) > 0:
            self._transactionStates[-1]['lastNote'] = val
        else:
            self.__dict__['_lastNote_val'] = val

    def _normalize_xpath(self, xpath: str) -> str:
        if not xpath:
            return xpath
        xpath = xpath.strip()

        # Map absolute paths /configuration or / to .
        if xpath == '/configuration' or xpath == '/configuration/':
            xpath = '.'
        elif xpath.startswith('/configuration/'):
            xpath = '.' + xpath[len('/configuration'):]
        elif xpath.startswith('/') and not xpath.startswith('//'):
            xpath = '.' + xpath

        parts = xpath.split('/')
        new_parts = []
        for part in parts:
            if not part:
                new_parts.append('')
                continue
            if part in ('.', '..', '*'):
                new_parts.append(part)
                continue
            if part.startswith('@'):
                new_parts.append(part)
                continue
            if '[' in part:
                tag, predicate = part.split('[', 1)
                predicate = '[' + predicate
            else:
                tag = part
                predicate = ''
            if tag and not tag.startswith('x:'):
                if not tag.startswith('@'):
                    tag = 'x:' + tag
            new_parts.append(tag + predicate)
        return '/'.join(new_parts)

    def _is_wildcard_path(self, xpath: str) -> bool:
        import re
        def strip_preds(p):
            return re.sub(r'\[[^\]]*\]', '', p)
        
        normalized_xpath = strip_preds(self._normalize_xpath(xpath))
        for wc_path in _wildcard_manifest_xpaths():
            normalized_wc = strip_preds(self._normalize_xpath(wc_path))
            if normalized_xpath == normalized_wc or \
               normalized_xpath.startswith(normalized_wc + '/') or \
               normalized_xpath.startswith(normalized_wc + '['):
                return True
        return False

    def __enter__(self):
        logger.debug('enter')
        self._backupTree.append(copy.deepcopy(self._xmlTree))
        self._transactionStates.append({
            'lastError': None,
            'lastNote': None,
            'configCount': self._configCount,
        })
        for listener in list(self._transactionListeners):
            try:
                listener.on_transaction_enter()
            except Exception as e:
                logger.exception(f"Error calling transaction listener enter hook: {e}")
                _reportListenerFailure('enter', e)

        return self

    def __exit__(self, eType, eValue, eTraceback):
        assert len(self._backupTree) > 0
        tree = self._backupTree.pop()
        state = self._transactionStates.pop()

        is_rollback = (state['lastError'] is not None or eType is not None)
        if is_rollback:
            self._xmlTree = tree
            # A1 P3: the count goes back with the tree, or a change that was
            # never kept leaves the project "modified".
            self._configCount = state['configCount']
            _reload_coredb_reader()

        for listener in list(self._transactionListeners):
            try:
                listener.on_transaction_exit(is_rollback)
            except Exception as e:
                logger.exception(f"Error calling transaction listener exit hook: {e}")
                _reportListenerFailure('exit', e)

        if eType == Cancel:
            logger.debug('exit with Cancel')
            return True
        else: # To make it clear
            logger.debug('exit without error')
            return None

    def markRollbackOnly(self):
        self._lastError = True

    def getAttribute(self, xpath: str, name: str) -> str:
        """Returns attribute value on specified configuration path.

        Returns attribute value specified by 'xpath', and 'name'

        Args:
            xpath: XML xpath for the configuration item
            name: attribute name

        Returns:
            attribute value

        Raises:
            LookupError: Less or more than one item are matched, or attribute not found
        """
        elements = self._xmlTree.findall(*_find_args(xpath))
        if len(elements) != 1:
            raise LookupError(
                f'{xpath} matches {len(elements)} elements, not one')

        value = elements[0].get(name)
        if value is None:
            raise LookupError(
                f'{xpath} has no {name} attribute')

        logger.debug(f'getAttribute( {xpath}:{name} -> {value} )')

        return value

    @require_transaction
    def setAttribute(self, xpath: str, name: str, value: str):
        """Returns attribute value on specified configuration path.

        Returns attribute value specified by 'xpath', and 'name'

        Args:
            xpath: XML xpath for the configuration item
            name: attribute name
            value: attribute value

        Returns:

        Raises:
            LookupError: Less or more than one item are matched, or attribute not found
        """
        elements = self._xmlTree.findall(*_find_args(xpath))
        if len(elements) != 1:
            raise LookupError(
                f'{xpath} matches {len(elements)} elements, not one')

        if name not in elements[0].keys():
            raise LookupError(
                f'{xpath} has no {name} attribute to set')

        oldValue = elements[0].get(name)
        elements[0].set(name, value)
        if value != oldValue:
            self._configCount += 1

        logger.debug(f'setAttribute( {xpath}:{name} -> {value} )')

    def getValue(self, xpath: str) -> str:
        """Returns specified configuration setting.

        Returns configuration value specified by 'xpath'

        Args:
            xpath: XML xpath for the configuration item

        Returns:
            user parameter or configuration value

        Raises:
            LookupError: Less or more than one item are matched
        """
        element = self.getElement(xpath)
        if parameter := element.get('batchParameter'):
            return '$' + parameter

        path = self._xmlTree.getelementpath(element)
        schema = self._schema.find('/{https://foamflow.org}configuration/' + path, namespaces=nsmap)

        if schema is None or schema.type is None:   # FF-0250: xs:any has no type
            if schema is not None or self._is_wildcard_path(xpath):
                logger.debug(f'getValue( {xpath} -> {element.text} )')
                return element.text or ''
            # FF-0148. Bare, and `CoreDBWriter` reports `str(ex)`, so the user
            # was shown a refusal that named nothing. Both halves are in hand:
            # `xpath` is what the caller asked for and `path` is where the
            # resolution actually landed, and only the second says why the
            # schema lookup missed.
            raise LookupError(f'{xpath}  [no schema declaration for {path}]')

        if not schema.type.has_simple_content():
            raise LookupError(
                f'{xpath}  [schema type {schema.type.local_name!r} has no '
                f'simple content]')

        logger.debug(f'getValue( {xpath} -> {element.text} )')

        if element.text is None:
            return ''
        else:
            return element.text

    def validate(self, xpath: str, value: str):
        """Validates configuration value in specified path

        Validates configuration value in specified path
        Returns tuple: (xml element to be set, value, batch parameter name)

        Args:
            xpath: XML xpath for the configuration item
            value: configuration value

        Raises:
            LookupError: Less or more than one item are matched
            ValueError: Invalid configuration value by program
            DBValueException: Invalid configuration value by user
        """
        element = self.getElement(xpath)

        path = self._xmlTree.getelementpath(element)
        schema = self._schema.find('/{https://foamflow.org}configuration/' + path, namespaces=nsmap)

        if schema is None:
            if self._is_wildcard_path(xpath):
                return element, value, None
            # FF-0148. These three lines were `print(f"DEBUG SCHEMA: ...")`.
            # The shipped launcher is `pythonw`, where `sys.stdout` is None and
            # `print` returns without writing, so they produced nothing on the
            # path that ships -- while the exception beside them went out bare
            # and `CoreDBWriter` fell back to "Invalid configuration path."
            # Two of the three were constants anyway (`nsmap` is imported from
            # libdb; `target_namespace` is fixed by the XSD). `path` was the
            # one carrying information, and it belongs in the exception.
            raise LookupError(f'{xpath}  [no schema declaration for {path}]')

        if not schema.type.has_simple_content():
            raise LookupError(
                f'{xpath}  [schema type {schema.type.local_name!r} has no '
                f'simple content]')

        batchParameter = None
        value = value.strip() if isinstance(value, str) else _refuse_non_text(xpath, value)  # FF-0003 defect 1

        if schema.type.is_complex() and 'batchParameter' in schema.type.attributes:
            if value and value[0] == '$':
                batchParameter = value[1:]
                batchParameterXPath = f'/runCalculation/batch/parameters/parameter[name="{batchParameter}"]'
                batchParameterValue = self._xmlTree.findall(f'.{batchParameterXPath}/value', namespaces=nsmap)

                if len(batchParameterValue) == 1:
                    value = batchParameterValue[0].text
                else:
                    batchParameter = None

        if schema.type.local_name == 'inputNumberListType':
            numbers = value.split()
            # To check if the strings in value are valid numbers
            # 'ValueError' exception is raised if invalid number found
            try:
                [_xsdDouble(n) for n in numbers]
            except ValueError:
                self._lastError = DBError.FLOAT_ONLY
                raise ValueException(DBError.FLOAT_ONLY, xpath, self._lastNote)

            return element, ' '.join(numbers), None

        elif schema.type.is_derived(schema.type.maps.types[XSD_DOUBLE]):  # The case when the type has restrictions or attributes
            try:
                decimal = _xsdDouble(value)
            except ValueError:
                self._lastError = DBError.FLOAT_ONLY
                raise ValueException(DBError.FLOAT_ONLY, xpath, self._lastNote)

            if (minValue := getattr(schema.type.base_type.get_facet(XSD_MIN_INCLUSIVE), 'value', None)) is not None:
                if decimal < minValue:
                    self._lastError = DBError.OUT_OF_RANGE
                    raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            if (maxValue := getattr(schema.type.base_type.get_facet(XSD_MAX_INCLUSIVE), 'value', None)) is not None:
                if decimal > maxValue:
                    self._lastError = DBError.OUT_OF_RANGE
                    raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            if (minValue := getattr(schema.type.base_type.get_facet(XSD_MIN_EXCLUSIVE), 'value', None)) is not None:
                if decimal <= minValue:
                    self._lastError = DBError.OUT_OF_RANGE
                    raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            if (maxValue := getattr(schema.type.base_type.get_facet(XSD_MAX_EXCLUSIVE), 'value', None)) is not None:
                if decimal >= maxValue:
                    self._lastError = DBError.OUT_OF_RANGE
                    raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            return element, value.lower(), batchParameter

        elif schema.type.is_decimal():
            if schema.type.is_simple():
                name = schema.type.local_name.lower()
                minValue = schema.type.min_value
                maxValue = schema.type.max_value
            else:
                name = schema.type.content.primitive_type.local_name.lower()
                minValue = schema.type.content.min_value
                maxValue = schema.type.content.max_value

            if 'integer' in name:
                try:
                    decimal = _xsdInteger(value)
                except ValueError:
                    self._lastError = DBError.INTEGER_ONLY
                    raise ValueException(DBError.INTEGER_ONLY, xpath, self._lastNote)
            else:
                try:
                    decimal = _xsdDouble(value)
                except ValueError:
                    self._lastError = DBError.FLOAT_ONLY
                    raise ValueException(DBError.FLOAT_ONLY, xpath, self._lastNote)

            if minValue is not None and decimal < minValue:
                self._lastError = DBError.OUT_OF_RANGE
                raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            if maxValue is not None and decimal > maxValue:
                self._lastError = DBError.OUT_OF_RANGE
                raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)

            return element, value.lower(), None

        # String
        # For now, string value is set only by VIEW code not by user.
        # Therefore, raising exception(not returning value) is reasonable.
        else:
            # FF-0004 correction 2 / FF-0005. Both of these were bare
            # `raise ValueError`. `coredb_writer` reports `str(e)`, so the user
            # was shown an Input Error box with no text in it and lost the
            # save. Name the address, the rejected value and the reason.
            if schema.type.is_restriction():
                if schema.type.enumeration is not None and value not in schema.type.enumeration:
                    raise RefusedValue(
                        f'{xpath}: "{value}" is not one of '
                        f'{", ".join(str(v) for v in schema.type.enumeration)}', xpath, self._lastNote)

                if schema.type.patterns is not None:
                    for p in schema.type.patterns.patterns:
                        if p.match(value) is None:
                            raise RefusedValue(
                                f'{xpath}: "{value}" does not match the '
                                f'pattern {p.pattern}', xpath, self._lastNote)

            return element, value, None

    @require_transaction
    def setValue(self, xpath: str, value: str, note=None):
        """Sets configuration value in specified path

        Sets configuration value in specified path

        Args:
            xpath: XML xpath for the configuration item
            value: configuration value

        Raises:
            LookupError: Less or more than one item are matched
            ValueError: Invalid configuration value
            ValueException: Invalid configuration value by user
        """
        self._lastNote = note
        element, value, parameter = self.validate(xpath, value)

        # Set and validated together: on DocumentInvalid the old text is back
        # and nothing counts; a ''/None change still does not count (see
        # _set_text_or_restore at the end of this module).
        self._configCount += _set_text_or_restore(
            self._xmlSchema, self._xmlTree, element, value)

        logger.debug(f'setValue( {xpath} -> {element.text} )')

        # (validated above)

        if element.get('batchParameter') != parameter:
            if parameter:
                element.set('batchParameter', parameter)
            else:
                del element.attrib['batchParameter']
            self._configCount += 1; _stampStore(self._xmlTree)  # FF-1116z

    @require_transaction
    def setBulk(self, xpath: str, value: dict):
        """Set the value at the specified path

        Current configuration under the xpath will be cleared.
        Usually process is like following.
            1. A value of type dictionary is read by getBulk()
            2. Some values in the dictionary are modified
            3. the dictionary value is written back by setBulk
        It handles only dictionary, list and simple types

        Args:
            xpath: XML xpath for the configuration item
            value: configuration value of dictionary type

        Raises:
            LookupError: Less or more than one item are matched
            ValueError: Invalid configuration value
            RuntimeError: Called not in "with" context
        """
        def _setBulkInternal(element: etree.Element, data: dict):
            for k, v in data.items():
                # process attributes
                if k.startswith('@'):
                    element.set(k[1:], v)
                # process text
                elif k.startswith('$'):
                    element.text = str(v)
                # process dictionary
                elif isinstance(v, dict):
                    _setBulkInternal(etree.SubElement(element, f'{{{ns}}}{k}'), v)
                elif isinstance(v, list):
                    # Only primitive types or dictionary can be a member of the value
                    if len(v) == 0:
                        etree.SubElement(element, f'{{{ns}}}{k}')
                    elif isinstance(v[0], dict):
                        for item in v:
                            if not isinstance(item, dict):
                                raise ValueError
                            _setBulkInternal(etree.SubElement(element, f'{{{ns}}}{k}'), item)
                    else:
                        for item in v:
                            etree.SubElement(element, f'{{{ns}}}{k}').text = str(item)
                else:
                    etree.SubElement(element, f'{{{ns}}}{k}').text = str(v)

        if len(self._backupTree) == 0:  # not in context
            raise RuntimeError

        if not isinstance(value, dict):
            raise ValueError

        elements = self._xmlTree.findall(*_find_args(xpath))
        if len(elements) != 1:
            # FF-0148. `0` and `2` are different defects with different
            # corrections, and a bare raise said neither.
            raise LookupError(
                f'{xpath}  [matched {len(elements)} elements, expected 1]')

        # Rewritten and validated together; on failure the element is put back
        # (see _rewrite_or_restore at the end of this module).
        _rewrite_or_restore(self._xmlSchema, self._xmlTree, elements[0],
                            lambda e: (e.clear(), _setBulkInternal(e, value)))
        self._configCount += 1

    def getBulk(self, xpath: str) -> dict:
        """Get the value at the specified path

        Current configuration under the xpath will be returned in dictionary type

        Args:
            xpath: XML xpath for the configuration item

        Raises:
            LookupError: Less or more than one item are matched
        """
        def _getBulkInternal(element: etree.Element) -> dict:
            data = {}

            # process attributes
            for k, v in element.items():
                data['@' + k] = v

            # process dictionary
            for child in element:
                tag = etree.QName(child.tag).localname
                result = _getBulkInternal(child)
                if tag in data:
                    if isinstance(data[tag], list):
                        data[tag].append(result)
                    else:
                        data[tag] = [
                            data[tag],
                            result
                        ]
                else:
                    data[tag] = result

            # process text
            if element.text is not None:
                if data:  # dictionary is not empty
                    data['$'] = element.text
                else:
                    data = element.text

            return data

        elements = self._xmlTree.findall(*_find_args(xpath))
        if len(elements) != 1:
            # FF-0148, as in setBulk.
            raise LookupError(
                f'{xpath}  [matched {len(elements)} elements, expected 1]')

        return _getBulkInternal(elements[0])

    def availableID(self, xpath, attribute):
        idList = [e.get(attribute) for e in self.getElements(xpath)]
        index = 1
        while str(index) in idList:
            index += 1

        return str(index)

    def toUniqueText(self, xpath, name, desiredText):
        seq = 0
        text = desiredText
        while self.exists(f'{xpath}[{name}="{text}"]'):
            seq += 1
            text = f'{desiredText}{seq}'

        return text

    @require_transaction
    def addRegion(self, rname: str):
        region = self._xmlTree.find(f'.//regions/region[name="{rname}"]', namespaces=nsmap)

        if region is not None:
            raise FileExistsError

        parent = self._xmlTree.find('.//regions', namespaces=nsmap)

        region = etree.SubElement(parent, f'{{{ns}}}region')

        etree.SubElement(region, f'{{{ns}}}name').text = rname

        # use the first material for default material for the region
        materials = self._xmlTree.findall('.//materials/material', namespaces=nsmap)
        default_mid = materials[0].attrib['mid'] if materials else '1'
        etree.SubElement(region, f'{{{ns}}}material').text = default_mid
        etree.SubElement(region, f'{{{ns}}}secondaryMaterials')
        phaseInteraction = etree.SubElement(region, f'{{{ns}}}phaseInteractions')
        etree.SubElement(phaseInteraction, f'{{{ns}}}surfaceTensions')
        etree.SubElement(phaseInteraction, f'{{{ns}}}massTransfers')

        _mrmpRegionMultiphase(self, region); cellZones = etree.SubElement(region, f'{{{ns}}}cellZones')  # MRMP / FF-0841
        etree.SubElement(region, f'{{{ns}}}boundaryConditions')

        e = etree.fromstring('''
                <initialization xmlns="https://foamflow.org">
                    <initialValues>
                        <velocity>
                            <x>0</x>
                            <y>0</y>
                            <z>0</z>
                        </velocity>
                        <pressure>0</pressure>
                        <temperature>300</temperature>
                        <scaleOfVelocity>1</scaleOfVelocity>
                        <turbulentIntensity>1</turbulentIntensity>
                        <turbulentViscosity>10</turbulentViscosity>
                        <intermittency>1</intermittency>
                        <momentumThicknessRe>200</momentumThicknessRe>
                        <!-- Direct turbulence seeds. EMPTY means "derive from
                             scaleOfVelocity/turbulentIntensity/turbulentViscosity";
                             any value present overrides the derivation, which is
                             the only way to reproduce a reference case that
                             simply states its seeds. Empty rather than 0 because
                             0 is itself a seed three tutorials need (the
                             pitzDaily LES pair and diffuserIntake ship 0/k with
                             internalField uniform 0) — see turbulentViscosityValue,
                             which has always worked this way.
                             Present in the template so they ALWAYS exist. They
                             cannot be created on demand: addElementFromString
                             appends at the end of the element, and the last
                             slots in this sequence already belong to
                             scalarFields/vectorFields, which are themselves
                             created that way. -->
                        <turbulentKineticEnergy/>
                        <turbulentDissipationRate/>
                        <specificDissipationRate/>
                        <modifiedTurbulentViscosity/>
                        <volumeFractions/>
                        <userDefinedScalars/>
                        <species/>
                    </initialValues>
                    <advanced>
                        <sections></sections>
                    </advanced>
                </initialization>
            ''')
        region.append(e)

        # add default cell zone named "All"
        self.addCellZone(rname, 'All')

        self._configCount += 1

        self._xmlSchema.assertValid(self._xmlTree)

    def getRegions(self) -> list[str]:
        elements = self._xmlTree.findall('./regions/region', namespaces=nsmap)
        return [e.find('name', namespaces=nsmap).text or '' for e in elements]

    @require_transaction
    def clearRegions(self):
        parent = self._xmlTree.find('./regions', namespaces=nsmap)
        parent.clear()

    @require_transaction
    def addCellZone(self, rname: str, zname: str) -> int:
        zone = self._xmlTree.find(f'./regions/region[name="{rname}"]/cellZones/cellZone[name="{zname}"]', namespaces=nsmap)

        if zone is not None:
            raise FileExistsError

        idList = self._xmlTree.xpath('/x:configuration/x:regions/x:region/x:cellZones/x:cellZone/@czid', namespaces={'x': ns})

        for index in range(1, self.CELL_ZONE_MAX_INDEX):
            if str(index) not in idList:
                break
        else:
            raise OverflowError

        # 'region' cannot be None because zoneTree lookup above succeeded
        cellZones = self._xmlTree.find(f'./regions/region[name="{rname}"]/cellZones', namespaces=nsmap)

        zoneTree = etree.parse(resource.file(self.CELL_ZONE_PATH), self._xmlParser)
        zone = zoneTree.getroot()
        zone.find('name', namespaces=nsmap).text = zname
        zone.attrib['czid'] = str(index)

        cellZones.append(zone)

        self._configCount += 1

        self._xmlSchema.assertValid(self._xmlTree)

        return index

    def getCellZones(self, rname: str) -> list[tuple[int, str]]:
        elements = self._xmlTree.findall(f'./regions/region[name="{rname}"]/cellZones/cellZone', namespaces=nsmap)
        return [(int(e.attrib['czid']), e.find('name', namespaces=nsmap).text) for e in elements]

    def getCellZonesByType(self, rname: str, zoneType: str) -> list[int]:
        elements = self._xmlTree.findall(f'./regions/region[name="{rname}"]/cellZones/cellZone[zoneType="{zoneType}"]',
                                         namespaces=nsmap)
        return [e.attrib['czid'] for e in elements]

    @require_transaction
    def addBoundaryCondition(self, rname: str, bname: str, geometricalType: str, physicalType: str = 'wall') -> int:
        bc = self._xmlTree.find(f'./regions/region[name="{rname}"]/boundaryConditions/boundaryCondition[name="{bname}"]',
                                namespaces=nsmap)

        if bc is not None:
            raise FileExistsError

        idList = self._xmlTree.xpath('/x:configuration/x:regions/x:region/x:boundaryConditions/x:boundaryCondition/@bcid', namespaces={'x': ns})

        for index in range(1, self.BOUNDARY_CONDITION_MAX_INDEX):
            if str(index) not in idList:
                break
        else:
            raise OverflowError

        parent = self._xmlTree.find(f'./regions/region[name="{rname}"]/boundaryConditions', namespaces=nsmap)

        bcTree = etree.parse(resource.file(self.BOUNDARY_CONDITION_PATH), self._xmlParser)
        bc = bcTree.getroot()
        bc.find('name', namespaces=nsmap).text = bname
        bc.attrib['bcid'] = str(index)

        if geometricalType is not None:
            bc.find('geometricalType', namespaces=nsmap).text = geometricalType

        bc.find('physicalType', namespaces=nsmap).text = physicalType

        # Prepopulate volumeFractions, species, and userDefinedScalars based on existing region state
        from foamflow.coredb.region_db import RegionDB
        from foamflow.coredb.material_db import MaterialDB
        from foamflow.base.material.material import MaterialType

        primary = RegionDB.getMaterial(rname)
        secondaries = RegionDB.getSecondaryMaterials(rname)

        if secondaries:
            volumeFractions = bc.find('volumeFractions', namespaces=nsmap)
            if volumeFractions is not None:
                for sec_mid in secondaries:
                    volumeFractions.append(etree.fromstring(
                        '<volumeFraction xmlns="https://foamflow.org">'
                        f' <material>{sec_mid}</material>'
                        f' <fraction>0</fraction>'
                        '</volumeFraction>'
                    ))

        if primary and MaterialDB.getType(primary) == MaterialType.MIXTURE:
            primarySpecie = MaterialDB.getPrimarySpecie(primary)
            species = {mid: mid == primarySpecie for mid, _ in MaterialDB.getSpecies(primary).items()}
            if species:
                ratios_xml = ''
                for mid, isPrimary in species.items():
                    ratios_xml += f'<specie><mid>{mid}</mid><value>{1 if isPrimary else 0}</value></specie>'
                
                species_xml = f'''<mixture xmlns="https://foamflow.org">
                                    <mid>{primary}</mid>{ratios_xml}
                                 </mixture>'''
                speciesElement = bc.find('species', namespaces=nsmap)
                if speciesElement is not None:
                    speciesElement.append(etree.fromstring(species_xml))

        scalars = self.getUserDefinedScalarsInRegion(rname)
        if scalars:
            userDefinedScalars = bc.find('userDefinedScalars', namespaces=nsmap)
            if userDefinedScalars is not None:
                for scalar_id, _ in scalars:
                    scalar_xml = f'''<scalar xmlns="https://foamflow.org">
                                        <scalarID>{scalar_id}</scalarID>
                                        <value>0</value>
                                    </scalar>'''
                    userDefinedScalars.append(etree.fromstring(scalar_xml))

        parent.append(bc); _addMissingWallAdhesions(bc, primary, secondaries)

        self._configCount += 1

        self._xmlSchema.assertValid(self._xmlTree)

        return index

    def getBoundaryConditions(self, rname: str) -> list[tuple[int, str, str]]:
        """Returns list of boundary conditions in the region

        Returns list of boundary conditions in the region

        Args:
            rname: region name

        Returns:
            List of boundary conditions in tuple, '(bcid, name, physicalType)'
        """
        elements = self._xmlTree.findall(
            f'./regions/region[name="{rname}"]/boundaryConditions/boundaryCondition', namespaces=nsmap)
        return [(int(e.attrib['bcid']),
                 e.find('name', namespaces=nsmap).text,
                 e.find('physicalType', namespaces=nsmap).text) for e in elements]

    @require_transaction
    def copyBoundaryConditions(self, sourceID, targetID):
        old = self.getElement(f'regions/region/boundaryConditions/boundaryCondition[@bcid="{targetID}"]')
        new = copy.deepcopy(self.getElement(f'regions/region/boundaryConditions/boundaryCondition[@bcid="{sourceID}"]'))
        new.set('bcid', str(targetID))
        new.find('name', namespaces=nsmap).text = old.find('name', namespaces=nsmap).text
        new.find('geometricalType', namespaces=nsmap).text = old.find('geometricalType', namespaces=nsmap).text
        old.getparent().replace(old, new); _completeRegionBoundaries(self, _regionNameOf(new))

    def hasMesh(self):
        return True if self._xmlTree.findall('./regions/region', namespaces=nsmap) else False

    def getBatchParameters(self):
        parameters = {}
        for e in self._xmlTree.findall('./runCalculation/batch/parameters/parameter', namespaces=nsmap):
            name = e.find('name', namespaces=nsmap).text
            parameters[name] = {'value': e.find('value', namespaces=nsmap).text, 'usages': 0}

        for e in self._xmlTree.findall('.//*[@batchParameter]', namespaces=nsmap):
            parameters[e.get('batchParameter')]['usages'] += 1

        return parameters

    def getBatchDefaults(self):
        return {e.find('name', namespaces=nsmap).text: e.find('value', namespaces=nsmap).text
                for e in self._xmlTree.findall('./runCalculation/batch/parameters/parameter', namespaces=nsmap)}

    def getSurfaceTensions(self, rname):
        xpath = f'./regions/region[name="{rname}"]/phaseInteractions/surfaceTensions/surfaceTension'
        elements = self._xmlTree.findall(xpath, namespaces=nsmap)

        surfaceTensions = []
        for e in elements:
            mid1, mid2 = (m.text for m in e.findall('mid', namespaces=nsmap))
            value = self.getValue(f'{xpath}[mid="{mid1}"][mid="{mid2}"]/value')
            surfaceTensions.append((mid1, mid2, value))

        return surfaceTensions

    def getUserDefinedScalars(self):
        elements = self._xmlTree.findall('./models/userDefinedScalars/scalar', namespaces=nsmap)
        return [(int(e.attrib['scalarID']), e.find('fieldName', namespaces=nsmap).text)
                for e in elements if e.attrib['scalarID'] != '0']

    def getUserDefinedScalarsInRegion(self, rname):
        elements = self._xmlTree.findall(f'./models/userDefinedScalars/scalar[region="{rname}"]', namespaces=nsmap)
        return [(int(e.attrib['scalarID']), e.find('fieldName', namespaces=nsmap).text)
                for e in elements if e.attrib['scalarID'] != '0']

    @require_transaction
    def addElementFromString(self, xpath, text):
        normalized = self._normalize_xpath(xpath)
        parent = self._xmlTree.find(*_find_args(normalized))
        if parent is None:
            # FF-0148. FF-0004 correction 2, at the site it did not reach.
            raise LookupError(normalized)

        element = etree.fromstring(text)
        # _insert_in_order, then assertValid; on failure the element is taken
        # out again (see _insert_or_restore at the end of this module).
        _insert_or_restore(self._xmlSchema, self._xmlTree, parent, element)

        self._configCount += 1

    @require_transaction
    def addElement(self, xpath, element):
        normalized = self._normalize_xpath(xpath)
        parent = self._xmlTree.find(*_find_args(normalized))
        if parent is None:
            # FF-0148.
            raise LookupError(normalized)

        # Inserted and validated together; taken out again on failure.
        _insert_or_restore(self._xmlSchema, self._xmlTree, parent, element)
        # (see _insert_or_restore at the end of this module)

        self._configCount += 1

    @require_transaction
    def removeElement(self, xpath):
        normalized = self._normalize_xpath(xpath)
        element = self._xmlTree.find(*_find_args(normalized))
        if element is None:
            return

        parent = self._xmlTree.find(*_find_args(self._normalize_xpath(xpath + '/..')))
        parent.remove(element)

        self._configCount += 1

    @require_transaction
    def replaceElement(self, xpath, element):
        normalized = self._normalize_xpath(xpath)
        oldElement = self._xmlTree.find(*_find_args(normalized))
        if oldElement is None:
            # FF-0148.
            raise LookupError(normalized)

        parent = oldElement.getparent()
        # An invalid replacement puts the old element back, in or out of a
        # transaction (see _replace_or_restore at the end of this module).
        _replace_or_restore(self._xmlSchema, self._xmlTree, parent, oldElement, element)

        self._configCount += 1

    @require_transaction
    def clearElement(self, xpath):
        normalized = self._normalize_xpath(xpath)
        element = self._xmlTree.find(*_find_args(normalized))
        if element is None:
            # FF-0148.
            raise LookupError(normalized)

        # Cleared and validated together; put back on failure
        _rewrite_or_restore(self._xmlSchema, self._xmlTree, element, lambda e: e.clear())
        # (see _rewrite_or_restore at the end of this module).

        self._configCount += 1

    def getList(self, xpath) -> list[str]:
        normalized = self._normalize_xpath(xpath)
        return [e.text for e in self._xmlTree.findall(*_find_args(normalized))]

    def exists(self, xpath: str):
        """Returns if specified configuration path exists.

        Args:
            xpath: XML xpath for the configuration item.

        Returns:
            True if xpath element exists, False otherwise.
        """
        normalized = self._normalize_xpath(xpath)
        return self._xmlTree.find(*_find_args(normalized)) is not None

    def getVector(self, xpath: str):
        return [float(self.getValue(xpath + '/x')),
                float(self.getValue(xpath + '/y')),
                float(self.getValue(xpath + '/z'))]

    def getBool(self, xpath: str):
        return self.getValue(xpath) == 'true'

    @property
    def isModified(self) -> bool:
        return self._configCountAtSave != self._configCount

    @property
    def configCount(self) -> int:
        return self._configCount

    def saveAs(self, path: str):
        # A SCALAR dataset, matching save(). The previous shape-(1,) form made
        # load() receive a numpy array from ds[()] instead of bytes, and
        # etree.fromstring raised "can only parse strings" -- so a file written
        # here could never be opened again. Nothing in the product called this
        # (Save As goes through FileDB._save -> CoreDB.save), which is why it
        # went unnoticed; the L0 round-trip gate found it on its first run.
        with h5py.File(path, 'w') as f:
            f['configuration'] = etree.tostring(
                self._xmlTree.getroot(), xml_declaration=True, encoding='UTF-8')

        # self._filePath = path
        self._configCountAtSave = self._configCount

    def save(self, path: str):
        with h5py.File(path, 'a') as f:
            if 'configuration' in f.keys():
                del f['configuration']

            f['configuration'] = etree.tostring(self._xmlTree.getroot(), xml_declaration=True, encoding='UTF-8')

        self._configCountAtSave = self._configCount

    @no_transaction_required
    def load(self, path: str):
        with h5py.File(path, 'r') as f:
            ds = f['configuration']
            if h5py.check_string_dtype(ds.dtype) is None:
                raise ValueError

            root = etree.fromstring(ds[()])

        migrate.migrate(root, path)

        tree = etree.ElementTree(root)
        self._xmlSchema.assertValid(tree)
        self._xmlTree = tree

        self._configCountAtSave = self._configCount
        _reload_coredb_reader()

    @no_transaction_required
    def loadDefault(self):
        self._xmlTree = etree.parse(resource.file(self.XML_PATH), self._xmlParser)
        # Add 'air' as default material
        # self.addMaterial('air', 'air')

        self._configCountAtSave = self._configCount
        _reload_coredb_reader()

    def getXmlTree(self):
        return self._xmlTree

    def getRoot(self):
        return self._xmlTree.getroot()

    def getXmlString(self) -> bytes:
        return etree.tostring(self._xmlTree, encoding='utf-8')

    def getElement(self, xpath):
        normalized = self._normalize_xpath(xpath)
        element = self._xmlTree.find(*_find_args(normalized))
        if element is None:
            # FF-0004 correction 2. This was a bare `raise LookupError`, and
            # every caller that reports `str(e)` reported nothing: the user got
            # `Failed to persist ... settings:` and stopped at the colon. The
            # normalised xpath is in hand at the moment of the raise, so the
            # message costs one word and turns an unactionable refusal into a
            # self-explaining one.
            raise LookupError(normalized)

        return element

    def getElements(self, xpath):
        normalized = self._normalize_xpath(xpath)
        return self._xmlTree.findall(*_find_args(normalized))

    def getMaterialsFromDB(self, phase=None):
        from foamflow.base.material.database import materialsBase
        mats = materialsBase.getMaterials()
        if phase:
            return [(k, v['chemicalFormula'], v['phase']) for k, v in mats.items() if v['phase'] == phase]
        else:
            return [(k, v['chemicalFormula'], v['phase']) for k, v in mats.items()]

    def getMaterials(self, type_=None):
        from foamflow.coredb.material_db import MaterialDB
        mats = MaterialDB.getMaterials(type_)
        return [(int(m[0]), m[1], None if m[2] == 'nonmixture' else m[2], m[3]) for m in mats]

    def addMaterial(self, template: str) -> str:
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.addNonMixture(self, template)

    @require_transaction
    def removeMaterial(self, mid: str):
        from foamflow.coredb.material_db import MaterialDB
        return MaterialDB.removeMaterial(self, str(mid))

    def addForceMonitor(self) -> str:
        from foamflow.base.monitor.monitor import MonitorManager
        data = MonitorManager.newForceMonitor()
        MonitorManager.addForceMonitor(data)
        return data.monitorBase.name

    def getForceMonitors(self) -> list[str]:
        from foamflow.base.monitor.monitor import MonitorManager
        return [m.monitorBase.name for m in MonitorManager.getForceMonitors()]

    def removeForceMonitor(self, name: str):
        from foamflow.base.monitor.monitor import MonitorManager
        for m in MonitorManager.getForceMonitors():
            if m.monitorBase.name == name:
                MonitorManager.removeForceMonitor(m.monitorBase.uuid)
                break

    def addPointMonitor(self) -> str:
        from foamflow.base.monitor.monitor import MonitorManager
        data = MonitorManager.newPointMonitor()
        MonitorManager.addPointMonitor(data)
        return data.monitorBase.name

    def getPointMonitors(self) -> list[str]:
        from foamflow.base.monitor.monitor import MonitorManager
        return [m.monitorBase.name for m in MonitorManager.getPointMonitors()]

    def removePointMonitor(self, name: str):
        from foamflow.base.monitor.monitor import MonitorManager
        for m in MonitorManager.getPointMonitors():
            if m.monitorBase.name == name:
                MonitorManager.removePointMonitor(m.monitorBase.uuid)
                break

    def addSurfaceMonitor(self) -> str:
        from foamflow.base.monitor.monitor import MonitorManager
        data = MonitorManager.newSurfaceMonitor()
        MonitorManager.addSurfaceMonitor(data)
        return data.monitorBase.name

    def getSurfaceMonitors(self) -> list[str]:
        from foamflow.base.monitor.monitor import MonitorManager
        return [m.monitorBase.name for m in MonitorManager.getSurfaceMonitors()]

    def removeSurfaceMonitor(self, name: str):
        from foamflow.base.monitor.monitor import MonitorManager
        for m in MonitorManager.getSurfaceMonitors():
            if m.monitorBase.name == name:
                MonitorManager.removeSurfaceMonitor(m.monitorBase.uuid)
                break

    def addVolumeMonitor(self) -> str:
        from foamflow.base.monitor.monitor import MonitorManager
        data = MonitorManager.newVolumeMonitor()
        MonitorManager.addVolumeMonitor(data)
        return data.monitorBase.name

    def getVolumeMonitors(self) -> list[str]:
        from foamflow.base.monitor.monitor import MonitorManager
        return [m.monitorBase.name for m in MonitorManager.getVolumeMonitors()]

    def removeVolumeMonitor(self, name: str):
        from foamflow.base.monitor.monitor import MonitorManager
        for m in MonitorManager.getVolumeMonitors():
            if m.monitorBase.name == name:
                MonitorManager.removeVolumeMonitor(m.monitorBase.uuid)
                break

    def addFunctionObjectMonitor(self, functionObjectKey: str) -> str:
        from foamflow.base.monitor.monitor import MonitorManager
        data = MonitorManager.newFunctionObjectMonitor(functionObjectKey)
        MonitorManager.addFunctionObjectMonitor(data)
        return data.monitorBase.name

    def getFunctionObjectMonitors(self) -> list[str]:
        from foamflow.base.monitor.monitor import MonitorManager
        return [m.monitorBase.name for m in MonitorManager.getFunctionObjectMonitors()]

    def removeFunctionObjectMonitor(self, name: str):
        from foamflow.base.monitor.monitor import MonitorManager
        for m in MonitorManager.getFunctionObjectMonitors():
            if m.monitorBase.name == name:
                MonitorManager.removeFunctionObjectMonitor(m.monitorBase.uuid)
                break

    @require_transaction
    def increaseConfigCount(self):
        try:
            self._xmlSchema.assertValid(self._xmlTree)
        except Exception as e:
            raise ValueError(str(e))

        self._configCount += 1


def _reload_coredb_reader():
    try:
        from foamflow.coredb.coredb_reader import CoreDBReader
        if hasattr(CoreDBReader, '_instance'):
            CoreDBReader().reloadCoreDB()
    except Exception as e:
        logger.debug(f"Failed to reload CoreDBReader: {e}")


def _wildcard_manifest_xpaths():
    # FF-0015. This re-read and re-parsed the YAML on every lookup, and on any
    # read failure answered [] -- which `_is_wildcard_path` takes to mean "no
    # schema-free subtrees", so every wildcard path became a LookupError.
    # "Could not find out" is not "there are none": the loader now reads the
    # manifest once per process and raises when it cannot. It sits at the end
    # of this module so the lines the register cites below here do not move.
    # A fresh list each call, so no caller can mutate the cached answer.
    return list(_load_wildcard_manifest())


def _local_name(element):
    tag = element.tag
    if isinstance(tag, str) and tag.startswith('{'):
        return tag.split('}', 1)[1]
    return tag


_element_orders = {
    # Optional BC leaves are seeded on demand (the tutorial driver and the BC
    # dialogs create minOccurs=0 elements when first written); the XSD
    # xs:sequence requires them at a FIXED position, so appending at the end
    # fails schema validation whenever a later-in-sequence sibling already
    # exists (e.g. pressureOutlet/entrainmentP0 before backflowTurbulence).
    # The boundaryCondition element itself: `outflow` is minOccurs=0 and sits at
    # position 24 of 38, so appending it lands after `turbulence`, `temperature`
    # and the dozen other blocks a real boundary always carries — schema-invalid,
    # and the transaction rolls back silently.
    # flowRateInlet: pressureTreatment, velocitySeed, phaseInlets, speciesTotalFlowRate: optional
    # leaves in XSD order after `flowRate`; a later sibling must not precede an earlier one.
    'flowRateInlet': ['flowRate', 'pressureTreatment', 'waveGammaAutomatic', 'waveGamma', 'velocitySeed', 'phaseInlets', 'speciesTotalFlowRate', 'viscoelasticStress'], 'velocityInlet': ['velocity', 'pressureTreatment', 'waveGammaAutomatic', 'waveGamma', 'phaseInlets', 'viscoelasticStress'],  # PF-17
    'outflow': ['velocityTreatment', 'pressureTreatment', 'matchedInletPatch', 'matchedMassFlow'],
    'boundaryCondition': [
        'name', 'geometricalType', 'physicalType',
        'velocityInlet', 'velocityOutlet', 'flowRateInlet', 'flowRateOutlet',
        'pressureInlet', 'pressureOutlet', 'openChannelInlet',
        'openChannelOutlet', 'plenum', 'freeStream',
        'supersonicInflow', 'supersonicFreestream', 'wall', 'thermoCoupledWall',
        'interface', 'porousJump', 'fan', 'cyclic', 'outflow', 'mapped', 'turbulence',
        'temperature', 'structural', 'coupledBoundary', 'fallbackBoundary',
        'volumeFractions', 'userDefinedScalars', 'species', 'pressure',
        'fanCurveName', 'patchInteraction', 'film', 'phaseFieldBC', 'thermalExtras', 'adsorption', 'waveInletOutlet',
    ],
    'pressureOutlet': [
        'pressureSpecification', 'totalPressure', 'staticPressure',
        'nonReflective', 'calculatedBackflow',
        'backflowTemperatureSpecification', 'backflowTotalTemperature',
        'backflowStaticTemperature', 'prghForm', 'prghEntrainmentP0', 'outletFormCoeffs',
        'backflowTurbulence', 'fixedInletValues', 'totalPressureProfile',
        'totalPressureTemporal', 'fixedMeanValue', 'entrainmentP0',
        'backflowVelocity',
        'backflowVelocityValue',
        'backflowTemperature',
        'backflowVolumeFraction',
        'velocitySeed',
        'backflowNut',
        'fieldInf', 'lInf', 'waveGammaAutomatic', 'waveGamma', 'tangentialVelocity',
        'phaseTemperatureTreatment'
    ],
    # Region initial values. Several of these are minOccurs=0 and are created on
    # demand by different code paths — the direct turbulence seeds by the
    # Initialization widget, scalarFields/vectorFields by InitializationDB — so
    # whichever runs second used to append after the first and fail validation
    # ("Element 'scalarFields': This element is not expected", stratified).
    'initialValues': [
        'velocity', 'pressure', 'temperature', 'scaleOfVelocity',
        'turbulentIntensity', 'turbulentViscosity', 'intermittency',
        'momentumThicknessRe', 'reynoldsStress',
        'turbulentKineticEnergy', 'turbulentDissipationRate',
        'specificDissipationRate', 'modifiedTurbulentViscosity',
        'volumeFractions', 'userDefinedScalars', 'species',
        'scalarFields', 'vectorFields', 'turbulentViscosityValue',
    ],
    # Wall velocity condition (contains the optional prescribedNormalVelocity
    # block between translationalMovingWall and rotationalMovingWall).
    'velocity': [
        'wallMotion', 'shearCondition', 'slipTurbulence', 'wallRoughness',
        'translationalMovingWall', 'prescribedNormalVelocity',
        'rotationalMovingWall', 'maxwellSlip'
    ],
    'configuration': [
        'general',
        'referenceValues',
        'materials',
        'models',
        'regions',
        'dynamicMesh',
        'numericalConditions',
        'monitors',
        'scaffolds',
        'graphics',
        'reports',
        'expressions',
        'runCalculation'
    ],
    'monitors': [
        'forces',
        'points',
        'surfaces',
        'volumes',
        'functionObjects'
    ],
    'numericalConditions': [
        'linearSolvers',
        'schemeOverrides',
        'relaxationOverrides',
        'pressureVelocityCouplingScheme',
        'useMomentumPredictor',
        'solutionControls',
        'discretizationSchemes',
        'underRelaxationFactors',
        'highOrderTermRelaxation',
        'maxIterationsPerTimeStep',
        'numberOfCorrectors',
        'numberOfNonOrthogonalCorrectors',
        'checkMeshCourantNo',  # R2-fix4 S GG-214
        'multiphase',
        'convergenceCriteria',
        'advanced',
        'structuralSolid',
        'writeSwitches'  # R2-fix5 SW
    ],
    # Keeps optional elements (solverAlgorithm, solverWrapper) added via
    # addElement in XSD sequence order (generalType).
    'general': [
        'flowType',
        'timeTransient',
        'solverType',
        'solverAlgorithm',
        'solverWrapper',
        'operatingConditions',
        'atmosphericBoundaryLayer',
        'highSpeedCompressible'
    ],
    'p': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'p_rgh': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'momentum': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'energy': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'rho': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'alpha': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'cellDisplacement': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'radiation': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ],
    'shock': [
        'solver', 'preconditioner', 'tolerance', 'relTol', 'minIter', 'maxIter',
        'smoother', 'preconditionerSmoother', 'preconditionerTolerance', 'preconditionerRelTol',
        'cacheAgglomeration', 'nCellsInCoarsestLevel', 'agglomerator', 'mergeLevels'
    ]
}


_XS = '{http://www.w3.org/2001/XMLSchema}'
_xsd_orders_cache = None
_xsd_decls_cache = None
_xsd_attrs_cache = None


def _xsd_decls():
    """Schema path -> the declarations of its children, in sequence order.

    FF-0025. `_xsd_child_orders` answers WHERE a child goes; this answers WHICH
    children a parent cannot exist without. Seeding `<phaseChange/>` empty and
    filling it afterwards made the whole document invalid at the moment of
    insertion -- `addElementFromString` validates there -- and the
    `DocumentInvalid` took the entire multiphase save down with it, rolled back
    by `CoreDB.__exit__`. The fix needs the required set, derived from the XSD
    rather than hand-listed, because a hand list is what created the defect one
    level down where `saturationTemperature` requires `type` and `value`.

    Each entry is `(name, minOccurs, default, complex)`. `complex` says the
    child has a content model of its own, so it must be seeded recursively
    rather than given text.
    """
    _xsd_child_orders()          # fills both caches in one parse
    return _xsd_decls_cache or {}


def _xsd_child_orders():
    """schema path -> child local-names, in xs:sequence order.

    Keyed by PATH, not by name. `_element_orders` is keyed by parent local-name
    and maintained by hand; that shape cannot express `k-epsilon` under a
    boundary condition having different children from `k-epsilon` under the
    turbulence model, and six such names account for every seed position a
    name-keyed derivation had to abandon.

    Every optional element seeded under a parent with no known order gets
    appended after its siblings, and an xs:sequence rejects that as soon as a
    later-in-sequence sibling is present -- which is how seeding
    `smoluchowskiJump` produced a DocumentInvalid that took a whole wall save
    down in silence.
    """
    global _xsd_orders_cache, _xsd_decls_cache, _xsd_attrs_cache
    if _xsd_orders_cache is not None:
        return _xsd_orders_cache

    orders: dict[str, list[str]] = {}
    decls: dict[str, list[tuple]] = {}
    attrs: dict[str, list[tuple]] = {}
    try:
        xsd = etree.parse(resource.file(_CoreDB.XSD_PATH))
        root = xsd.getroot()
        named_types = {ct.get('name'): ct
                       for ct in root.findall(f'{_XS}complexType') if ct.get('name')}

        def content_children(element):
            """(children, ordered). `xs:all` has children but no ORDER.

            Treating an xs:all parent as childless stopped the walk descending
            into it, so `materialType` -- which is xs:all -- hid every path below
            `materials/material`, including the ordered `thermal` sequence. The
            missing path is worse than a missing order: a lookup then matches
            some other element that happens to share the name.
            """
            ctype = element.find(f'{_XS}complexType')
            if ctype is None:
                tname = (element.get('type') or '').split(':')[-1]
                ctype = named_types.get(tname)
            if ctype is None:
                return [], False
            model = ctype.find(f'{_XS}sequence')
            ordered = model is not None
            if model is None:
                model = ctype.find(f'{_XS}all')
            if model is None:
                return [], False
            out = []
            for child in model:
                if child.tag != f'{_XS}element':
                    continue
                name = child.get('name') or (child.get('ref') or '').split(':')[-1]
                if name:
                    out.append((name, child))
            return out, ordered

        def declared_attrs(element):
            """(name, default) for every attribute this element DECLARES.

            Only attributes carrying an XSD `default` are returned. An
            attribute with `use="required"` and no default has no value to
            materialise, and its absence is already loud: the document is
            invalid at insertion and `addElementFromString` says so. The
            defaulted ones are the silent half -- valid while absent, and
            refused by `setAttribute` the moment anything writes them.
            """
            ctype = element.find(f'{_XS}complexType')
            if ctype is None:
                tname = (element.get('type') or '').split(':')[-1]
                ctype = named_types.get(tname)
            if ctype is None:
                return []
            out = []
            for attribute in ctype.findall(f'{_XS}attribute'):
                name = attribute.get('name')
                default = attribute.get('default')
                if name and default is not None:
                    out.append((name, default))
            return out

        def walk(element, prefix, depth):
            name = element.get('name')
            if not name or depth > 24:
                return
            path = f'{prefix}/{name}'
            children, ordered = content_children(element)
            declared = declared_attrs(element)
            if declared:
                attrs[path] = declared
            if children and ordered:
                orders[path] = [n for n, _ in children]
            if children:
                # FF-0025. Recorded for xs:all parents too: a required child is
                # required there as well, and only the ORDER is undefined.
                decls[path] = [
                    (child_name,
                     int(child.get('minOccurs', '1') or '1'),
                     child.get('default') or '',
                     bool(content_children(child)[0]))
                    for child_name, child in children
                ]
            for _, child in children:
                walk(child, path, depth + 1)

        for element in root.findall(f'{_XS}element'):
            walk(element, '', 0)
    except Exception:                                          # noqa: BLE001
        # A schema that cannot be read must not stop the application: the hand
        # map still applies and everything else appends, as it always did.
        orders = {}
        decls = {}
        attrs = {}

    _xsd_orders_cache = orders
    _xsd_decls_cache = decls
    _xsd_attrs_cache = attrs
    return _xsd_orders_cache


def _decl_path_for(steps):
    """The schema path for a document element, by longest AGREEING suffix.

    FF-0025. The same resolution `_order_for` uses, and for the same reason: a
    local name can be declared in several places, `boundaryCondition` is
    declared at the top level and referenced from `regions/region`, and an
    exact chain match therefore misses the elements this was written for.
    Several matching declarations that DISAGREE about their children yield
    nothing and the caller seeds an empty container -- the old behaviour, which
    is wrong sometimes but never confidently wrong.
    """
    decls = _xsd_decls()
    if not decls:
        return None
    if len(steps) > 1:
        # A simple-typed leaf has no declaration key of its own, so the suffix
        # walk below would fall through to a same-named complex element
        # elsewhere (phaseChange/saturationTemperature/B resolved to
        # liquidProperties/B). A tag the resolved parent declares as a child,
        # with no key under that parent, is a leaf: nothing to seed.
        parent = _decl_path_for(steps[:-1])
        if (parent and f'{parent}/{steps[-1]}' not in decls
                and any(child[0] == steps[-1] for child in decls[parent])):
            return None
    for depth in range(len(steps), 0, -1):
        suffix = '/' + '/'.join(steps[-depth:])
        matches = [k for k in decls if k.endswith(suffix)]
        if not matches:
            continue
        shapes = {tuple(decls[k]) for k in matches}
        return matches[0] if len(shapes) == 1 else None
    return None


def _xsd_attrs():
    """Schema path -> [(attribute name, XSD default)] for that element.

    The attribute-level counterpart of `_xsd_decls`. lxml validates an
    absent defaulted attribute as present, but does NOT put it in the
    tree, and `setAttribute` refuses to create one -- so an element seeded
    without its defaults is valid and unwritable at the same time.
    """
    _xsd_child_orders()          # fills all three caches in one parse
    return _xsd_attrs_cache or {}


def _attr_text(path):
    """The declared attribute defaults of `path` as ` name=\"value\"` text."""
    return ''.join(
        ' %s="%s"' % (name, saxutils.escape(default, {'"': '&quot;'}))
        for name, default in _xsd_attrs().get(path, ()))


def _required_inner(path, depth=0):
    """The required children of `path`, recursively, as an XML fragment."""
    if depth > 12:
        return ''
    parts = []
    for name, minimum, default, complex_ in _xsd_decls().get(path, ()):
        if minimum < 1:
            continue
        if complex_:
            child = f'{path}/{name}'
            parts.append('<%s%s>%s</%s>' % (
                name, _attr_text(child),
                _required_inner(child, depth + 1), name))
        else:
            parts.append('<%s>%s</%s>' % (name, saxutils.escape(default), name))
    return ''.join(parts)


def required_element_xml(parent_xpath, tag, inner=''):
    """XML for <tag>, seeded with the children its complexType REQUIRES.

    FF-0025. `<phaseChange/>` is invalid the instant it lands, because `phases`
    is a required child and the `default=""` on it does NOT bring it into
    existence. `addElementFromString` validates the whole document at the point
    of insertion, so the loop that would have added `phases` a moment later
    never runs -- and the exception leaves the enclosing transaction, which
    rolls back every other edit the dialog made.

    An explicit `inner` is left alone: a caller that names its own content
    knows more than the schema walk does.

    The DECLARED ATTRIBUTES carrying an XSD `default` are seeded with it.
    lxml validates an absent defaulted attribute as present but leaves the
    tree without it, and `setAttribute` refuses to create an attribute that
    is not already there -- so `<phaseChange>` was seeded valid and
    unwritable, and the `disabled` write one line later in
    `FvModelEditor.save` raised a bare LookupError that the dialog reported
    as an empty string.
    """
    attributes = ''
    if not inner:
        steps = [step.split('[')[0] for step in str(parent_xpath).split('/')
                 if step and step != 'configuration']
        steps.append(tag)
        path = _decl_path_for(steps)
        if path:
            inner = _required_inner(path)
            attributes = _attr_text(path)
    return f'<{tag} xmlns="{ns}"{attributes}>{inner}</{tag}>'


def _order_for(parent):
    """The child order for THIS parent, resolved by its position.

    The parent's own ancestor chain is matched against the schema paths, longest
    suffix first, so an ambiguous local name is resolved by where it sits. A
    suffix that still matches several paths which DISAGREE yields nothing, and
    the caller appends -- wrong sometimes, never confidently wrong.
    """
    steps = [_local_name(parent)]
    for ancestor in parent.iterancestors():
        if isinstance(ancestor.tag, str):
            steps.append(_local_name(ancestor))
    steps.reverse()

    # Longest suffix that every matching schema path AGREES on.
    #
    # An exact chain match is not enough: `boundaryCondition` is declared at the
    # top level of the XSD and referenced from `regions/region`, so its schema
    # path is `/boundaryCondition/wall/heatTransfer` while the document chain is
    # `/configuration/regions/region/boundaryConditions/boundaryCondition/wall/
    # heatTransfer`. Requiring an exact match therefore missed the very element
    # this was written for.
    #
    # Agreement is what makes the shorter match safe. When several declarations
    # share a suffix and DISAGREE, nothing is returned and the caller appends --
    # the old behaviour, wrong sometimes but never confidently wrong. The case
    # that made this necessary was `/thermal` alone resolving a materials
    # element against `models/turbulenceModels/thermal`; that one is now a
    # disagreement rather than a lone wrong answer, because the walk descends
    # through xs:all and both paths exist.
    orders = _xsd_child_orders()
    for depth in range(len(steps), 0, -1):
        suffix = '/' + '/'.join(steps[-depth:])
        matches = {tuple(v) for k, v in orders.items() if k.endswith(suffix)}
        if len(matches) == 1:
            return list(next(iter(matches)))
        if matches:
            return None
    return None


def _insert_in_order(parent, element):
    parent_local = _local_name(parent)
    element_local = _local_name(element)
    # Hand map first: it encodes decisions already verified against real
    # documents, and an entry there is deliberate.
    order = _element_orders.get(parent_local) or _order_for(parent)
    # A name can mean two parents (`energy` is a solver-control block under solution and a
    # Function1 child elsewhere): a hand list that does not know this element is the wrong
    # parent's list, so use the schema-derived order instead.
    if order and element_local not in order:
        order = _order_for(parent) or order
    if order and element_local in order:
        target_idx = order.index(element_local)
        inserted = False
        for idx, child in enumerate(parent):
            child_local = _local_name(child)
            if child_local in order:
                child_idx = order.index(child_local)
                if child_idx > target_idx:
                    parent.insert(idx, element)
                    inserted = True
                    break
        if not inserted:
            parent.append(element)
    else:
        parent.append(element)


class WildcardManifestError(RuntimeError):
    """db_wildcard_manifest.yaml could not be read or parsed (FF-0015)."""


@functools.lru_cache(maxsize=None)
def _load_wildcard_manifest():
    # lru_cache does not cache a raise, so a failed read is retried next time.
    import yaml
    manifest_path = 'configurations/db_wildcard_manifest.yaml'
    try:
        manifest_path = resource.file(manifest_path)
        with open(manifest_path, 'r', encoding='utf-8') as f:
            data = yaml.safe_load(f) or {}
        return tuple(entry['xpath']
                     for entry in data.get('wildcard_containers', []))
    except Exception as e:
        logger.error('wildcard manifest %s unreadable: %s', manifest_path, e)
        raise WildcardManifestError(
            f'wildcard manifest {manifest_path} unreadable: {e}') from e


def _finiteFloat(text):
    """float(text), refusing NaN and +/-inf with ValueError.

    `validate` reads numeric leaves with float(), which accepts 'nan', 'inf'
    and '-inf'. NaN compares False against every facet, so it passed each
    range check; the lowered text then failed `assertValid` as a
    `DocumentInvalid` that no dialog caught, and the whole sitting was lost
    with no message (FF-0014, NaN row). Raising ValueError here routes it
    through the existing FLOAT_ONLY `ValueException`, which dialogs report.
    """
    value = float(text)
    if value != value or value in (float('inf'), float('-inf')):
        raise ValueError(f'{text!r} is not a finite number')
    return value


def _replace_or_restore(schema, tree, parent, oldElement, element):
    """Swap `element` in for `oldElement`; if the document is then invalid,
    swap `oldElement` back and re-raise.

    A transaction only undoes a failed write when the exception reaches
    `__exit__`. Outside a transaction (the guard is off under pytest), or
    when a caller catches the error inside its `with` block, the invalid
    element used to stay in the live tree and the next save wrote it.

    WB3: a child of the root replaced by one with the same tag is validated
    on its own, before the swap (see _topLevelSchema): the whole document was
    validated for it before, 30-45 ms on a mesh with hundreds of patches.
    """
    alone = _topLevelSchema() if parent is tree.getroot() and element.tag == oldElement.tag else None
    if alone is not None:
        alone.assertValid(element)
        parent.replace(oldElement, element)
        return

    parent.replace(oldElement, element)
    try:
        schema.assertValid(tree)
    except BaseException:
        parent.replace(element, oldElement)
        raise


_XS = '{http://www.w3.org/2001/XMLSchema}'
_topLevelSchemaLock = threading.Lock()
_topLevelSchemaCache = {}


def _topLevelSchema():
    """WB3. The configuration schema with every child of the root declared
    as a global element too, so that one child can be validated on its own.

    With no identity constraints (key, keyref, unique) and no ID / IDREF
    types, an element's validity depends only on its own content, and a
    child swapped for one with the same tag keeps the root's sequence. So
    "the document is valid" after the swap is "the new child is valid",
    given the document was valid before. None, and the whole document is
    validated, when the schema has any of those or a root particle other
    than a named or referenced element.
    """
    import os
    path = resource.file(_CoreDB.XSD_PATH)
    st = os.stat(path)
    key = (os.path.abspath(str(path)), st.st_size, st.st_mtime_ns)
    with _topLevelSchemaLock:
        if key not in _topLevelSchemaCache:
            _topLevelSchemaCache.clear()
            try:
                _topLevelSchemaCache[key] = _buildTopLevelSchema(path)
            except Exception:
                logger.warning('Validating whole documents: no per-element schema', exc_info=True)
                _topLevelSchemaCache[key] = None
        return _topLevelSchemaCache[key]


def _buildTopLevelSchema(path):
    doc = etree.parse(str(path))
    root = doc.getroot()
    if any(root.iter(f'{_XS}key', f'{_XS}keyref', f'{_XS}unique',
                     f'{_XS}include', f'{_XS}import', f'{_XS}redefine')):
        return None
    if any(token.rsplit(':', 1)[-1] in ('ID', 'IDREF', 'IDREFS')
           for node in root.iter() if isinstance(node.tag, str)
           for value in node.attrib.values() for token in value.split()):
        return None

    sequence = root.find(f'{_XS}element[@name="configuration"]/{_XS}complexType/{_XS}sequence')
    if sequence is None:
        return None
    globalNames = {e.get('name') for e in root.findall(f'{_XS}element')}
    declarations = []
    for particle in sequence:
        if not isinstance(particle.tag, str):
            continue    # a comment
        if particle.tag != f'{_XS}element':
            return None
        if particle.get('ref') is not None:
            continue    # already global
        if particle.get('name') in globalNames:
            return None
        declaration = copy.deepcopy(particle)
        for occurs in ('minOccurs', 'maxOccurs'):
            declaration.attrib.pop(occurs, None)
        declarations.append(declaration)

    for declaration in declarations:
        root.append(declaration)
    return etree.XMLSchema(doc)


# b107. The siblings of _replace_or_restore. Each of addElement,
# addElementFromString, clearElement, setBulk and setValue changed the live
# tree and only then ran `assertValid`; on DocumentInvalid the invalid change
# stayed, because a transaction undoes a failed write only when the exception
# reaches `__exit__`. Each helper below puts the document back exactly (same
# element objects, text, tail, attributes and child order) and re-raises.

def _element_state(element):
    return element.text, element.tail, dict(element.attrib), list(element)


def _put_element_state(element, state):
    text, tail, attrib, children = state
    element.clear()
    element.text = text
    element.tail = tail
    for key, value in attrib.items():
        element.set(key, value)
    element.extend(children)


def _insert_or_restore(schema, tree, parent, element):
    """Insert `element` under `parent` in schema order; if the document is then
    invalid, take it out again (back to where it came from, if it had a
    parent) and re-raise."""
    origin = element.getparent()
    originState = None if origin is None else _element_state(origin)
    tail = element.tail
    parentState = _element_state(parent)
    try:
        _insert_in_order(parent, element)
        schema.assertValid(tree)
    except BaseException:
        _put_element_state(parent, parentState)
        element.tail = tail
        if origin is not None:
            _put_element_state(origin, originState)
        raise


def _rewrite_or_restore(schema, tree, element, rewrite):
    """Run `rewrite(element)`; if it raises or the document is then invalid,
    put `element` back as it was and re-raise."""
    state = _element_state(element)
    try:
        rewrite(element)
        schema.assertValid(tree)
    except BaseException:
        _put_element_state(element, state)
        raise


def _set_text_or_restore(schema, tree, element, value):
    """Set `element.text`, validate, and return 1 when the change counts
    (0 otherwise). On failure the old text is back and nothing counts.

    A change from '' to None is not counted: that pair happens because of XML
    processing, as the comment it replaces in setValue said."""
    oldText = element.text
    counted = int(oldText != value and bool(oldText or value))
    if oldText != value:
        element.text = value
    try:
        schema.assertValid(tree)
    except BaseException:
        element.text = oldText
        raise
    return counted


# b113. int() and float() read spellings no XSD numeric type accepts: PEP 515
# digit grouping ('1_000', '1_0.5') and any Unicode decimal digit (Arabic-Indic
# U+0661 U+0662, full-width U+FF11). validate() passed them, the text was
# written, and `assertValid` raised DocumentInvalid instead of the
# INTEGER_ONLY / FLOAT_ONLY ValueException that dialogs report. These check the
# XSD lexical space first. [0-9], not \d: in a str pattern \d matches every
# Unicode decimal digit. `validate` strips the text before it gets here.
import re as _re  # noqa: E402

_XSD_INTEGER = _re.compile(r'[+-]?[0-9]+')
_XSD_DOUBLE = _re.compile(r'[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?')


def _xsdInteger(text):
    """int(text) for an xs:integer lexical form only, else ValueError."""
    if _XSD_INTEGER.fullmatch(text) is None:
        raise ValueError(f'{text!r} is not an xs:integer')
    return int(text)


def _xsdDouble(text):
    """A finite xs:double lexical form as a float, else ValueError. INF and
    NaN stay refused, as in `_finiteFloat`."""
    if _XSD_DOUBLE.fullmatch(text) is None:
        raise ValueError(f'{text!r} is not a finite xs:double')
    return _finiteFloat(text)


# FF-H1085. With a DEFAULT namespace in the map, lxml's ElementPath reads a
# positional `[1]` as a child element named `1` (and refuses `last()`), so a
# positional step never matched. Only a path that carries a position is
# rewritten: every bare name gets the `x:` prefix and the map drops the
# default; any other path is searched exactly as before. Kept at the end of
# the module so no line above it moves (line-pinned guards read this file).
_POSITIONAL = _re.compile(r'\[\s*(?:\d+|last\(\)[^\]]*)\s*\]')
_BARE_NAME = _re.compile(
    r'("[^"]*"|\'[^\']*\'|\{[^}]*\})'
    r'|(?<![@:{\w.-])([A-Za-z_][\w.-]*)(?![\w.-])(?!\s*[(:])')
_positional_nsmap = {'x': ns}


def _find_args(path: str):
    """(path, namespaces) for an ElementPath search under `_find_nsmap`."""
    if path and path[0] == '/':
        # lxml's ElementTree.find/findall prefix '.' to a path that starts
        # with '/' and warn (FutureWarning) that this will change; prefix it
        # here so the search stays identical and silent.
        path = '.' + path
    if not path or not _POSITIONAL.search(path):
        return path, _find_nsmap
    return (_BARE_NAME.sub(lambda m: m.group(1) or 'x:' + m.group(2), path),
            _positional_nsmap)


def _refuse_non_text(xpath, value):
    """FF-0003 defect 1: `validate` takes text. Any other type is a caller
    bug, reported as a ValueError naming the leaf, which the dialogs' save
    handlers show, instead of an AttributeError that escaped them."""
    raise ValueError(f'{xpath}: expected a text value, got {type(value).__name__} {value!r}')


# ---------------------------------------------------------------------------
# P-A5D-4 (fx2): every _CoreDB() -- the loaded project DB, the CoreDBReader singleton, each
# reopen / case switch -- recompiled the same configuration XSD with xmlschema (~1.4 s each,
# on the GUI thread; two of them per first project open). The compiled schema is only read
# (find / types), so it is built once per process per file and shared. Keyed on the file's
# path, size and mtime so an edited XSD is recompiled.
_xsdSchemaCache = {}
_xsdSchemaLock = threading.Lock()


def _sharedXsdSchema(path):
    import os
    st = os.stat(path)
    key = (os.path.abspath(str(path)), st.st_size, st.st_mtime_ns)
    with _xsdSchemaLock:
        schema = _xsdSchemaCache.get(key)
        if schema is None:
            schema = xmlschema.XMLSchema(path)
            _xsdSchemaCache.clear()
            _xsdSchemaCache[key] = schema
        return schema


def inTransaction() -> bool:
    """True while a ``with CoreDB():`` transaction is open (the tree may be half built)."""
    return __instance is not None and len(__instance._backupTree) > 0


_listenerFailureHandler = None


def setListenerFailureHandler(handler):
    """``handler(hook, error)`` is called when a transaction listener fails (the GUI shows it)."""
    global _listenerFailureHandler
    _listenerFailureHandler = handler


def _reportListenerFailure(hook, error):
    if _listenerFailureHandler is not None:
        try:
            _listenerFailureHandler(hook, error)
        except Exception:
            logger.exception('The transaction listener failure handler failed')


# FA-A56-6: a throw-away transaction for previews. The dialogs persist their
# widgets inside it, render a file, and every change is rolled back on exit,
# so a preview never edits the project.
from contextlib import contextmanager as _contextmanager


@_contextmanager
def temp_snapshot():
    db = CoreDB()
    with db:
        try:
            yield db
        finally:
            db.markRollbackOnly()


# T8-M2 (2026-11-23): an inputOptionalNumberType value (xs:double or empty; the flow rates since T8-S6
# 6b70c56e) is checked as a number here, as inputNumberType is. Before, a non-number passed this check and
# only the schema assertion at commit refused it, with the raw union text ("The settings could not be
# saved...") instead of "<xpath>: not a number; enter a number.", and a defined $parameter lost its
# batchParameter attribute. Empty stays allowed (the type's other member).
_validate_before_optional_number = _CoreDB.validate


def _validate_optional_number(self, xpath: str, value: str):
    if not isinstance(value, str):
        return _validate_before_optional_number(self, xpath, value)
    element = self.getElement(xpath)
    path = self._xmlTree.getelementpath(element)
    schema = self._schema.find('/{https://foamflow.org}configuration/' + path, namespaces=nsmap)
    if schema is None or schema.type.local_name != 'inputOptionalNumberType':
        return _validate_before_optional_number(self, xpath, value)
    value = value.strip()
    if not value:
        return element, '', None
    batchParameter = None
    if value[0] == '$':
        batchParameter = value[1:]
        found = self._xmlTree.findall(
            f'./runCalculation/batch/parameters/parameter[name="{batchParameter}"]/value', namespaces=nsmap)
        if len(found) == 1:
            value = found[0].text
        else:
            batchParameter = None
    try:
        _xsdDouble(value)
    except (ValueError, TypeError):
        self._lastError = DBError.FLOAT_ONLY
        raise ValueException(DBError.FLOAT_ONLY, xpath, self._lastNote)
    return element, value.lower(), batchParameter


_CoreDB.validate = _validate_optional_number


# ---- MRMP / FF-0841: every new region carries its own <multiphase> -------------------------------------
# The multiphase model moved from /models/multiphaseModels into regions/region/multiphase (one per region;
# foamMultiRun builds each region from its own module, regionSolvers.C:122-158). addRegion creates the
# element at its schema place, seeded from the New Project wizard's recorded choice
# (/models/multiphaseRequested). Appended so no register-cited line moves.
def _mrmpRegionMultiphase(self, region):
    """addRegion's multiphase element (before cellZones), seeded from the wizard's recorded choice."""
    from foamflow.coredb.region_db import newRegionMultiphaseElement, requestedMultiphaseModel
    region.append(newRegionMultiphaseElement(requestedMultiphaseModel(self._xmlTree.getroot())))


# AB1.FXR. A stored raw-YAML override (rawMomentumTransfer, rawHeatTransfer,
# rawPhaseProperties) is text in the XML. Anything else is not a stored value:
# a MagicMock left bound to `CoreDB` by a test made yaml.safe_load read a mock
# stream forever (227 GB on a test PC). Refuse it by name instead of looping.
# Appended so no register-cited line moves.
def storedYamlText(xpath, raw):
    """The stripped override text at `xpath`, or '' when none is stored."""
    if raw is None or raw == '':
        return ''
    if not isinstance(raw, str):
        raise TypeError(f'{xpath}: a stored YAML override must be text, not {type(raw).__name__}')
    return raw.strip()


# GW.6 lane A (DF-10 / DF-11 / DF-21, 2026-12-08): inputOptionalNonNegativeNumberType and
# inputOptionalPositiveNumberType (unions of nonNegative / positive and the empty string: triple point T / p
# and the mixture Dm left blank are not written) has no facet of its own, so the range check
# above never saw it; a negative value was accepted and only the commit-time schema assertion refused it, with
# the raw union text. Empty stays allowed; anything else is a number >= 0 / > 0 (OUT_OF_RANGE otherwise).
_validate_before_optional_non_negative = _CoreDB.validate


def _validate_optional_non_negative(self, xpath: str, value: str):
    if not isinstance(value, str):
        return _validate_before_optional_non_negative(self, xpath, value)
    element = self.getElement(xpath)
    path = self._xmlTree.getelementpath(element)
    schema = self._schema.find('/{https://foamflow.org}configuration/' + path, namespaces=nsmap)
    if schema is None or schema.type.local_name not in ('inputOptionalNonNegativeNumberType',
                                                         'inputOptionalPositiveNumberType'):
        return _validate_before_optional_non_negative(self, xpath, value)
    value = value.strip()
    if not value:
        return element, '', None
    try:
        number = _xsdDouble(value)
    except (ValueError, TypeError):
        self._lastError = DBError.FLOAT_ONLY
        raise ValueException(DBError.FLOAT_ONLY, xpath, self._lastNote)
    if number < 0 or (number == 0 and schema.type.local_name == 'inputOptionalPositiveNumberType'):
        self._lastError = DBError.OUT_OF_RANGE
        raise ValueException(DBError.OUT_OF_RANGE, xpath, self._lastNote)
    return element, value.lower(), None


_CoreDB.validate = _validate_optional_non_negative


# FF-0958 (2026-12-11): a boundary written by addBoundaryCondition (Create Baffles Now) had no wall adhesion
# of the region's phases, so its wall dialog raised LookupError and never opened; one copied from a region with
# other phases had only the source region's. A new boundary gets the pairs of its region's phases, angles blank
# (boundary_db.addMissingWallAdhesions); a copied one gets what the phase change gives every boundary of the region
# (boundary_db.completeRegionBoundaries). Appended so no cited line moves (FF-H712).
def _completeRegionBoundaries(db, rname):
    from foamflow.coredb.boundary_db import completeRegionBoundaries
    completeRegionBoundaries(db, rname)


def _regionNameOf(boundary) -> str:
    return boundary.getparent().getparent().find('name', namespaces=nsmap).text or ''


def _addMissingWallAdhesions(bc, primary, secondaries):
    from foamflow.coredb.boundary_db import addMissingWallAdhesions
    addMissingWallAdhesions(bc, primary, secondaries)


# R11.14 A2 a23x (FF-1116t): the schema walk above visits ~31 000 schema paths and asked
# the same few hundred schema elements for their content model and attributes again at
# every path (1 s on the GUI thread, at the first element insert of every session: the
# chart ids during the main window's construction).  This is the same walk with the two
# per-element answers memoised (pure functions of the static schema element): the same
# three tables, several times faster.  Appended so no register-cited line moves.
_xsdChildOrdersPlainWalk = _xsd_child_orders


def _xsd_child_orders():
    global _xsd_orders_cache, _xsd_decls_cache, _xsd_attrs_cache
    if _xsd_orders_cache is not None:
        return _xsd_orders_cache

    orders: dict[str, list[str]] = {}
    decls: dict[str, list[tuple]] = {}
    attrs: dict[str, list[tuple]] = {}
    try:
        xsd = etree.parse(resource.file(_CoreDB.XSD_PATH))
        root = xsd.getroot()
        named_types = {ct.get('name'): ct
                       for ct in root.findall(f'{_XS}complexType') if ct.get('name')}
        keep = []                   # holds the element proxies, so the memo keys stay the same objects
        children_memo: dict = {}
        attrs_memo: dict = {}

        def ctype_of(element):
            ctype = element.find(f'{_XS}complexType')
            if ctype is None:
                tname = (element.get('type') or '').split(':')[-1]
                ctype = named_types.get(tname)
            return ctype

        def content_children(element):
            found = children_memo.get(element)
            if found is not None:
                return found
            keep.append(element)
            ctype = ctype_of(element)
            out, ordered = [], False
            if ctype is not None:
                model = ctype.find(f'{_XS}sequence')
                ordered = model is not None
                if model is None:
                    model = ctype.find(f'{_XS}all')
                if model is None:
                    ordered = False
                else:
                    for child in model:
                        if child.tag != f'{_XS}element':
                            continue
                        name = child.get('name') or (child.get('ref') or '').split(':')[-1]
                        if name:
                            out.append((name, child))
            found = (out, ordered)
            children_memo[element] = found
            return found

        def declared_attrs(element):
            found = attrs_memo.get(element)
            if found is not None:
                return found
            keep.append(element)
            ctype = ctype_of(element)
            out = []
            if ctype is not None:
                for attribute in ctype.findall(f'{_XS}attribute'):
                    name = attribute.get('name')
                    default = attribute.get('default')
                    if name and default is not None:
                        out.append((name, default))
            attrs_memo[element] = out
            return out

        decl_memo: dict = {}

        def child_decls(element, children):
            found = decl_memo.get(element)
            if found is None:
                found = [(child_name,
                          int(child.get('minOccurs', '1') or '1'),
                          child.get('default') or '',
                          bool(content_children(child)[0]))
                         for child_name, child in children]
                decl_memo[element] = found
            return list(found)

        def walk(element, prefix, depth):
            name = element.get('name')
            if not name or depth > 24:
                return
            path = f'{prefix}/{name}'
            children, ordered = content_children(element)
            declared = declared_attrs(element)
            if declared:
                attrs[path] = list(declared)
            if children and ordered:
                orders[path] = [n for n, _ in children]
            if children:
                decls[path] = child_decls(element, children)
            for _, child in children:
                walk(child, path, depth + 1)

        for element in root.findall(f'{_XS}element'):
            walk(element, '', 0)
    except Exception:                                          # noqa: BLE001
        orders = {}
        decls = {}
        attrs = {}

    _xsd_orders_cache = orders
    _xsd_decls_cache = decls
    _xsd_attrs_cache = attrs
    return _xsd_orders_cache


# FF-1116z (R11.14, owner 2026-12-16; the remainder of FF-1116v). Every
# setValue validated the whole document, also when it changed nothing: eleven
# full checks per General-page save, about 0.12 s on the 1.2 MB motorBike
# store here and 0.35-0.45 s on a test PC. The last successful check is now
# remembered as "this exact document state passed this exact schema", and a
# check whose key equals it is not run again; it is never skipped otherwise.
#
# Key: (id of the tree, its write stamp, id of the schema, its stamp). A stamp
# comes from one monotonic clock and is renewed on every write to the store:
#   - assigning `_xmlTree` or `_xmlSchema` on any instance (load, loadDefault,
#     transaction rollback, CoreDBReader.reloadCoreDB, the writer-probe
#     restore, a test's monkeypatch) - the properties below;
#   - every public _CoreDB method that is not a read (setAttribute, setBulk,
#     add*/remove*/replace*/clear*, copyBoundaryConditions,
#     increaseConfigCount, ...), after it returns or raises;
#   - the module helpers _insert_or_restore, _rewrite_or_restore and
#     _replace_or_restore, before and after they run;
#   - _set_text_or_restore when it changes the text and again when it puts
#     the old text back, and setValue's batchParameter change;
#   - any hand-out of live nodes to code outside this module: getElement,
#     getElements, getXmlTree, getRoot and a read of `_xmlTree` - the caller
#     may change what it got, so its tree is treated as written.
# An object that was never stamped has no key and is always checked. A
# refused check never fills the cache (it is emptied before every full check).
# Not covered: a node taken from the store earlier and changed later, with no
# store call in between; the next write after it runs the full check, and
# increaseConfigCount (what GUI editors call after changing nodes) always
# runs it.
import itertools as _itertools  # noqa: E402

_storeClock = _itertools.count(1)
_storeStamps = {}
_lastPassedValidation = [None]
_COREDB_GLOBALS = globals()


def _stampStore(obj):
    if obj is not None:
        _storeStamps[id(obj)] = next(_storeClock)


def _validationKey(schema, tree):
    treeStamp = _storeStamps.get(id(tree))
    schemaStamp = _storeStamps.get(id(schema))
    if treeStamp is None or schemaStamp is None:
        return None
    return id(tree), treeStamp, id(schema), schemaStamp


def _assertValidCached(schema, tree):
    """schema.assertValid(tree), unless this tree state already passed this
    schema (FF-1116z)."""
    key = _validationKey(schema, tree)
    if key is not None and key == _lastPassedValidation[0]:
        return
    _lastPassedValidation[0] = None
    schema.assertValid(tree)
    if key is not None and key == _validationKey(schema, tree):
        _lastPassedValidation[0] = key


def _set_text_or_restore(schema, tree, element, value):  # noqa: F811
    """Set `element.text`, validate, and return 1 when the change counts
    (0 otherwise). On failure the old text is back and nothing counts.

    A change from '' to None is not counted: that pair happens because of XML
    processing, as the comment it replaces in setValue said.

    FF-1116z: the check is _assertValidCached; an unchanged text skips it when
    the document already passed this schema since its last write."""
    oldText = element.text
    counted = int(oldText != value and bool(oldText or value))
    if oldText != value:
        element.text = value
        _stampStore(tree)
    try:
        _assertValidCached(schema, tree)
    except BaseException:
        if element.text != oldText:
            element.text = oldText
            _stampStore(tree)
        raise
    return counted


def _stampingHelper(helper):
    @functools.wraps(helper)
    def stamped(schema, tree, *args, **kwargs):
        _stampStore(tree)
        try:
            return helper(schema, tree, *args, **kwargs)
        finally:
            _stampStore(tree)
    return stamped


_insert_or_restore = _stampingHelper(_insert_or_restore)
_rewrite_or_restore = _stampingHelper(_rewrite_or_restore)
_replace_or_restore = _stampingHelper(_replace_or_restore)


def _calledFromOutside():
    return sys._getframe(2).f_globals is not _COREDB_GLOBALS


def _getStoreTree(self):
    tree = self.__dict__.get('_xmlTree')
    if _calledFromOutside():
        _stampStore(tree)
    return tree


def _setStoreTree(self, tree):
    old = self.__dict__.get('_xmlTree')
    if old is not None and old is not tree:
        _storeStamps.pop(id(old), None)
    self.__dict__['_xmlTree'] = tree
    _stampStore(tree)


def _getStoreSchema(self):
    return self.__dict__.get('_xmlSchema')


def _setStoreSchema(self, schema):
    self.__dict__['_xmlSchema'] = schema
    _stampStore(schema)


_CoreDB._xmlTree = property(_getStoreTree, _setStoreTree)
_CoreDB._xmlSchema = property(_getStoreSchema, _setStoreSchema)

# Public methods that only read. Every other public method is a write.
_STORE_READS = frozenset({
    'validate', 'exists', 'isModified', 'hasMesh', 'availableID', 'toUniqueText',
    'save', 'saveAs', 'setValue', 'markRollbackOnly',
    'registerTransactionListener', 'unregisterTransactionListener',
})
# Reads that hand out live nodes.
_STORE_HANDOUTS = frozenset({'getElement', 'getElements', 'getXmlTree', 'getRoot'})


def _stampingWrite(method):
    @functools.wraps(method)
    def write(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        finally:
            _stampStore(self.__dict__.get('_xmlTree'))
    return write


def _stampingHandout(method):
    @functools.wraps(method)
    def handout(self, *args, **kwargs):
        if sys._getframe(1).f_globals is not _COREDB_GLOBALS:
            _stampStore(self.__dict__.get('_xmlTree'))
        return method(self, *args, **kwargs)
    return handout


for _name, _member in list(vars(_CoreDB).items()):
    if _name.startswith('_') or not callable(_member) or isinstance(_member, type):
        continue
    if _name in _STORE_HANDOUTS:
        setattr(_CoreDB, _name, _stampingHandout(_member))
    elif not _name.startswith('get') and _name not in _STORE_READS:
        setattr(_CoreDB, _name, _stampingWrite(_member))
del _name, _member
