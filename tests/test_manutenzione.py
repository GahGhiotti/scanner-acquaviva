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
