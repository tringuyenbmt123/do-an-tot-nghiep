# ==============================================================================
# enroll_certs.py - Tự động đăng ký và nhận chứng chỉ mTLS riêng cho Agent
# - Tự sinh Private Key (agent.key) + CSR ngay tại máy Agent (key không rời máy)
# - Gửi CSR + agent_id + secret_key lên SOC Server (/api/v1/agents/enroll)
# - Nhận lại ca.crt và agent.crt riêng biệt cho Agent này
# ==============================================================================

import argparse
import json
import logging
import os
import platform
import socket
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


def _derive_enroll_url(server_url: str, override_url: Optional[str] = None) -> str:
    if override_url:
        return override_url
    env_url = os.getenv("SOC_ENROLL_URL", "").strip()
    if env_url:
        return env_url
    host = server_url.split(":")[0].strip() or "localhost"
    api_port = os.getenv("SOC_API_PORT", "8080").strip()
    scheme = os.getenv("SOC_API_SCHEME", "http").strip()
    return f"{scheme}://{host}:{api_port}/api/v1/agents/enroll"


def _generate_key_and_csr(agent_id: str):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    key_pem = key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    csr = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(x509.Name([
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC Platform"),
            x509.NameAttribute(NameOID.COMMON_NAME, agent_id),
        ]))
        .sign(key, hashes.SHA256())
    )
    csr_pem = csr.public_bytes(serialization.Encoding.PEM)
    return key_pem, csr_pem


def enroll_agent(
    server_url: str,
    agent_id: str,
    secret_key: str,
    ca_cert_path: str = "certs/ca.crt",
    client_cert_path: str = "certs/agent.crt",
    client_key_path: str = "certs/agent.key",
    enroll_url: Optional[str] = None,
    force: bool = False,
) -> bool:
    """
    Đảm bảo Agent có bộ chứng chỉ mTLS riêng.
    Nếu đã đủ file và force=False -> bỏ qua.
    """
    ca_p = Path(ca_cert_path)
    crt_p = Path(client_cert_path)
    key_p = Path(client_key_path)

    if not force and ca_p.exists() and crt_p.exists() and key_p.exists():
        return True

    url = _derive_enroll_url(server_url, enroll_url)
    hostname = socket.gethostname() or agent_id
    try:
        ip_addr = socket.gethostbyname(hostname)
    except Exception:
        ip_addr = "127.0.0.1"

    payload = {
        "agent_id": agent_id or hostname,
        "secret_key": secret_key,
        "hostname": hostname,
        "ip_address": ip_addr,
        "os_type": platform.system().lower(),
    }

    local_key_pem: Optional[bytes] = None
    try:
        local_key_pem, csr_pem = _generate_key_and_csr(payload["agent_id"])
        payload["csr_pem"] = csr_pem.decode("utf-8")
    except ImportError:
        logger.warning("[PKI] Chưa cài 'cryptography', yêu cầu Server cấp bundle key+cert.")

    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Enroll thất bại (HTTP {e.code}): {body}") from e
    except Exception as e:
        raise RuntimeError(f"Không thể kết nối tới {url}: {e}") from e

    ca_p.parent.mkdir(parents=True, exist_ok=True)
    crt_p.parent.mkdir(parents=True, exist_ok=True)
    key_p.parent.mkdir(parents=True, exist_ok=True)

    ca_p.write_text(data["ca_cert"], encoding="utf-8")
    crt_p.write_text(data["agent_cert"], encoding="utf-8")

    if local_key_pem is not None:
        key_p.write_bytes(local_key_pem)
    elif "agent_key" in data:
        key_p.write_text(data["agent_key"], encoding="utf-8")
    else:
        raise RuntimeError("Server không trả về agent_key dù không gửi CSR")

    if os.name != "nt":
        try:
            os.chmod(key_p, 0o600)
        except Exception:
            pass

    logger.info(
        "[PKI] Đã cấp phát chứng chỉ mTLS riêng cho Agent '%s' (fingerprint=%s...)",
        payload["agent_id"],
        str(data.get("fingerprint", ""))[:16],
    )
    return True


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(description="SOC Agent mTLS Certificate Enrollment")
    parser.add_argument("--config", default="config.json", help="Đường dẫn tới config.json")
    parser.add_argument("--enroll-url", default=None, help="Override URL /api/v1/agents/enroll")
    parser.add_argument("--force", action="store_true", help="Cấp lại cert mới ngay cả khi đã tồn tại")
    args = parser.parse_args()

    cfg_path = Path(args.config)
    if not cfg_path.exists():
        raise FileNotFoundError(f"Không tìm thấy {cfg_path}")

    cfg = json.loads(cfg_path.read_text(encoding="utf-8-sig"))
    agent_id = cfg.get("agent_id") or socket.gethostname()
    enroll_agent(
        server_url=cfg.get("server_url", "localhost:50051"),
        agent_id=agent_id,
        secret_key=cfg.get("agent_secret_key", "soc-agent-secret-token-2026"),
        ca_cert_path=cfg.get("ca_cert_path", "certs/ca.crt"),
        client_cert_path=cfg.get("client_cert_path", "certs/agent.crt"),
        client_key_path=cfg.get("client_key_path", "certs/agent.key"),
        enroll_url=args.enroll_url,
        force=args.force,
    )


if __name__ == "__main__":
    main()

