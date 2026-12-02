"""V6.9 one-shot — inject the 2026-12-02 Iranian user report as REAL telemetry.

Run ONLY while the bot container is stopped (single-writer store):
  docker compose run --rm --entrypoint "" telegram_bot python /app/app/bot/inject_v69.py

What it does:
  1. Records the user's MahsaNG test: 4 engage IPv4 relays DEAD (-1ms), the
     IPv6 path ALIVE (1315ms) — via the engine's own feedback path so the
     ranking, demotion and re-sorting behave exactly like a button press.
  2. Enqueues every eligible IPv4 pool relay into the Iran urgent queue —
     the Iranian worker verifies them from inside Iran as soon as it is
     back online and the ranking becomes Iran-aware again.
  3. Renders the ready-to-run Iran probe agent (real panel URL + token) to
     /app/data/iran_probe_generated.py for the admin to run on any Iranian
     connection.
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/app")

from app.bot.store import PersistentHubStore
from app.bot.bg_engine import BackgroundScannerEngine
from app.bot.iran_gate import IranGate
from app.bot.ir_probe_agent import render_agent_script

# From the user's MahsaNG screenshot (2026-12-02, mobile 5G, Iran):
V4_DEAD = [
    "162.159.192.87:2408",
    "162.159.195.211:2408",
    "162.159.192.127:2408",
    "188.114.98.21:2408",
]
V6_ALIVE = "[2606:4700:d1::6b80:abf7:20f9:47d6]:7152"


def main() -> None:
    store = PersistentHubStore()
    eng = BackgroundScannerEngine(store)

    print("== 1) user feedback (global path — op was 'auto') ==")
    for ep in V4_DEAD:
        r = eng.record_user_feedback(ep, False)
        print("  dead:", ep, "->", r)
    r = eng.record_user_feedback(V6_ALIVE, True)
    print("  alive:", V6_ALIVE, "->", r)

    print("== 2) Iran urgent queue ==")
    cands: list[str] = []
    for key in ("manual_warp_v4_pool", "warp_v4_pool"):
        for e in store.data.get(key, []):
            ep = str(e.get("endpoint") or "")
            if (ep and ep not in cands and e.get("enabled", True)
                    and int(e.get("ir_fails") or 0) < 3):
                cands.append(ep)
    added = IranGate(store).enqueue_urgent(cands[:80])
    print(f"  enqueued {added} relays (candidates: {len(cands)}); "
          f"pending urgent: {len(store.data.get('ir_urgent') or [])}")

    print("== 3) Iran probe agent script ==")
    cfg = store.data.get("settings") or {}
    url = str(cfg.get("webapp_url") or "").strip()
    tok = str(cfg.get("probe_token") or "").strip()
    if url and tok:
        with open("/app/data/iran_probe_generated.py", "w", encoding="utf-8") as f:
            f.write(render_agent_script(url, tok))
        print("  written -> /app/data/iran_probe_generated.py (panel:", url + ")")
    else:
        print("  SKIPPED — webapp_url or probe_token missing")

    print("== 4) ranking after injection ==")
    for fam in (4, 6):
        tops = eng._family_candidates(fam)[:5]
        print(f"  v{fam}:", [(c.get("endpoint"), c.get("ir_ok"),
                                c.get("ir_fails")) for c in tops])


if __name__ == "__main__":
    main()
