"""reforge — turn past AI coding sessions into model-agnostic build specs.

Reads Claude Code and Codex session logs that already exist on disk, distills
each one into a portable spec (goal + prompts + lessons learned), so you can
hand it to a newer model and rebuild the app better.
"""

__version__ = "0.1.0"
