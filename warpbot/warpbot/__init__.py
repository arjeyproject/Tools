"""WARP Bot — Production-Grade Cloudflare WARP WireGuard config factory.

Modules:
    config        settings loader (.env)
    db            SQLite (WAL) storage: account pool + endpoint double buffers
    endpoints     official WARP ranges / ports + candidate generators
    handshake     real WireGuard Noise_IKpsk2 handshake build / verify / probe
    warp_api      real Cloudflare WARP registration engine
    account_pool  background account pool worker (jitter + exponential backoff)
    scanner       dual-stack async scanner (IPv4+IPv6) with atomic swap & self-heal
    uri_builder   v2rayNG wireguard:// URI builder (anti-DPI noise params)
    selector      one-click weighted config-set selection (<200 ms)
    webapi        aiohttp API: agent push receiver + configs delivery
    telegram_bot  aiogram 3 one-click Telegram delivery
"""

__version__ = "1.0.0"
