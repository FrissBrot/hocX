"""seccomp-Filter für die Kindprozesse des Parser-Dienstes (1.14, C-06) - zusätzlich zu Landlock.

Ein Kindprozess dekodiert nur Bytes aus seiner Standardeingabe und schreibt das Ergebnis auf die
Standardausgabe. Gelingt einer präparierten Datei Code-Ausführung, soll er nichts Neues starten und
keine Verbindung aufbauen können. Der Filter verbietet deshalb (EPERM statt Abbruch, damit ein
Bibliotheksaufruf sauber scheitert):

- Sockets jeder Art (socket, socketpair, connect, bind, listen, accept) - zusätzlich zu Landlock
  (nur TCP) und ``network_mode: none`` des Dienstes,
- Programme starten (execve, execveat); fork/vfork sind gesperrt, clone/clone3 bleiben aber für
  Threads erlaubt (libheif dekodiert mit Threads) - ohne exec bringt ein geklonter Prozess nichts Neues,
- Signale an andere Prozesse (kill, tkill, pidfd_send_signal; tgkill bleibt für abort/raise im
  eigenen Prozess, Signale nach aussen sperrt zusätzlich Landlock ab ABI 6),
- Eingriffe in andere Prozesse und den Kernel (ptrace, process_vm_*, pidfd_getfd, process_madvise,
  kcmp, mount samt neuer Mount-API, unshare, setns, bpf, keyctl, userfaultfd, perf_event_open,
  io_uring, Module, kexec, chroot, pivot_root, personality, open_by_handle_at). Ein Denylist-Filter statt
einer Allowlist: Pillow, libheif, numpy/scipy und pdfminer brauchen je nach Version andere
Systemaufrufe, eine Allowlist würde bei jedem Update still Dekodierungen brechen. Den Rest begrenzt
Docker mit seinem Standard-seccomp-Profil (der Dienst läuft nie ``unconfined``).

Installiert wird nach dem Laden aller Bibliotheken (``child.py``) und nach Landlock (no_new_privs
ist dann gesetzt). Unbekannte Architektur: kein Filter, ``install`` gibt False zurück (der Dienst
meldet das im Health-Check)."""

from __future__ import annotations

import ctypes
import errno
import platform

_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2
_SECCOMP_SET_MODE_FILTER = 1
_SECCOMP_FILTER_FLAG_TSYNC = 1
_SYS_SECCOMP = {"x86_64": 317, "aarch64": 277, "arm64": 277}

_BPF_LD_W_ABS = 0x20
_BPF_JEQ_K = 0x15
_BPF_JGE_K = 0x35
_BPF_RET_K = 0x06

_RET_ALLOW = 0x7FFF0000
_RET_KILL_PROCESS = 0x80000000
_RET_ERRNO = 0x00050000 | errno.EPERM

_AUDIT_ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7, "arm64": 0xC00000B7}
_X32_SYSCALL_BIT = 0x40000000

# Systemaufrufnummern (asm/unistd_64.h bzw. asm-generic/unistd.h)
DENIED_X86_64 = {
    "socket": 41, "connect": 42, "accept": 43, "bind": 49, "listen": 50, "socketpair": 53, "accept4": 288,
    "fork": 57, "vfork": 58, "execve": 59, "execveat": 322,
    "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311,
    "mount": 165, "umount2": 166, "pivot_root": 155, "chroot": 161, "unshare": 272, "setns": 308,
    "personality": 135, "bpf": 321, "keyctl": 250, "add_key": 248, "request_key": 249,
    "userfaultfd": 323, "perf_event_open": 298, "io_uring_setup": 425, "io_uring_enter": 426,
    "io_uring_register": 427, "kexec_load": 246, "kexec_file_load": 320, "init_module": 175,
    "finit_module": 313, "open_by_handle_at": 304,
    "kill": 62, "tkill": 200, "pidfd_send_signal": 424, "pidfd_getfd": 438, "process_madvise": 440, "kcmp": 312,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432, "fspick": 433,
}
DENIED_AARCH64 = {
    "socket": 198, "socketpair": 199, "bind": 200, "listen": 201, "accept": 202, "connect": 203, "accept4": 242,
    "execve": 221, "execveat": 281,
    "ptrace": 117, "process_vm_readv": 270, "process_vm_writev": 271,
    "mount": 40, "umount2": 39, "pivot_root": 41, "chroot": 51, "unshare": 97, "setns": 268,
    "personality": 92, "bpf": 280, "keyctl": 219, "add_key": 217, "request_key": 218,
    "userfaultfd": 282, "perf_event_open": 241, "io_uring_setup": 425, "io_uring_enter": 426,
    "io_uring_register": 427, "kexec_load": 104, "kexec_file_load": 294, "init_module": 105,
    "finit_module": 273, "open_by_handle_at": 265,
    "kill": 129, "tkill": 130, "pidfd_send_signal": 424, "pidfd_getfd": 438, "process_madvise": 440, "kcmp": 272,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432, "fspick": 433,
}


