import sys, json, requests
BASE = "http://127.0.0.1:8000"
INGEST_URL = f"{BASE}/ingest"
WHOAMI_URL = f"{BASE}/whoami"

def main():
    try:
        print("[shipper] whoami ->", requests.get(WHOAMI_URL, timeout=3).text,
              file=sys.stderr, flush=True)
    except Exception as e:
        print("[shipper] whoami failed:", e, file=sys.stderr, flush=True)

    sent = 0
    for line in sys.stdin:
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        obj = json.loads(line)
        r = requests.post(INGEST_URL, json=obj, timeout=5)
        r.raise_for_status()
        sent += 1
        if sent % 10 == 0:
            print(f"[shipper] ok -> {r.text}", file=sys.stderr, flush=True)

if __name__ == "__main__":
    main()
