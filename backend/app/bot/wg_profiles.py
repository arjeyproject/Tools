"""
WarpScout DPI-evasion profile library (Python port of warp-scout-src core).

Source architecture: https://github.com/arjeyproject/warp-scout-src
  - core/junk/JunkLibrary.kt   -> profile registry (none / tls-fixed / quic:<sni> / sip / http-get)
  - core/junk/JunkTemplates.kt -> exact byte templates (TLS 1250B, SIP I1 348B / I2 245B)
  - core/junk/QuicMask.kt      -> QUIC v1 Initial + ClientHello(SNI) mask generator
  - core/model/Model.kt        -> AwgParams (S1..S4, Jc/Jmin/Jmax, H1..H4)

The profiles are emitted as AmneziaWG I1/I2 templates ("<b 0x..>" literal bytes and
"<r N>" random chunks) plus the AWG interface parameters, identical in spirit to the
byte-for-byte templates the original generator produces.
"""
from __future__ import annotations

import hmac
import hashlib
import os
import struct
from dataclasses import dataclass, field

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

# --------------------------------------------------------------------------- #
#  Exact byte templates from warp-scout JunkTemplates.kt (AUTO-GENERATED there) #
# --------------------------------------------------------------------------- #

TLS_FIXED_HEX = (
    "ce000000010897a297ecc34cd6dd000044d0ec2e2e1ea2991f467ace4222129b5a098823784694b4897b9986ae0b7280"
    "135fa85e196d9ad980b150122129ce2a9379531b0fd3e871ca5fdb883c369832f730e272d7b8b74f393f9f0fa43f11e5"
    "10ecb2219a52984410c204cf875585340c62238e14ad04dff382f2c200e0ee22fe743b9c6b8b043121c5710ec289f471"
    "c91ee414fca8b8be8419ae8ce7ffc53837f6ade262891895f3f4cecd31bc93ac5599e18e4f01b472362b8056c3172b51"
    "3051f8322d1062997ef4a383b01706598d08d48c221d30e74c7ce000cdad36b706b1bf9b0607c32ec4b3203a4ee21ab6"
    "4df336212b9758280803fcab14933b0e7ee1e04a7becce3e2633f4852585c567894a5f9efe9706a151b615856647e8b7"
    "dba69ab357b3982f554549bef9256111b2d67afde0b496f16962d4957ff654232aa9e845b61463908309cfd9de0a6abf"
    "5f425f577d7e5f6440652aa8da5f73588e82e9470f3b21b27b28c649506ae1a7f5f15b876f56abc4615f49911549b9bb"
    "39dd804fde182bd2dcec0c33bad9b138ca07d4a4a1650a2c2686acea05727e2a78962a840ae428f55627516e73c83dd8"
    "893b02358e81b524b4d99fda6df52b3a8d7a5291326e7ac9d773c5b43b8444554ef5aea104a738ed650aa979674bbed3"
    "8da58ac29d87c29d387d80b526065baeb073ce65f075ccb56e47533aef357dceaa8293a523c5f6f790be90e4731123d3"
    "c6152a70576e90b4ab5bc5ead01576c68ab633ff7d36dcde2a0b2c68897e1acfc4d6483aaaeb635dd63c96b2b6a7a2bf"
    "e042f6aed82e5363aa850aace12ee3b1a93f30d8ab9537df483152a5527faca21efc9981b304f11fc95336f5b9637b17"
    "4c5a0659e2b22e159a9fed4b8e93047371175b1d6d9cc8ab745f3b2281537d1c75fb9451871864efa5d184c38c185fd2"
    "03de206751b92620f7c369e031d2041e152040920ac2c5ab5340bfc9d0561176abf10a147287ea90758575ac6a9f5ac9"
    "f390d0d5b23ee12af583383d994e22c0cf42383834bcd3ada1b3825a0664d8f3fb678261d57601ddf94a8a68a7c273a1"
    "8c08aa99c7ad8c6c42eab67718843597ec9930457359dfdfbce024afc2dcf9348579a57d8d3490b2fa99f278f1c37d87"
    "dad9b221acd575192ffae1784f8e60ec7cee4068b6b988f0433d96d6a1b1865f4e155e9fe020279f434f3bf1bd117b71"
    "7b92f6cd1cc9bea7d45978bcc3f24bda631a36910110a6ec06da35f8966c9279d130347594f13e9e07514fa370754d14"
    "24c0a1545c5070ef9fb2acd14233e8a50bfc5978b5bdf8bc1714731f798d21e2004117c61f2989dd44f0cf027b27d401"
    "9e81ed4b5c31db347c4a3a4d85048d7093cf16753d7b0d15e078f5c7a5205dc2f87e330a1f716738dce1c6180e9d0286"
    "9b5546f1c4d2748f8c90d9693cba4e0079297d22fd61402dea32ff0eb69ebd65a5d0b687d87e3a8b2c42b648aa723c7c"
    "7daf37abcc4bb85caea2ee8f55bec20e913b3324ab8f5c3304f820d42ad1b9f2ffc1a3af9927136b4419e1e579ab4c2a"
    "e3c776d293d397d575df181e6cae0a4ada5d67ecea171cca3288d57c7bbdaee3befe745fb7d634f70386d873b90c4d6c"
    "6596bb65af68f9e5121e67ebf0d89d3c909ceedfb32ce9575a7758ff080724e1ab5d5f43074ecb53a479af21ed03d7b6"
    "899c36631c0166f9d47e5e1d4528a5d3d3f744029c4b1c190cbfbad06f5f83f7ad0429fa9a2719c56ffe3783460e166d"
    "e2d8"
)

