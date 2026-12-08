"""Check the effective Windows token before launching autonomous agents."""

import os


def has_autonomous_isolation():
    # Check the kernel token. A project label, environment variable, or agent
    # command-line argument cannot stand in for this OS boundary.
    if os.name != "nt":
        return False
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
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return False
    try:
        size = wintypes.DWORD()
        appcontainer = wintypes.DWORD()
        if not advapi.GetTokenInformation(token, 29, ctypes.byref(appcontainer), ctypes.sizeof(appcontainer),
                                         ctypes.byref(size)) or appcontainer.value != 1:
            return False
        # Permit only the Internet client capability. Broad access capabilities
        # and unrecognized capabilities require a separate security review.
        class SidAndAttributes(ctypes.Structure):
            _fields_ = [("sid", ctypes.c_void_p), ("attributes", wintypes.DWORD)]

        class TokenGroups(ctypes.Structure):
            _fields_ = [("count", wintypes.DWORD), ("first", SidAndAttributes)]

        advapi.GetTokenInformation(token, 30, None, 0, ctypes.byref(size))
        if not size.value or size.value > 65_536:
            return False
        buffer = ctypes.create_string_buffer(size.value)
        if not advapi.GetTokenInformation(token, 30, buffer, size.value, ctypes.byref(size)):
            return False
        count = wintypes.DWORD.from_buffer(buffer).value
        if count == 0:
            return True
        if TokenGroups.first.offset + count * ctypes.sizeof(SidAndAttributes) > size.value:
            return False
        capabilities = (SidAndAttributes * count).from_buffer(buffer, TokenGroups.first.offset)
        for capability in capabilities:
            label = wintypes.LPWSTR()
            if not advapi.ConvertSidToStringSidW(capability.sid, ctypes.byref(label)):
                return False
            try:
                if label.value != "S-1-15-3-1":
                    return False
            finally:
                kernel.LocalFree(ctypes.cast(label, wintypes.HLOCAL))
        return True
    finally:
        kernel.CloseHandle(token)
