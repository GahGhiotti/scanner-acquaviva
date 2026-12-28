"""Prova dal vivo: ascolta il bot per 6 minuti e registra tutto in data/sonda.json."""
import json, os, time, requests
from datetime import datetime, timezone

T = os.environ["TELEGRAM_BOT_TOKEN"]
mem = json.load(open("data/seen.json"))
offset = mem.get("ultimo_update", 0) + 1
log = []

def api(m, d=None, t=40):
    try:
        r = requests.post(f"https://api.telegram.org/bot{T}/{m}", json=d or {}, timeout=t)
        return r.status_code, r.json()
    except Exception as e:
        return 0, {"errore": str(e)[:200]}

def ora():
    return datetime.now(timezone.utc).strftime("%H:%M:%S")

c, me = api("getMe"); log.append({"t": ora(), "getMe": me.get("result", me).get("username") if isinstance(me.get("result"), dict) else me})
fine = time.time() + 360
while time.time() < fine:
    _, info = api("getWebhookInfo")
    r = info.get("result", {})
    c, up = api("getUpdates", {"offset": offset, "timeout": 25, "allowed_updates": ["message", "callback_query"]})
    voce = {"t": ora(), "coda_prima": r.get("pending_update_count"), "webhook": r.get("url"),
            "ultimo_errore_webhook": r.get("last_error_message"), "stato": c}
    if c != 200:
        voce["errore"] = up
    else:
        voce["ricevuti"] = [{"id": u["update_id"], "tipo": [k for k in u if k != "update_id"],
                             "testo": (u.get("message") or {}).get("text"),
                             "dato": (u.get("callback_query") or {}).get("data")} for u in up.get("result", [])]
    log.append(voce)
    time.sleep(3)
json.dump(log, open("data/sonda.json", "w"), ensure_ascii=False, indent=1)
