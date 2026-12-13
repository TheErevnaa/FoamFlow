# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto

class FType(Enum):
    SCALAR = auto()
    VECTOR = auto()

@dataclass(frozen=True)
class ASTNode:
    col_offset: int
    end_col_offset: int

@dataclass(frozen=True)
class Num(ASTNode):
    value: float | int

@dataclass(frozen=True)
class FieldRef(ASTNode):
    name: str
    ftype: FType | None = None

@dataclass(frozen=True)
class Component(ASTNode):
    field: ASTNode
    axis: str

@dataclass(frozen=True)
class Call(ASTNode):
    fn: str
    args: tuple[ASTNode, ...]

@dataclass(frozen=True)
class BinOp(ASTNode):
    op: str
    left: ASTNode
    right: ASTNode

@dataclass(frozen=True)
class UnaryOp(ASTNode):
    op: str
    operand: ASTNode
