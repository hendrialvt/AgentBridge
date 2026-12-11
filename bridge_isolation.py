"""Check the effective Windows token before launching autonomous agents."""

import os


def has_autonomous_isolation():
    try:
        return _allows_autonomous(current_token())
    except OSError:
        return False


def _allows_autonomous(token):
    return token is not None and token["appcontainer"] and set(token["capabilities"]) <= {"S-1-15-3-1"}


def isolation_readiness(authentication=None):
    """A token and verified sign-in cannot establish provider tool credential separation."""
    return {
        "available": False,
        "code": "isolated_worker_unavailable" if os.name == "nt" else "windows_required",
        "message": "Live AUTONOMOUS requires verified sign-in and credential separation for provider tools. "
                   "A child with the provider's package identity can read its provider home. "
                   "Production provider sandbox compatibility remains unverified. You can still run a dry run.",
        "checks": {
            "codex": (authentication or {}).get("codex", "Check available"),
            "antigravity": (authentication or {}).get("antigravity", "Check available"),
            "isolation": "Provider tool boundary blocked",
            "snapshots": "Host-validated snapshot transport implemented",
            "verification": "Credential-free Windows Python verifier implemented",
        },
    }


def current_token(process=None):
    """Read effective process token properties for diagnostics and enforcement."""
    # Check the kernel token. A project label, environment variable, or agent
    # command-line argument cannot stand in for this OS boundary.
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.LocalFree.argtypes = [wintypes.HLOCAL]
    advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi.GetTokenInformation.argtypes = [
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
    ]
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    handle = wintypes.HANDLE()
    if not advapi.OpenProcessToken(process or kernel.GetCurrentProcess(), 0x0008, ctypes.byref(handle)):
        raise ctypes.WinError(ctypes.get_last_error())

    class SidAndAttributes(ctypes.Structure):
        _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

    class TokenGroups(ctypes.Structure):
        _fields_ = [("count", wintypes.DWORD), ("first", SidAndAttributes)]

    def query(kind, minimum):
        size = wintypes.DWORD()
        advapi.GetTokenInformation(handle, kind, None, 0, ctypes.byref(size))
        if not minimum <= size.value <= 65_536:
            raise OSError(f"Unexpected Windows token information size for class {kind}.")
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(handle, kind, buffer, size.value, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return buffer

    def sid_string(sid):
        label = wintypes.LPWSTR()
        if not sid or not advapi.ConvertSidToStringSidW(sid, ctypes.byref(label)):
            raise OSError("Windows did not return a valid token SID.")
        try:
            return label.value
        finally:
            kernel.LocalFree(ctypes.cast(label, wintypes.HLOCAL))

    try:
        appcontainer = wintypes.DWORD.from_buffer(query(29, ctypes.sizeof(wintypes.DWORD))).value == 1
        integrity = query(25, ctypes.sizeof(SidAndAttributes))
        report = {"appcontainer": appcontainer, "integrity_sid": sid_string(SidAndAttributes.from_buffer(integrity).sid),
                  "package_sid": None, "capabilities": []}
        if not appcontainer:
            return report
        package = query(31, ctypes.sizeof(ctypes.c_void_p))
        report["package_sid"] = sid_string(ctypes.c_void_p.from_buffer(package).value)
        buffer = query(30, ctypes.sizeof(wintypes.DWORD))
        count = wintypes.DWORD.from_buffer(buffer).value
        if count == 0:
            return report
        if TokenGroups.first.offset + count * ctypes.sizeof(SidAndAttributes) > len(buffer):
            raise OSError("Windows returned an invalid token capability list.")
        capabilities = (SidAndAttributes * count).from_buffer(buffer, TokenGroups.first.offset)
        report["capabilities"] = [sid_string(capability.sid) for capability in capabilities]
        return report
    finally:
        kernel.CloseHandle(handle)
