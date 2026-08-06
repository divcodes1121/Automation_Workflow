"""The ONLY package in this subsystem that touches the network.

Nothing here runs on a timer. It executes when, and only when, a human types
``collect`` or ``update`` at a command prompt. The offline half of the
subsystem never imports this package -- and cannot, because the offline entry
points block socket creation before anything else is imported.
"""

from youtube_dataset.collector.harvester import CollectionReport, Collector
from youtube_dataset.collector.quota import QuotaExceeded, QuotaTracker
from youtube_dataset.collector.shorts import classify_short, is_on_topic

__all__ = [
    "CollectionReport",
    "Collector",
    "QuotaExceeded",
    "QuotaTracker",
    "classify_short",
    "is_on_topic",
]
