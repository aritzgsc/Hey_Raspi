"""Local-only TLS for HEY RASPI. No network downloads or global trust changes."""
import argparse
import contextlib
import ipaddress
import os
import re
import socket
import ssl
import stat
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DIR = ROOT / ".local/https"
LAN = tuple(ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def local_address(value):
    ip = ipaddress.IPv4Address(value)
    if not (ip.is_loopback or any(ip in net for net in LAN)):
        raise ValueError("Usa una IPv4 privada RFC1918 o loopback, nunca una IP pública.")
    return ip


def lan_host():
    configured = os.getenv("HEYRASPI_LAN_IP", "").strip()
    if configured:
        return str(local_address(configured))
    values = subprocess.check_output(["hostname", "-I"], text=True).split()
    ips = set()
    for value in values:
        with contextlib.suppress(ValueError):
            ip = local_address(value)
            if not ip.is_loopback:
                ips.add(str(ip))
    if len(ips) != 1:
        raise ValueError("No hay una única IPv4 LAN: indica --host IP_PRIVADA (o HEYRASPI_LAN_IP).")
    return ips.pop()


def local_name():
    label = socket.gethostname().split(".")[0].lower()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label):
        raise ValueError("Hostname no válido para mDNS.")
    return label + ".local"


def sans(host, name=None):
    ip = local_address("127.0.0.1" if host == "localhost" else host)
    dns = name or local_name()
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.local", dns):
        raise ValueError("El nombre local debe tener la forma equipo.local.")
    return [
        x509.IPAddress(ip),
        x509.IPAddress(ipaddress.IPv4Address("127.0.0.1")),
        x509.DNSName("localhost"),
        x509.DNSName(dns),
    ]


def private_dir(directory):
    if directory.is_symlink():
        raise ValueError("No se admite un directorio TLS simbólico.")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.name != "nt":
        directory.chmod(0o700)
    for name in ("ca.key", "ca.crt", "ca.cer", "server.key", "server.crt", ".lock"):
        path = directory / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError("Ruta TLS no válida: " + name)
        if path.exists() and name.endswith(".key") and os.name != "nt":
            path.chmod(0o600)


def atomic(path, content, mode=0o600):
    fd, temporary = tempfile.mkstemp(prefix=".tls-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as target:
            target.write(content)
            target.flush()
            os.fsync(target.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def new_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=3072)


def key_bytes(key):
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())


def read_key(path):
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def read_cert(path):
    return x509.load_pem_x509_certificate(path.read_bytes())


def same_key(cert, key):
    fmt = (serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return cert.public_key().public_bytes(*fmt) == key.public_key().public_bytes(*fmt)


def valid_for(cert, days=0):
    now = datetime.now(timezone.utc)
    return cert.not_valid_before_utc <= now and cert.not_valid_after_utc > now + timedelta(days=days)


def certificate(subject, issuer, key, days):
    now = datetime.now(timezone.utc)
    return (
        x509.CertificateBuilder()
        .subject_name(subject).issuer_name(issuer).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=days))
    )


def ca_pair(directory):
    key_path, cert_path = directory / "ca.key", directory / "ca.crt"
    if key_path.exists() != cert_path.exists():
        raise ValueError("CA incompleta. Recupera ca.key y ca.crt de la copia segura; no se regenera.")
    if not key_path.exists():
        if any((directory / n).exists() for n in ("server.key", "server.crt", "ca.cer")):
            raise ValueError("Hay restos de una CA previa. No se sustituirá automáticamente.")
        key = new_key()
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HEY RASPI Local Root")])
        cert = (
            certificate(name, name, key, 3650)
            .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
            .add_extension(x509.KeyUsage(False, False, False, False, False, True, True, None, None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256())
        )
        atomic(key_path, key_bytes(key))
        atomic(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    key, cert = read_key(key_path), read_cert(cert_path)
    if not same_key(cert, key) or not valid_for(cert, 181):
        raise ValueError("CA no válida, próxima a caducar o clave no coincidente. Revisión manual requerida.")
    if not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca:
        raise ValueError("El certificado raíz no es una CA.")
    cert.verify_directly_issued_by(cert)
    der = cert.public_bytes(serialization.Encoding.DER)
    public = directory / "ca.cer"
    if not public.exists() or public.read_bytes() != der:
        atomic(public, der, 0o644)
    return key, cert


def leaf_valid(cert, key, ca, names, days):
    try:
        cert.verify_directly_issued_by(ca)
        actual = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        usages = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        return (
            same_key(cert, key) and valid_for(cert, days)
            and set(actual) == set(names) and ExtendedKeyUsageOID.SERVER_AUTH in usages
            and not cert.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        )
    except Exception:
        return False


def ensure(directory, host, name=None):
    """Reuse the CA and leaf key; renew the leaf on SAN changes or within 30 days."""
    import fcntl

    directory = Path(directory)
    names = list(dict.fromkeys(sans(host, name)))
    private_dir(directory)
    with (directory / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        ca_key, ca = ca_pair(directory)
        key_path, cert_path = directory / "server.key", directory / "server.crt"
        if cert_path.exists() and not key_path.exists():
            raise ValueError("Falta server.key. Recupera la clave de la copia segura.")
        if not key_path.exists():
            atomic(key_path, key_bytes(new_key()))
        key = read_key(key_path)
        if cert_path.exists():
            # A corrupted certificate is not silently discarded.
            old = read_cert(cert_path)
            if leaf_valid(old, key, ca, names, 30):
                return cert_path, key_path
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name or local_name())])
        leaf = (
            certificate(subject, ca.subject, key, 180)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.SubjectAlternativeName(names), critical=False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.KeyUsage(True, False, True, False, False, False, False, None, None), critical=True)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256())
        )
        atomic(cert_path, leaf.public_bytes(serialization.Encoding.PEM))
        return cert_path, key_path


