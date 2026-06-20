"""Shared result type for assertion-class checks."""

from dataclasses import dataclass


@dataclass
class AssertionResult:
    passed: bool
    name: str
    detail: str
