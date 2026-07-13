from pathlib import Path

from .._common import load_golden
from .schema import VerifierItem


def load_verifier_golden(path: Path) -> list[VerifierItem]:
    return load_golden(path, VerifierItem)
