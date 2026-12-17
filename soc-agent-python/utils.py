"""
backend/utils.py  (refactored)
Tiện ích dùng chung: queue, detector_updater, interface detection, loaders.

Thay đổi:
- get_default_interface(): cache kết quả module-level, không log lại mỗi lần gọi
- Log "Available network interfaces" chỉ 1 lần khi tìm interface lần đầu
- get_local_ip(): cache module-level
- Xóa logging.basicConfig (logging được cấu hình tập trung trong app.py)
- detector_updater: remove noisy DEBUG "Queue empty"
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
from logging.handlers import RotatingFileHandler
from queue import Empty, Queue
from typing import Optional

import joblib
import psutil

logger = logging.getLogger("DDoSDetector")

# ---------------------------------------------------------------------------
# Shared queue
# ---------------------------------------------------------------------------

detector_queue: Queue = Queue(maxsize=1000)

# ---------------------------------------------------------------------------
# Module-level cache cho interface + local_ip (computed once)
# ---------------------------------------------------------------------------
_cached_interface: Optional[str] = None
_cached_local_ip: Optional[str] = None

# Virtual/noise interface patterns
_VIRTUAL_PATTERNS = (
    "loopback", "vmware", "vmnet", "vethernet", "virtualbox", "vbox",
    "hyper-v", "hyperv", "docker", "npcap loopback", "teredo", "isatap",
    "bluetooth", "pseudo", "tunnel", "6to4", "vlan", "tap", "tun",
    "vnic", "dummy", "virbr", "lxc", "lxd", "wsl", "vpn", "zerotier",
)
_PHYSICAL_PREFIXES_LINUX = ("eth", "ens", "enp", "eno", "em", "wlan", "wlp", "bond", "br")
_PHYSICAL_PREFIXES_WIN   = ("ethernet", "local area connection", "wi-fi", "wireless")


def _is_virtual(name: str) -> bool:
    n = name.lower()
    return any(pat in n for pat in _VIRTUAL_PATTERNS)


def _interface_score(name: str) -> int:
    n = name.lower()
    if _is_virtual(n):
        return -100
    score = 0
    prefixes = _PHYSICAL_PREFIXES_WIN if sys.platform == "win32" else _PHYSICAL_PREFIXES_LINUX
    for prefix in prefixes:
        if n.startswith(prefix):
            score += 10
            break
    return score


def get_default_interface() -> str:
    """
    Detect the best network interface — computed ONCE and cached.
    Logs only on first call; subsequent calls return cached value silently.
    """
    global _cached_interface
    if _cached_interface is not None:
        return _cached_interface

    is_win = sys.platform == "win32"
    fallback = "Ethernet" if is_win else "eth0"
    interfaces = psutil.net_if_addrs()

    # Only log interface list on first detection
    logger.info(f"Detecting network interface (one-time). Available: {list(interfaces.keys())}")

    # Priority 1: interface used by OS default gateway
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]

        for iface_name, addrs in interfaces.items():
            for addr in addrs:
                if addr.family == socket.AF_INET and addr.address == local_ip:
                    logger.info(f"Selected interface (gateway match): {iface_name} ({local_ip})")
                    _cached_interface = iface_name
                    _cached_local_ip = local_ip
                    return _cached_interface
    except Exception as e:
        logger.debug(f"Gateway detection failed: {e}")

    # Priority 2: score-based selection
    candidates = []
    for iface_name, addrs in interfaces.items():
        for addr in addrs:
            if addr.family == socket.AF_INET and not addr.address.startswith("127."):
                score = _interface_score(iface_name)
                candidates.append((score, iface_name, addr.address))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        best_score, best_name, best_ip = candidates[0]
        logger.info(f"Selected interface (score={best_score}): {best_name} ({best_ip})")
        _cached_interface = best_name
        return _cached_interface

    # Priority 3: fallback
    logger.warning(f"No suitable interface found, using fallback: '{fallback}'")
    _cached_interface = fallback
    return _cached_interface


def get_local_ip() -> str:
    """Return the primary outgoing IPv4 of this machine. Cached after first call."""
    global _cached_local_ip
    if _cached_local_ip is not None:
        return _cached_local_ip
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            s.connect(("8.8.8.8", 80))
            _cached_local_ip = s.getsockname()[0]
            return _cached_local_ip
    except Exception:
        return "127.0.0.1"


# ---------------------------------------------------------------------------
# Detector updater thread
# ---------------------------------------------------------------------------

def detector_updater(queue: Queue, detector) -> None:
    """Thread: lấy flow từ queue và cập nhật detector (dashboard data)."""
    while detector.running:
        try:
            features, is_attack, priority = queue.get(timeout=0.1)
            if not isinstance(features, dict):
                logger.error(f"Invalid feature format in queue: {type(features)}")
                continue
            detector.add_sample(features, is_attack)
            queue.task_done()
        except Empty:
            continue   # bình thường, không log
        except Exception as e:
            logger.error(f"Error in detector_updater: {e}", exc_info=True)


# ---------------------------------------------------------------------------
# Signal handler (legacy — replaced by graceful_shutdown in app.py)
# ---------------------------------------------------------------------------

def signal_handler(sig, frame) -> None:
    logger.info(f"Signal {sig} received — shutting down...")
    sys.exit(0)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DDoS Detection Server")
    parser.add_argument("-i", "--interface", default=get_default_interface(),
                        help="Network interface for packet capture")
    parser.add_argument("-w", "--window", type=float, default=3.0,
                        help="Flow aggregation window size (seconds)")
    parser.add_argument("-r", "--retention", type=int, default=10,
                        help="Data retention period (minutes)")
    parser.add_argument("-u", "--update", type=int, default=1,
                        help="Dashboard update interval (seconds)")
    parser.add_argument("-m", "--model",   default="backend/models/aggregated_model.pt")
    parser.add_argument("-s", "--scaler",  default="backend/models/scaler_server.pkl")
    parser.add_argument("-e", "--encoder", default="backend/models/label_encoder_server.pkl")
    parser.add_argument("-p", "--port", type=int, default=5000)
    parser.add_argument("-d", "--debug", action="store_true")
    args = parser.parse_args()
    if args.debug:
        logging.getLogger("DDoSDetector").setLevel(logging.DEBUG)
    return args


# ---------------------------------------------------------------------------
# Model loaders
# ---------------------------------------------------------------------------

def load_scaler(scaler_path: str):
    try:
        if not os.path.exists(scaler_path):
            logger.error(f"Scaler file not found: {scaler_path}")
            return None
        scaler = joblib.load(scaler_path)
        logger.info(f"Loaded scaler from {scaler_path}")
        return scaler
    except Exception as e:
        logger.error(f"Error loading scaler: {e}", exc_info=True)
        return None


def load_label_encoder(encoder_path: str):
    try:
        if not os.path.exists(encoder_path):
            logger.error(f"Label encoder file not found: {encoder_path}")
            return None
        encoder = joblib.load(encoder_path)
        logger.info(f"Loaded label encoder from {encoder_path}")
        return encoder
    except Exception as e:
        logger.error(f"Error loading label encoder: {e}", exc_info=True)
        return None