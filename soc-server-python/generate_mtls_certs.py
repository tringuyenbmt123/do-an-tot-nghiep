"""
Script tạo bộ chứng chỉ mTLS (CA, Server, Agent) phục vụ demo & triển khai SOC/EDR Python.
Chạy bằng venv của soc-server-python:
    venv\\Scripts\\python.exe generate_mtls_certs.py
Tùy chọn thêm IP/DNS cho server cert (ví dụ khi agent chạy ở máy khác):
    venv\\Scripts\\python.exe generate_mtls_certs.py --ip 192.168.1.28 --dns soc-server
"""

import argparse
import ipaddress
import os
import shutil
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def _generate_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _save_pem(path: str, data: bytes):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(data)


def generate_mtls_pki(
    server_certs_dir: str,
    agent_certs_dir: str,
    extra_ips: list[str],
    extra_dns: list[str],
    agent_cn: str = "endpoint-win11-01",
    days: int = 365,
):
    now = datetime.now(timezone.utc)

    # 1. Root CA
    ca_key = _generate_key()
    ca_name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "VN"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC-EDR"),
        x509.NameAttribute(NameOID.COMMON_NAME, "SOC-Root-CA"),
    ])
    ca_cert = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days * 3))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=False,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # 2. Server Certificate (có SAN đầy đủ để gRPC / BoringSSL verify hợp lệ)
    server_key = _generate_key()
    server_name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "VN"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC-EDR"),
        x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
    ])

    san_entries: list[x509.GeneralName] = [
        x509.DNSName("localhost"),
        x509.DNSName("soc-server"),
        x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
        x509.IPAddress(ipaddress.ip_address("::1")),
    ]
    for dns in extra_dns:
        if dns and dns not in ("localhost", "soc-server"):
            san_entries.append(x509.DNSName(dns))
    for ip_str in extra_ips:
        if ip_str and ip_str not in ("127.0.0.1", "::1"):
            san_entries.append(x509.IPAddress(ipaddress.ip_address(ip_str)))

    server_cert = (
        x509.CertificateBuilder()
        .subject_name(server_name)
        .issuer_name(ca_name)
        .public_key(server_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(san_entries), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # 3. Agent Client Certificate (EKU = clientAuth)
    agent_key = _generate_key()
    agent_name = x509.Name([
        x509.NameAttribute(NameOID.COUNTRY_NAME, "VN"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SOC-EDR-Agent"),
        x509.NameAttribute(NameOID.COMMON_NAME, agent_cn),
    ])
    agent_cert = (
        x509.CertificateBuilder()
        .subject_name(agent_name)
        .issuer_name(ca_name)
        .public_key(agent_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                key_encipherment=True,
                content_commitment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=False,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]),
            critical=False,
        )
        .sign(ca_key, hashes.SHA256())
    )

    # Serialize PEM
    ca_cert_pem = ca_cert.public_bytes(serialization.Encoding.PEM)
    ca_key_pem = ca_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    server_cert_pem = server_cert.public_bytes(serialization.Encoding.PEM)
    server_key_pem = server_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )
    agent_cert_pem = agent_cert.public_bytes(serialization.Encoding.PEM)
    agent_key_pem = agent_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.TraditionalOpenSSL,
        serialization.NoEncryption(),
    )

    # Lưu vào soc-server-python/certs
    _save_pem(os.path.join(server_certs_dir, "ca.crt"), ca_cert_pem)
    _save_pem(os.path.join(server_certs_dir, "ca.key"), ca_key_pem)
    _save_pem(os.path.join(server_certs_dir, "server.crt"), server_cert_pem)
    _save_pem(os.path.join(server_certs_dir, "server.key"), server_key_pem)

    # Lưu vào soc-agent-python/certs (chỉ cần ca.crt, agent.crt, agent.key)
    _save_pem(os.path.join(agent_certs_dir, "ca.crt"), ca_cert_pem)
    _save_pem(os.path.join(agent_certs_dir, "agent.crt"), agent_cert_pem)
    _save_pem(os.path.join(agent_certs_dir, "agent.key"), agent_key_pem)

    agent_fp = agent_cert.fingerprint(hashes.SHA256()).hex()
    print(f"[OK] Đã tạo bộ cert mTLS:")
    print(f"  - Server certs : {os.path.abspath(server_certs_dir)}")
    print(f"  - Agent certs  : {os.path.abspath(agent_certs_dir)}")
    print(f"  - Server SANs  : {[str(x.value) for x in san_entries]}")
    print(f"  - Agent CN     : {agent_cn}")
    print(f"  - Agent SHA256 : {agent_fp}")


if __name__ == "__main__":
    base_dir = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Generate mTLS certs for SOC Python Server & Agent")
    parser.add_argument("--ip", action="append", default=[], help="Extra Server IP for SAN (repeatable)")
    parser.add_argument("--dns", action="append", default=[], help="Extra Server DNS for SAN (repeatable)")
    parser.add_argument("--agent-cn", default="endpoint-win11-01", help="Common Name for Agent cert")
    args = parser.parse_args()

    generate_mtls_pki(
        server_certs_dir=os.path.join(base_dir, "certs"),
        agent_certs_dir=os.path.normpath(os.path.join(base_dir, "..", "soc-agent-python", "certs")),
        extra_ips=args.ip,
        extra_dns=args.dns,
        agent_cn=args.agent_cn,
    )