def allowed_hosts(cert_path, key_path, host):
    """Validate the configured TLS pair before starting the core, return exact SAN hosts."""
    key_path = Path(key_path)
    if os.name != "nt" and stat.S_IMODE(key_path.stat().st_mode) & 0o077:
        raise ValueError("La clave TLS debe tener permisos 600.")
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(str(cert_path), str(key_path))
    cert = read_cert(Path(cert_path))
    if not valid_for(cert):
        raise ValueError("El certificado TLS está caducado o aún no es válido.")
    names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    hosts = [str(n.value) for n in names if isinstance(n, (x509.IPAddress, x509.DNSName)) and "*" not in str(n.value)]
    if host not in hosts:
        raise ValueError("El certificado no incluye --host en sus SAN.")
    return hosts


def report(directory, host, port):
    ca = read_cert(directory / "ca.crt")
    leaf = read_cert(directory / "server.crt")
    leaf.verify_directly_issued_by(ca)
    hosts = allowed_hosts(directory / "server.crt", directory / "server.key", host)
    if not valid_for(ca):
        raise ValueError("CA caducada o aún no válida.")
    print(f"URL: https://{host}:{port}")
    print("SAN:", ", ".join(hosts))
    print("Certificado servidor válido hasta:", leaf.not_valid_after_utc.isoformat())
    print("CA válida hasta:", ca.not_valid_after_utc.isoformat())
    print("CA SHA-256:", ca.fingerprint(hashes.SHA256()).hex(":").upper())
    print("Copia SOLO este certificado público a los clientes:", directory / "ca.cer")
    print("No copies ca.key ni server.key. No aceptes avisos TLS.")
    print("Para renovar: detén Raspi y vuelve a arrancar; la CA no cambia.")
    if leaf.not_valid_after_utc <= datetime.now(timezone.utc) + timedelta(days=30):
        print("AVISO: el certificado servidor vence en menos de 30 días.")
    if os.name != "nt":
        print("Nombre mDNS (si Avahi y la red lo resuelven):", local_name())
        try:
            service = subprocess.run(["systemctl", "is-active", "avahi-daemon"], capture_output=True, text=True, timeout=3, check=False)
            print("Avahi:", service.stdout.strip() or "sin comprobar")
        except (OSError, subprocess.SubprocessError):
            pass
    print("Diagnóstico con Raspi arrancado:")
    print(f"  curl --cacert '{directory / 'ca.crt'}' https://{host}:{port}/api/v1/setup")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["prepare", "check", "diagnose"], nargs="?", default="prepare")
    parser.add_argument("--host")
    parser.add_argument("--port", type=int, default=8765, choices=[8765, 8766])
    args = parser.parse_args()
    try:
        host = args.host or lan_host()
        local_address("127.0.0.1" if host == "localhost" else host)
        if args.command == "prepare":
            ensure(DEFAULT_DIR, host)
        report(DEFAULT_DIR, host, args.port)
        if args.command == "diagnose":
            context = ssl.create_default_context(cafile=str(DEFAULT_DIR / "ca.crt"))
            with socket.create_connection((host, args.port), timeout=5) as raw:
                with context.wrap_socket(raw, server_hostname=host) as tls:
                    print("TLS verificado:", tls.version())
    except (OSError, ValueError, subprocess.SubprocessError, x509.ExtensionNotFound, InvalidSignature) as exc:
        parser.exit(1, f"HTTPS: {exc}\n")


if __name__ == "__main__":
    main()
