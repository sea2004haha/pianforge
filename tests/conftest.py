"""Default pytest always isolates writable runtime state before loading any app module.

Existing tests may import server or WorkshopService during collection, so
setting test directories only in a later fixture is too late.  This guard
never points tests at the developer's live library.
"""
from pathlib import Path
import os
import tempfile

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="pianforge-pytest-isolation-"))
for variable, name in (("PIANFORGE_DATA","projects"),("PIANFORGE_WORKSHOP","workshop")):
    target = _TEST_ROOT / name
    target.mkdir()
    os.environ[variable] = str(target)
os.environ["PIANFORGE_NO_SEED"]="1"
os.environ["PIANFORGE_SEED_BACKGROUNDS"]="0"
os.environ["PIANFORGE_AUTO_PREPARE_DEMO"]="0"
