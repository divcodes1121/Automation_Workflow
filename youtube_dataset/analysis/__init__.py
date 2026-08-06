"""Offline analysis of the collected dataset.

Nothing in this package opens a socket. It reads SQLite, computes with pandas
/ scikit-learn, and writes files. The ``analyze`` entry point enforces that at
runtime by blocking socket creation before importing any of it.
"""

from youtube_dataset.analysis.loader import load_channels, load_videos
from youtube_dataset.analysis.report import AnalysisReport, run_analysis

__all__ = ["AnalysisReport", "load_channels", "load_videos", "run_analysis"]
