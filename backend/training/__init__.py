"""Trains the model that scores payments, on made-up ones: uv run python -m training"""

import sys

from app.core.config import REPO_ROOT

# The simulator is a single file of its own, not a package.
sys.path.append(str(REPO_ROOT / "simulator"))
