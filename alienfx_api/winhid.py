"""Minimal Windows HID access via ctypes.

Enough of setupapi/hid.dll to enumerate HID interfaces and exchange feature or
output reports with them. No third-party dependencies, no driver, no compiler.
"""

import ctypes as C
from ctypes import wintypes as W

_setupapi = C.WinDLL("setupapi", use_last_error=True)
_hid = C.WinDLL("hid", use_last_error=True)
_k32 = C.WinDLL("kernel32", use_last_error=True)

INVALID_HANDLE = (1 << (8 * C.sizeof(C.c_void_p))) - 1

DIGCF_PRESENT = 0x02
DIGCF_DEVICEINTERFACE = 0x10
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
FILE_SHARE_RW = 0x03
OPEN_EXISTING = 3
FILE_FLAG_SEQUENTIAL_SCAN = 0x08000000
ERROR_NO_MORE_ITEMS = 259


class _GUID(C.Structure):
    _fields_ = [("d1", W.DWORD), ("d2", W.WORD), ("d3", W.WORD), ("d4", C.c_ubyte * 8)]


class _DevInterfaceData(C.Structure):
    _fields_ = [
        ("cbSize", W.DWORD),
        ("InterfaceClassGuid", _GUID),
        ("Flags", W.DWORD),
        ("Reserved", C.c_void_p),
    ]


class _Attributes(C.Structure):
    _fields_ = [
        ("Size", W.ULONG),
        ("VendorID", W.USHORT),
        ("ProductID", W.USHORT),
        ("VersionNumber", W.USHORT),
    ]


class _Caps(C.Structure):
    _fields_ = [
        ("Usage", W.USHORT),
        ("UsagePage", W.USHORT),
        ("InputReportByteLength", W.USHORT),
        ("OutputReportByteLength", W.USHORT),
        ("FeatureReportByteLength", W.USHORT),
        ("Reserved", W.USHORT * 17),
        ("NumberLinkCollectionNodes", W.USHORT),
        ("NumberInputButtonCaps", W.USHORT),
        ("NumberInputValueCaps", W.USHORT),
        ("NumberInputDataIndices", W.USHORT),
        ("NumberOutputButtonCaps", W.USHORT),
        ("NumberOutputValueCaps", W.USHORT),
        ("NumberOutputDataIndices", W.USHORT),
        ("NumberFeatureButtonCaps", W.USHORT),
        ("NumberFeatureValueCaps", W.USHORT),
        ("NumberFeatureDataIndices", W.USHORT),
    ]


_setupapi.SetupDiGetClassDevsW.restype = C.c_void_p
_setupapi.SetupDiGetClassDevsW.argtypes = [C.POINTER(_GUID), C.c_wchar_p, C.c_void_p, W.DWORD]
_setupapi.SetupDiEnumDeviceInterfaces.argtypes = [
    C.c_void_p, C.c_void_p, C.POINTER(_GUID), W.DWORD, C.POINTER(_DevInterfaceData)]
_setupapi.SetupDiGetDeviceInterfaceDetailW.argtypes = [
    C.c_void_p, C.POINTER(_DevInterfaceData), C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
_setupapi.SetupDiDestroyDeviceInfoList.argtypes = [C.c_void_p]

_k32.CreateFileW.restype = C.c_void_p
_k32.CreateFileW.argtypes = [C.c_wchar_p, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, C.c_void_p]
_k32.CloseHandle.argtypes = [C.c_void_p]
_k32.WriteFile.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]

# The HidD_* entry points all take a handle as a void*; declaring argtypes per
# function buys nothing here, but the handle must be wrapped in c_void_p at the
# call site so 64-bit handles are not truncated to int.


class HidInterface:
    """One enumerated HID interface (a single collection of one USB device)."""

    def __init__(self, path, vid, pid, usage, usage_page,
                 in_len, out_len, feat_len, manufacturer, product):
        self.path = path
        self.vid = vid
        self.pid = pid
        self.usage = usage
        self.usage_page = usage_page
        self.input_len = in_len
        self.output_len = out_len
        self.feature_len = feat_len
        self.manufacturer = manufacturer
        self.product = product

    @property
    def dev_id(self):
        return "%04x:%04x" % (self.vid, self.pid)

    def describe(self):
        return {
            "id": self.dev_id,
            "vid": self.vid,
            "pid": self.pid,
            "usage": self.usage,
            "usage_page": self.usage_page,
            "input_len": self.input_len,
            "output_len": self.output_len,
            "feature_len": self.feature_len,
            "manufacturer": self.manufacturer,
            "product": self.product,
            "path": self.path,
        }

    def __repr__(self):
        return ("<HidInterface %s usage=%#06x/%#06x out=%d feat=%d %r>"
                % (self.dev_id, self.usage, self.usage_page,
                   self.output_len, self.feature_len, self.product))


def _read_string(handle, fn):
    buf = C.create_unicode_buffer(256)
    if fn(C.c_void_p(handle), buf, C.sizeof(buf)):
        return buf.value
    return ""


