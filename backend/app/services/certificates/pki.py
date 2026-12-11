"""Strict private-PKI policy. Keys stay at their owner; only public CSR/chain travel."""

import hashlib
import ipaddress
import re
from datetime import datetime, timedelta, timezone

from cryptography import x509
from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, ExtensionOID, NameOID


class CertificateError(ValueError):
    pass


def require(ok, message="certificate policy rejected"):
    if not ok:
        raise CertificateError(message)


def utcnow():
    return datetime.now(timezone.utc)


def fingerprint(cert):
    return cert.fingerprint(hashes.SHA256()).hex()


def spki(key):
    return key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def certs(pem):
    try:
        require(isinstance(pem, str) and 0 < len(pem.encode()) <= 65536)
        require(
            re.fullmatch(
                r"(?:\s*-----BEGIN CERTIFICATE-----\s+[A-Za-z0-9+/=\r\n]+\s+-----END CERTIFICATE-----\s*)+",
                pem,
            )
            is not None
        )
        values = x509.load_pem_x509_certificates(pem.encode())
        require(0 < len(values) <= 5)
        return values
    except (ValueError, TypeError):
        raise CertificateError("invalid public certificate chain") from None


def valid_time(cert, now):
    require(
        cert.not_valid_before_utc <= now < cert.not_valid_after_utc,
        "certificate is not currently valid",
    )


def chain(leaf_pem, issuer_pem, trust_pem, *, now=None):
    """Build only through explicitly installed roots, never trust supplied chain roots."""
    now = now or utcnow()
    leaves, supplied, roots = (
        certs(leaf_pem),
        certs(issuer_pem),
        trust_roots(trust_pem, now=now),
    )
    require(len(leaves) == 1)
    leaf = leaves[0]
    pool = {fingerprint(c): c for c in [*supplied, *roots]}
    anchors = {fingerprint(c) for c in roots}
    seen, path = set(), [leaf]
    allowed_critical = {
        ExtensionOID.BASIC_CONSTRAINTS,
        ExtensionOID.KEY_USAGE,
        ExtensionOID.EXTENDED_KEY_USAGE,
        ExtensionOID.SUBJECT_ALTERNATIVE_NAME,
        ExtensionOID.SUBJECT_KEY_IDENTIFIER,
        ExtensionOID.AUTHORITY_KEY_IDENTIFIER,
    }
    for _ in range(6):
        current = path[-1]
        ident = fingerprint(current)
        require(ident not in seen, "certificate chain cycle")
        seen.add(ident)
        valid_time(current, now)
        require(
            current.signature_hash_algorithm.name == "sha256",
            "unsupported certificate signature",
        )
        require(
            all(
                not e.critical or e.oid in allowed_critical for e in current.extensions
            ),
            "unsupported critical constraint",
        )
        if ident in anchors:
            require(len(path) > 1, "leaf is not a trust anchor")
            break
        candidates = [c for c in pool.values() if c.subject == current.issuer]
        issuers = []
        for candidate in candidates:
            try:
                current.verify_directly_issued_by(candidate)
                issuers.append(candidate)
            except (ValueError, TypeError, InvalidSignature, UnsupportedAlgorithm):
                pass
        require(len(issuers) == 1, "untrusted or ambiguous issuer")
        issuer = issuers[0]
        try:
            bc = issuer.extensions.get_extension_for_class(x509.BasicConstraints).value
            ku = issuer.extensions.get_extension_for_class(x509.KeyUsage).value
            require(bc.ca and ku.key_cert_sign, "issuer is not an issuing CA")
            require(
                bc.path_length is None or len(path) - 1 <= bc.path_length,
                "issuer path length exceeded",
            )
        except x509.ExtensionNotFound:
            raise CertificateError("CA constraints missing") from None
        path.append(issuer)
    else:
        raise CertificateError("certificate chain too deep")
    require(fingerprint(path[-1]) in anchors)
    supplied_ids = [fingerprint(c) for c in supplied]
    require(len(supplied_ids) == len(set(supplied_ids)), "duplicate supplied issuer")
    require(
        set(supplied_ids) <= {fingerprint(c) for c in path[1:]},
        "unrelated object in issuer chain",
    )
    try:
        require(
            not leaf.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
        )
        ku = leaf.extensions.get_extension_for_class(x509.KeyUsage).value
        require(ku.digital_signature and not ku.key_cert_sign and not ku.crl_sign)
        key = leaf.public_key()
        require(
            isinstance(key, ec.EllipticCurvePublicKey)
            and isinstance(key.curve, ec.SECP256R1)
        )
    except x509.ExtensionNotFound:
        raise CertificateError("leaf constraints missing") from None
    return leaf, path


