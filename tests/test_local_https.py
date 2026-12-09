"""Exercise the actual local CA, renewal, and certificate verification."""
import importlib.util
import os
import socket
import ssl
import threading
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.x509.oid import ExtendedKeyUsageOID

SPEC = importlib.util.spec_from_file_location(
    "local_https", Path(__file__).resolve().parents[1] / "scripts" / "local_https.py"
)
tls = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(tls)
pytestmark = pytest.mark.skipif(os.name == "nt", reason="Local CA management targets Debian/Linux")


def test_persistent_ca_and_leaf_renewal(tmp_path):
    cert, key = tls.ensure(tmp_path, "192.168.1.50", "grupo05.local")
    ca = (tmp_path / "ca.crt").read_bytes()
    first = cert.read_bytes()
    first_key = key.read_bytes()
    assert x509.load_der_x509_certificate((tmp_path / "ca.cer").read_bytes()).public_bytes(
        serialization.Encoding.PEM
    ) == ca
    assert tls.ensure(tmp_path, "192.168.1.50", "grupo05.local") == (cert, key)
    assert cert.read_bytes() == first
    assert key.read_bytes() == first_key
    assert (tmp_path / "ca.key").stat().st_mode & 0o777 == 0o600
    assert key.stat().st_mode & 0o777 == 0o600
    assert tmp_path.stat().st_mode & 0o777 == 0o700
    assert "grupo05.local" in tls.allowed_hosts(cert, key, "192.168.1.50")

    # New DHCP address changes only the leaf, not the root or private key.
    tls.ensure(tmp_path, "192.168.1.51", "grupo05.local")
    assert (tmp_path / "ca.crt").read_bytes() == ca
    assert cert.read_bytes() != first
    assert key.read_bytes() == first_key
    tls.read_cert(cert).verify_directly_issued_by(tls.read_cert(tmp_path / "ca.crt"))
    with pytest.raises(ValueError, match="SAN"):
        tls.allowed_hosts(cert, key, "192.168.1.50")
    assert "192.168.1.51" in tls.allowed_hosts(cert, key, "192.168.1.51")

    # An expiring leaf is replaced, with the original CA preserved.
    root_key = tls.read_key(tmp_path / "ca.key")
    root = tls.read_cert(tmp_path / "ca.crt")
    old = (
        tls.certificate(tls.read_cert(cert).subject, root.subject, tls.read_key(key), 5)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(tls.sans("192.168.1.51", "grupo05.local")), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(root_key, hashes.SHA256())
    )
    cert.write_bytes(old.public_bytes(serialization.Encoding.PEM))
    tls.ensure(tmp_path, "192.168.1.51", "grupo05.local")
    assert tls.valid_for(tls.read_cert(cert), 30)
    assert (tmp_path / "ca.crt").read_bytes() == ca


def test_incomplete_ca_refuses_to_replace_trust(tmp_path):
    tls.ensure(tmp_path, "192.168.1.50", "grupo05.local")
    old = (tmp_path / "ca.crt").read_bytes()
    (tmp_path / "ca.key").unlink()
    with pytest.raises(ValueError, match="CA incompleta"):
        tls.ensure(tmp_path, "192.168.1.50", "grupo05.local")
    assert (tmp_path / "ca.crt").read_bytes() == old
    assert not (tmp_path / "ca.key").exists()


@pytest.mark.parametrize("host", ["0.0.0.0", "8.8.8.8", "169.254.1.1", "224.0.0.1"])
def test_disallowed_bind_addresses(host):
    with pytest.raises(ValueError):
        tls.local_address(host)


def test_real_tls_handshakes_reject_untrusted_and_wrong_host(tmp_path):
    cert, key = tls.ensure(tmp_path, "127.0.0.1", "grupo05.local")
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    trusted = ssl.create_default_context(cafile=str(tmp_path / "ca.crt"))
    untrusted = ssl.create_default_context()

    def connect(context, name):
        errors = []
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(5)
            addr = listener.getsockname()

            def serve():
                try:
                    raw, _ = listener.accept()
                    with raw, server.wrap_socket(raw, server_side=True) as channel:
                        channel.sendall(b"ok")
                except ssl.SSLError:
                    pass  # Expected when the client refuses the certificate.
                except Exception as exc:
                    errors.append(exc)

            thread = threading.Thread(target=serve)
            thread.start()
            try:
                with socket.create_connection(addr, timeout=5) as raw:
                    with context.wrap_socket(raw, server_hostname=name) as channel:
                        assert channel.recv(2) == b"ok"
            finally:
                thread.join(6)
                assert not thread.is_alive()
                assert not errors

    connect(trusted, "127.0.0.1")
    connect(trusted, "grupo05.local")
    with pytest.raises(ssl.SSLCertVerificationError):
        connect(untrusted, "grupo05.local")
    with pytest.raises(ssl.SSLCertVerificationError):
        connect(trusted, "otro.local")


def test_expired_leaf_rejected_before_launch(tmp_path):
    cert, key = tls.ensure(tmp_path, "127.0.0.1", "grupo05.local")
    root = tls.read_cert(tmp_path / "ca.crt")
    # Build an actually expired signed certificate using an earlier clock.
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    leaf = (
        x509.CertificateBuilder().subject_name(tls.read_cert(cert).subject)
        .issuer_name(root.subject).public_key(tls.read_key(key).public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=3)).not_valid_after(now - timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName(tls.sans("127.0.0.1", "grupo05.local")), critical=False)
        .sign(tls.read_key(tmp_path / "ca.key"), hashes.SHA256())
    )
    cert.write_bytes(leaf.public_bytes(serialization.Encoding.PEM))
    with pytest.raises(ValueError, match="caducado"):
        tls.allowed_hosts(cert, key, "127.0.0.1")
