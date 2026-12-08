"""Read-only host measurements. CPU is measured between two actual samples."""

import ctypes
import os
import platform
import shutil
import threading
import time
from collections import deque
from datetime import UTC, datetime, timedelta
from pathlib import Path


def _windows_cpu():
    idle, kernel, user = (ctypes.c_ulonglong() for _ in range(3))
    kernel32 = ctypes.windll.kernel32
    if kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return kernel.value + user.value, idle.value
    return None


def _windows_memory():
    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("length", ctypes.c_uint32),
            ("load", ctypes.c_uint32),
            *[
                (key, ctypes.c_uint64)
                for key in (
                    "total",
                    "available",
                    "page",
                    "free_page",
                    "virtual",
                    "free_virtual",
                    "extended",
                )
            ],
        ]

    status = MemoryStatus()
    status.length = ctypes.sizeof(status)
    kernel32 = ctypes.windll.kernel32
    if kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        return status.total, status.available
    return None


def cpu_times():
    if os.name == "nt":
        return _windows_cpu()
    try:
        with Path("/proc/stat").open() as source:
            values = [int(v) for v in source.readline().split()[1:9]]
        if len(values) >= 5:
            return sum(values), values[3] + values[4]
    except (OSError, ValueError):
        pass
    return None


def memory_bytes():
    if os.name == "nt":
        return _windows_memory()
    try:
        fields = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines())
        return tuple(int(fields[key].split()[0]) * 1024 for key in ("MemTotal", "MemAvailable"))
    except (OSError, ValueError, KeyError, IndexError):
        return None


class HostMonitor:
    def __init__(self, directory):
        self.directory = directory
        self.lock = threading.Lock()
        self.previous = None
        self.last = float("-inf")
        self.history: deque[dict] = deque(maxlen=301)
        self.machine = platform.system() or "Equipo local"
        try:
            self.machine = (
                Path("/proc/device-tree/model").read_bytes().rstrip(b"\0").decode() or self.machine
            )
        except (OSError, UnicodeError):
            pass

    def snapshot(self):
        with self.lock:
            tick = time.monotonic()
            if self.history and tick - self.last < 2:
                return self.history[-1].copy()
            cpu = None
            current = cpu_times()
            if self.previous and current and tick - self.last <= 20:
                total = current[0] - self.previous[0]
                idle = current[1] - self.previous[1]
                if 0 <= idle <= total and total:
                    cpu = round(100 * (total - idle) / total, 1)
            self.previous, self.last = current, tick
            memory = memory_bytes()
            temperature = None
            if "raspberry pi" in self.machine.lower():
                try:
                    temperature = round(
                        int(Path("/sys/class/thermal/thermal_zone0/temp").read_text()) / 1000, 1
                    )
                except (ValueError, OSError):
                    pass
            item = {
                "ts": time.time(),
                "cpu_percent": cpu,
                "temperature_c": temperature,
                "ram_total_mb": round(memory[0] / 1048576) if memory else None,
                "ram_used_mb": round((memory[0] - memory[1]) / 1048576) if memory else None,
            }
            self.history.append(item)
            return item.copy()

    def report(self):
        self.snapshot()
        with self.lock:
            history = [item.copy() for item in self.history if item["ts"] >= time.time() - 600]
        try:
            disk = shutil.disk_usage(self.directory)
            storage = {"free": disk.free, "total": disk.total}
        except OSError:
            storage = None
        return {"samples": history, "disk": storage}


def command_history(store, hours):
    start = datetime.now(UTC).replace(minute=0, second=0, microsecond=0) - timedelta(
        hours=hours - 1
    )
    buckets = [
        {"ts": int(start.timestamp()) + i * 3600, "applied": 0, "issues": 0, "other": 0}
        for i in range(hours)
    ]
    for row in store.rows(
        """SELECT CAST(strftime('%s',created_at) AS INTEGER)/3600 AS hour, state, COUNT(*) AS n
        FROM command WHERE created_at>=? GROUP BY hour,state""",
        (start.isoformat(),),
    ):
        if row["hour"] is None:
            continue
        index = row["hour"] - int(start.timestamp()) // 3600
        if 0 <= index < hours:
            outcome = (
                "applied"
                if row["state"] == "APPLIED"
                else "issues"
                if row["state"] in {"UNKNOWN", "FAILED", "PARTIAL", "UNAVAILABLE"}
                else "other"
            )
            buckets[index][outcome] += row["n"]
    return buckets
