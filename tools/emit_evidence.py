#!/usr/bin/env python3
# Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away.
"""Assemble a Verification Evidence Packet from resolved control results.

Keying contract (harkers/repo-standards#23): ``controls`` is keyed by canonical
control ID, not by the profile's producer name. Several producer names can map
to one control ID (``tests``/``lint``/``markdown_lint``/``link_check`` all feed
``RS-BUILD-001``), so the block aggregates its members: the requirement is
REQUIRED if any member is REQUIRED, and the status is the worst member status.

Every control ID in the taxonomy appears in every packet. A control with no
producer name in the current profile (``RS-BUILD-002``, ``RS-SEC-006`` today)
is emitted as ``NOT_APPLICABLE`` with an explicit reason rather than omitted:
omission is indistinguishable from "never required", which is the ambiguity
the completion evidence standard exists to remove.

A required control whose producer reported no result is ``BLOCKED`` with
``missing_control``/``missing_tool`` set. It is never omitted and never PASS.

This module also provides the controlled Grype vulnerability database lifecycle
(``--prepare-grype-db``) and reconciles scanner dependency/database failures into
``BLOCKED`` status before emitting the Verification Evidence Packet.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from tools.assurance import resolve
from tools.findings import fingerprint
from tools.producers import remediation_for
from tools.validate_evidence import overall_status

CONTROL_ORDER = [
    "RS-BUILD-001",
    "RS-BUILD-002",
    "RS-SEC-001",
    "RS-SEC-002",
    "RS-SEC-003",
    "RS-SEC-004",
    "RS-SEC-005",
    "RS-SEC-006",
]

STATUS_PRECEDENCE = ["PASS", "NOT_APPLICABLE", "WARN", "BLOCKED", "FAIL"]

DEFAULT_TOOLS = {
    "secret_detection": "gitleaks",
    "sbom": "syft",
    "vulnerability_scan": "grype",
    "sast": "opengrep",
    "infrastructure_scan": "trivy",
}

NO_PRODUCER_REASON = "no producer mapped for this control in the current profile"

#: RS-BUILD-002 is satisfied by the gate's own validate step, so it can have no
#: producer by construction. Saying so explicitly is better than a generic
#: "no producer mapped" that reads like a missing tool (rs#77).
GATE_ONLY_REASON = (
    "completion evidence is validated by the gate's validate-evidence step; "
    "this control has no separate producer by design"
)

DEFAULT_MANIFEST_URL = "https://grype.anchore.io/databases/v6/latest.json"
DEFAULT_MAX_AGE_HOURS = 72.0  # 3 days (matches policy/policy.yaml max_data_age_days: 3)
EXPECTED_SCHEMA_PATTERN = re.compile(r"^v?6(?:\.\d+)*$")
SHA256_CHECKSUM_PATTERN = re.compile(r"^sha256:([0-9a-f]{64})$")
SAFE_ARCHIVE_NAME_PATTERN = re.compile(r"^[A-Za-z0-9._:-]+\.tar\.(?:zst|gz|xz)$")

ARCHIVE_FILENAME = "vulnerability-db.tar.zst"
METADATA_FILENAME = "metadata.json"
DEFAULT_STATUS_FILENAME = "grype-db-status.json"
CACHE_KEY_PREFIX = "grype-db-v6-linux-amd64"

INFRA_FAILURE_PATTERNS = (
    "unable to update vulnerability database",
    "unable to download db",
    "failed to load vulnerability db",
    "database does not exist",
    "vulnerability database is older than",
    "vulnerability database was built",
    "bad record mac",
    "decryption failed or bad record mac",
    "the requested url returned error: 504",
    "504 gateway time-out",
)

LOGGER = logging.getLogger("repo_standards.grype_db")


def configure_logging(level_name: str | None = None) -> None:
    resolved_name = (level_name or os.environ.get("LOG_LEVEL") or "info").strip().upper()
    level = getattr(logging, resolved_name, logging.INFO)
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )
    LOGGER.setLevel(level)


@dataclass
class CachedDbCheck:
    state: str  # "valid" | "missing" | "stale" | "corrupt" | "incompatible"
    metadata: dict[str, Any] | None
    age_hours: float | None
    reason: str


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_iso_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_compatible_schema(schema_version: Any) -> bool:
    if not isinstance(schema_version, str):
        return False
    return bool(EXPECTED_SCHEMA_PATTERN.match(schema_version.strip()))


def _is_regular_non_symlink(path: Path) -> bool:
    try:
        st = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode)


def _safe_remove(path: Path) -> None:
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    except OSError as exc:
        LOGGER.warning("failed to stat %s during cleanup: %s", path, exc)
        return
    try:
        if stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode):
            shutil.rmtree(path)
        else:
            path.unlink()
    except OSError as exc:
        LOGGER.warning("failed to remove %s during cleanup: %s", path, exc)


def prepare_cache_dir(cache_dir: Path) -> None:
    """Ensure cache_dir is a real directory owned by the runner (never a symlink)."""
    try:
        st = cache_dir.lstat()
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            LOGGER.warning("replacing non-directory or symlinked cache_dir: %s", cache_dir)
            _safe_remove(cache_dir)
    except FileNotFoundError:
        pass
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_dir.chmod(0o700)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def purge_cache_entries(cache_dir: Path) -> None:
    for name in (ARCHIVE_FILENAME, METADATA_FILENAME):
        _safe_remove(cache_dir / name)


def validate_cached_db(
    cache_dir: Path,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
) -> CachedDbCheck:
    """Validate a cached Grype DB archive and its metadata before any use."""
    current_time = now or _utc_now()
    meta_path = cache_dir / METADATA_FILENAME
    archive_path = cache_dir / ARCHIVE_FILENAME

    meta_exists = meta_path.exists() or meta_path.is_symlink()
    archive_exists = archive_path.exists() or archive_path.is_symlink()
    if not meta_exists and not archive_exists:
        return CachedDbCheck(
            state="missing",
            metadata=None,
            age_hours=None,
            reason="no cached database archive present",
        )

    if not _is_regular_non_symlink(meta_path) or not _is_regular_non_symlink(archive_path):
        LOGGER.warning(
            "rejecting cached Grype DB: irregular or incomplete cache entry in %s",
            cache_dir,
        )
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=None,
            age_hours=None,
            reason="cached database entry is missing a regular file or is a symlink/special file",
        )

    try:
        metadata = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        LOGGER.warning("rejecting cached Grype DB: unreadable metadata.json: %s", exc)
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=None,
            age_hours=None,
            reason=f"corrupt metadata.json: {exc}",
        )

    if not isinstance(metadata, dict):
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=None,
            age_hours=None,
            reason="metadata.json root is not an object",
        )

    schema_version = metadata.get("schemaVersion")
    if not is_compatible_schema(schema_version):
        LOGGER.warning(
            "rejecting cached Grype DB: incompatible schemaVersion=%r",
            schema_version,
        )
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="incompatible",
            metadata=metadata,
            age_hours=None,
            reason=f"incompatible Grype database schemaVersion: {schema_version!r}",
        )

    checksum = metadata.get("checksum", "")
    checksum_match = (
        SHA256_CHECKSUM_PATTERN.match(checksum) if isinstance(checksum, str) else None
    )
    if not checksum_match:
        LOGGER.warning("rejecting cached Grype DB: invalid checksum=%r", checksum)
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=metadata,
            age_hours=None,
            reason=f"invalid checksum format in metadata.json: {checksum!r}",
        )

    expected_sha = checksum_match.group(1)
    actual_sha = sha256_file(archive_path)
    if actual_sha != expected_sha:
        LOGGER.warning(
            "rejecting cached Grype DB: SHA-256 mismatch (expected %s, got %s)",
            expected_sha,
            actual_sha,
        )
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=metadata,
            age_hours=None,
            reason=f"cached database archive SHA-256 mismatch: expected {expected_sha}, got {actual_sha}",
        )

    built_dt = parse_iso_timestamp(metadata.get("built"))
    if built_dt is None:
        LOGGER.warning("rejecting cached Grype DB: invalid built timestamp=%r", metadata.get("built"))
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=metadata,
            age_hours=None,
            reason=f"invalid built timestamp in metadata.json: {metadata.get('built')!r}",
        )

    age_hours = round((current_time - built_dt).total_seconds() / 3600.0, 3)
    if age_hours < -1.0:
        LOGGER.warning("rejecting cached Grype DB: built timestamp is in the future (%sh)", age_hours)
        purge_cache_entries(cache_dir)
        return CachedDbCheck(
            state="corrupt",
            metadata=metadata,
            age_hours=age_hours,
            reason=f"database built timestamp is unreasonably in the future ({age_hours:.2f}h)",
        )

    metadata["archive_sha256"] = expected_sha
    if age_hours > max_age_hours:
        LOGGER.warning(
            "cached Grype DB is stale: age=%.2fh exceeds max_age_hours=%.2fh (built=%s)",
            age_hours,
            max_age_hours,
            metadata.get("built"),
        )
        return CachedDbCheck(
            state="stale",
            metadata=metadata,
            age_hours=age_hours,
            reason=f"cached database age {age_hours:.2f}h exceeds freshness threshold {max_age_hours:.2f}h",
        )

    return CachedDbCheck(
        state="valid",
        metadata=metadata,
        age_hours=age_hours,
        reason="cached database is hash-verified, schema-compatible, and fresh",
    )


def _download_to_path(
    url: str,
    dest: Path,
    retries: int = 3,
    retry_delay: int = 2,
    timeout: int = 300,
) -> None:
    """Download url to dest using curl with bounded retries, or copy from file://."""
    parsed = urlparse(url)
    if parsed.scheme == "file":
        src = Path(parsed.path)
        if not src.is_file():
            raise RuntimeError(f"local source file does not exist: {src}")
        shutil.copyfile(src, dest)
        return
    if parsed.scheme not in {"https", "http"}:
        raise RuntimeError(f"unsupported URL scheme {parsed.scheme!r} for {url}")

    cmd = [
        "curl",
        "--retry",
        str(retries),
        "--retry-all-errors",
        "--retry-delay",
        str(retry_delay),
        "--connect-timeout",
        "15",
        "--max-time",
        str(timeout),
        "-sSfL",
        "-o",
        str(dest),
        url,
    ]
    LOGGER.debug("downloading %s -> %s", url, dest)
    completed = subprocess.run(cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        _safe_remove(dest)
        stderr = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(
            f"download failed for {url} (curl exit {completed.returncode}): {stderr}"
        )
    if not _is_regular_non_symlink(dest) or dest.stat().st_size == 0:
        _safe_remove(dest)
        raise RuntimeError(f"download produced empty or invalid file for {url}")


def _resolve_archive_url(manifest_url: str, raw_path: str) -> str:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise RuntimeError("latest.json missing archive 'path'")
    cleaned = raw_path.strip()
    if "/" in cleaned or "\\" in cleaned or ".." in cleaned or not SAFE_ARCHIVE_NAME_PATTERN.match(cleaned):
        raise RuntimeError(f"latest.json contains unsafe archive path: {raw_path!r}")
    base = manifest_url.rsplit("/", 1)[0] + "/"
    return urljoin(base, cleaned)


def refresh_from_source(
    cache_dir: Path,
    manifest_url: str = DEFAULT_MANIFEST_URL,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
    existing_valid_sha256: str | None = None,
    retries: int = 3,
    retry_delay: int = 2,
    timeout: int = 300,
) -> dict[str, Any]:
    """Fetch latest.json, validate manifest metadata, and atomically stage archive if needed."""
    current_time = now or _utc_now()
    pid = os.getpid()
    manifest_part = cache_dir / f"latest.json.part.{pid}"
    archive_part = cache_dir / f"{ARCHIVE_FILENAME}.part.{pid}"
    meta_part = cache_dir / f"{METADATA_FILENAME}.part.{pid}"

    try:
        _download_to_path(
            manifest_url,
            manifest_part,
            retries=retries,
            retry_delay=retry_delay,
            timeout=min(timeout, 60),
        )
        try:
            manifest = json.loads(manifest_part.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"upstream latest.json is not valid JSON: {exc}") from exc
    finally:
        _safe_remove(manifest_part)

    if not isinstance(manifest, dict):
        raise RuntimeError("upstream latest.json root is not a JSON object")

    if manifest.get("status") not in {None, "active"}:
        raise RuntimeError(f"upstream database status is not active: {manifest.get('status')!r}")

    schema_version = manifest.get("schemaVersion")
    if not is_compatible_schema(schema_version):
        raise RuntimeError(f"upstream database schemaVersion is incompatible: {schema_version!r}")

    checksum = manifest.get("checksum", "")
    checksum_match = (
        SHA256_CHECKSUM_PATTERN.match(checksum) if isinstance(checksum, str) else None
    )
    if not checksum_match:
        raise RuntimeError(f"upstream latest.json has invalid checksum: {checksum!r}")
    expected_sha = checksum_match.group(1)

    built_raw = manifest.get("built")
    built_dt = parse_iso_timestamp(built_raw)
    if built_dt is None:
        raise RuntimeError(f"upstream latest.json has invalid built timestamp: {built_raw!r}")

    age_hours = round((current_time - built_dt).total_seconds() / 3600.0, 3)
    if age_hours < -1.0:
        raise RuntimeError(f"upstream database built timestamp is in the future ({age_hours:.2f}h)")
    if age_hours > max_age_hours:
        raise RuntimeError(
            f"upstream database is stale: age {age_hours:.2f}h exceeds max_age_hours {max_age_hours:.2f}h"
        )

    archive_url = _resolve_archive_url(manifest_url, manifest.get("path", ""))

    if existing_valid_sha256 and existing_valid_sha256 == expected_sha:
        LOGGER.info(
            "cached Grype DB archive already matches upstream sha256:%s (schema=%s, built=%s, age=%.2fh)",
            expected_sha[:16],
            schema_version,
            built_raw,
            age_hours,
        )
        return {
            "refreshed": False,
            "cache_current": True,
            "schemaVersion": schema_version,
            "built": built_raw,
            "checksum": f"sha256:{expected_sha}",
            "archive_sha256": expected_sha,
            "path": manifest.get("path"),
            "source_url": archive_url,
            "age_hours": age_hours,
        }

    try:
        _download_to_path(
            archive_url,
            archive_part,
            retries=retries,
            retry_delay=retry_delay,
            timeout=timeout,
        )
        actual_sha = sha256_file(archive_part)
        if actual_sha != expected_sha:
            raise RuntimeError(
                f"downloaded Grype DB archive SHA-256 mismatch: expected {expected_sha}, got {actual_sha}"
            )
        metadata = {
            "status": "active",
            "schemaVersion": schema_version,
            "built": built_raw,
            "path": manifest.get("path"),
            "checksum": f"sha256:{expected_sha}",
            "archive_sha256": expected_sha,
            "source_url": archive_url,
            "downloaded_at": _iso_utc(current_time),
        }
        meta_part.write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(archive_part, cache_dir / ARCHIVE_FILENAME)
        os.replace(meta_part, cache_dir / METADATA_FILENAME)
    finally:
        _safe_remove(archive_part)
        _safe_remove(meta_part)

    LOGGER.info(
        "refreshed and verified Grype DB archive sha256:%s (schema=%s, built=%s, age=%.2fh)",
        expected_sha[:16],
        schema_version,
        built_raw,
        age_hours,
    )
    return {
        "refreshed": True,
        "cache_current": False,
        "schemaVersion": schema_version,
        "built": built_raw,
        "checksum": f"sha256:{expected_sha}",
        "archive_sha256": expected_sha,
        "path": manifest.get("path"),
        "source_url": archive_url,
        "age_hours": age_hours,
    }


def import_and_verify_grype_db(
    archive_path: Path,
    expected_schema: str | None = None,
    grype_bin: str = "grype",
) -> dict[str, Any]:
    """Import the verified DB archive into Grype and confirm `grype db status`."""
    if not _is_regular_non_symlink(archive_path):
        raise RuntimeError(f"Grype DB archive is missing or not a regular file: {archive_path}")

    import_cmd = [grype_bin, "db", "import", str(archive_path)]
    completed = subprocess.run(import_cmd, capture_output=True, text=True)
    if completed.returncode != 0:
        stderr = (completed.stderr or completed.stdout or "").strip()
        raise RuntimeError(f"grype db import failed (exit {completed.returncode}): {stderr}")

    status_cmd = [grype_bin, "db", "status", "-o", "json"]
    status_proc = subprocess.run(status_cmd, capture_output=True, text=True)
    raw = (status_proc.stdout or "").strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"grype db status returned invalid JSON: {exc}") from exc

    if status_proc.returncode != 0 or not payload.get("valid", False):
        err = payload.get("error") or (status_proc.stderr or raw).strip()
        raise RuntimeError(f"grype db status reported invalid database: {err}")

    schema_version = payload.get("schemaVersion")
    if not is_compatible_schema(schema_version):
        raise RuntimeError(f"imported Grype DB has incompatible schemaVersion: {schema_version!r}")
    if expected_schema and schema_version != expected_schema:
        raise RuntimeError(
            f"imported Grype DB schemaVersion mismatch: expected {expected_schema!r}, got {schema_version!r}"
        )
    return payload