def enumerate_hid():
    """Enumerate every present HID interface on the system."""
    guid = _GUID()
    _hid.HidD_GetHidGuid(C.byref(guid))
    hdev = _setupapi.SetupDiGetClassDevsW(
        C.byref(guid), None, None, DIGCF_PRESENT | DIGCF_DEVICEINTERFACE)
    if not hdev:
        raise OSError(C.get_last_error(), "SetupDiGetClassDevs failed")

    # SP_DEVICE_INTERFACE_DETAIL_DATA begins with cbSize, then the path as a
    # flexible array. The documented cbSize is 8 on 64-bit, 6 on 32-bit, and the
    # path starts at a fixed offset of 4 bytes regardless.
    cb_size = 8 if C.sizeof(C.c_void_p) == 8 else 6
    found = []
    try:
        index = 0
        while True:
            did = _DevInterfaceData()
            did.cbSize = C.sizeof(_DevInterfaceData)
            if not _setupapi.SetupDiEnumDeviceInterfaces(
                    hdev, None, C.byref(guid), index, C.byref(did)):
                break
            index += 1

            needed = W.DWORD(0)
            _setupapi.SetupDiGetDeviceInterfaceDetailW(
                hdev, C.byref(did), None, 0, C.byref(needed), None)
            if not needed.value:
                continue
            buf = C.create_string_buffer(needed.value)
            C.memmove(buf, C.byref(W.DWORD(cb_size)), 4)
            if not _setupapi.SetupDiGetDeviceInterfaceDetailW(
                    hdev, C.byref(did), C.cast(buf, C.c_void_p), needed.value, None, None):
                continue
            path = C.wstring_at(C.addressof(buf) + 4)

            # Probing only needs metadata, so fall back to a zero-access handle
            # for interfaces another process holds exclusively.
            handle = _k32.CreateFileW(path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_RW,
                                      None, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, None)
            if handle is None or handle == INVALID_HANDLE:
                handle = _k32.CreateFileW(path, 0, FILE_SHARE_RW, None, OPEN_EXISTING,
                                          FILE_FLAG_SEQUENTIAL_SCAN, None)
            if handle is None or handle == INVALID_HANDLE:
                continue
            try:
                attrs = _Attributes()
                attrs.Size = C.sizeof(_Attributes)
                if not _hid.HidD_GetAttributes(C.c_void_p(handle), C.byref(attrs)):
                    continue
                caps = _Caps()
                prep = C.c_void_p()
                if _hid.HidD_GetPreparsedData(C.c_void_p(handle), C.byref(prep)):
                    _hid.HidP_GetCaps(prep, C.byref(caps))
                    _hid.HidD_FreePreparsedData(prep)
                found.append(HidInterface(
                    path, attrs.VendorID, attrs.ProductID, caps.Usage, caps.UsagePage,
                    caps.InputReportByteLength, caps.OutputReportByteLength,
                    caps.FeatureReportByteLength,
                    _read_string(handle, _hid.HidD_GetManufacturerString),
                    _read_string(handle, _hid.HidD_GetProductString)))
            finally:
                _k32.CloseHandle(C.c_void_p(handle))
    finally:
        _setupapi.SetupDiDestroyDeviceInfoList(C.c_void_p(hdev))
    return found


class HidHandle:
    """An open, writable handle to one HID interface."""

    def __init__(self, interface):
        self.interface = interface
        handle = _k32.CreateFileW(
            interface.path, GENERIC_READ | GENERIC_WRITE, FILE_SHARE_RW,
            None, OPEN_EXISTING, FILE_FLAG_SEQUENTIAL_SCAN, None)
        if handle is None or handle == INVALID_HANDLE:
            err = C.get_last_error()
            raise OSError(err, "cannot open %s for writing (error %d)" % (interface.dev_id, err))
        self._handle = handle

    def close(self):
        if self._handle is not None:
            _k32.CloseHandle(C.c_void_p(self._handle))
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _buffer(self, data, length):
        buf = (C.c_ubyte * length)()
        for i, value in enumerate(data[:length]):
            buf[i] = value & 0xFF
        return buf

    def set_feature(self, data, length):
        return bool(_hid.HidD_SetFeature(
            C.c_void_p(self._handle), self._buffer(data, length), length))

    def get_feature(self, report_id, length):
        buf = (C.c_ubyte * length)()
        buf[0] = report_id & 0xFF
        if _hid.HidD_GetFeature(C.c_void_p(self._handle), buf, length):
            return bytes(buf)
        return None

    def set_output_report(self, data, length):
        return bool(_hid.HidD_SetOutputReport(
            C.c_void_p(self._handle), self._buffer(data, length), length))

    def get_input_report(self, report_id, length):
        buf = (C.c_ubyte * length)()
        buf[0] = report_id & 0xFF
        if _hid.HidD_GetInputReport(C.c_void_p(self._handle), buf, length):
            return bytes(buf)
        return None

    def write(self, data, length):
        written = W.DWORD(0)
        buf = self._buffer(data, length)
        return bool(_k32.WriteFile(C.c_void_p(self._handle), buf, length,
                                   C.byref(written), None))
