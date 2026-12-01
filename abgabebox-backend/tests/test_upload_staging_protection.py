"""Security-Review 1.10 (Abgabebox-Schutz): Platzprüfung beim Staging, Aufräumen alter Staging-
Verzeichnisse, Absenderadresse nur über vertrauenswürdige Proxys."""
from __future__ import annotations

import io
import os
import shutil
import time
from collections import namedtuple

import pytest

from app.routes import public


def test_stage_upload_stops_when_disk_runs_full(tmp_path, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(0, 0, public.STAGING_MIN_FREE_BYTES))
    with pytest.raises(public.InsufficientStorage):
        public._stage_upload(io.BytesIO(b"x" * 10), tmp_path / "f.upload", 100)


def test_strip_gps_checks_free_space(tmp_path, monkeypatch):
    usage = namedtuple("usage", "total used free")
    target = tmp_path / "a.jpg"
    target.write_bytes(b"original")
    monkeypatch.setattr(public.gps_strip, "strip_gps", lambda content, mime: b"stripped")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(0, 0, 0))
    with pytest.raises(public.InsufficientStorage):
        public._strip_gps_file(target, "image/jpeg")
    assert target.read_bytes() == b"original"


def test_cleanup_stale_staging_removes_only_old_upload_dirs(tmp_path, monkeypatch):
    monkeypatch.setattr(public, "_staging_root", lambda: tmp_path)
    old = tmp_path / "upload-old"
    fresh = tmp_path / "upload-fresh"
    other = tmp_path / "keep-me"
    for directory in (old, fresh, other):
        directory.mkdir()
        (directory / "0.upload").write_bytes(b"x")
    past = time.time() - 3 * 3600
    os.utime(old, (past, past))
    os.utime(other, (past, past))
    assert public.cleanup_stale_staging() == 1
    assert not old.exists() and fresh.exists() and other.exists()


def test_client_ip_ignores_spoofed_first_forwarded_entry(monkeypatch):
    from starlette.requests import Request

    from app import client_source

    monkeypatch.setattr(client_source.settings, "trusted_proxy_hosts", "")
    monkeypatch.setattr(client_source.settings, "trusted_proxy_cidrs", "172.16.0.0/12")
    scope = {"type": "http", "client": ("172.18.0.5", 1234),
             "headers": [(b"x-forwarded-for", b"6.6.6.6, 203.0.113.9")]}
    assert public._client_ip(Request(scope)) == "203.0.113.9"
    # Direkt (ohne Proxy) zählt der Header nicht
    direct = {"type": "http", "client": ("198.51.100.1", 1234), "headers": [(b"x-forwarded-for", b"6.6.6.6")]}
    assert public._client_ip(Request(direct)) == "198.51.100.1"
