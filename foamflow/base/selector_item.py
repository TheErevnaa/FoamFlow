#!/usr/bin/env python
# -*- coding: utf-8 -*-

from dataclasses import dataclass


@dataclass
class SelectorItem:
    label: str
    text: str
    data: str
