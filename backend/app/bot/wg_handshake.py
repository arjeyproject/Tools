from __future__ import annotations
import asyncio, base64, hashlib, ipaddress, os, socket, struct, time
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import x25519
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

_CONSTRUCTION = b"Noise_IKpsk2_25519_ChaChaPoly_BLAKE2s"
_IDENTIFIER = b"WireGuard v1 zx2c4 Jason@zx2c4.com"
_LABEL_MAC1 = b"mac1----"

def _blake2s(data: bytes, key: bytes = b"", digest_size: int = 32) -> bytes:
    return hashlib.blake2s(data, key=key, digest_size=digest_size).digest()

def _hmac_blake2s(key: bytes, data: bytes) -> bytes:
    if len(key) > 64: key = _blake2s(key)
    key = key.ljust(64, b"\x00")
    return _blake2s(bytes(b ^ 0x5C for b in key) + _blake2s(bytes(b ^ 0x36 for b in key) + data))

def _kdf2(key: bytes, inp: bytes) -> tuple[bytes, bytes]:
    t0 = _hmac_blake2s(key, inp)
    t1 = _hmac_blake2s(t0, b"\x01")
    return t1, _hmac_blake2s(t0, t1 + b"\x02")

def _aead_encrypt(key: bytes, counter: int, plaintext: bytes, aad: bytes) -> bytes:
    return ChaCha20Poly1305(key).encrypt(b"\x00\x00\x00\x00" + struct.pack("<Q", counter), plaintext, aad)

def _tai64n_now() -> bytes:
    ns = time.time_ns()
    return struct.pack(">QI", (ns // 1_000_000_000) + 4611686018427387914, ns % 1_000_000_000)

def build_wireguard_handshake_initiation(client_private_key_b64: str, peer_public_key_b64: str, reserved: list[int] | None = None, magic_header: int | None = None) -> tuple[bytes, int]:
    """Build a WG (or AmneziaWG, via magic_header) handshake initiation packet.

    Standard WireGuard: first 4 bytes = type(1B) + reserved(3B).
    AmneziaWG: the whole first 4 bytes are replaced by the H1 magic header (LE u32).
    """
    s_priv = x25519.X25519PrivateKey.from_private_bytes(base64.b64decode(client_private_key_b64))
    s_pub_bytes = s_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    r_pub_bytes = base64.b64decode(peer_public_key_b64)
    r_pub = x25519.X25519PublicKey.from_public_bytes(r_pub_bytes)
    e_priv = x25519.X25519PrivateKey.generate()
    e_pub_bytes = e_priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ck = _blake2s(_CONSTRUCTION)
    h = _blake2s(_blake2s(ck + _IDENTIFIER) + r_pub_bytes)
    ck = _hmac_blake2s(_hmac_blake2s(ck, e_pub_bytes), b"\x01")
    h = _blake2s(h + e_pub_bytes)
    ck, k = _kdf2(ck, e_priv.exchange(r_pub))
    enc_s = _aead_encrypt(k, 0, s_pub_bytes, h)
    h = _blake2s(h + enc_s)
    ck, k = _kdf2(ck, s_priv.exchange(r_pub))
    enc_t = _aead_encrypt(k, 0, _tai64n_now(), h)
    sidx = struct.unpack("<I", os.urandom(4))[0]
    if magic_header is not None:
        head = struct.pack("<I", int(magic_header) & 0xFFFFFFFF)
    else:
        res = (reserved or [0, 0, 0])[:3]
        head = bytes([1, res[0] & 0xFF, res[1] & 0xFF, res[2] & 0xFF])
    body = head + struct.pack("<I", sidx) + e_pub_bytes + enc_s + enc_t
    mac1 = _blake2s(body, key=_blake2s(_LABEL_MAC1 + r_pub_bytes), digest_size=16)
    return body + mac1 + (b"\x00" * 16), sidx


async def probe_awg_handshake(host: str, port: int, client_private_key_b64: str, server_public_key_b64: str, h1: int, h2: int, s1: int = 0, s2: int = 0, timeout_sec: float = 2.5) -> tuple[bool, float | None]:
    """Real AmneziaWG handshake (AWG v3 wire format, no header-protection key).

    Client datagram = S1 random junk bytes + 148-byte initiation whose first
    4 bytes are the H1 magic (LE u32). A valid server answers with an S2-junk
    prefix + 92-byte response whose first 4 bytes are H2 and whose bytes
    [8:12] echo our sender index.

    Uses an UNCONNECTED UDP socket on purpose: when the panel self-tests from
    inside a container the reply's source address differs from the target
    (bridge IP vs target IP) and a connected socket would filter it out.
    """
    loop = asyncio.get_running_loop()
    transport = None
    try:
        clean = host.strip("[]")
        family = socket.AF_INET6 if ipaddress.ip_address(clean).version == 6 else socket.AF_INET
        pkt, sidx = build_wireguard_handshake_initiation(client_private_key_b64, server_public_key_b64, magic_header=h1)
        if s1 > 0:
            pkt = os.urandom(s1) + pkt
        fut = loop.create_future()
        transport, _ = await asyncio.wait_for(
            loop.create_datagram_endpoint(lambda: _WGRespProto(fut), family=family),
            timeout=timeout_sec,
        )
        t0 = time.perf_counter()
        transport.sendto(pkt, (clean, port))
        resp: bytes = await asyncio.wait_for(fut, timeout=timeout_sec)
        rtt = round((time.perf_counter() - t0) * 1000.0, 2)
        if len(resp) >= s2 + 92:
            body = resp[s2:]
            # response = Type(4) + ServerSenderIndex(4) + Receiver(4, echoes our sidx)
            if struct.unpack("<I", body[:4])[0] == (int(h2) & 0xFFFFFFFF) and struct.unpack("<I", body[8:12])[0] == sidx:
                return True, rtt
        return False, None
    except Exception:
        return False, None
    finally:
        if transport is not None:
            transport.close()

class _WGRespProto(asyncio.DatagramProtocol):
    def __init__(self, fut: asyncio.Future): self.fut = fut
    def datagram_received(self, data: bytes, addr):
        if not self.fut.done(): self.fut.set_result(data)
    def error_received(self, exc):
        if not self.fut.done(): self.fut.set_exception(exc)

async def probe_real_warp_handshake(host: str, port: int, client_private_key_b64: str, peer_public_key_b64: str, reserved: list[int] | None = None, timeout_sec: float = 2.0) -> tuple[bool, float | None]:
    loop = asyncio.get_running_loop()
    transport = None
    try:
        clean = host.strip("[]")
        family = socket.AF_INET6 if ipaddress.ip_address(clean).version == 6 else socket.AF_INET
        pkt, sidx = build_wireguard_handshake_initiation(client_private_key_b64, peer_public_key_b64, reserved=reserved)
        fut = loop.create_future()
        transport, _ = await asyncio.wait_for(loop.create_datagram_endpoint(lambda: _WGRespProto(fut), remote_addr=(clean, port), family=family), timeout=timeout_sec)
        t0 = time.perf_counter()
        transport.sendto(pkt)
        resp: bytes = await asyncio.wait_for(fut, timeout=timeout_sec)
        rtt = round((time.perf_counter() - t0) * 1000.0, 2)
        if len(resp) >= 92 and resp[0] == 2 and struct.unpack("<I", resp[8:12])[0] == sidx:
            return True, rtt
        return False, None
    except Exception:
        return False, None
    finally:
        if transport is not None: transport.close()
