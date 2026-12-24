"""Deterministic file integrity helpers for G04/G05.

Digest algorithm is explicit and must be decided by FILE-009; this module does
not silently choose MD5 or SM3. It never treats derived formats (e.g. generated
entry XML vs original PDF/OFD) as having the same digest as the original.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Mapping

SUPPORTED_DIGESTS = ("md5", "sm3")
MAX_ARCHIVE_MEMBER = 32 * 1024 * 1024
MAX_ARCHIVE_TOTAL = 128 * 1024 * 1024


class FileCheckError(ValueError):
    pass


def decode_base64(text: str) -> bytes:
    if not isinstance(text, str) or not text.strip():
        raise FileCheckError("EMPTY_BASE64")
    try:
        return base64.b64decode(text.encode("ascii"), validate=True)
    except (binascii.Error, UnicodeEncodeError, ValueError) as exc:
        raise FileCheckError("INVALID_BASE64") from exc


def digest_hex(data: bytes, algorithm: str) -> str:
    if algorithm not in SUPPORTED_DIGESTS:
        raise FileCheckError("UNSUPPORTED_DIGEST_ALGORITHM")
    if not isinstance(data, (bytes, bytearray)):
        raise FileCheckError("DATA_MUST_BE_BYTES")
    try:
        return hashlib.new(algorithm, bytes(data)).hexdigest()
    except ValueError as exc:
        raise FileCheckError("DIGEST_UNAVAILABLE:" + algorithm) from exc


def digest_from_file(path: Path, algorithm: str) -> str:
    return digest_hex(Path(path).read_bytes(), algorithm)


def compare_digest(data: bytes, expected_hex: str, algorithm: str) -> bool:
    if not isinstance(expected_hex, str):
        return False
    expected = expected_hex.strip().lower()
    if len(expected) != len(digest_hex(b"", algorithm)):
        return False
    return digest_hex(data, algorithm) == expected


def extract_zip(data: bytes) -> dict[str, bytes]:
    result: dict[str, bytes] = {}
    total = 0
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise FileCheckError("INVALID_ZIP") from exc
    with archive:
        for info in archive.infolist():
            name = info.filename
            normalized = name.replace("\\", "/")
            parts = [p for p in normalized.split("/") if p]
            if (name.startswith("/") or ".." in parts or any(":" in p for p in parts)
                    or info.is_dir()):
                if info.is_dir():
                    continue
                raise FileCheckError("UNSAFE_ZIP_PATH")
            if info.file_size > MAX_ARCHIVE_MEMBER:
                raise FileCheckError("ZIP_MEMBER_TOO_LARGE")
            content = archive.read(info)
            total += len(content)
            if total > MAX_ARCHIVE_TOTAL:
                raise FileCheckError("ZIP_TOO_LARGE")
            if info.flag_bits & 0x1:
                raise FileCheckError("ENCRYPTED_ZIP_UNSUPPORTED")
            result[normalized] = content
    return result


def parse_xml(data: bytes) -> ET.Element:
    try:
        return ET.fromstring(data)
    except ET.ParseError as exc:
        raise FileCheckError("INVALID_XML") from exc


def digest_manifest(files: Mapping[str, bytes], algorithm: str) -> dict[str, str]:
    return {name: digest_hex(content, algorithm) for name, content in sorted(files.items())}
