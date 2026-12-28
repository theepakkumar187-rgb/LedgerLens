"""Local tools behind small interfaces: virus scanning (ClamAV when installed) and conversion of
images (Pillow) and office files (LibreOffice when installed) to PDF."""

from __future__ import annotations

import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from PIL import Image, ImageSequence

from ledgerlens.core.config import Settings

ScanStatus = Literal["clean", "infected", "not_scanned"]


@dataclass(frozen=True)
class ScanResult:
    status: ScanStatus
    engine: str
    signature: str | None = None


class VirusScanner(Protocol):
    name: str

    def scan(self, data: bytes) -> ScanResult: ...


class NoopScanner:
    """Used when no scanner is installed: documents are flagged `not_scanned`."""

    name = "none"

    def scan(self, data: bytes) -> ScanResult:
        return ScanResult("not_scanned", self.name)


class ClamAvScanner:
    name = "clamav"

    def __init__(self, binary: str, *, timeout: float = 120) -> None:
        self.binary = binary
        self.timeout = timeout

    def scan(self, data: bytes) -> ScanResult:
        proc = subprocess.run(  # noqa: S603 - argv list, binary from PATH lookup
            [self.binary, "--no-summary", "-"],
            input=data,
            capture_output=True,
            timeout=self.timeout,
            check=False,
        )
        if proc.returncode == 0:
            return ScanResult("clean", self.name)
        if proc.returncode == 1:
            output = proc.stdout.decode("utf-8", errors="replace")
            signature = output.split(":", 1)[-1].replace("FOUND", "").strip()[:200] or None
            return ScanResult("infected", self.name, signature)
        raise RuntimeError(f"clamav exited with {proc.returncode}")


def build_scanner(settings: Settings) -> VirusScanner:
    if settings.virus_scanner == "none":
        return NoopScanner()
    binary = shutil.which("clamdscan") or shutil.which("clamscan")
    if binary is None:
        if settings.virus_scanner == "clamav":
            raise RuntimeError("VIRUS_SCANNER=clamav but clamdscan/clamscan is not installed")
        return NoopScanner()
    return ClamAvScanner(binary)


class ConversionUnavailable(RuntimeError):
    pass


def image_to_pdf(data: bytes) -> bytes:
    """Convert PNG, JPEG or (multi-page) TIFF to a PDF with one page per frame."""
    with Image.open(io.BytesIO(data)) as image:
        frames = [frame.convert("RGB") for frame in ImageSequence.Iterator(image)]
    if not frames:
        raise ValueError("image has no frames")
    out = io.BytesIO()
    frames[0].save(out, format="PDF", save_all=True, append_images=frames[1:], resolution=150.0)
    return out.getvalue()


def office_to_pdf(data: bytes, suffix: str, settings: Settings, *, timeout: float = 180) -> bytes:
    binary = settings.libreoffice_binary or shutil.which("soffice") or shutil.which("libreoffice")
    if binary is None:
        raise ConversionUnavailable("LibreOffice is not installed")
    with tempfile.TemporaryDirectory(prefix="ll-convert-") as tmp:
        source = Path(tmp) / f"input.{suffix}"
        source.write_bytes(data)
        subprocess.run(  # noqa: S603 - argv list, fixed arguments
            [binary, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(source)],
            capture_output=True,
            timeout=timeout,
            check=True,
        )
        result = Path(tmp) / "input.pdf"
        if not result.is_file():
            raise ConversionUnavailable("LibreOffice produced no PDF")
        return result.read_bytes()
