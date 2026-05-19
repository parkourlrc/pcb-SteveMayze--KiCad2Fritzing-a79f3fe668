"""Tests for scripts/build_kicad10_dist.py output correctness."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Import the build script as a module (it lives under scripts/, not src/)
# ---------------------------------------------------------------------------
_SCRIPTS_DIR = Path(__file__).resolve().parents[1] / "scripts"
_BUILD_SCRIPT = _SCRIPTS_DIR / "build_kicad10_dist.py"

_spec = importlib.util.spec_from_file_location("build_kicad10_dist", _BUILD_SCRIPT)
_build = importlib.util.module_from_spec(_spec)  # type: ignore[arg-type]
_spec.loader.exec_module(_build)  # type: ignore[union-attr]

_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestFileSha256:
    """_file_sha256 must return a bare 64-char hex digest — no prefix."""

    def test_returns_64_hex_chars(self, tmp_path: Path) -> None:
        f = tmp_path / "dummy.zip"
        f.write_bytes(b"hello world")
        result = _build._file_sha256(f)
        assert _SHA256_RE.match(result), (
            f"_file_sha256 returned {result!r} — expected bare 64-char hex, no 'sha256:' prefix"
        )

    def test_no_sha256_prefix(self, tmp_path: Path) -> None:
        f = tmp_path / "dummy.zip"
        f.write_bytes(b"test content")
        result = _build._file_sha256(f)
        assert not result.startswith("sha256:"), (
            f"_file_sha256 must not include 'sha256:' prefix; got {result!r}"
        )


class TestResolveDownloadSha256:
    """_resolve_download_sha256 strips any legacy sha256: prefix from config values."""

    def test_strips_prefix_from_config_value(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        f = tmp_path / "pkg.zip"
        f.write_bytes(b"irrelevant")
        hex_only = "a" * 64
        monkeypatch.setattr(_build, "_DOWNLOAD_SHA256", f"sha256:{hex_only}")
        result = _build._resolve_download_sha256(f)
        assert result == hex_only

    def test_passes_through_bare_hex(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        f = tmp_path / "pkg.zip"
        f.write_bytes(b"irrelevant")
        hex_only = "b" * 64
        monkeypatch.setattr(_build, "_DOWNLOAD_SHA256", hex_only)
        result = _build._resolve_download_sha256(f)
        assert result == hex_only

    def test_computes_from_file_when_no_config(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        f = tmp_path / "pkg.zip"
        f.write_bytes(b"compute me")
        monkeypatch.setattr(_build, "_DOWNLOAD_SHA256", "YOUR_SHA256_HERE")
        result = _build._resolve_download_sha256(f)
        assert _SHA256_RE.match(result), f"Expected 64-char hex, got {result!r}"


class TestRegistryMetadataSchema:
    """The download_sha256 field in the generated metadata must match ^[a-f0-9]{64}$."""

    def test_download_sha256_format(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        # Build a minimal zip so _build_registry_metadata can hash it
        zip_path = tmp_path / "PCB2FritzingPart-pcm.zip"
        with zipfile.ZipFile(zip_path, "w") as zf:
            zf.writestr("metadata.json", "{}")
        monkeypatch.setattr(_build, "_DOWNLOAD_SHA256", "YOUR_SHA256_HERE")
        monkeypatch.setattr(_build, "_DOWNLOAD_URL", "https://example.com/pkg.zip")

        metadata = _build._build_registry_metadata(zip_path, install_size=1024)
        sha256_value = metadata["versions"][0]["download_sha256"]

        assert _SHA256_RE.match(sha256_value), (
            f"metadata download_sha256 {sha256_value!r} does not match ^[a-f0-9]{{64}}$"
        )


class TestInstallSize:
    """install_size in registry metadata must include metadata.json itself.

    KiCad PCM measures install_size after extracting the zip (which includes
    metadata.json).  The build script must therefore compute _dir_size_bytes
    AFTER writing metadata.json into the archive directory, not before.
    """

    def test_install_size_includes_metadata_json(self, tmp_path: Path) -> None:
        archive_dir = tmp_path / "archive"
        archive_dir.mkdir()
        (archive_dir / "plugin.py").write_bytes(b"x" * 1000)

        # Size without metadata.json
        size_before = _build._dir_size_bytes(archive_dir)

        # Write metadata.json (as the build script does)
        metadata_content = json.dumps({"version": "0.1.0"}, indent=4).encode()
        (archive_dir / "metadata.json").write_bytes(metadata_content)

        # Size after — must be larger by exactly the metadata file size
        size_after = _build._dir_size_bytes(archive_dir)
        assert size_after == size_before + len(metadata_content), (
            "install_size must include metadata.json; "
            f"before={size_before}, after={size_after}, metadata={len(metadata_content)}"
        )
