"""Accelerators offered by Colab's session API, with rough burn rates.

Reference rates are only a starting point: published figures disagree by up to
2x and Google adjusts them. Once a single runtime of a type has been active,
the measured ``consumptionRateHourly`` from Colab replaces the reference value.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Accel:
    id: str  # what the app sends and shows
    label: str
    variant: str  # colab_cli Variant value: DEFAULT / GPU / TPU
    api: str  # colab_cli Accelerator value
    memory: str
    ref_rate: float  # compute units per hour, rough
    high_mem: bool  # offers a High-RAM machine shape
    note: str = ""


ACCELERATORS = [
    Accel("CPU", "CPU", "DEFAULT", "NONE", "", 0.1, True, "适合轻量处理和测试"),
    Accel("T4", "T4", "GPU", "T4", "16 GB", 1.2, True, "最容易分配，性价比高"),
    Accel("L4", "L4", "GPU", "L4", "24 GB", 2.0, False, "支持 bf16，适合中等模型"),
    Accel("A100", "A100", "GPU", "A100", "40/80 GB", 8.0, True, "大模型训练，常需排队"),
    Accel("G4", "G4 · RTX PRO 6000", "GPU", "G4", "96 GB", 10.0, False, "显存最大"),
    Accel("H100", "H100", "GPU", "H100", "80 GB", 15.0, False, "最快，消耗也最高"),
    Accel("V5E1", "TPU v5e-1", "TPU", "V5E1", "16 GB", 1.6, False, "JAX / TPU 程序"),
    Accel("V6E1", "TPU v6e-1", "TPU", "V6E1", "32 GB", 2.5, False, "JAX / TPU 程序"),
]
BY_ID = {a.id: a for a in ACCELERATORS}


def from_api(value: str | None) -> str:
    """Map an assignment's accelerator ('NONE', 'T4', 'V5E1', ...) to our id."""
    v = (value or "NONE").upper()
    return "CPU" if v == "NONE" else v


def label(accel_id: str) -> str:
    a = BY_ID.get(accel_id)
    return a.label if a else accel_id


def rate_key(accel_id: str, shape: str | None) -> str:
    return f"{accel_id}:HM" if shape == "HIGH_RAM" else accel_id


def rate_for(accel_id: str, shape: str | None, learned: dict) -> tuple[float, str]:
    """Best known burn rate for a runtime type and where it came from."""
    hit = learned.get(rate_key(accel_id, shape))
    if hit and float(hit.get("rate", 0)) > 0:
        return float(hit["rate"]), "measured"
    a = BY_ID.get(accel_id)
    base = a.ref_rate if a else 1.0
    if shape == "HIGH_RAM":
        base *= 1.1
    return round(base, 2), "reference"


def as_dicts() -> list[dict]:
    return [asdict(a) for a in ACCELERATORS]
