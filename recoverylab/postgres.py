"""PostgreSQL lab adapter. Only fixed Docker Compose services are addressed."""
from __future__ import annotations

import csv
import hashlib
import io
import tempfile
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .policy import Check


class LabError(Exception):
    """An operational error with a user-readable message."""


@dataclass(frozen=True)
class Fingerprint:
    rows: int
    sha256: str


SOURCE = "source"
RECOVERY = "recovery"
SOURCE_DB = "lab"
DB_PATTERN = re.compile(r"recoverylab_[0-9a-f]{32}")
QUERY = (
    "COPY (SELECT id, payload FROM public.recoverylab_items ORDER BY id) "
    "TO STDOUT WITH (FORMAT CSV)"
)


class ComposePostgres:
    def __init__(self, compose_file: Path, timeout: int = 120) -> None:
        self.base = ["docker", "compose", "-f", str(compose_file.resolve())]
        self.timeout = timeout

    def _run(self, service: str, args: list[str], *, stdin=None, stdout=None) -> bytes:
        if service not in (SOURCE, RECOVERY):
            raise LabError("Unknown lab service.")
        command = [*self.base, "exec", "-T", service, *args]
        try:
            result = subprocess.run(
                command,
                stdin=stdin,
                stdout=stdout if stdout is not None else subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=self.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise LabError("Docker CLI was not found. Install/start Docker Desktop.") from exc
        except subprocess.TimeoutExpired as exc:
            raise LabError(f"{service}: {args[0]} exceeded {self.timeout}s") from exc
        except OSError as exc:
            raise LabError(f"Unable to execute {args[0]}: {exc}") from exc
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise LabError(f"{service}: {args[0]} failed: {detail[:1500]}")
        return result.stdout or b""

    @staticmethod
    def _guard_recovery_db(database: str) -> None:
        if not DB_PATTERN.fullmatch(database):
            raise LabError("Refusing to operate on a non-generated recovery database.")

    def dump(self, archive: Path) -> None:
        with archive.open("wb") as output:
            self._run(
                SOURCE, ["pg_dump", "-U", "postgres", "-d", SOURCE_DB, "-Fc"],
                stdout=output,
            )

    def create(self, database: str) -> None:
        self._guard_recovery_db(database)
        self._run(RECOVERY, ["createdb", "-U", "postgres", database])

    def restore(self, database: str, archive: Path) -> None:
        self._guard_recovery_db(database)
        with archive.open("rb") as input_file:
            self._run(
                RECOVERY,
                ["pg_restore", "-U", "postgres", "-d", database,
                 "--exit-on-error", "--no-owner", "--no-privileges"],
                stdin=input_file,
            )

    def drop(self, database: str) -> None:
        self._guard_recovery_db(database)
        self._run(RECOVERY, ["dropdb", "-U", "postgres", "--if-exists", database])

    def fingerprint(self, service: str, database: str) -> Fingerprint:
        return self._fingerprint_query(service, database, QUERY)

    def fingerprint_check(self, service: str, database: str, check: Check) -> Fingerprint:
        return self._fingerprint_query(service, database, check.copy_query())

    def _fingerprint_query(self, service: str, database: str, query: str) -> Fingerprint:
        if service == RECOVERY:
            self._guard_recovery_db(database)
        elif (service, database) != (SOURCE, SOURCE_DB):
            raise LabError("Refusing to inspect a non-lab database.")
        # Spool COPY to disk; never hold a large dataset in RAM. Hash the
        # exact bytes, then parse CSV (including multiline values) incrementally.
        with tempfile.TemporaryFile(mode="w+b") as raw:
            self._run(
                service,
                ["psql", "-X", "-q", "-U", "postgres", "-d", database,
                 "-v", "ON_ERROR_STOP=1", "-c", query],
                stdout=raw,
            )
            raw.seek(0)
            digest = hashlib.sha256()
            while chunk := raw.read(1024 * 1024):
                digest.update(chunk)
            raw.seek(0)
            try:
                with io.TextIOWrapper(raw, encoding="utf-8", newline="") as decoded:
                    rows = sum(1 for _ in csv.reader(decoded, strict=True))
            except (UnicodeError, csv.Error) as exc:
                raise LabError("Invalid fingerprint output.") from exc
        return Fingerprint(rows, digest.hexdigest())



class LocalRecoveryPostgres(ComposePostgres):
    """Recovery-only PostgreSQL tools, fixed to the pod-local sidecar."""

    def __init__(self, timeout: int = 120) -> None:
        self.timeout = timeout

    def dump(self, archive: Path) -> None:
        raise LabError("The local recovery adapter cannot access or back up a source database.")

    def _run(self, service: str, args: list[str], *, stdin=None, stdout=None) -> bytes:
        import os

        if service != RECOVERY or args[0] not in {"createdb", "pg_restore", "psql", "dropdb"}:
            raise LabError("The local adapter only permits recovery operations.")
        password = os.environ.get("PGPASSWORD")
        if not password:
            raise LabError("The local recovery PostgreSQL password is not configured.")
        # Ignore ambient libpq routing settings: only the dedicated loopback
        # instance is an allowed target. No shell or Docker socket is used.
        env = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
        env.update({
            "PGHOST": "127.0.0.1",
            "PGPORT": "5432",
            "PGPASSWORD": password,
            "PGCONNECT_TIMEOUT": "5",
            "PGCLIENTENCODING": "UTF8",
            "PGSSLMODE": "disable",
        })
        try:
            result = subprocess.run(
                args, stdin=stdin, stdout=stdout if stdout is not None else subprocess.PIPE,
                stderr=subprocess.PIPE, timeout=self.timeout, check=False, env=env,
            )
        except FileNotFoundError as exc:
            raise LabError("PostgreSQL client tools are not installed in the recovery worker.") from exc
        except subprocess.TimeoutExpired as exc:
            raise LabError(f"recovery: {args[0]} exceeded {self.timeout}s") from exc
        except OSError as exc:
            raise LabError(f"Unable to execute {args[0]}: {exc}") from exc
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace").strip()
            raise LabError(f"recovery: {args[0]} failed: {detail[:1500]}")
        return result.stdout or b""
