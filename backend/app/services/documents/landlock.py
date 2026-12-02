"""Landlock-Eingrenzung für Sandbox-Kindprozesse (media-worker, Review Videos M4; document-worker
ab 1.9.1, Security-Audit 2026-11-28 C-01).

ffmpeg/ffprobe (Videos) sowie LibreOffice, Poppler, Tesseract und die Python-Parser (Dokumente)
öffnen nicht vertrauenswürdige Dateien. Gelingt einer präparierten Datei Code-
Ausführung im Kindprozess, läuft dieser mit derselben uid wie der Worker und könnte
``/run/secrets/app_database_url`` lesen: Compose hängt Secret-Dateien mit den Rechten der Host-
Datei ein (0644, siehe ``scripts/deploy.sh::write_secret_file``), eine zweite uid hilft deshalb
nicht, und ohne Capabilities lässt sich der Mount weder verbergen noch ein Namespace anlegen.

Landlock (Linux ≥ 5.13, ohne Capabilities nutzbar, im Standard-seccomp-Profil von Docker erlaubt)
grenzt den Kindprozess vor dem ``exec`` ein:

- Dateisystem: lesen/ausführen nur unter den Systempfaden (``/usr``, ``/etc``, …), lesen/schreiben
  nur im eigenen Arbeitsordner; ``/run/secrets``, ``/app``, ``/proc`` und alle Speicherpfade sind
  unerreichbar.
- Netz (ABI ≥ 4): kein TCP-Verbindungsaufbau und kein Binden (Datenbank, S3, Redis).
- ABI ≥ 6: keine Signale an Prozesse ausserhalb der Sandbox, keine abstrakten Unix-Sockets.
- Landlock verbietet zudem ``ptrace`` auf weniger eingeschränkte Prozesse (den Worker selbst).

Ausnahmen je Aufruf (``build_ruleset``): ``read_paths`` nur lesen (die Python-Parser brauchen den
Code unter ``/app/app``, nie ``/app`` selbst mit den Speicherpfaden), ``socket_dirs`` nur Unix-
Sockets anlegen und Einträge löschen, ohne Dateien zu lesen oder zu schreiben (LibreOffice legt
seine Einzelinstanz-Pipe fest unter ``/tmp`` an, ``OSL_SOCKET_PATH`` greift dort nicht).

Der Regelsatz wird im Elternprozess gebaut (Pfade öffnen, Regeln anlegen) und nur noch per
``landlock_restrict_self`` im Kind aktiviert: so läuft im ``preexec_fn`` (nach ``fork`` in einem
Prozess mit Threads) kein Python-Import und keine Speicheranforderung über ctypes-Objekte hinaus.
Ohne Landlock verarbeitet der media-worker nichts (fail closed, ``available()``)."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path

_SYS_CREATE_RULESET = 444
_SYS_ADD_RULE = 445
_SYS_RESTRICT_SELF = 446
_PR_SET_NO_NEW_PRIVS = 38
_CREATE_RULESET_VERSION = 1
_RULE_PATH_BENEATH = 1

_EXECUTE = 1 << 0
_WRITE_FILE = 1 << 1
_READ_FILE = 1 << 2
_READ_DIR = 1 << 3
_REMOVE_DIR = 1 << 4
_REMOVE_FILE = 1 << 5
_MAKE_CHAR = 1 << 6
_MAKE_DIR = 1 << 7
_MAKE_REG = 1 << 8
_MAKE_SOCK = 1 << 9
_MAKE_FIFO = 1 << 10
_MAKE_BLOCK = 1 << 11
_MAKE_SYM = 1 << 12
_REFER = 1 << 13  # ABI 2
_TRUNCATE = 1 << 14  # ABI 3
_NET_BIND_TCP = 1 << 0  # ABI 4
_NET_CONNECT_TCP = 1 << 1
_SCOPE_ABSTRACT_UNIX_SOCKET = 1 << 0  # ABI 6
_SCOPE_SIGNAL = 1 << 1

_FILE_RIGHTS_READ = _EXECUTE | _READ_FILE
_DIR_RIGHTS_READ = _EXECUTE | _READ_FILE | _READ_DIR

# Was ffmpeg/ffprobe zum Starten braucht (Bibliotheken, ld.so.cache, Zeitzonen); /lib, /bin usw.
# sind im Image Verweise nach /usr. Bewusst nicht: /app, /run, /proc, /home, /tmp, Speicherpfade.
SYSTEM_READ_PATHS = ("/usr", "/lib", "/lib64", "/bin", "/sbin", "/etc", "/sys/devices/system/cpu")
DEVICE_PATHS = ("/dev/null", "/dev/zero", "/dev/urandom", "/dev/random")


class _RulesetAttr(ctypes.Structure):
    _fields_ = [("handled_access_fs", ctypes.c_uint64), ("handled_access_net", ctypes.c_uint64), ("scoped", ctypes.c_uint64)]


class _PathBeneathAttr(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"  # gepackt, 12 Byte wie im Kernel-Header (ab Python 3.14 ausdrücklich verlangt)
    _fields_ = [("allowed_access", ctypes.c_uint64), ("parent_fd", ctypes.c_int32)]


_libc = ctypes.CDLL(None, use_errno=True)
_syscall = _libc.syscall
_prctl = _libc.prctl


def abi_version() -> int:
    """Landlock-ABI des Kernels, 0 = nicht verfügbar (alter Kernel, nicht aktiviert, seccomp)."""
    try:
        version = _syscall(_SYS_CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(_CREATE_RULESET_VERSION))
    except (AttributeError, OSError):
        return 0
    return max(int(version), 0)


def available() -> bool:
    return abi_version() >= 1


def _handled_fs(abi: int) -> int:
    rights = (
        _EXECUTE | _WRITE_FILE | _READ_FILE | _READ_DIR | _REMOVE_DIR | _REMOVE_FILE | _MAKE_CHAR | _MAKE_DIR
        | _MAKE_REG | _MAKE_SOCK | _MAKE_FIFO | _MAKE_BLOCK | _MAKE_SYM
    )
    if abi >= 2:
        rights |= _REFER
    if abi >= 3:
        rights |= _TRUNCATE
    return rights


def _add_path(ruleset_fd: int, path: str, access: int) -> None:
    try:
        fd = os.open(path, os.O_PATH | os.O_CLOEXEC)
    except OSError:
        return  # nicht vorhanden (z. B. /lib64 auf arm64): nichts freizugeben
    try:
        if not Path(path).is_dir():
            access &= _EXECUTE | _WRITE_FILE | _READ_FILE | _TRUNCATE
        attr = _PathBeneathAttr(allowed_access=access, parent_fd=fd)
        if _syscall(_SYS_ADD_RULE, ctypes.c_int(ruleset_fd), ctypes.c_int(_RULE_PATH_BENEATH), ctypes.byref(attr), ctypes.c_uint32(0)) < 0:
            error = ctypes.get_errno()
            raise OSError(error, f"landlock_add_rule {path}: {os.strerror(error)}")
    finally:
        os.close(fd)


def build_ruleset(
    work_dir: Path, *, read_paths: tuple[str, ...] = (), exec_paths: tuple[str, ...] = (), socket_dirs: tuple[str, ...] = ()
) -> int:
    """Regelsatz für einen Aufruf: Systempfade und ``exec_paths`` lesen/ausführen, ``read_paths`` nur
    lesen, ``work_dir`` lesen und
    schreiben, in ``socket_dirs`` nur Sockets anlegen/entfernen, sonst nichts. Gibt den Datei-
    Deskriptor zurück (der Aufrufer reicht ihn dem Kind weiter und schliesst ihn danach). OSError,
    wenn Landlock fehlt."""
    abi = abi_version()
    if abi < 1:
        raise OSError("Landlock ist nicht verfügbar")
    handled_fs = _handled_fs(abi)
    attr = _RulesetAttr(
        handled_access_fs=handled_fs,
        handled_access_net=(_NET_BIND_TCP | _NET_CONNECT_TCP) if abi >= 4 else 0,
        scoped=(_SCOPE_ABSTRACT_UNIX_SOCKET | _SCOPE_SIGNAL) if abi >= 6 else 0,
    )
    size = 24 if abi >= 6 else 16 if abi >= 4 else 8
    ruleset_fd = _syscall(_SYS_CREATE_RULESET, ctypes.byref(attr), ctypes.c_size_t(size), ctypes.c_uint32(0))
    if ruleset_fd < 0:
        error = ctypes.get_errno()
        raise OSError(error, f"landlock_create_ruleset: {os.strerror(error)}")
    try:
        for path in SYSTEM_READ_PATHS:
            _add_path(ruleset_fd, path, _DIR_RIGHTS_READ)
        for path in exec_paths:
            _add_path(ruleset_fd, path, _DIR_RIGHTS_READ)
        for path in read_paths:
            _add_path(ruleset_fd, path, _READ_FILE | _READ_DIR)
        for path in socket_dirs:
            _add_path(ruleset_fd, path, _MAKE_SOCK | _REMOVE_FILE)
        for path in DEVICE_PATHS:
            _add_path(ruleset_fd, path, _READ_FILE | _WRITE_FILE)
        _add_path(ruleset_fd, str(work_dir), handled_fs & ~(_MAKE_CHAR | _MAKE_BLOCK | _MAKE_SOCK | _MAKE_FIFO | _EXECUTE))
    except BaseException:
        os.close(ruleset_fd)
        raise
    return ruleset_fd


def restrict_self(ruleset_fd: int) -> None:
    """Im Kind vor ``exec`` (preexec_fn): nur zwei Systemaufrufe, keine Imports. Scheitert es, bricht
    der Start des Kindprozesses ab (subprocess meldet die Ausnahme im Elternprozess)."""
    if _prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
    if _syscall(_SYS_RESTRICT_SELF, ctypes.c_int(ruleset_fd), ctypes.c_uint32(0)) != 0:
        raise OSError(ctypes.get_errno(), "landlock_restrict_self")
