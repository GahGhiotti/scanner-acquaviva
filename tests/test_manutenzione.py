from scanner.__main__ import spiega_errore_telegram, controlla_fonti, FONTI_IN_ERRORE


class M:
    def __init__(self):
        self.diagnostica = {}


def test_spiega_token():
    assert "token" in spiega_errore_telegram('401: {"ok":false,"description":"Unauthorized"}')
    assert "amministratore" in spiega_errore_telegram("Telegram ha risposto 403: Forbidden")


def test_fonte_avvisa_dopo_tre_giri():
    m = M()
    FONTI_IN_ERRORE.clear()
    FONTI_IN_ERRORE["Libertas"] = "timeout"
    assert controlla_fonti(m) == [] and controlla_fonti(m) == []
    assert "Libertas" in controlla_fonti(m)[0]
    FONTI_IN_ERRORE.clear()
    assert controlla_fonti(m) == [] and m.diagnostica["fonti_ko"] == {}


def test_errore_di_rete_non_e_un_codice():
    assert "non risponde" in spiega_errore_telegram("ProxyError('Tunnel connection failed: 403 Forbidden')")


def test_scarta_e_ripensaci(monkeypatch):
    import scanner.__main__ as S
    chiamate = []
    coda = []

    def finto(token, metodo, dati):
        chiamate.append((metodo, dati))
        if metodo == "getUpdates":
            return coda.pop(0) if coda else []
        return {}
    monkeypatch.setattr(S, "chiama", finto)

    class Mem:
        ultimo_update = 0
        diagnostica = {}
        valutare_pendenti = {"k1": {"titolo": "T", "fonte": "F", "url": "https://x", "msg_id": 5}}

    def premi(dato, uid):
        coda.append([{"update_id": uid, "callback_query": {"id": "q", "from": {"id": 9}, "data": dato}}])
        return S.leggi_pulsanti("tok", "9", Mem, False)

    def ultimi_pulsanti():
        dati = [d for m, d in chiamate if m == "editMessageText"][-1]
        return [b["callback_data"] for b in dati.get("reply_markup", {}).get("inline_keyboard", [[]])[0]]

    assert premi("no:k1", 1) == [] and ultimi_pulsanti() == ["rip:k1"]
    assert premi("rip:k1", 2) == [] and ultimi_pulsanti() == ["pub:k1", "no:k1"]
    assert [a.titolo for a in premi("pub:k1", 3)] == ["T"] and ultimi_pulsanti() == []
    assert "k1" not in Mem.valutare_pendenti


def test_errore_rete_in_italiano():
    from scanner.__main__ import spiega_errore_rete
    e = "HTTPSConnectionPool(host='www.interni.sm', port=443): Max retries exceeded (Caused by ConnectTimeoutError(...))"
    assert spiega_errore_rete(e) == "il sito non risponde (tempo scaduto)"
    assert "guasto" in spiega_errore_rete("503 Server Error: Service Unavailable")


def test_limite_per_fonte():
    from datetime import datetime, timedelta, timezone
    m = M()
    t = datetime(2027, 1, 2, 0, 0, tzinfo=timezone.utc)
    FONTI_IN_ERRORE.clear()
    FONTI_IN_ERRORE["Ordinanze Affari Interni"] = "tempo scaduto"
    cfg = {"fonti": [{"nome": "Ordinanze Affari Interni", "avviso_dopo_ore": 12}]}
    ore = 0
    def giro():
        nonlocal ore
        ore += 1
        return controlla_fonti(m, cfg, t + timedelta(hours=ore))
    for _ in range(11):
        assert giro() == []
    assert giro()                      # ora 12: primo avviso
    for _ in range(23):
        assert giro() == []            # stesso errore: silenzio per 24 ore
    assert giro()                      # ora 36: promemoria
    FONTI_IN_ERRORE["Ordinanze Affari Interni"] = "il sito ha un guasto interno"
    assert giro()                      # errore diverso: avviso subito
    FONTI_IN_ERRORE.clear()
    assert giro() == [] and m.diagnostica["avvisi_fonti"] == {}


def test_ordinanze_anno_nuovo_non_ancora_pubblicato(monkeypatch):
    import requests
    from scanner import fonti as F

    class R:
        def __init__(self, url, code):
            self.url, self.status_code, self.text = url, code, '<a href="Ordinanza1.pdf" aria-label="Ordinanza n.1-2026">x</a>'

    def finto(url):
        if "2027" in url:
            e = requests.HTTPError("404"); e.response = R(url, 404); raise e
        return R(url, 200)
    monkeypatch.setattr(F, "scarica", finto)
    arts = F.leggi_ordinanze({"nome": "Ordinanze Affari Interni"}, 2027)
    assert len(arts) == 1 and "2026" in arts[0].url or "Ordinanza1" in arts[0].url
def test_pulsanti_link(monkeypatch):
    import scanner.__main__ as S
    from scanner.telegram import tastiera
    monkeypatch.setitem(S.NOME_BOT, "username", "Acquavivanews_bot")
    assert tastiera([("✅ Pubblica", "pub:k1")])["inline_keyboard"][0][0]["url"] == \
        "https://t.me/Acquavivanews_bot?start=pub_k1"
    coda, chiamate = [], []

    def finto(token, metodo, dati):
        chiamate.append(metodo)
        return coda.pop(0) if metodo == "getUpdates" and coda else ([] if metodo == "getUpdates" else {})
    monkeypatch.setattr(S, "chiama", finto)

    class Mem:
        ultimo_update = 0
        diagnostica = {}
        valutare_pendenti = {"k1": {"titolo": "T", "fonte": "F", "url": "https://x", "msg_id": 5, "link": True}}
    coda.append([{"update_id": 7, "message": {"message_id": 30, "from": {"id": 9}, "text": "/start pub_k1"}}])
    assert [a.titolo for a in S.leggi_pulsanti("tok", "9", Mem, False)] == ["T"]
    assert "deleteMessage" in chiamate


