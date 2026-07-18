"""Public Python API for Deep Discover."""

from .discovery import DiscoveredPaper, DiscoveryResult, discover
from .pipeline import Pipeline, Result

__all__ = [
    "DiscoveredPaper",
    "DiscoveryResult",
    "Pipeline",
    "Result",
    "discover",
]
__version__ = "0.2.0"
