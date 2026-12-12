"""Build a reproducible, metadata-free XIAO replay archive from a verified input directory."""

import argparse
import gzip
from io import BytesIO
from pathlib import Path
import tarfile


FILES = (
    "board/02 XIAO Header & nRF52840.kicad_sch",
    "board/Seeed Studio XIAO nRF52840 v1.1.kicad_pcb",
    "build-provenance.md", "stock-order.csv", "dnp-order.csv",
    "easyeda-import.json", "verification.md", "verification.txt",
) + tuple(
    f"{build}/{name}"
    for build in ("address", "header", "stock")
    for name in (".config", "include/generated/zephyr/devicetree_generated.h",
                 "zephyr.bin", "zephyr.dts", "zephyr.elf")
)


def package(source: Path, output: Path) -> None:
    source = source.resolve(strict=True)
    archive = BytesIO()
    with gzip.GzipFile(fileobj=archive, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as bundle:
            for name in sorted(FILES):
                path = source / name
                if path.resolve(strict=True) != path or not path.is_file():
                    raise ValueError(f"Expected a regular file in the bundle directory: {name}")
                info = tarfile.TarInfo(f"firmware-review/{name}")
                info.size = path.stat().st_size
                if not info.size:
                    raise ValueError(f"Empty input: {name}")
                with path.open("rb") as payload:
                    bundle.addfile(info, payload)
    with output.open("xb") as dest:
        dest.write(archive.getbuffer())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package(args.source, args.output)
