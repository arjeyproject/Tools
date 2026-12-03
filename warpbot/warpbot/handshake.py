"""Real WireGuard handshake engine (Noise_IKpsk2) — probe build & crypto verify.

Constants and formulas match the REFERENCE implementation (wireguard-go /
wireguard-linux), verified empirically against real kernel handshakes:

    CONSTRUCTION = "Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
    IDENTIFIER   = "WireGuard v1 zx2c4 Jason@zx2c4.com"
    LABEL_MAC1   = "mac1----"

IMPORTANT: the "HMAC" in the KDF is a REAL HMAC construction over BLAKE2s
(hmac.new(key, msg, digestmod=blake2s)) — NOT a plain keyed BLAKE2s. Using
keyed BLAKE2s produces packets the server silently drops ("Invalid handshake
initiation" in the kernel log).

A Handshake Initiation is a 148-byte UDP packet:

    type(1) | reserved(3) | sender(4 LE) | ephemeral(32) |
    encrypted_static(48) | encrypted_timestamp(28) | mac1(16) | mac2(16)

A Handshake Response is 92 bytes with the first byte 0x02; we additionally
decrypt its `encrypted_nothing` tag to cryptographically verify the responder
holds the peer private key (spoofed replies are rejected).

Hash chain (verified):
    ck = HASH(CONSTRUCTION)
    h  = HASH(HASH(ck || IDENTIFIER) || S_pub_responder)
    h  = HASH(h || S_pub_ephemeral);  ck = KDF_1(ck, S_pub_ephemeral)
    (ck, k1) = KDF_2(ck, DH(eph_priv, S_pub_responder))
    enc_static = AEAD(k1, 0, S_pub_initiator, h);  h = HASH(h || enc_static)
    (ck, k2) = KDF_2(ck, DH(static_priv, S_pub_responder))
    enc_ts = AEAD(k2, 0, TAI64N, h)
    mac1 = MAC16(HASH(LABEL_MAC1 || S_pub_responder), msg[0:116])
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac as _hmac
import os
import struct
import time
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.asymmetric.x25519 import (
    X25519PrivateKey,
    X25519PublicKey,
)
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
from cryptography.hazmat.primitives import serialization

CONSTRUCTION = b"Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
IDENTIFIER = b"WireGuard v1 zx2c4 Jason@zx2c4.com"
LABEL_MAC1 = b"mac1----"

INITIATION_LEN = 148
RESPONSE_LEN = 92


def _b2s(data: bytes, digest_size: int = 32) -> bytes:
    """Plain (unkeyed) BLAKE2s — used for HASH / mixHash."""
    return hashlib.blake2s(data, digest_size=digest_size).digest()


def _hmac_blake2s(key: bytes, *msgs: bytes) -> bytes:
    """REAL HMAC over BLAKE2s (as in wireguard-go's HMAC1/HMAC2)."""
    h = _hmac.new(key, digestmod=hashlib.blake2s)
    for m in msgs:
        h.update(m)
    return h.digest()


def kdf1(ck: bytes, data: bytes) -> bytes:
    """KDF_1: returns the new chaining key."""
    return _hmac_blake2s(_hmac_blake2s(ck, data), b"\x01")


def kdf2(ck: bytes, data: bytes) -> tuple[bytes, bytes]:
    """KDF_2: returns (new chaining key, temp key)."""
    prk = _hmac_blake2s(ck, data)
    ck_out = _hmac_blake2s(prk, b"\x01")
    temp = _hmac_blake2s(prk, ck_out, b"\x02")
    return ck_out, temp


def kdf3(ck: bytes, data: bytes) -> tuple[bytes, bytes, bytes]:
    """KDF_3: returns (new chaining key, tau, temp key)."""
    prk = _hmac_blake2s(ck, data)
    ck_out = _hmac_blake2s(prk, b"\x01")
    t1 = _hmac_blake2s(prk, ck_out, b"\x02")
    t2 = _hmac_blake2s(prk, t1, b"\x03")
    return ck_out, t1, t2


def aead_encrypt(key: bytes, counter: int, plaintext: bytes, aad: bytes) -> bytes:
    nonce = b"\x00" * 4 + struct.pack("<Q", counter)
    return ChaCha20Poly1305(key).encrypt(nonce, plaintext, aad)


def aead_decrypt(key: bytes, counter: int, ciphertext: bytes, aad: bytes) -> bytes:
    nonce = b"\x00" * 4 + struct.pack("<Q", counter)
    return ChaCha20Poly1305(key).decrypt(nonce, ciphertext, aad)


# --------------------------------------------------------------- timestamps
_last_ts_ns = 0  # monotonic guarantee across the whole process


def tai64n() -> bytes:
    """12-byte TAI64N timestamp, strictly increasing per process."""
    global _last_ts_ns
    now = time.time_ns()
    _last_ts_ns = max(now, _last_ts_ns + 1)
    secs = _last_ts_ns // 1_000_000_000 + 37  # TAI offset
    nanos = _last_ts_ns % 1_000_000_000
    return struct.pack(">Q", (1 << 62) + secs) + struct.pack(">I", nanos)


# ------------------------------------------------------------------- keys
def generate_keypair() -> tuple[str, str]:
    """(private_key_b64, public_key_b64) — standard base64, raw 32 bytes."""
    priv = X25519PrivateKey.generate()
    priv_raw = priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    pub_raw = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    return base64.b64encode(priv_raw).decode(), base64.b64encode(pub_raw).decode()


def _priv_obj(priv_b64: str) -> X25519PrivateKey:
    return X25519PrivateKey.from_private_bytes(base64.b64decode(priv_b64))


def _pub_bytes(pub_b64: str) -> bytes:
    raw = base64.b64decode(pub_b64)
    if len(raw) != 32:
        raise ValueError("peer public key must be exactly 32 bytes")
    return raw


# ------------------------------------------------------- handshake messages
@dataclass
class HandshakeState:
    """Everything needed to cryptographically verify the response."""
    priv_b64: str
    eph_priv: X25519PrivateKey
    sender_index: int
    chaining_key: bytes
    hash: bytes
    reserved: tuple[int, int, int] = (0, 0, 0)


def build_initiation(priv_b64: str, peer_pub_b64: str,
                     reserved: tuple[int, int, int] = (0, 0, 0),
                     sender_index: int | None = None) -> tuple[bytes, HandshakeState]:
    """Build a standards-compliant 148-byte WireGuard Handshake Initiation."""
    peer_pub = _pub_bytes(peer_pub_b64)
    priv = _priv_obj(priv_b64)
    my_pub = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )

    ck = _b2s(CONSTRUCTION)
    h = _b2s(ck + IDENTIFIER)
    h = _b2s(h + peer_pub)

    eph = X25519PrivateKey.generate()
    eph_pub = eph.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )

    sidx = sender_index if sender_index is not None else struct.unpack("<I", os.urandom(4))[0]
    header = bytes([0x01, reserved[0] & 0xFF, reserved[1] & 0xFF, reserved[2] & 0xFF])
    body = header + struct.pack("<I", sidx) + eph_pub            # 8 + 32 = 40 B

    ck = kdf1(ck, eph_pub)
    h = _b2s(h + eph_pub)

    dh1 = eph.exchange(X25519PublicKey.from_public_bytes(peer_pub))
    ck, k1 = kdf2(ck, dh1)
    enc_static = aead_encrypt(k1, 0, my_pub, h)                  # 48 B (32+16)
    h = _b2s(h + enc_static)

    dh2 = priv.exchange(X25519PublicKey.from_public_bytes(peer_pub))
    ck, k2 = kdf2(ck, dh2)
    enc_ts = aead_encrypt(k2, 0, tai64n(), h)                    # 28 B (12+16)
    # reference behavior: mix the timestamp ciphertext into the hash AFTER
    # sealing — the response-processing hash includes it.
    h = _b2s(h + enc_ts)

    packet_body = body + enc_static + enc_ts                     # 40+48+28 = 116 B
    mac1_key = _b2s(LABEL_MAC1 + peer_pub)
    mac1 = hashlib.blake2s(packet_body, key=mac1_key, digest_size=16).digest()
    packet = packet_body + mac1 + b"\x00" * 16                   # 148 B
    state = HandshakeState(priv_b64=priv_b64, eph_priv=eph, sender_index=sidx,
                           chaining_key=ck, hash=h, reserved=reserved)
    return packet, state