def purge_active_grype_db(grype_bin: str = "grype") -> None:
    """Remove any active Grype DB so Grype cannot execute with a stale or corrupt DB."""
    cache_dir_env = os.environ.get("GRYPE_DB_CACHE_DIR")
    if cache_dir_env:
        _safe_remove(Path(cache_dir_env))
    if shutil.which(grype_bin):
        subprocess.run([grype_bin, "db", "delete"], capture_output=True, text=True)


def _write_github_kv(path_str: str | None, values: dict[str, Any]) -> None:
    if not path_str:
        return
    path = Path(path_str)
    with path.open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def _blocked_record(
    *,
    case: str,
    resolution: str,
    cached: CachedDbCheck,
    cached_rejected: str | None,
    max_age_hours: float,
    refresh_error: str | None,
    current_time: datetime,
    stale: bool,
) -> dict[str, Any]:
    meta = cached.metadata if isinstance(cached.metadata, dict) else {}
    return {
        "status": "BLOCKED",
        "case": case,
        "resolution": resolution,
        "valid": False,
        "fresh": False,
        "stale": stale,
        "schema_version": meta.get("schemaVersion"),
        "built": meta.get("built"),
        "age_hours": cached.age_hours,
        "max_age_hours": max_age_hours,
        "checksum": meta.get("checksum"),
        "archive_sha256": meta.get("archive_sha256"),
        "source_url": meta.get("source_url"),
        "cache_key": "",
        "cache_updated": False,
        "refresh_attempted": True,
        "refresh_succeeded": False,
        "refresh_error": refresh_error,
        "error": refresh_error,
        "cached_db_state": cached.state,
        "cached_db_rejected": cached_rejected,
        "checked_at": _iso_utc(current_time),
    }