SIP_I1_HEX = (
    "494e56495445207369703a626f624062696c6f78692e636f6d205349502f322e300d0a5669613a205349502f322e302f"
    "55445020706333332e61746c616e74612e636f6d3b6272616e63683d7a39684734624b3737366173646864730d0a4d61"
    "782d466f7277617264733a2037300d0a546f3a20426f62203c7369703a626f624062696c6f78692e636f6d3e0d0a4672"
    "6f6d3a20416c696365203c7369703a616c6963654061746c616e74612e636f6d3e3b7461673d31393238333031373734"
    "0d0a43616c6c2d49443a20613834623463373665363637313040706333332e61746c616e74612e636f6d0d0a43536571"
    "3a2033313431353920494e564954450d0a436f6e746163743a203c7369703a616c69636540706333332e61746c616e74"
    "612e636f6d3e0d0a436f6e74656e742d547970653a206170706c69636174696f6e2f7364700d0a436f6e74656e742d4c"
    "656e6774683a20300d0a0d0a"
)

SIP_I2_HEX = (
    "5349502f322e302031303020547279696e670d0a5669613a205349502f322e302f55445020706333332e61746c616e74"
    "612e636f6d3b6272616e63683d7a39684734624b3737366173646864730d0a546f3a20426f62203c7369703a626f6240"
    "62696c6f78692e636f6d3e0d0a46726f6d3a20416c696365203c7369703a616c6963654061746c616e74612e636f6d3e"
    "3b7461673d313932383330313737340d0a43616c6c2d49443a20613834623463373665363637313040706333332e61746"
    "c616e74612e636f6d0d0a435365713a2033313431353920494e564954450d0a436f6e74656e742d4c656e6774683a2030"
    "0d0a0d0a"
)

# SNI whitelist for QUIC masks — adapted for Iranian networks: always-reachable
# domestic high-trust domains replace warp-scout's Russia-oriented list.
IRAN_SNI_DOMAINS = [
    "digikala.com", "aparat.com", "divar.ir", "snapp.ir",
    "varzesh3.com", "isna.ir", "iran.ir", "filimo.com",
]

QUIC_V1_INITIAL_SALT = bytes.fromhex("38762cf7f55934b34d179ae6a4c80cadccbb7f0a")


# --------------------------------------------------------------------------- #
#  AmneziaWG params (Model.kt AwgParams)                                        #
# --------------------------------------------------------------------------- #

