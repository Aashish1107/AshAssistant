"""API keys, kept in the operating system's own store.

Windows: Credential Manager (generic credentials named "AshCode/<name>", readable only by
the signed-in Windows user). macOS: the login Keychain. Linux: the Secret Service
(GNOME Keyring, KWallet) through `secret-tool`. Where none of these exists, a key file
readable only by the user (~/.ashcode/credentials.json, mode 600) is used, after asking.

Keys are never printed, logged or written into settings files.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, Optional

SERVICE = "AshCode"


def _target(name: str) -> str:
    return f"{SERVICE}/{name}"


# --------------------------------------------------------------------------
# Windows Credential Manager (advapi32 through ctypes)
# --------------------------------------------------------------------------

def _win():
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wintypes.DWORD), ("dwHighDateTime", wintypes.DWORD)]

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD),
                    ("TargetName", wintypes.LPWSTR), ("Comment", wintypes.LPWSTR),
                    ("LastWritten", FILETIME), ("CredentialBlobSize", wintypes.DWORD),
                    ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)), ("Persist", wintypes.DWORD),
                    ("AttributeCount", wintypes.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", wintypes.LPWSTR), ("UserName", wintypes.LPWSTR)]

    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 ctypes.POINTER(ctypes.POINTER(CREDENTIALW))]
    advapi.CredReadW.restype = wintypes.BOOL
    advapi.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIALW), wintypes.DWORD]
    advapi.CredWriteW.restype = wintypes.BOOL
    advapi.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    advapi.CredDeleteW.restype = wintypes.BOOL
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    return ctypes, CREDENTIALW, advapi


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2


def _win_get(name: str) -> Optional[str]:
    ctypes, CREDENTIALW, advapi = _win()
    pcred = ctypes.POINTER(CREDENTIALW)()
    if not advapi.CredReadW(_target(name), CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        return None
    try:
        cred = pcred.contents
        blob = ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize)
        return blob.decode("utf-8")
    finally:
        advapi.CredFree(pcred)


def _win_set(name: str, value: str) -> None:
    ctypes, CREDENTIALW, advapi = _win()
    data = value.encode("utf-8")
    buf = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    cred = CREDENTIALW()
    cred.Type = CRED_TYPE_GENERIC
    cred.TargetName = _target(name)
    cred.Comment = "API key used by AshCode"
    cred.CredentialBlobSize = len(data)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = SERVICE
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        raise OSError(f"Credential Manager refused the key (error {ctypes.get_last_error()})")


def _win_delete(name: str) -> None:
    _, _, advapi = _win()
    advapi.CredDeleteW(_target(name), CRED_TYPE_GENERIC, 0)


# --------------------------------------------------------------------------
# macOS Keychain and the Linux Secret Service (through their command-line tools)
# --------------------------------------------------------------------------

def _run(argv, stdin: Optional[str] = None) -> subprocess.CompletedProcess:
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, timeout=20)


def _mac_get(name: str) -> Optional[str]:
    r = _run(["security", "find-generic-password", "-s", _target(name), "-a", SERVICE, "-w"])
    return r.stdout.rstrip("\n") if r.returncode == 0 and r.stdout.strip() else None


def _mac_set(name: str, value: str) -> None:
    # `security -i` reads the command from stdin, so the key never appears in the process list.
    quoted = value.replace("\\", "\\\\").replace('"', '\\"')
    r = _run(["security", "-i"], stdin=f'add-generic-password -U -s "{_target(name)}" -a "{SERVICE}" '
                                        f'-w "{quoted}"\n')
    if r.returncode != 0:
        raise OSError("the Keychain refused the key: " + (r.stderr.strip() or "unknown error"))


def _mac_delete(name: str) -> None:
    _run(["security", "delete-generic-password", "-s", _target(name), "-a", SERVICE])


def _secret_tool() -> Optional[str]:
    return shutil.which("secret-tool")


def _linux_get(name: str) -> Optional[str]:
    r = _run([_secret_tool() or "secret-tool", "lookup", "service", SERVICE, "account", name])
    return r.stdout.rstrip("\n") if r.returncode == 0 and r.stdout.strip() else None


def _linux_set(name: str, value: str) -> None:
    r = _run([_secret_tool() or "secret-tool", "store", "--label", f"AshCode: {name}",
              "service", SERVICE, "account", name], stdin=value)
    if r.returncode != 0:
        raise OSError("the Secret Service refused the key: " + (r.stderr.strip() or "unknown error"))


def _linux_delete(name: str) -> None:
    _run([_secret_tool() or "secret-tool", "clear", "service", SERVICE, "account", name])


# --------------------------------------------------------------------------
# The fallback file (only where the system has no store)
# --------------------------------------------------------------------------

def key_file() -> Path:
    from .config import ash_home
    return ash_home() / "credentials.json"


def _file_read() -> Dict[str, str]:
    try:
        data = json.loads(key_file().read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _file_write(data: Dict[str, str]) -> None:
    path = key_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


# --------------------------------------------------------------------------
# The public face
# --------------------------------------------------------------------------

def store_name() -> str:
    """Where keys go on this computer, in words for the user."""
    backend = _backend()
    return {"windows": "Windows Credential Manager", "mac": "the macOS Keychain",
            "linux": "the system keyring (Secret Service)"}.get(backend, f"{key_file()} (readable only by you)")


def _backend() -> str:
    if os.environ.get("ASHCODE_CREDENTIALS") == "file":
        return "file"
    if sys.platform == "win32":
        return "windows"
    if sys.platform == "darwin" and shutil.which("security"):
        return "mac"
    if sys.platform.startswith("linux") and _secret_tool() and (os.environ.get("DBUS_SESSION_BUS_ADDRESS")
                                                                or os.environ.get("XDG_RUNTIME_DIR")):
        return "linux"
    return "file"


def has_system_store() -> bool:
    return _backend() != "file"


def get(name: str) -> Optional[str]:
    """The stored key for `name` ("anthropic", "openai", "server:<name>"), or None."""
    backend = _backend()
    try:
        if backend == "windows":
            value = _win_get(name)
        elif backend == "mac":
            value = _mac_get(name)
        elif backend == "linux":
            value = _linux_get(name)
        else:
            value = None
    except (OSError, subprocess.SubprocessError, AttributeError, ValueError):
        value = None
    if value is None:
        value = _file_read().get(name)   # also finds keys saved before a keyring was set up
    return value or None


def set(name: str, value: str) -> str:   # noqa: A001 - mirrors get()
    """Store a key. Returns where it went."""
    value = value.strip()
    if not value:
        raise ValueError("empty key")
    backend = _backend()
    if backend == "windows":
        _win_set(name, value)
    elif backend == "mac":
        _mac_set(name, value)
    elif backend == "linux":
        _linux_set(name, value)
    else:
        data = _file_read()
        data[name] = value
        _file_write(data)
    return store_name()


def delete(name: str) -> None:
    backend = _backend()
    try:
        if backend == "windows":
            _win_delete(name)
        elif backend == "mac":
            _mac_delete(name)
        elif backend == "linux":
            _linux_delete(name)
    except (OSError, subprocess.SubprocessError):
        pass
    data = _file_read()
    if name in data:
        del data[name]
        _file_write(data)


def mask(value: str) -> str:
    """Enough of a key to recognise it: sk-ant-…a1b2."""
    if not value:
        return ""
    return (value[:7] + "…" + value[-4:]) if len(value) > 14 else "…" + value[-2:]