def verify_response(state: HandshakeState, resp: bytes, peer_pub_b64: str) -> bool:
    """Full crypto verification of a 92-byte Handshake Response.

    Checks: length, type byte 0x02, echo of our sender index, and successful
    ChaCha20-Poly1305 decryption of `encrypted_nothing` — which proves the
    responder actually holds the peer private key.

    Mirrors wireguard-go CreateMessageResponse (responder side), mirrored at
    the initiator: after the two DH-mixed KDF_2 steps, KDF_3 mixes the (all
    zero) preshared key, tau is mixed into the hash, and the empty payload is
    AEAD-encrypted under KDF_3's THIRD output.
    """
    if len(resp) < RESPONSE_LEN:
        return False
    if resp[0] != 0x02:
        return False
    if struct.unpack("<I", resp[8:12])[0] != state.sender_index:
        return False
    eph_r = resp[12:44]
    enc_nothing = resp[44:60]
    try:
        ck = kdf1(state.chaining_key, eph_r)
        h = _b2s(state.hash + eph_r)
        dh1 = state.eph_priv.exchange(X25519PublicKey.from_public_bytes(eph_r))
        ck, _k1 = kdf2(ck, dh1)
        priv = _priv_obj(state.priv_b64)
        dh2 = priv.exchange(X25519PublicKey.from_public_bytes(eph_r))
        ck, _k2 = kdf2(ck, dh2)
        # preshared key (zero) mixing + tau hash mix
        ck, tau, k3 = kdf3(ck, b"\x00" * 32)
        h = _b2s(h + tau)
        aead_decrypt(k3, 0, enc_nothing, h)
        return True
    except Exception:
        return False