def prepare_database(
    cache_dir: Path,
    status_out: Path | None = None,
    manifest_url: str = DEFAULT_MANIFEST_URL,
    max_age_hours: float = DEFAULT_MAX_AGE_HOURS,
    now: datetime | None = None,
    grype_bin: str = "grype",
    skip_import: bool = False,
    retries: int = 3,
    retry_delay: int = 2,
    timeout: int = 300,
) -> dict[str, Any]:
    """Execute the full controlled Grype DB lifecycle and return the status record."""
    current_time = now or _utc_now()
    prepare_cache_dir(cache_dir)

    cached = validate_cached_db(cache_dir, max_age_hours=max_age_hours, now=current_time)
    cached_rejected: str | None = (
        cached.state if cached.state in {"stale", "corrupt", "incompatible"} else None
    )
    existing_valid_sha = (
        cached.metadata.get("archive_sha256")
        if cached.state == "valid" and isinstance(cached.metadata, dict)
        else None
    )

    refresh_attempted = True
    refresh_succeeded = False
    refresh_error: str | None = None
    refresh_info: dict[str, Any] | None = None

    try:
        refresh_info = refresh_from_source(
            cache_dir=cache_dir,
            manifest_url=manifest_url,
            max_age_hours=max_age_hours,
            now=current_time,
            existing_valid_sha256=existing_valid_sha,
            retries=retries,
            retry_delay=retry_delay,
            timeout=timeout,
        )
        refresh_succeeded = True
    except Exception as exc:  # noqa: BLE001
        refresh_error = str(exc)
        LOGGER.warning("Grype DB upstream refresh failed: %s", refresh_error)

    archive_path = cache_dir / ARCHIVE_FILENAME

    if refresh_succeeded and refresh_info is not None:
        try:
            if not skip_import:
                import_and_verify_grype_db(
                    archive_path,
                    expected_schema=refresh_info["schemaVersion"],
                    grype_bin=grype_bin,
                )
        except Exception as import_exc:  # noqa: BLE001
            LOGGER.warning("Grype DB import failed after refresh/cache hit: %s", import_exc)
            purge_cache_entries(cache_dir)
            cached_rejected = "corrupt"
            if refresh_info.get("cache_current"):
                try:
                    refresh_info = refresh_from_source(
                        cache_dir=cache_dir,
                        manifest_url=manifest_url,
                        max_age_hours=max_age_hours,
                        now=current_time,
                        existing_valid_sha256=None,
                        retries=retries,
                        retry_delay=retry_delay,
                        timeout=timeout,
                    )
                    if not skip_import:
                        import_and_verify_grype_db(
                            archive_path,
                            expected_schema=refresh_info["schemaVersion"],
                            grype_bin=grype_bin,
                        )
                    refresh_succeeded = True
                except Exception as retry_exc:  # noqa: BLE001
                    refresh_succeeded = False
                    refresh_error = f"cached archive failed import ({import_exc}); recovery failed: {retry_exc}"
            else:
                refresh_succeeded = False
                refresh_error = f"downloaded archive failed grype db import: {import_exc}"

    if refresh_succeeded and refresh_info is not None:
        sha_hex = refresh_info["archive_sha256"]
        cache_updated = bool(refresh_info.get("refreshed"))
        if cached_rejected == "stale":
            case = "CASE_C_STALE_REFRESHED"
            resolution = "refreshed_from_stale"
        elif cached_rejected in {"corrupt", "incompatible"}:
            case = "CASE_D_CORRUPT_RECOVERED"
            resolution = "recovered_from_corrupt"
        elif refresh_info.get("cache_current"):
            case = "CACHE_HIT_CURRENT"
            resolution = "cache_hit"
        else:
            case = "COLD_REFRESHED" if cached.state == "missing" else "CACHE_REFRESHED"
            resolution = "refreshed"

        record = {
            "status": "READY",
            "case": case,
            "resolution": resolution,
            "valid": True,
            "fresh": True,
            "stale": False,
            "schema_version": refresh_info["schemaVersion"],
            "built": refresh_info["built"],
            "age_hours": refresh_info["age_hours"],
            "max_age_hours": max_age_hours,
            "checksum": refresh_info["checksum"],
            "archive_sha256": sha_hex,
            "source_url": refresh_info["source_url"],
            "cache_key": f"{CACHE_KEY_PREFIX}-{refresh_info['schemaVersion']}-{sha_hex[:16]}",
            "cache_updated": cache_updated,
            "refresh_attempted": refresh_attempted,
            "refresh_succeeded": True,
            "refresh_error": None,
            "cached_db_state": cached.state,
            "cached_db_rejected": cached_rejected,
            "checked_at": _iso_utc(current_time),
        }
    elif cached.state == "valid" and isinstance(cached.metadata, dict):
        try:
            if not skip_import:
                import_and_verify_grype_db(
                    archive_path,
                    expected_schema=cached.metadata.get("schemaVersion"),
                    grype_bin=grype_bin,
                )
            sha_hex = cached.metadata["archive_sha256"]
            LOGGER.warning(
                "Case A: upstream refresh failed (%s); continuing with validated cached Grype DB (built=%s, age=%.2fh <= %.2fh)",
                refresh_error,
                cached.metadata.get("built"),
                cached.age_hours or 0.0,
                max_age_hours,
            )
            record = {
                "status": "READY",
                "case": "CASE_A_REFRESH_FAILED_VALID_CACHE",
                "resolution": "cache_fallback",
                "valid": True,
                "fresh": True,
                "stale": False,
                "schema_version": cached.metadata.get("schemaVersion"),
                "built": cached.metadata.get("built"),
                "age_hours": cached.age_hours,
                "max_age_hours": max_age_hours,
                "checksum": cached.metadata.get("checksum"),
                "archive_sha256": sha_hex,
                "source_url": cached.metadata.get("source_url"),
                "cache_key": f"{CACHE_KEY_PREFIX}-{cached.metadata.get('schemaVersion')}-{sha_hex[:16]}",
                "cache_updated": False,
                "refresh_attempted": refresh_attempted,
                "refresh_succeeded": False,
                "refresh_error": refresh_error,
                "cached_db_state": cached.state,
                "cached_db_rejected": None,
                "checked_at": _iso_utc(current_time),
            }
        except Exception as fallback_exc:  # noqa: BLE001
            purge_cache_entries(cache_dir)
            purge_active_grype_db(grype_bin=grype_bin)
            err = f"refresh failed ({refresh_error}) and cached archive failed import ({fallback_exc})"
            LOGGER.error("Case D escalation: %s", err)
            record = _blocked_record(
                case="CASE_D_CORRUPT_DB_REJECTED",
                resolution="blocked_corrupt_db",
                cached=cached,
                cached_rejected="corrupt",
                max_age_hours=max_age_hours,
                refresh_error=err,
                current_time=current_time,
                stale=False,
            )
    else:
        purge_active_grype_db(grype_bin=grype_bin)
        if cached.state == "stale":
            purge_cache_entries(cache_dir)
            case = "CASE_C_STALE_DB_REJECTED"
            resolution = "blocked_stale_db"
            stale = True
            err = f"{cached.reason}; upstream refresh also failed: {refresh_error}"
        elif cached.state in {"corrupt", "incompatible"} or cached_rejected in {"corrupt", "incompatible"}:
            case = "CASE_D_CORRUPT_DB_REJECTED"
            resolution = "blocked_corrupt_db"
            stale = False
            err = f"{cached.reason}; recovery refresh failed: {refresh_error}"
        else:
            case = "CASE_B_REFRESH_FAILED_NO_VALID_DB"
            resolution = "blocked_no_db"
            stale = False
            err = f"no valid cached Grype database available and refresh failed: {refresh_error}"

        LOGGER.error("Grype DB blocked (%s): %s", case, err)
        record = _blocked_record(
            case=case,
            resolution=resolution,
            cached=cached,
            cached_rejected=cached_rejected,
            max_age_hours=max_age_hours,
            refresh_error=err,
            current_time=current_time,
            stale=stale,
        )

    if status_out is not None:
        status_out.parent.mkdir(parents=True, exist_ok=True)
        status_out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return record