@dataclass
class AwgParams:
    jc: int = 4
    jmin: int = 40
    jmax: int = 70
    h1: int = 1
    h2: int = 2
    h3: int = 3
    h4: int = 4
    s1: int = 0
    s2: int = 0
    s3: int = 0
    s4: int = 0

    def render(self) -> list[str]:
        return [
            f"S1 = {self.s1}", f"S2 = {self.s2}", f"S3 = {self.s3}", f"S4 = {self.s4}",
            f"Jc = {self.jc}", f"Jmin = {self.jmin}", f"Jmax = {self.jmax}",
            f"H1 = {self.h1}", f"H2 = {self.h2}", f"H3 = {self.h3}", f"H4 = {self.h4}",
        ]


# A junk chunk: literal bytes or a run of N random bytes.
Chunk = tuple[str, bytes | int]  # ("b", bytes) | ("r", int)


def render_chunks(chunks: list[Chunk]) -> str:
    """Render to the AmneziaWG I1/I2 template syntax: <b 0x..> / <r N>."""
    out = []
    for kind, val in chunks:
        if kind == "b":
            out.append(f"<b 0x{bytes(val).hex()}>")
        else:
            out.append(f"<r {int(val)}>")
    return "".join(out)


def materialize(chunks: list[Chunk]) -> list[bytes]:
    """Materialize template chunks into concrete junk packets (one per chunk)."""
    pkts = []
    for kind, val in chunks:
        if kind == "b":
            pkts.append(bytes(val))
        else:
            pkts.append(os.urandom(int(val)))
    return pkts


@dataclass
class JunkProfile:
    pid: str                      # "none" | "tls-fixed" | "quic:<sni>" | "sip" | "http-get"
    title_fa: str
    i1: list[Chunk] = field(default_factory=list)
    i2: list[Chunk] = field(default_factory=list)
    awg: AwgParams = field(default_factory=AwgParams)
    note_fa: str = ""

    @property
    def is_empty(self) -> bool:
        return not self.i1 and not self.i2


# --------------------------------------------------------------------------- #
#  QUIC mask (QuicMask.kt port) — QUIC v1 Initial + ClientHello(SNI)            #
# --------------------------------------------------------------------------- #

