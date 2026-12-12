"""Stock-control ledger: FIFO lots, a JSON store and a reorder report.

The project is deliberately small but not single-module: the ledger owns lot state, the store
serialises it, the report groups it, and the CLI is the user entry point.
"""

from .ledger import Ledger
from .models import Lot
from .store import load, save

__all__ = ["Ledger", "Lot", "load", "save"]
