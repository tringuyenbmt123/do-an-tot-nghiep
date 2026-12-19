# ==============================================================================
# app/services/cert_service.py - Automated PKI / mTLS Certificate Service
# Tự động sinh Root CA, Server Certificate (kèm SAN động) khi khởi động lần đầu
# và cấp phát chứng chỉ riêng cho từng Agent (hỗ trợ CSR hoặc bundle).
# ==============================================================================

import datetime
import ipaddress
import logging
import os
import socket
from pathlib import Path
from typing import List, Optional, Tuple

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

logger = logging.getLogger(__name__)


def _generate_rsa_key(key_size: int = 2048) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=key_size)


def _discover_server_sans() -> List[x509.GeneralName]:
    """Thu thập toàn bộ DNS và IP của máy chủ để đưa vào SAN của server.crt."""
    dns_names = {"localhost", "soc-server"}
    ip_addrs = {"127.0.0.1"}

    try:
        hostname = socket.gethostname()
        if hostname:
            dns_names.add(hostname)
            for info in socket.getaddrinfo(hostname, None, family=socket.AF_INET):
                ip = info[4][0]
                if ip:
                    ip_addrs.add(ip)
    except Exception:
        pass

    # Thử kết nối UDP giả để lấy IP outbound chính (không gửi gói tin)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            local_ip = s.getsockname()[0]
            if local_ip:
                ip_addrs.add(local_ip)
    except Exception:
        pass

    # Cho phép bổ sung SAN qua biến môi trường GRPC_TLS_SANS (vd: "192.168.1.194,soc.example.com")
    extra_sans = os.getenv("GRPC_TLS_SANS", "")
    for item in [x.strip() for x in extra_sans.split(",") if x.strip()]:
        try:
            ipaddress.ip_address(item)
            ip_addrs.add(item)
        except ValueError:
            dns_names.add(item)

    sans: List[x509.GeneralName] = [x509.DNSName(d) for d in sorted(dns_names)]
    for ip in sorted(ip_addrs):
        try:
            sans.append(x509.IPAddress(ipaddress.ip_address(ip)))
        except ValueError:
            pass
    return sans