class _SockFilter(ctypes.Structure):
    _fields_ = [("code", ctypes.c_uint16), ("jt", ctypes.c_uint8), ("jf", ctypes.c_uint8), ("k", ctypes.c_uint32)]


class _SockFprog(ctypes.Structure):
    _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(_SockFilter))]


def _machine() -> str:
    return platform.machine().lower()


def supported() -> bool:
    return _machine() in _AUDIT_ARCH


def build_program(machine: str | None = None) -> list[tuple[int, int, int, int]]:
    """BPF-Programm als Liste (code, jt, jf, k): Architektur prüfen, verbotene Nummern -> EPERM."""
    machine = machine or _machine()
    arch = _AUDIT_ARCH[machine]
    denied = sorted(set((DENIED_X86_64 if machine == "x86_64" else DENIED_AARCH64).values()))
    program: list[tuple[int, int, int, int]] = [
        (_BPF_LD_W_ABS, 0, 0, 4),  # seccomp_data.arch
        (_BPF_JEQ_K, 1, 0, arch),
        (_BPF_RET_K, 0, 0, _RET_KILL_PROCESS),  # fremde Architektur (z. B. 32-Bit-Aufrufe)
        (_BPF_LD_W_ABS, 0, 0, 0),  # seccomp_data.nr
    ]
    checks: list[tuple[int, int]] = []
    if machine == "x86_64":
        checks.append((_BPF_JGE_K, _X32_SYSCALL_BIT))
    checks.extend((_BPF_JEQ_K, number) for number in denied)
    errno_index = len(program) + len(checks) + 1
    for code, value in checks:
        jump = errno_index - len(program) - 1
        if jump > 255:
            raise ValueError("seccomp-Programm zu lang")
        program.append((code, jump, 0, value))
    program.append((_BPF_RET_K, 0, 0, _RET_ALLOW))
    program.append((_BPF_RET_K, 0, 0, _RET_ERRNO))
    return program


def install() -> bool:
    """Filter für den aufrufenden Prozess (und alle späteren Threads) aktivieren. True bei Erfolg,
    False bei unbekannter Architektur; OSError, wenn der Kernel ihn ablehnt."""
    if not supported():
        return False
    program = build_program()
    filters = (_SockFilter * len(program))(*[_SockFilter(code, jt, jf, k) for code, jt, jf, k in program])
    fprog = _SockFprog(len(program), ctypes.cast(filters, ctypes.POINTER(_SockFilter)))
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
    # TSYNC: auch Threads, die eine Bibliothek beim Laden schon gestartet hat, bekommen den Filter.
    result = libc.syscall(
        ctypes.c_long(_SYS_SECCOMP[_machine()]), ctypes.c_uint(_SECCOMP_SET_MODE_FILTER),
        ctypes.c_uint(_SECCOMP_FILTER_FLAG_TSYNC), ctypes.byref(fprog),
    )
    if result != 0:
        raise OSError(ctypes.get_errno(), "seccomp(SECCOMP_SET_MODE_FILTER, TSYNC)")
    return True


def program_text(machine: str | None = None) -> str:
    """Das BPF-Programm als kompakter Text (eine Anweisung je `;`, Felder je `,`). Für Kindprozesse,
    die dieses Modul nicht importieren können, weil sie unter Landlock ohne Lesezugriff auf ``/app``
    laufen (XLSX-Import, ``services/tabular_import_entry.py``). Der Elternprozess baut den Text,
    der Kindprozess wendet genau diese Anweisungen an - die Denylist (``DENIED_*``) bleibt damit
    allein hier gepflegt, nicht in einer zweiten Kopie."""
    return ";".join(",".join(str(field) for field in row) for row in build_program(machine))
