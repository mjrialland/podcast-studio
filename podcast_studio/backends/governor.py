"""Unified memory and GPU telemetry / resource governor."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass
class SystemMemorySnapshot:
    ram_total_mb: int
    ram_available_mb: int
    ram_used_mb: int
    gtt_total_mb: int
    gtt_used_mb: int
    gtt_free_mb: int
    vram_total_mb: int
    vram_used_mb: int
    cpu_load_1m: float
    cpu_cores: int

    def to_dict(self) -> dict[str, int | float]:
        return {
            "ram_total_mb": self.ram_total_mb,
            "ram_available_mb": self.ram_available_mb,
            "ram_used_mb": self.ram_used_mb,
            "gtt_total_mb": self.gtt_total_mb,
            "gtt_used_mb": self.gtt_used_mb,
            "gtt_free_mb": self.gtt_free_mb,
            "vram_total_mb": self.vram_total_mb,
            "vram_used_mb": self.vram_used_mb,
            "cpu_load_1m": self.cpu_load_1m,
            "cpu_cores": self.cpu_cores,
        }


class ResourceGovernor:
    """Monitors unified system memory & AMD GTT before launching expensive models."""

    def __init__(self, min_free_ram_mb: int = 6144, min_free_gtt_mb: int = 4096) -> None:
        self.min_free_ram_mb = min_free_ram_mb
        self.min_free_gtt_mb = min_free_gtt_mb

    @staticmethod
    def _read_sysfs_mb(path: Path) -> int:
        try:
            return int(path.read_text().strip()) // (1024 * 1024)
        except Exception:
            return 0

    def snapshot(self) -> SystemMemorySnapshot:
        meminfo: dict[str, int] = {}
        try:
            for line in Path("/proc/meminfo").read_text().splitlines():
                if ":" in line:
                    k, v = line.split(":", 1)
                    parts = v.strip().split()
                    if parts:
                        meminfo[k] = int(parts[0]) // 1024  # kB -> MB
        except Exception:
            pass

        ram_total = meminfo.get("MemTotal", 0)
        ram_avail = meminfo.get("MemAvailable", 0)
        ram_used = max(0, ram_total - ram_avail)

        drm_base = Path("/sys/class/drm/card0/device")
        gtt_total = self._read_sysfs_mb(drm_base / "mem_info_gtt_total")
        gtt_used = self._read_sysfs_mb(drm_base / "mem_info_gtt_used")
        gtt_free = max(0, gtt_total - gtt_used)
        vram_total = self._read_sysfs_mb(drm_base / "mem_info_vram_total")
        vram_used = self._read_sysfs_mb(drm_base / "mem_info_vram_used")

        try:
            load_1m = round(os.getloadavg()[0], 2)
        except Exception:
            load_1m = 0.0

        return SystemMemorySnapshot(
            ram_total_mb=ram_total,
            ram_available_mb=ram_avail,
            ram_used_mb=ram_used,
            gtt_total_mb=gtt_total,
            gtt_used_mb=gtt_used,
            gtt_free_mb=gtt_free,
            vram_total_mb=vram_total,
            vram_used_mb=vram_used,
            cpu_load_1m=load_1m,
            cpu_cores=os.cpu_count() or 1,
        )

    def can_fit(self, estimated_mb: int) -> tuple[bool, str, SystemMemorySnapshot]:
        snap = self.snapshot()
        projected_ram_free = snap.ram_available_mb - estimated_mb
        if projected_ram_free < self.min_free_ram_mb:
            return (
                False,
                f"Insufficient free RAM: need {estimated_mb} MB + {self.min_free_ram_mb} MB reserve, "
                f"but only {snap.ram_available_mb} MB available.",
                snap,
            )
        if snap.gtt_total_mb > 0 and (snap.gtt_free_mb - estimated_mb) < self.min_free_gtt_mb:
            return (
                False,
                f"Insufficient free GPU GTT: need {estimated_mb} MB + {self.min_free_gtt_mb} MB reserve, "
                f"but only {snap.gtt_free_mb} MB free.",
                snap,
            )
        return True, "OK", snap