def _extract_grype_report_db_status(artifact: Path) -> dict[str, Any] | None:
    if not artifact.is_file():
        return None
    try:
        report = json.loads(artifact.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(report, dict):
        return None
    descriptor = report.get("descriptor")
    if not isinstance(descriptor, dict):
        return None
    db_block = descriptor.get("db")
    if not isinstance(db_block, dict):
        return None
    db_status = db_block.get("status")
    if not isinstance(db_status, dict):
        return None
    return {
        "status": "READY" if db_status.get("valid", False) else "BLOCKED",
        "valid": bool(db_status.get("valid", False)),
        "schema_version": db_status.get("schemaVersion"),
        "built": db_status.get("built"),
        "from": db_status.get("from"),
    }


def _is_infra_dependency_failure(log_text: str) -> bool:
    lowered = log_text.lower()
    return any(pattern in lowered for pattern in INFRA_FAILURE_PATTERNS)


def _summarize_log_failure(log_text: str) -> str:
    for line in reversed(log_text.splitlines()):
        stripped = line.strip()
        if stripped:
            return stripped[:300]
    return "scanner dependency or database acquisition failed"


def _infer_results_dir_for_control(
    result: dict[str, Any],
    explicit_dir: Path | None,
) -> Path | None:
    if explicit_dir is not None and explicit_dir.is_dir():
        return explicit_dir
    for link in result.get("evidence_links") or []:
        if isinstance(link, str) and link:
            candidate = Path(link).parent
            if candidate.is_dir():
                return candidate
    return None


def reconcile_results(
    results: dict[str, dict[str, Any]],
    results_dir: Path | None = None,
    vulnerability_db: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Reconcile scanner dependency/DB status with raw control results."""
    reconciled: dict[str, dict[str, Any]] = {}
    for name, raw in results.items():
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        ctrl_dir = _infer_results_dir_for_control(item, results_dir)

        if name == "vulnerability_scan":
            db_status = vulnerability_db or item.get("database")
            if db_status is None and ctrl_dir is not None:
                db_status = _load_optional_json_dict(None, ctrl_dir, DEFAULT_STATUS_FILENAME)
            if db_status is None and ctrl_dir is not None:
                db_status = _extract_grype_report_db_status(ctrl_dir / "grype.json")

            if isinstance(db_status, dict):
                item["database"] = db_status
                if (
                    db_status.get("status") != "READY"
                    or db_status.get("valid") is False
                    or db_status.get("stale") is True
                ):
                    item["status"] = "BLOCKED"
                    item["findings"] = []
                    item["findings_by_severity"] = {}
                    item["notes"] = (
                        f"Grype vulnerability database unavailable ({db_status.get('case', 'BLOCKED')}): "
                        f"{db_status.get('error') or db_status.get('refresh_error') or 'no valid fresh database'}"
                    )
                elif db_status.get("case") == "CASE_A_REFRESH_FAILED_VALID_CACHE" and not item.get("notes"):
                    item["notes"] = (
                        f"Grype DB refresh failed ({db_status.get('refresh_error')}); "
                        f"used valid cached DB built {db_status.get('built')} "
                        f"(age {db_status.get('age_hours')}h <= {db_status.get('max_age_hours')}h)"
                    )

        if item.get("status") == "FAIL" and not item.get("findings"):
            log_text = ""
            if ctrl_dir is not None:
                log_file = ctrl_dir / f"{name}.log"
                if log_file.is_file():
                    try:
                        log_text = log_file.read_text(encoding="utf-8")
                    except OSError:
                        log_text = ""
            if not log_text:
                for link in item.get("evidence_links") or []:
                    if isinstance(link, str) and link.endswith(".log") and Path(link).is_file():
                        try:
                            log_text = Path(link).read_text(encoding="utf-8")
                            break
                        except OSError:
                            pass
            if log_text and _is_infra_dependency_failure(log_text):
                tool_name = item.get("tool") or DEFAULT_TOOLS.get(name, name)
                item["status"] = "BLOCKED"
                item.setdefault(
                    "notes",
                    f"{tool_name} infrastructure/dependency failure: {_summarize_log_failure(log_text)}",
                )

        reconciled[name] = item
    return reconciled


# Severities the packet schema accepts on a finding. A scanner's own value
# outside these (grype "negligible" or "unknown") is recorded as "low", so it
# is still counted. findings_by_severity has no "info" key, so "info" findings
# are listed but not counted.
PACKET_SEVERITIES = ("critical", "high", "medium", "low", "info")
COUNTED_SEVERITIES = ("critical", "high", "medium", "low")


def _packet_finding(
    repository: str, control_id: str, finding: dict[str, Any]
) -> dict[str, Any]:
    """A finding in the packet's shape (schema: fingerprint, severity, status).

    Raw scanner findings from tools/assemble_results.py carry scanner,
    rule_or_vuln_id and component but no fingerprint or status; without them
    every packet with a SAST, vulnerability or IaC finding failed validation
    (mediaflow#93 era: 72 opengrep findings, 144 schema errors). A finding that
    already has a fingerprint is kept as given. The fingerprint is
    tools.findings.fingerprint over the same fields the issue reconciler uses,
    so packet and tracking issue agree.
    """
    out = {key: value for key, value in finding.items() if key != "control_name"}
    if "fingerprint" not in out:
        out["fingerprint"] = fingerprint(
            repository,
            control_id,
            str(finding.get("scanner", "unknown")),
            str(finding.get("rule_or_vuln_id", finding.get("id", "unknown"))),
            str(finding.get("component", "unknown")),
        )
    out.setdefault("status", "OPEN")
    severity = str(out.get("severity", "info")).lower()
    out["severity"] = severity if severity in PACKET_SEVERITIES else "low"
    return out


def _base_entry(control_id: str, requirement: str, status: str) -> dict[str, Any]:
    return {
        "control_id": control_id,
        "requirement": requirement,
        "tool": None,
        "tool_version": None,
        "command": None,
        "started_at": None,
        "duration_seconds": None,
        "status": status,
        "findings_by_severity": {},
        "findings": [],
        "artifacts": [],
        "evidence_links": [],
    }


def _worst(
    member_results: list[tuple[str, dict[str, Any]]],
) -> tuple[str, dict[str, Any]]:
    return max(
        member_results,
        key=lambda pair: STATUS_PRECEDENCE.index(pair[1].get("status", "FAIL")),
    )


def _merge_from_results(
    entry: dict[str, Any],
    member_results: list[tuple[str, dict[str, Any]]],
    preferred: dict[str, Any],
) -> None:
    for key in (
        "tool",
        "tool_version",
        "command",
        "started_at",
        "duration_seconds",
    ):
        if preferred.get(key) is not None:
            entry[key] = preferred[key]
    for name, result in member_results:
        for key in (
            "tool",
            "tool_version",
            "command",
            "started_at",
            "duration_seconds",
        ):
            if entry.get(key) is None and result.get(key) is not None:
                entry[key] = result[key]
        for key in ("artifacts", "evidence_links"):
            entry[key].extend(result.get(key) or [])
        # A member that recorded itself BLOCKED carries the reason. Dropping it
        # left the packet stating a control failed with no explanation (rs#77).
        if result.get("status") == "BLOCKED":
            entry.setdefault("missing_control", name)
            if entry.get("missing_tool") is None:
                entry["missing_tool"] = result.get("missing_tool") or DEFAULT_TOOLS.get(
                    name, name
                )
        if entry.get("notes") is None and result.get("notes") is not None:
            entry["notes"] = result["notes"]
        if entry.get("database") is None and result.get("database") is not None:
            entry["database"] = result["database"]
        if entry.get("exception") is None and result.get("exception") is not None:
            entry["exception"] = result["exception"]
        for key, value in (result.get("findings_by_severity") or {}).items():
            entry["findings_by_severity"][key] = (
                entry["findings_by_severity"].get(key, 0) + value
            )


def _tracked_finding(
    repository: str,
    resolved: dict[str, Any],
    finding: dict[str, Any],
) -> dict[str, Any]:
    """Convert a raw scanner finding to the packet's tracked-finding shape."""
    if "fingerprint" in finding:
        return {key: value for key, value in finding.items() if key != "control_name"}
    from tools.findings import fingerprint

    control_name = str(finding.get("control_name", ""))
    control_id = resolved["controls"].get(control_name, {}).get(
        "control_id", control_name
    )
    scanner = str(finding.get("scanner", "unknown"))
    finding_id = str(
        finding.get("rule_or_vuln_id", finding.get("id", "unknown"))
    )
    component = str(finding.get("component", "unknown"))
    return {
        "fingerprint": fingerprint(
            repository, control_id, scanner, finding_id, component
        ),
        "severity": str(finding.get("severity", "info")).lower(),
        "status": finding.get("status", "OPEN"),
        "id": finding.get("id", finding_id),
        "component": finding.get("component", component),
        "fixed_version": finding.get("fixed_version"),
        "issue": finding.get("issue"),
    }


def build_packet(
    profile: str,
    repository: str,
    commit: str,
    baseline: str,
    results: dict[str, dict[str, Any]],
    findings: list[dict[str, Any]],
    generated_at: str,
    build: str | None = None,
    workflow: str | None = None,
    runner: str | None = None,
    scanner_digests: dict[str, str] | None = None,
    vulnerability_db: dict[str, Any] | None = None,
) -> dict[str, Any]:
    results = reconcile_results(results, results_dir=None, vulnerability_db=vulnerability_db)
    resolved = resolve(baseline)
    members_by_id: dict[str, list[str]] = {
        control_id: [] for control_id in CONTROL_ORDER
    }
    for name, block in resolved["controls"].items():
        control_id = block["control_id"]
        if control_id in members_by_id:
            members_by_id[control_id].append(name)

    controls: dict[str, Any] = {}
    for control_id in CONTROL_ORDER:
        members = members_by_id[control_id]
        required_members = [
            name
            for name in members
            if resolved["controls"][name]["requirement"] == "REQUIRED"
        ]

        if not required_members:
            if control_id == "RS-BUILD-002":
                reason = GATE_ONLY_REASON
            elif members:
                reason = resolved["controls"][members[0]]["reason"]
            else:
                reason = NO_PRODUCER_REASON
            entry = _base_entry(control_id, "NOT_APPLICABLE", "NOT_APPLICABLE")
            entry["notes"] = reason
            controls[control_id] = entry
            continue

        missing = next((name for name in required_members if name not in results), None)
        if missing is not None:
            entry = _base_entry(control_id, "REQUIRED", "BLOCKED")
            entry.update(
                {
                    "missing_control": missing,
                    "missing_tool": DEFAULT_TOOLS.get(missing, missing),
                    "notes": (
                        f"{missing} did not report a result; treated as BLOCKED. "
                        f"{remediation_for(missing)}"
                    ),
                }
            )
            controls[control_id] = entry
            continue

        member_results = [(name, results[name]) for name in required_members]
        _, worst_result = _worst(member_results)
        entry = _base_entry(control_id, "REQUIRED", worst_result.get("status", "FAIL"))
        entry["findings"] = [
            _packet_finding(repository, control_id, finding)
            for finding in findings
            if finding.get("control_name") in (None, control_id, *members)
        ]
        counts: dict[str, int] = {}
        for finding in entry["findings"]:
            severity = finding["severity"]
            if severity in COUNTED_SEVERITIES:
                counts[severity] = counts.get(severity, 0) + 1
        entry["findings_by_severity"] = counts
        _merge_from_results(entry, member_results, worst_result)
        controls[control_id] = entry

    if (
        vulnerability_db is not None
        and "RS-SEC-003" in controls
        and controls["RS-SEC-003"].get("requirement") == "REQUIRED"
        and controls["RS-SEC-003"].get("database") is None
    ):
        controls["RS-SEC-003"]["database"] = vulnerability_db

    packet: dict[str, Any] = {
        "schema_version": "1.0",
        "repository": repository,
        "commit": commit,
        "generated_at": generated_at,
        "profile": profile,
        "build": build,
        "controls": controls,
        "tracked_findings": [
            _packet_finding(
                repository,
                resolved["controls"]
                .get(finding.get("control_name"), {})
                .get("control_id", finding.get("control_name") or "unknown"),
                finding,
            )
            for finding in findings
        ],
    }
    if workflow is not None:
        packet["workflow"] = workflow
    if runner is not None:
        packet["runner"] = runner
    if scanner_digests is not None:
        packet["scanner_digests"] = scanner_digests
    if vulnerability_db is not None:
        packet["vulnerability_db"] = vulnerability_db
    packet["state"] = overall_status(packet)
    return packet


def load_results(path: Path | None) -> dict[str, dict[str, Any]]:
    if path is None:
        return {}
    results_dir = path if path.is_dir() else path.parent
    target = path / "results.json" if path.is_dir() else path
    if not target.exists():
        return {}
    raw = json.loads(target.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    return reconcile_results(raw, results_dir=results_dir)


def load_findings(path: Path | None) -> list[dict[str, Any]]:
    """Normalized findings, or an empty list when the file is absent.

    An absent findings file means "this run produced none", not "the run is
    broken": `load_results` has always tolerated a missing file, and a hard
    failure here turned a clean run into a traceback. A genuinely broken run is
    still caught, because `results.json` is what resolves control status and a
    missing one leaves every required control BLOCKED.
    """
    if path is None or not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _load_optional_json_dict(
    explicit_path: Path | None,
    results_dir: Path | None,
    default_filename: str,
) -> dict[str, Any] | None:
    candidate = explicit_path
    if candidate is None and results_dir is not None and results_dir.is_dir():
        candidate = results_dir / default_filename
    if candidate is None or not candidate.is_file():
        return None
    try:
        loaded = json.loads(candidate.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return loaded if isinstance(loaded, dict) else None


def _run_prepare_grype_db_cli(
    cache_dir: Path,
    status_out: Path,
    manifest_url: str,
    max_age_hours: float,
    grype_bin: str,
    skip_import: bool,
    defer_fail_to_vep: bool,
    log_level: str,
) -> int:
    configure_logging(log_level)
    record = prepare_database(
        cache_dir=cache_dir,
        status_out=status_out,
        manifest_url=manifest_url,
        max_age_hours=max_age_hours,
        grype_bin=grype_bin,
        skip_import=skip_import,
    )

    _write_github_kv(
        os.environ.get("GITHUB_OUTPUT"),
        {
            "status": record["status"],
            "case": record["case"],
            "resolution": record["resolution"],
            "cache_ready": "true" if record["status"] == "READY" else "false",
            "cache_key": record["cache_key"],
            "cache_updated": "true" if record["cache_updated"] else "false",
            "schema_version": record.get("schema_version") or "",
            "built": record.get("built") or "",
            "age_hours": "" if record.get("age_hours") is None else record["age_hours"],
            "checksum": record.get("checksum") or "",
        },
    )

    if record["status"] == "READY":
        max_hours_int = max(1, int(round(max_age_hours)))
        _write_github_kv(
            os.environ.get("GITHUB_ENV"),
            {
                "GRYPE_DB_AUTO_UPDATE": "false",
                "GRYPE_DB_VALIDATE_BY_HASH_ON_START": "true",
                "GRYPE_DB_VALIDATE_AGE": "true",
                "GRYPE_DB_MAX_ALLOWED_BUILT_AGE": f"{max_hours_int}h",
            },
        )
        return 0

    _write_github_kv(
        os.environ.get("GITHUB_ENV"),
        {
            "GRYPE_DB_AUTO_UPDATE": "false",
            "GRYPE_DB_CACHE_DIR": str(cache_dir / "blocked-empty-db"),
        },
    )
    if defer_fail_to_vep:
        return 0
    return 2


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--prepare-grype-db",
        action="store_true",
        help="Prepare, validate, and import the Grype vulnerability DB before verification.",
    )
    parser.add_argument(
        "--grype-cache-dir",
        type=Path,
        default=None,
        help="Directory holding cached vulnerability-db.tar.zst and metadata.json.",
    )
    parser.add_argument(
        "--grype-status-out",
        type=Path,
        default=Path("results") / DEFAULT_STATUS_FILENAME,
        help="Path to write grype-db-status.json.",
    )
    parser.add_argument(
        "--grype-manifest-url",
        default=os.environ.get("GRYPE_DB_MANIFEST_URL", DEFAULT_MANIFEST_URL),
    )
    parser.add_argument(
        "--grype-max-age-hours",
        type=float,
        default=float(os.environ.get("GRYPE_DB_MAX_AGE_HOURS", str(DEFAULT_MAX_AGE_HOURS))),
    )
    parser.add_argument(
        "--grype-bin",
        default=os.environ.get("GRYPE_BIN", "grype"),
    )
    parser.add_argument(
        "--grype-skip-import",
        action="store_true",
    )
    parser.add_argument(
        "--defer-fail-to-vep",
        action="store_true",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("LOG_LEVEL", "info"),
    )
    parser.add_argument("--profile", default=None)
    parser.add_argument("--repository", default=None)
    parser.add_argument("--commit", default=None)
    parser.add_argument("--baseline", default=None)
    parser.add_argument("--results", type=Path, default=None)
    parser.add_argument("--findings", type=Path, default=None)
    parser.add_argument("--generated-at", default=None)
    parser.add_argument("--build", default=None)
    parser.add_argument("--workflow", default=None)
    parser.add_argument("--runner", default=None)
    parser.add_argument("--scanner-digests", type=Path, default=None)
    parser.add_argument("--grype-db-status", type=Path, default=None)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args(argv)

    if args.prepare_grype_db:
        if args.grype_cache_dir is None:
            parser.error("--grype-cache-dir is required with --prepare-grype-db")
        return _run_prepare_grype_db_cli(
            cache_dir=args.grype_cache_dir,
            status_out=args.grype_status_out,
            manifest_url=args.grype_manifest_url,
            max_age_hours=args.grype_max_age_hours,
            grype_bin=args.grype_bin,
            skip_import=args.grype_skip_import,
            defer_fail_to_vep=args.defer_fail_to_vep,
            log_level=args.log_level,
        )

    for required_flag in ("profile", "repository", "commit", "baseline", "out"):
        if getattr(args, required_flag) is None:
            parser.error(f"--{required_flag} is required")

    scanner_digests = _load_optional_json_dict(
        args.scanner_digests, args.results, "scanner-digests.json"
    )
    vulnerability_db = _load_optional_json_dict(
        args.grype_db_status, args.results, DEFAULT_STATUS_FILENAME
    )

    packet = build_packet(
        profile=args.profile,
        repository=args.repository,
        commit=args.commit,
        baseline=args.baseline,
        results=load_results(args.results),
        findings=load_findings(args.findings),
        generated_at=args.generated_at or "1970-01-01T00:00:00Z",
        build=args.build,
        workflow=args.workflow,
        runner=args.runner,
        scanner_digests=scanner_digests,
        vulnerability_db=vulnerability_db,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(packet, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(f"{args.out}: state={packet['state']}")
    return 0 if packet["state"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