def csr(pem, policy):
    try:
        require(isinstance(pem, str) and 0 < len(pem.encode()) <= 65536)
        require(
            re.fullmatch(
                r"\s*-----BEGIN CERTIFICATE REQUEST-----\s+[A-Za-z0-9+/=\r\n]+\s+-----END CERTIFICATE REQUEST-----\s*",
                pem,
            )
            is not None
        )
        value = x509.load_pem_x509_csr(pem.encode())
        require(value.is_signature_valid, "CSR proof of possession failed")
        key = value.public_key()
        require(
            isinstance(key, ec.EllipticCurvePublicKey)
            and isinstance(key.curve, ec.SECP256R1)
        )
        require(value.signature_hash_algorithm.name == "sha256")
        require(
            value.subject
            == x509.Name(
                [x509.NameAttribute(NameOID.COMMON_NAME, policy["subject_cn"])]
            ),
            "CSR subject outside enrollment",
        )
        # SAN is issued exclusively from the enrolled policy, never from a caller.
        require(len(value.extensions) == 0, "CSR extensions are not authorized")
        return value
    except (ValueError, TypeError, x509.ExtensionNotFound, UnsupportedAlgorithm):
        raise CertificateError("CSR does not match enrollment") from None


def new_key_and_csr(policy):
    key = ec.generate_private_key(ec.SECP256R1())
    request = (
        x509.CertificateSigningRequestBuilder()
        .subject_name(
            x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, policy["subject_cn"])])
        )
        .sign(key, hashes.SHA256())
    )
    return (
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
        request.public_bytes(serialization.Encoding.PEM).decode(),
    )


def validate(
    leaf_pem,
    issuer_pem,
    trust_pem,
    policy,
    *,
    private_pem=None,
    csr_pem=None,
    now=None,
    renewal=False,
):
    now = now or utcnow()
    try:
        leaf, path = chain(leaf_pem, issuer_pem, trust_pem, now=now)
        require(
            leaf.subject
            == x509.Name(
                [x509.NameAttribute(NameOID.COMMON_NAME, policy["subject_cn"])]
            )
        )
        usages = set(
            leaf.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        )
        expected = (
            ExtendedKeyUsageOID.SERVER_AUTH
            if policy["role"] == "server"
            else ExtendedKeyUsageOID.CLIENT_AUTH
        )
        require(usages == {expected}, "certificate purpose outside enrollment")
        try:
            names = leaf.extensions.get_extension_for_class(
                x509.SubjectAlternativeName
            ).value
            dns = sorted(names.get_values_for_type(x509.DNSName))
            ips = sorted(str(x) for x in names.get_values_for_type(x509.IPAddress))
            require(len(names) == len(dns) + len(ips))
        except x509.ExtensionNotFound:
            dns, ips = [], []
        require(
            dns == sorted(policy.get("san_dns", []))
            and ips == sorted(policy.get("san_ips", [])),
            "SAN outside enrollment",
        )
        for issuer in path[1:]:
            try:
                require(
                    expected
                    in issuer.extensions.get_extension_for_class(
                        x509.ExtendedKeyUsage
                    ).value,
                    "CA purpose constraint",
                )
            except x509.ExtensionNotFound:
                pass
        if private_pem is not None:
            key = serialization.load_pem_private_key(
                private_pem.encode(), password=None
            )
            require(
                spki(key.public_key()) == spki(leaf.public_key()),
                "private key mismatch",
            )
        if csr_pem is not None:
            require(
                spki(csr(csr_pem, policy).public_key()) == spki(leaf.public_key()),
                "CSR key mismatch",
            )
        if renewal:
            require(
                leaf.not_valid_after_utc <= now + timedelta(days=90),
                "leaf lifetime exceeds policy",
            )
            require(
                leaf.not_valid_after_utc - leaf.not_valid_before_utc
                <= timedelta(days=90)
            )
        require(
            all(leaf.not_valid_after_utc <= c.not_valid_after_utc for c in path[1:]),
            "leaf outlives chain",
        )
        return {
            "fingerprint": fingerprint(leaf),
            "expires_at": leaf.not_valid_after_utc.isoformat(),
            "chain_expires_at": min(c.not_valid_after_utc for c in path).isoformat(),
            "authentication": "mTLS",
            "ca_digest": hashlib.sha256(trust_pem.encode()).hexdigest(),
            "issuer_expires_at": min(
                c.not_valid_after_utc for c in path[1:]
            ).isoformat(),
            "root_expires_at": path[-1].not_valid_after_utc.isoformat(),
        }
    except (ValueError, TypeError, x509.ExtensionNotFound, UnsupportedAlgorithm):
        raise CertificateError("certificate or key failed enrolled policy") from None


