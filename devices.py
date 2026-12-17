"""OriginQ QCloud discovery and authentication (QC_API only)."""

import os
from typing import Optional

PROJECT_NAME = "qdna-id-originq"
INSTANCE_NAME = "originq_qcloud"
_service_cache = None
SIMULATORS = {"full_amplitude", "partial_amplitude", "single_amplitude", "noise"}


def api_key() -> str:
    """Also read Windows user/system variables saved after this process started."""
    value = os.environ.get("QC_API", "").strip()
    if not value and os.name == "nt":
        import winreg
        locations = (
            (winreg.HKEY_CURRENT_USER, r"Environment"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        )
        for hive, path in locations:
            try:
                with winreg.OpenKey(hive, path) as key:
                    value = str(winreg.QueryValueEx(key, "QC_API")[0]).strip()
                if value:
                    break
            except OSError:
                continue
    return value


def safe_error(exc: Exception) -> str:
    message = str(exc)
    key = api_key()
    return message.replace(key, "[REDACTED]") if key else message


def get_runtime_service():
    global _service_cache
    if _service_cache is None:
        key = api_key()
        if not key:
            raise RuntimeError("Missing QC_API environment variable.")
        from pyqpanda3.qcloud import QCloudService
        try:
            _service_cache = QCloudService(key)
        except Exception as exc:
            raise RuntimeError("QCloud initialization failed: " + safe_error(exc)) from None
    return _service_cache


def active_channel() -> str:
    return "originq_qcloud"


def list_real_devices() -> list[dict]:
    """Require real-chip metadata; never infer hardware from a backend name."""
    service = get_runtime_service()
    out = []
    for name, available in service.backends().items():
        if not available or name in SIMULATORS:
            continue
        try:
            chip = service.backend(name).chip_info()
        except RuntimeError as exc:
            if "only for real QPU" in str(exc):
                continue
            raise RuntimeError(f"Cannot inspect {name}: {safe_error(exc)}") from None
        if len(chip.available_qubits()) < 2:
            continue
        out.append({"name": name, "num_qubits": chip.qubits_num(),
                    "chip_id": chip.chip_id(), "queue": None,
                    "simulator": False, "operational": True})
    return sorted(out, key=lambda item: item["name"])


def pick_best_device(preferred: Optional[str] = None) -> str:
    preferred = preferred or os.environ.get("QDNA_BACKEND")
    names = [item["name"] for item in list_real_devices()]
    if preferred:
        if preferred not in names:
            raise RuntimeError(f"Real backend {preferred!r} unavailable. Available: {names}")
        return preferred
    if not names:
        raise RuntimeError("No available real OriginQ QPU with at least two qubits.")
    # Queue lengths are not exposed here. Select deterministically.
    return names[0]


def select_qubits(chip, requested=None) -> list[int]:
    """Use a stable connected physical pair for comparable device fingerprints."""
    available = set(chip.available_qubits())
    edges = sorted({tuple(sorted(map(int, edge))) for edge in chip.get_chip_topology()
                    if len(edge) == 2 and set(edge) <= available and edge[0] != edge[1]})
    if requested is None and os.environ.get("QDNA_QUBITS"):
        requested = [int(q.strip()) for q in os.environ["QDNA_QUBITS"].split(",")]
    if requested is not None:
        pair = list(requested)
        if len(pair) != 2 or tuple(sorted(pair)) not in edges:
            raise ValueError("QDNA_QUBITS/--qubits must name two available, connected physical qubits.")
        return pair
    if not edges:
        raise RuntimeError("No available connected two-qubit block on this chip.")
    return list(edges[0])


def diagnose_connection() -> dict:
    info = {"project_name": PROJECT_NAME, "token_provided": bool(api_key()),
            "channel_used": active_channel()}
    try:
        devs = list_real_devices()
        info.update(service_ok=True, devices_count_real=len(devs),
                    device_names_real=[d["name"] for d in devs])
    except Exception as exc:
        info.update(service_ok=False, service_error=safe_error(exc))
    return info