def _quic_varint(value: int) -> bytes:
    if value < 0x40:
        return bytes([value])
    if value < 0x4000:
        return bytes([0x40 | (value >> 8), value & 0xFF])
    if value < 0x40000000:
        return bytes([0x80 | (value >> 24), (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF])
    return bytes([0xC0 | (value >> 56), (value >> 48) & 0xFF, (value >> 40) & 0xFF, (value >> 32) & 0xFF,
                  (value >> 24) & 0xFF, (value >> 16) & 0xFF, (value >> 8) & 0xFF, value & 0xFF])


def _str8(data: bytes) -> bytes:
    return bytes([len(data)]) + data


def _str16(data: bytes) -> bytes:
    return struct.pack(">H", len(data)) + data


def _hmac_sha256(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _tls13_derive_secret(secret: bytes, length: int, label: str) -> bytes:
    """HKDF-Expand-Label (RFC 8446 §7.1 + RFC 9001 §5.1)."""
    full = b"tls13 " + label.encode()
    out = _hmac_sha256(secret, struct.pack(">H", length) + bytes([len(full)]) + full + b"\x00" + b"\x01")
    return out[:length]


def _aes_gcm(key: bytes, iv: bytes, plaintext: bytes, aad: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key).encrypt(iv, plaintext, aad)


def _aes_ecb_block(key: bytes, block: bytes) -> bytes:
    enc = Cipher(algorithms.AES(key), modes.ECB()).encryptor()
    return enc.update(block[:16]) + enc.finalize()


def _client_hello_sni_only(sni: str, ch_random: bytes) -> bytes:
    sni_bytes = sni.encode()
    sni_list = _str16(sni_bytes)
    ext_inner = struct.pack(">H", len(sni_list) + 1) + b"\x00" + sni_list
    ext = struct.pack(">HH", 0, len(ext_inner)) + ext_inner          # server_name (0)
    sni_ext_block = _str16(ext)
    body = bytes([0x03, 0x03]) + ch_random + b"\x00\x00\x00\x00" + sni_ext_block
    return bytes([0x01]) + struct.pack(">I", len(body))[1:] + body


def _crypto_frame(data: bytes, offset: int) -> bytes:
    return b"\x06" + _quic_varint(offset) + _quic_varint(len(data)) + data


def _client_hello_to_frames(ch: bytes, level: int) -> tuple[bytes, list[int]]:
    if level == 0:
        payload = _crypto_frame(ch, 0)
        return payload, [len(payload) - len(ch) + 6, 32, len(ch) - 38, 16]
    if level == 1:
        p1s, p1e, p2s, p2e, drop_tail = 38, 1 << 62, 0, 38, 32
    elif level == 2:
        p1s, p1e, p2s, p2e, drop_tail = 38, 1 << 62, 0, 38, 37
    else:  # 3 and 4
        p1s, p1e, p2s, p2e, drop_tail = 0, 1, 38, 1 << 62, 0
    if level == 4:
        while p2s < len(ch) and ch[p2s] == 0:
            p2s += 1
    payload = _crypto_frame(ch[p1s:min(p1e, len(ch))], p1s) + _crypto_frame(ch[p2s:min(p2e, len(ch))], p2s)
    return payload, [len(payload) - drop_tail, 16 + drop_tail]


def _measure_lengths(dcid_len: int, scid_len: int, token_len: int, pkn_len: int, payload_len: int, padto: int):
    base_header = 8 + dcid_len + scid_len + token_len + pkn_len
    tag = 16
    padding = 0

    def length_bytes() -> int:
        return len(_quic_varint(pkn_len + payload_len + padding + tag))

    def overall() -> int:
        return base_header + length_bytes() + payload_len + padding + tag

    total = overall()
    if total < padto:
        padding = padto - total
        while padding > 0 and overall() > padto:
            padding -= 1
        if overall() < padto:
            padding += 1
        total = overall()
    if pkn_len + payload_len + padding + tag < 20:
        padding = 20 - pkn_len - payload_len - tag
        total = overall()
    return total, base_header + length_bytes(), padding


def _quic_initial(dcid: bytes, payload: bytes, pkn: bytes = b"\x00", padto: int = 0) -> bytes:
    total, header_len, padding = _measure_lengths(len(dcid), 0, 0, len(pkn), len(payload), padto)
    payload_total = len(pkn) + len(payload) + padding + 16
    header = (
        bytes([0xC0 | (len(pkn) - 1), 0, 0, 0, 1]) + _str8(dcid) + _str8(b"") + _str8(b"")
        + _quic_varint(payload_total) + pkn
    )
    initial_secret = _hmac_sha256(QUIC_V1_INITIAL_SALT, dcid)
    client_secret = _tls13_derive_secret(initial_secret, 32, "client in")
    key = _tls13_derive_secret(client_secret, 16, "quic key")
    iv = bytearray(_tls13_derive_secret(client_secret, 12, "quic iv"))
    hp = _tls13_derive_secret(client_secret, 16, "quic hp")
    for i in range(len(pkn)):
        iv[len(iv) - len(pkn) + i] ^= pkn[i]
    encrypted = _aes_gcm(key, bytes(iv), payload + b"\x00" * padding, header)
    sample_start = 4 - len(pkn)
    mask = bytearray(_aes_ecb_block(hp, encrypted[sample_start:sample_start + 16]))
    mask[0] &= 0x0F
    hdr = bytearray(header)
    hdr[0] ^= mask[0]
    for i in range(len(pkn)):
        hdr[len(hdr) - len(pkn) + i] ^= mask[1 + i]
    return bytes(hdr) + encrypted


def _to_awg_chunks(packet: bytes, cut: list[int], include_first: bool = True) -> list[Chunk]:
    if not cut:
        return [("b", packet)]
    out: list[Chunk] = []
    offset, include, idx = 0, include_first, 0
    while idx < len(cut) and offset < len(packet):
        part = cut[idx]
        if part > 0:
            take = min(part, len(packet) - offset)
            if include:
                out.append(("b", packet[offset:offset + take]))
            elif take > 0:
                out.append(("r", take))
            offset += take
        include = not include
        idx += 1
    if offset < len(packet):
        out.append(("b", packet[offset:]))
    return out


def build_quic_mask(sni: str, level: int = 3, seed: bytes | None = None) -> list[Chunk]:
    """QUIC Initial + ClientHello(SNI) mask -> AWG template chunks (QuicMask.buildTemplate)."""
    rnd = os.urandom if seed is None else (lambda n: hashlib.sha256(seed + bytes([n])).digest())
    dcid = bytes([rnd(1)[0]])
    ch_random = rnd(32)
    ch = _client_hello_sni_only(sni, ch_random)
    payload, cut0 = _client_hello_to_frames(ch, level)
    packet = _quic_initial(dcid, payload)
    cut = list(cut0)
    if cut[0] < 20 - 1:
        to_add = (20 - 1) - cut[0]
        cut[0] += to_add
        cut[1] -= to_add
    cut[0] += len(packet) - len(payload) - 16
    return _to_awg_chunks(packet, cut)


# --------------------------------------------------------------------------- #
#  Profile registry (JunkLibrary.kt port)                                       #
# --------------------------------------------------------------------------- #

def _p_none() -> JunkProfile:
    return JunkProfile(
        "none", "ویژه: وایرگارد خالص (بدون بسته‌های مزاحم)",
        [], [], AwgParams(jc=0),
        "بدون نویز — روی شبکه‌هایی که DPI وایرگارد را دست نمی‌زند سریع‌ترین حالت است.",
    )


def _p_tls_fixed() -> JunkProfile:
    return JunkProfile(
        "tls-fixed", "ماسک TLS ثابت (۱۲۵۰ بایتی)",
        [("b", bytes.fromhex(TLS_FIXED_HEX))], [], AwgParams(),
        "بسته‌های مزاحم شبیه ClientHello واقعی TLS — مؤثرترین ماسک عمومی ضد DPI.",
    )


def _p_quic(sni: str, level: int = 3) -> JunkProfile:
    return JunkProfile(
        f"quic:{sni}", f"ماسک QUIC با SNI {sni}",
        build_quic_mask(sni, level), [], AwgParams(),
        "بسته Initial واقعی QUIC با ClientHello و SNI داخلی ایران — برای شبکه‌هایی که QUIC را نمی‌بُرند.",
    )


def _p_sip() -> JunkProfile:
    return JunkProfile(
        "sip", "ماسک SIP INVITE",
        [("b", bytes.fromhex(SIP_I1_HEX))], [("b", bytes.fromhex(SIP_I2_HEX))], AwgParams(),
        "بسته‌های SIP INVITE / 100 Trying — گزینه جایگزین وقتی TLS و QUIC بُریده می‌شوند.",
    )


def _p_http_get() -> JunkProfile:
    return JunkProfile(
        "http-get", "ماسک HTTP GET",
        [("b", b"GET /generate_204 HTTP/1.1\r\nHost: www.gstatic.com\r\nUser-Agent: Mozilla/5.0\r\n\r\n")],
        [], AwgParams(jc=2, jmin=20, jmax=60),
        "نویز شبیه درخواست HTTP سبک — برای پورت‌های غیراستاندارد.",
    )


def _p_dns() -> JunkProfile:
    """Junk packets shaped like real DNS A-queries for always-trusted Iranian domains.

    Deep-packet inspectors that whitelist/throttle generic UDP but pass DNS traffic
    see a byte-exact recursive resolver query: random 16-bit ID, standard flags
    (0100 QD=1), compressed label-encoded qname, QTYPE=A, QCLASS=IN.
    """
    def _qname(host: str) -> bytes:
        out = b""
        for label in host.split("."):
            lb = label.encode("ascii")
            out += bytes([len(lb)]) + lb
        return out + b"\x00"

    q = _qname("www.digikala.com")
    head = b"\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"  # flags 0100, QDCOUNT=1
    tail = b"\x00\x01\x00\x01"                                # QTYPE=A, QCLASS=IN
    return JunkProfile(
        "dns", "ماسک DNS (کوئری واقعی دامنه ایرانی)",
        [("r", 2), ("b", head + q + tail)], [("r", 2), ("b", head + q + tail)],
        AwgParams(jc=5, jmin=60, jmax=110),
        "بسته‌های مزاحم دقیقاً شبیه کوئری DNS به دامنه‌های داخلی — روی شبکه‌های موبایل و اینترنت‌های محدودشده بسیار مؤثر است.",
    )


def _p_icmp() -> JunkProfile:
    """Junk packets shaped like ICMP echo requests (ping) — survives UDP-strict throttling windows."""
    return JunkProfile(
        "icmp", "ماسک ICMP (پینگ)",
        [("b", b"\x08\x00"), ("r", 2), ("r", 2), ("r", 2), ("r", 40)],
        [("b", b"\x00\x00"), ("r", 2), ("r", 2), ("r", 2), ("r", 40)],
        AwgParams(jc=4, jmin=64, jmax=120),
        "بسته‌های مزاحم شبیه پینگ (Echo Request/Reply) — برای سخت‌گیرانه‌ترین لحظه‌های اختلال که TLS و QUIC ب‌بریده می‌شوند.",
    )


def _p_fortress() -> JunkProfile:
    """STRONGEST profile — randomized multi-layer mask, rebuilt fresh for every config:

    - I1: real QUIC v1 Initial carrying a ClientHello with a random always-trusted
      Iranian SNI (different SNI + QUIC level per generation -> no fixed fingerprint).
    - I2: large random junk packet (1100-1240 B) sized like a full TLS ClientHello.
    - Handshake mask: fully randomized H1-H4 magic headers (distinct, per config),
      real handshake junk (S1/S2) and a wider junk flood (Jc/Jmin/Jmax).

    This is the "put everything in" mode for the heaviest Iranian filtering:
    even DPI boxes that learned yesterday's fingerprint see a different one today.
    """
    import random

    sni = random.choice(IRAN_SNI_DOMAINS)
    level = random.choice([2, 3, 4])
    hs: list[int] = []
    while len(hs) < 4:
        v = random.randint(0x40000000, 0x7FFFFFF0)  # AWG spec: H1..H4 in [4, 2147483647]
        if v not in hs:
            hs.append(v)
    awg = AwgParams(
        jc=random.randint(5, 8), jmin=random.randint(56, 72), jmax=random.randint(110, 150),
        s1=random.randint(12, 40), s2=random.randint(48, 90),
        h1=hs[0], h2=hs[1], h3=hs[2], h4=hs[3],
    )
    return JunkProfile(
        "fortress", "فورترس — ماسک چندلایه تصادفی (قوی‌ترین)",
        build_quic_mask(sni, level), [("r", random.randint(1100, 1240))], awg,
        "قوی‌ترین حالت: ماسک QUIC با SNI داخلی + پکت بزرگ TLS + هدرهای تصادفی برای هر کانفیگ — مخصوص اختلال سنگین و دائمی.",
    )


PROFILE_BUILDERS = {
    "none": _p_none,
    "fortress": _p_fortress,
    "tls-fixed": _p_tls_fixed,
    "sip": _p_sip,
    "http-get": _p_http_get,
    "dns": _p_dns,
    "icmp": _p_icmp,
}


def resolve_profile(pid: str) -> JunkProfile:
    """Resolve a profile id to a built JunkProfile. Unknown ids fall back to tls-fixed."""
    pid = (pid or "").strip().lower()
    if pid.startswith("quic:"):
        sni = pid.split(":", 1)[1].strip().lstrip(".") or IRAN_SNI_DOMAINS[0]
        return _p_quic(sni)
    if pid == "quic":
        import random
        return _p_quic(random.choice(IRAN_SNI_DOMAINS))
    builder = PROFILE_BUILDERS.get(pid)
    if builder:
        return builder()
    return _p_tls_fixed()


def list_profiles() -> list[dict]:
    """Menu-ready profile list (pid + fa title). quic resolves to a concrete SNI."""
    out = []
    for pid in ("fortress", "none", "tls-fixed", "quic", "dns", "icmp", "sip", "http-get"):
        p = resolve_profile(pid)
        out.append({"pid": pid, "title": p.title_fa, "note": p.note_fa})
    return out


def awg_interface_lines(profile: JunkProfile) -> list[str]:
    """Full AWG [Interface] parameter block for a profile (S/J/H + I1/I2 templates)."""
    lines = profile.awg.render()
    if profile.i1:
        lines.append(f"I1 = {render_chunks(profile.i1)}")
    if profile.i2:
        lines.append(f"I2 = {render_chunks(profile.i2)}")
    return lines
