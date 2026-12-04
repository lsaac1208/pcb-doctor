"""Runnable entry for ``python -m pcb_doctor`` and the ``pcb-doctor`` script."""

import sys
from pathlib import Path


def main():
    """Delegate to ``scripts.pcb_doctor.main`` without adding runtime dependencies.

    Source checkouts keep ``scripts`` beside this package. An installed
    distribution ships that directory as a package, so the same import works
    for ``python -m pcb_doctor`` and the ``pcb-doctor`` console script.
    """
    root = Path(__file__).resolve().parents[1]
    if (root / "scripts" / "pcb_doctor.py").is_file():
        root_text = str(root)
        if root_text not in sys.path:
            sys.path.insert(0, root_text)
    from scripts.pcb_doctor import main as cli_main

    return cli_main()


if __name__ == "__main__":
    sys.exit(main())
