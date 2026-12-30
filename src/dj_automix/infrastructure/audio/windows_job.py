"""Job Object de Windows para terminar procesos hijos al cerrar el proceso padre."""
from __future__ import annotations

import ctypes
import os
from typing import Any, Final

_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION: Final = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE: Final = 0x00002000
_PROCESS_TERMINATE: Final = 0x0001
_PROCESS_SET_QUOTA: Final = 0x0100


class KillOnCloseJob:
    """Agrupa hijos de un proceso en un Job Object con kill-on-close."""

    def __init__(self) -> None:
        self._handle = _create_job_handle() if os.name == "nt" else None

    def assign(self, process_id: int) -> None:
        if self._handle is None:
            return
        _assign_to_job(self._handle, process_id)

    def close(self) -> None:
        if self._handle is None:
            return
        handle, self._handle = self._handle, None
        _close_job_handle(handle)


def _create_job_handle() -> int:
    import ctypes.wintypes as wintypes

    kernel32 = _kernel32()
    kernel32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        wintypes.INT,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    kernel32.SetInformationJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    handle = kernel32.CreateJobObjectW(None, None)
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())

    information = _extended_limit_information(wintypes)
    information.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    configured = kernel32.SetInformationJobObject(
        handle,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
        ctypes.byref(information),
        ctypes.sizeof(information),
    )
    if not configured:
        error = ctypes.get_last_error()
        kernel32.CloseHandle(handle)
        raise ctypes.WinError(error)
    return int(handle)


def _extended_limit_information(wintypes: Any) -> Any:
    class BasicLimitInformation(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_longlong),
            ("PerJobUserTimeLimit", ctypes.c_longlong),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class IoCounters(ctypes.Structure):
        _fields_ = (
            ("ReadOperationCount", ctypes.c_ulonglong),
            ("WriteOperationCount", ctypes.c_ulonglong),
            ("OtherOperationCount", ctypes.c_ulonglong),
            ("ReadTransferCount", ctypes.c_ulonglong),
            ("WriteTransferCount", ctypes.c_ulonglong),
            ("OtherTransferCount", ctypes.c_ulonglong),
        )

    class ExtendedLimitInformation(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", BasicLimitInformation),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    return ExtendedLimitInformation()


def _assign_to_job(job_handle: int, process_id: int) -> None:
    import ctypes.wintypes as wintypes

    kernel32 = _kernel32()
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL

    process_handle = kernel32.OpenProcess(
        _PROCESS_TERMINATE | _PROCESS_SET_QUOTA,
        False,
        process_id,
    )
    if not process_handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        assigned = kernel32.AssignProcessToJobObject(job_handle, process_handle)
        if not assigned:
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        kernel32.CloseHandle(process_handle)


def _close_job_handle(job_handle: int) -> None:
    import ctypes.wintypes as wintypes

    kernel32 = _kernel32()
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.CloseHandle.restype = wintypes.BOOL
    if not kernel32.CloseHandle(job_handle):
        raise ctypes.WinError(ctypes.get_last_error())


def _kernel32() -> Any:
    return ctypes.WinDLL("kernel32", use_last_error=True)
