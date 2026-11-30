"""Death Stranding Director's Cut adapter (adapter.py), its install (install.py), launch, plug-in and probes."""

from capture import host

# The game is started through Steam (steam://rungameid, launch.py). Under Proton it shares the prefix
# that holds the Steam client of the Rockstar games and Kingdom Come (`capture host steam`), signed in
# to the account whose id names the save folder (233219126, the same as the PC's: checked 2026-11-30);
# nothing on Windows.
host.use_prefix("deathstranding", "rockstar")