def _create_ca(ca_cert_path: Path, ca_key_path: Path) -> Tuple[x509.Certificate, rsa.RSAPrivateKey]:
    """Sinh Root CA nội bộ duy nhất cho instance SOC Server hiện tại."""
    ca_key = _generate_rsa_key(2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC Platform"),
        x509.NameAttribute(NameOID.COMMON_NAME, "SOC-Internal-CA"),
    ])

    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=3650))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_cert_sign=True,
                crl_sign=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    ca_cert_path.parent.mkdir(parents=True, exist_ok=True)
    ca_key_path.write_bytes(
        ca_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    ca_cert_path.write_bytes(ca_cert.public_bytes(serialization.Encoding.PEM))
    logger.info(f"[PKI] Đã tự động sinh Root CA mới tại '{ca_cert_path}'")
    return ca_cert, ca_key


def _create_server_cert(
    ca_cert: x509.Certificate,
    ca_key: rsa.RSAPrivateKey,
    server_cert_path: Path,
    server_key_path: Path,
) -> None:
    """Sinh Server Certificate (kèm SAN động) được ký bởi CA của Server."""
    srv_key = _generate_rsa_key(2048)
    now = datetime.datetime.now(datetime.timezone.utc)
    sans = _discover_server_sans()

    subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC Platform"),
        x509.NameAttribute(NameOID.COMMON_NAME, "soc-server"),
    ])

    srv_cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(srv_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=1095))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    server_cert_path.parent.mkdir(parents=True, exist_ok=True)
    server_key_path.write_bytes(
        srv_key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    server_cert_path.write_bytes(srv_cert.public_bytes(serialization.Encoding.PEM))
    logger.info(f"[PKI] Đã tự động sinh Server Cert mới tại '{server_cert_path}'")


def _load_ca(ca_cert_path: Path, ca_key_path: Path) -> Tuple[x509.Certificate, rsa.RSAPrivateKey]:
    ca_cert = x509.load_pem_x509_certificate(ca_cert_path.read_bytes())
    ca_key = serialization.load_pem_private_key(ca_key_path.read_bytes(), password=None)
    return ca_cert, ca_key  # type: ignore[return-value]


def ensure_server_certs(
    ca_cert_path: str = "certs/ca.crt",
    server_cert_path: str = "certs/server.crt",
    server_key_path: str = "certs/server.key",
    ca_key_path: Optional[str] = None,
) -> Tuple[Path, Path]:
    """
    Đảm bảo CA và Server Cert tồn tại.
    Nếu chưa có (ví dụ người dùng mới clone repo và chạy lần đầu), tự động sinh mới.
    Trả về (ca_cert_path, ca_key_path).
    """
    ca_crt = Path(ca_cert_path)
    ca_key = Path(ca_key_path) if ca_key_path else ca_crt.with_suffix(".key")
    srv_crt = Path(server_cert_path)
    srv_key = Path(server_key_path)

    ca_created = False
    if not ca_crt.exists() or not ca_key.exists():
        ca_cert_obj, ca_key_obj = _create_ca(ca_crt, ca_key)
        ca_created = True
    else:
        ca_cert_obj, ca_key_obj = _load_ca(ca_crt, ca_key)

    if ca_created or not srv_crt.exists() or not srv_key.exists():
        _create_server_cert(ca_cert_obj, ca_key_obj, srv_crt, srv_key)

    return ca_crt, ca_key


def _sign_agent_public_key(
    public_key,
    agent_id: str,
    ca_cert: x509.Certificate,
    ca_key: rsa.RSAPrivateKey,
    valid_days: int = 365,
) -> Tuple[bytes, str]:
    """Ký public key thành X.509 Client Cert riêng cho agent_id."""
    now = datetime.datetime.now(datetime.timezone.utc)
    subject = x509.Name([
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC Platform"),
        x509.NameAttribute(NameOID.COMMON_NAME, agent_id),
    ])

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_cert.subject)
        .public_key(public_key)
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(days=valid_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    fingerprint = cert.fingerprint(hashes.SHA256()).hex()
    return cert_pem, fingerprint


def issue_agent_cert_from_csr(
    csr_pem: bytes,
    agent_id: str,
    ca_cert_path: str = "certs/ca.crt",
    ca_key_path: Optional[str] = None,
) -> Tuple[bytes, bytes, str]:
    """
    Ký chứng chỉ mTLS riêng cho Agent từ CSR do Agent tự sinh.
    Private key không bao giờ rời khỏi máy Agent.
    Trả về: (ca_cert_pem, agent_cert_pem, sha256_fingerprint)
    """
    ca_crt, ca_key = ensure_server_certs(ca_cert_path=ca_cert_path, ca_key_path=ca_key_path)
    ca_cert_obj, ca_key_obj = _load_ca(ca_crt, ca_key)

    csr = x509.load_pem_x509_csr(csr_pem)
    if not csr.is_signature_valid:
        raise ValueError("Chữ ký CSR không hợp lệ")

    agent_cert_pem, fingerprint = _sign_agent_public_key(
        public_key=csr.public_key(),
        agent_id=agent_id,
        ca_cert=ca_cert_obj,
        ca_key=ca_key_obj,
    )
    logger.info(f"[PKI] Đã ký cert từ CSR cho Agent '{agent_id}' (fingerprint={fingerprint[:16]}...)")
    return ca_crt.read_bytes(), agent_cert_pem, fingerprint


def issue_agent_cert_bundle(
    agent_id: str,
    ca_cert_path: str = "certs/ca.crt",
    ca_key_path: Optional[str] = None,
) -> Tuple[bytes, bytes, bytes, str]:
    """
    Sinh cặp key + cert riêng cho Agent trên Server (dùng cho script cài đặt khi chưa có CSR).
    Trả về: (ca_cert_pem, agent_cert_pem, agent_key_pem, sha256_fingerprint)
    """
    ca_crt, ca_key = ensure_server_certs(ca_cert_path=ca_cert_path, ca_key_path=ca_key_path)
    ca_cert_obj, ca_key_obj = _load_ca(ca_crt, ca_key)

    agent_key = _generate_rsa_key(2048)
    agent_key_pem = agent_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
    agent_cert_pem, fingerprint = _sign_agent_public_key(
        public_key=agent_key.public_key(),
        agent_id=agent_id,
        ca_cert=ca_cert_obj,
        ca_key=ca_key_obj,
    )
    logger.info(f"[PKI] Đã cấp phát bộ cert riêng cho Agent '{agent_id}' (fingerprint={fingerprint[:16]}...)")
    return ca_crt.read_bytes(), agent_cert_pem, agent_key_pem, fingerprint

