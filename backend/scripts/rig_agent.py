"""Reference on-rig telemetry agent (stdlib only, no dependencies).

Polls a local JSON telemetry endpoint on/near the rig and pushes signed
samples to CryptoMine's rig telemetry-ingest endpoint every INTERVAL
seconds. The local endpoint is whatever bridge converts your firmware's
native API (Antminer/Braiins/Whatsminer CGMiner RPC, hiveos, bare-metal
sensors...) into JSON with keys like:

    {"hashrate_ths": 187.5, "power_w": 3150, "board_temps": [60, 62, 64],
     "fan_rpm": 4100, "accepted_shares": 120, "rejected_shares": 3,
     "uptime_seconds": 86400}

The server parses keys flexibly (see apps/fleet/ingest.py), so close-enough
dialects work without changes here.

Configuration (environment):
    RIG_INGEST_URL       full ingest URL, e.g.
                         https://mine.example.com/api/v1/fleet/rigs/<rig-uuid>/telemetry-ingest/
    RIG_TELEMETRY_SECRET the rig's telemetry_secret (set in Django admin;
                         sent only as an HMAC, never in the body)
    LOCAL_TELEMETRY_URL  local JSON endpoint to poll (http://127.0.0.1:8080/stats.json)
    INTERVAL_SECONDS     push interval, default 30

Run:  python3 rig_agent.py
As a service, e.g. systemd or cron @reboot + a supervisor loop is enough:
the agent retries forever and never crashes on a network blip.
"""
import hashlib
import hmac
import json
import os
import sys
import time
import urllib.error
import urllib.request

INGEST_URL = os.environ.get("RIG_INGEST_URL", "")
SECRET = os.environ.get("RIG_TELEMETRY_SECRET", "")
LOCAL_URL = os.environ.get("LOCAL_TELEMETRY_URL", "")
INTERVAL = int(os.environ.get("INTERVAL_SECONDS", "30"))


def fetch_local_sample() -> dict:
    with urllib.request.urlopen(LOCAL_URL, timeout=5) as response:  # noqa: S310 - operator-configured URL
        return json.loads(response.read().decode("utf-8"))


def push_sample(sample: dict) -> None:
    body = json.dumps(sample).encode()
    signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
    request = urllib.request.Request(
        INGEST_URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "X-Signature": signature},
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 - operator-configured URL
        response.read()


def main() -> None:
    missing = [
        name
        for name, value in (
            ("RIG_INGEST_URL", INGEST_URL),
            ("RIG_TELEMETRY_SECRET", SECRET),
            ("LOCAL_TELEMETRY_URL", LOCAL_URL),
        )
        if not value
    ]
    if missing:
        raise SystemExit(f"Missing environment configuration: {', '.join(missing)}")

    print(f"rig_agent pushing {LOCAL_URL} -> {INGEST_URL} every {INTERVAL}s", flush=True)
    while True:
        try:
            push_sample(fetch_local_sample())
        except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
            print(f"rig_agent cycle failed (will retry): {exc}", file=sys.stderr, flush=True)
        time.sleep(INTERVAL)


if __name__ == "__main__":
    main()
