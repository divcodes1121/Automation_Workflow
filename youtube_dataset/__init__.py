"""Clash Royale YouTube dataset collector and offline title-intelligence lab.

A standalone subsystem, isolated the same way ``analyzer/`` and
``asset_manager/`` are: it NEVER imports ``backend`` (or is imported by it).
The only handoff to the production pipeline is a file -- the exported
``title_intelligence.json`` -- exactly like the analyzer's
``gameplay_analysis.json``.

Two halves, deliberately separated:

* ``collector/`` is the ONLY package that touches the network, and it only
  runs when you type ``collect`` or ``update`` at a command prompt. Nothing
  here polls, schedules, or refreshes in the background.
* ``database/``, ``analysis/`` and ``exporter/`` are strictly OFFLINE. The
  entry points that use them call :func:`youtube_dataset.offline.enforce_offline`
  which blocks socket creation for the whole process, so "offline" is
  enforced by the runtime rather than promised by a comment.
"""

__all__ = ["__version__"]

__version__ = "1.0"