def issue(csr_pem, policy, issuer_cert_pem, issuer_key_pem, *, now=None):
    """Called only in the isolated signer, never the Web process in production."""
    now = now or utcnow()
    request = csr(csr_pem, policy)
    issuers = certs(issuer_cert_pem)
    require(len(issuers) == 1)
    issuer = issuers[0]
    require(
        issuer.subject != issuer.issuer,
        "offline root key is forbidden in online signer",
    )
    require(policy["role"] in ("server", "model", "business", "maintenance"))
    valid_time(issuer, now)
    require(issuer.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)
    require(
        issuer.extensions.get_extension_for_class(x509.KeyUsage).value.key_cert_sign
    )
    key = serialization.load_pem_private_key(issuer_key_pem.encode(), password=None)
    require(spki(key.public_key()) == spki(issuer.public_key()))
    expires = min(now + timedelta(days=90, minutes=-5), issuer.not_valid_after_utc)
    require(
        expires > now + timedelta(days=30),
        "issuer requires maintenance; refusing too-short renewal",
    )
    certificate = (
        x509.CertificateBuilder()
        .subject_name(request.subject)
        .issuer_name(issuer.subject)
        .public_key(request.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(expires)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(True, False, False, False, False, False, False, False, False),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage(
                [
                    ExtendedKeyUsageOID.SERVER_AUTH
                    if policy["role"] == "server"
                    else ExtendedKeyUsageOID.CLIENT_AUTH
                ]
            ),
            critical=False,
        )
    )
    names = [x509.DNSName(x) for x in policy.get("san_dns", [])] + [
        x509.IPAddress(ipaddress.ip_address(x)) for x in policy.get("san_ips", [])
    ]
    if names:
        certificate = certificate.add_extension(
            x509.SubjectAlternativeName(names), critical=False
        )
    return (
        certificate.sign(key, hashes.SHA256())
        .public_bytes(serialization.Encoding.PEM)
        .decode()
    )


def trust_roots(pem, *, now=None):
    roots = certs(pem)
    for root in roots:
        valid_time(root, now or utcnow())
        try:
            require(
                root.extensions.get_extension_for_class(x509.BasicConstraints).value.ca
            )
            require(
                root.extensions.get_extension_for_class(
                    x509.KeyUsage
                ).value.key_cert_sign
            )
            require(root.subject == root.issuer)
            root.verify_directly_issued_by(root)
        except (
            ValueError,
            TypeError,
            InvalidSignature,
            UnsupportedAlgorithm,
            x509.ExtensionNotFound,
        ):
            raise CertificateError("invalid installed root") from None
    return roots
