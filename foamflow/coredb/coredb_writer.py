#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

from PySide6.QtCore import QCoreApplication

from foamflow.coredb.coredb import CoreDB, DBError, ValueException


logger = logging.getLogger(__name__)


def boolToDBText(value):
    return 'true' if value else 'false'


class WriteItem:
    def __init__(self, xpath, label=None):
        self._xpath = xpath
        self._label = label

    @property
    def label(self):
        return self._label


class ValueSet(WriteItem):
    def __init__(self, xpath, value, label):
        super().__init__(xpath, label)
        self._value = value

    def apply(self, db):
        return db.setValue(self._xpath, self._value)


class AttributeSet(WriteItem):
    def __init__(self, xpath, name, value):
        super().__init__(xpath)
        self._name = name
        self._value = value

    def apply(self, db):
        return db.setAttribute(self._xpath, self._name, self._value)


class ElementAdd(WriteItem):
    """Add a child element, given as XML TEXT.

    `element` is a string, not a parsed element — apply() forwards it to
    addElementFromString. Passing an lxml Element instead fails much later,
    inside the DB, as `ValueError: can only parse strings`, and a page that
    catches its save errors turns that into a rolled-back save with no clue
    where it came from. Caught at construction instead.
    """

    def __init__(self, xpath, element, label):
        super().__init__(xpath, label)
        if not isinstance(element, (str, bytes)):
            raise TypeError(
                f'ElementAdd({xpath!r}) takes the element as XML text, got '
                f'{type(element).__name__}. Pass the string, not a parsed '
                f'element.')
        self._element = element

    def apply(self, db):
        return db.addElementFromString(self._xpath, self._element)


class ElementRemove(WriteItem):
    def __init__(self, xpath):
        super().__init__(xpath)

    def apply(self, db):
        return db.removeElement(self._xpath)


class ElementClear(WriteItem):
    def __init__(self, xpath, label):
        super().__init__(xpath, label)  # pass label so errors report correctly

    def apply(self, db):
        return db.clearElement(self._xpath)


class FunctionCall(WriteItem):
    def __init__(self, function, args, label=None):
        super().__init__(None, label)
        self._function = function
        self._args = args

    def apply(self, db):
        if callable(self._function):
            return self._function(*self._args, db=db)
        return getattr(db, self._function)(*self._args)


class DBWriterError:
    def __init__(self, name, error, message=None):
        self._name = name
        self._error = error
        self._message = message

    def toMessage(self):
        if self._error == DBError.OUT_OF_RANGE:
            return QCoreApplication.translate('CoreDBWriter', '{0} is out of range.').format(self._name)
        elif self._error == DBError.INTEGER_ONLY:
            return QCoreApplication.translate('CoreDBWriter', '{0} must be a integer.').format(self._name)
        elif self._error == DBError.FLOAT_ONLY:
            return QCoreApplication.translate('CoreDBWriter', '{0} must be a float.').format(self._name)
        elif self._error == DBError.REFERENCED:
            if self._message:
                return QCoreApplication.translate(
                    'CoreDBWriter', '{0} could not be written. {1}').format(self._name, self._message)
            return QCoreApplication.translate('CoreDBWriter', '{0} is referenced by other configurations.').format(self._name)
        else:
            return QCoreApplication.translate('CoreDBWriter', '{0} is invalid. {1}').format(self._name, self._error)


class CoreDBWriter:
    def __init__(self):
        self._items = []
        self._errors = None

        self._db = CoreDB()

    def append(self, xpath, value, label):
        self._items.append(ValueSet(xpath, value, label))

    def setAttribute(self, xpath, name, value):
        self._items.append(AttributeSet(xpath, name, value))

    def addElement(self, xpath, element, label=None):
        self._items.append(ElementAdd(xpath, element, label))

    def removeElement(self, xpath):
        self._items.append(ElementRemove(xpath))

    def clearElement(self, xpath, label=None):
        self._items.append(ElementClear(xpath, label))

    def callFunction(self, func, args, label=None):
        self._items.append(FunctionCall(func, args, label))

    def write(self):
        self._errors = []
        with self._db:
            for i in self._items:
                try:
                    i.apply(self._db)
                except ValueException as ex:
                    error, message = ex.args
                    self._errors.append(DBWriterError(i.label, error, message))
                    self._db.markRollbackOnly()
                except LookupError as ex:
                    logger.exception('CoreDBWriter failed to apply item at %s', getattr(i, '_xpath', None))
                    # Bad XPath or structural DB error — report as a writer error
                    self._errors.append(DBWriterError(
                        i.label or str(i._xpath),
                        DBError.REFERENCED,
                        str(ex) or 'Invalid configuration path.'
                    ))
                    self._db.markRollbackOnly()
                except Exception as ex:
                    logger.exception('CoreDBWriter failed to apply item at %s', getattr(i, '_xpath', None))
                    self._errors.append(DBWriterError(
                        i.label or str(getattr(i, '_xpath', None)),
                        DBError.REFERENCED,
                        str(ex) or ex.__class__.__name__
                    ))
                    self._db.markRollbackOnly()
                    break

        return len(self._errors)

    def firstError(self):
        return self._errors[0]

    def updateInDB(self, db):
        for i in self._items:
            try:
                i.apply(db)
            except ValueException as ex:
                error, message = ex.args
                raise ValueError(DBWriterError(i.label, error, message).toMessage())


# FF-0330: "must be an integer" (it read "must be a integer"); every other error
# keeps the text of DBWriterError.toMessage.
_toMessageAIntegerText = DBWriterError.toMessage


def _toMessage(self):
    if self._error == DBError.INTEGER_ONLY:
        return QCoreApplication.translate('CoreDBWriter', '{0} must be an integer.').format(self._name)
    return _toMessageAIntegerText(self)


_toMessage.__wrapped__ = _toMessageAIntegerText
DBWriterError.toMessage = _toMessage
