"""Cyberpunk 2077 adapter (adapter.py), its install (install.py), launch and probes."""

from capture import host

# its own X display under Proton when the machine gives it one (out/config.json games.cyberpunk.display)
host.use_display("cyberpunk")
