"""Explicit lab faults applied exclusively to a private downloaded fixture."""
from __future__ import annotations

import json
import re
from pathlib import Path

from .engine import parse_manifest, write_json
from .postgres import LabError

LAB_FAULTS = ("missing-archive", "same-size-corruption", "fingerprint-mismatch")


def inject_download_fault(directory: Path, temporary_root: Path, fault: str) -> None:
    """Change only the verified download inside the caller's temporary directory.

    Never writes to object storage or to an original local backup directory.
    The CLI creates and owns temporary_root; the guard also rejects symlinks.
    """
    if fault not in LAB_FAULTS:
        raise LabError("Unknown lab fault.")
    root = temporary_root.resolve()
    if (
        not root.name.startswith("recoverylab-s3-")
        or not re.fullmatch(r"[0-9a-f]{32}", directory.name)
        or directory.is_symlink()
        or directory.resolve().parent != root
    ):
        raise LabError("Fault injection requires a private RecoveryLab S3 download.")
    archive = directory / "database.dump"
    manifest_path = directory / "manifest.json"
    if any(path.is_symlink() or not path.is_file() for path in (archive, manifest_path)):
        raise LabError("Fault injection requires regular, intact fixture files.")

    if fault == "missing-archive":
        archive.unlink()
    elif fault == "same-size-corruption":
        with archive.open("r+b") as handle:
            first = handle.read(1)
            if not first:
                raise LabError("Cannot mutate an empty fixture archive.")
            handle.seek(0)
            handle.write(bytes([first[0] ^ 1]))
    else:
        try:
            manifest, _, _ = parse_manifest(json.loads(manifest_path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise LabError("Fault injection requires a valid fixture manifest.") from exc
        # Change only the recorded expectation, not the restored data. This
        # deliberately models an incorrect application-level recovery contract.
        if manifest["schema_version"] == 1:
            expected = manifest["expected_fingerprint"]
        else:
            expected = manifest["expected_checks"][sorted(manifest["expected_checks"])[0]]
        expected["sha256"] = "0" * 64 if expected["sha256"] != "0" * 64 else "1" * 64
        write_json(manifest_path, manifest)
