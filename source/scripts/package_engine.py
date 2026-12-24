"""Bundle the engine package into a single zip the app runs with its own Python."""

import sys
import zipfile
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "engine"
dest = Path(sys.argv[1]) if len(sys.argv) > 1 else root.parent / "build" / "engine.pyz"
dest.parent.mkdir(parents=True, exist_ok=True)
with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as z:
    z.writestr("__main__.py", "from colabkeeper.cli import main\nraise SystemExit(main())\n")
    for file in sorted((root / "colabkeeper").glob("*.py")):
        z.write(file, file.relative_to(root))
print("engine ->", dest)