# ------------------------------------------------------------------- probing
@dataclass
class ProbeResult:
    host: str
    port: int
    ok: bool = False
    rtts: list[float] = field(default_factory=list)
    avg_rtt: float = 0.0
    jitter: float = 0.0
    loss: float = 100.0
    verified: bool = False
    error: str = ""

    def finalize(self, attempts: int) -> None:
        n = len(self.rtts)
        self.loss = round((attempts - n) / attempts * 100.0, 1) if attempts else 100.0
        if n:
            self.ok = True
            self.avg_rtt = round(sum(self.rtts) / n, 1)
            if n >= 2:
                mean = self.avg_rtt
                self.jitter = round(sum(abs(r - mean) for r in self.rtts) / n, 1)
            else:
                self.jitter = 0.0


class _UdpProto(asyncio.DatagramProtocol):
    def __init__(self, fut: asyncio.Future) -> None:
        self.fut = fut

    def datagram_received(self, data: bytes, addr) -> None:  # type: ignore[no-untyped-def]
        if not self.fut.done():
            self.fut.set_result(data)

    def error_received(self, exc: Exception) -> None:
        if not self.fut.done():
            self.fut.set_exception(exc)


async def probe_endpoint(host: str, port: int, family: int, priv_b64: str,
                         peer_pub_b64: str, *, reserved: tuple[int, int, int] = (0, 0, 0),
                         attempts: int = 3, timeout: float = 2.0,
                         full_verify: bool = True) -> ProbeResult:
    """Send real WireGuard handshakes and measure RTT / jitter / loss.

    family: socket.AF_INET (4) or socket.AF_INET6 (6).
    """
    res = ProbeResult(host=host, port=port)
    loop = asyncio.get_running_loop()
    for _ in range(max(1, attempts)):
        t0 = loop.time()
        try:
            packet, state = build_initiation(priv_b64, peer_pub_b64, reserved=reserved)
            transport, proto = await loop.create_datagram_endpoint(
                lambda: _UdpProto(loop.create_future()), remote_addr=(host, port),
                family=family,
            )
            try:
                transport.sendto(packet)
                resp = await asyncio.wait_for(proto.fut, timeout=timeout)  # type: ignore[attr-defined]
            finally:
                transport.close()
            rtt_ms = (loop.time() - t0) * 1000.0
            if full_verify:
                if not verify_response(state, resp, peer_pub_b64):
                    res.error = res.error or "bad-response"
                    continue
                res.verified = True
            else:
                if len(resp) < RESPONSE_LEN or resp[0] != 0x02:
                    res.error = res.error or "bad-response"
                    continue
                res.verified = True
            res.rtts.append(round(rtt_ms, 1))
        except (TimeoutError, asyncio.TimeoutError):
            res.error = res.error or "timeout"
        except OSError as exc:
            res.error = res.error or f"oserror:{exc}"
        except Exception as exc:  # noqa: BLE001 — probes must never crash the scanner
            res.error = res.error or f"error:{exc}"
    res.finalize(attempts)
    return res
