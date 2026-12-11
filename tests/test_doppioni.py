from pathlib import Path

import yaml

from scanner.doppioni import priorita, stessa_notizia
from scanner.fonti import Articolo
from scanner.telegram import post_telegram

CFG = yaml.safe_load((Path(__file__).parent.parent / "config" / "config.yaml").read_text(encoding="utf-8"))


def test_stessa_notizia_titoli_diversi():
    a = ("Sessant’anni del Sacchificio Industriale Sammarinese la Repubblica di San Marino celebra "
         "una storia di industria, innovazione e impresa")
    b = "San Marino, quattro francobolli per i 60 anni del Sacchificio Industriale Sammarinese"
    assert stessa_notizia(a, b)


def test_notizie_diverse_non_unite():
    assert not stessa_notizia("Virtus-Tre Fiori 2-1, decide Rossi", "Virtus-Fiorentino 4-5 nel posticipo")
    assert not stessa_notizia("Chiusura di strada Gaviano per lavori", "Festa di fine estate ad Acquaviva")


def test_priorita():
    assert priorita("San Marino RTV", CFG) < priorita("Insider", CFG) < priorita("Google News", CFG)


def test_post_con_altre_fonti():
    rtv = Articolo("Titolo", "https://rtv/x", "San Marino RTV", True)
    ins = Articolo("Altro titolo", "https://insider/y", "Insider", True)
    t = post_telegram(rtv, CFG, [ins])
    assert "Fonte: San Marino RTV\nAnche su: <a href=\"https://insider/y\">Insider</a>\n" in t


def test_silenzio_notturno():
    from datetime import datetime
    from scanner.__main__ import e_notte
    cfg = {"silenzio_notturno": {"dalle": 22, "alle": 7}}
    assert e_notte(cfg, datetime(2026, 11, 21, 23, 30))
    assert e_notte(cfg, datetime(2026, 11, 21, 3, 0))
    assert e_notte(cfg, datetime(2026, 11, 21, 6, 59))
    assert not e_notte(cfg, datetime(2026, 11, 21, 7, 0))
    assert not e_notte(cfg, datetime(2026, 11, 21, 21, 59))
    assert not e_notte({}, datetime(2026, 11, 21, 3, 0))


def test_post_whatsapp_ha_entrambi_i_canali():
    from scanner.telegram import post_whatsapp
    t = post_whatsapp(Articolo("Titolo", "https://rtv/x", "San Marino RTV", True), CFG)
    assert "WhatsApp: https://whatsapp.com/channel/" in t
    assert "Telegram: https://t.me/acquavivanews" in t


def test_forse_doppione_elly():
    from scanner.doppioni import forse_stessa_notizia
    a = ("Acquaviva, San Marino. Pattinaggio e raccolta fondi per Il Sogno di Elly "
         "Prima Pagina San Marino Sport Domenica 6 dicembre ad Acquaviva si è svolta la quinta edizione de Il Sogno di "
         "Elly, iniziativa della Federazione Sammarinese Roller Sports per realizzare un pattinodromo sul Titano.")
    b = ("San Marino, sport e musica nel ricordo di Elly Mattiuzzo: successo per la quinta edizione del gala "
         "Attualità In evidenza San Marino Sport, musica dal vivo e solidarietà nel ricordo di Elly Mattiuzzo. "
         "Grande partecipazione domenica 6 dicembre ad Acquaviva per la quinta edizione de Il Sogno di")
    assert forse_stessa_notizia(a, b)
    # due partite diverse della Virtus: nessun avviso
    c = "Tre Penne-Virtus, uno 0-0 che premia la Folgore Calcio Samm. Ai punti meglio i neroverdi, palo di Buonocunto"
    d = "San Marino. Calcio, Domagnano – Virtus 1-5 Sport La Virtus dilaga a Domagnano con la doppietta di Rossi"
    assert not forse_stessa_notizia(c, d)


def test_avviso_doppione_testo():
    from scanner.__main__ import avviso_doppione
    t = avviso_doppione({"titolo": "Il Sogno di Elly", "fonte": "GiornaleSM", "data": "2026-12-08T09:01:00+00:00"})
    assert t.startswith("⚠️ Possibile doppione") and "«Il Sogno di Elly» (GiornaleSM, 08/12 alle 10:01)" in t


def test_citazione_di_passaggio():
    import yaml as _y
    from scanner.__main__ import citato_di_passaggio
    from scanner.filtro import Filtro
    f = Filtro(_y.safe_load((Path(__file__).parent.parent / "config" / "keywords.yaml").read_text(encoding="utf-8")))
    titolo = "San Marino. Il Congresso di Stato vara un pacchetto di provvedimenti"
    corpo = ("Sicurezza intelligente, riforma della giustizia, nuove nomine. Scuola, opere pubbliche, sport e territorio: "
             "approvata una convenzione con M&B S.r.l. per interventi edilizi a Gualdicciolo. Altri dieci provvedimenti.")
    a = Articolo(titolo, "https://g/x", "GiornaleSM", True, nome_fonte_config="GiornaleSM")
    assert citato_di_passaggio(a, f"{titolo}\n{corpo}", titolo, False, f)
    # nel titolo: si pubblica
    t2 = "Gualdicciolo, al via i lavori della nuova piazza"
    assert not citato_di_passaggio(a, f"{t2}\n{corpo}", t2, False, f)
    # citato due volte: si pubblica
    corpo2 = corpo + " I lavori a Gualdicciolo inizieranno a marzo."
    assert not citato_di_passaggio(a, f"{titolo}\n{corpo2}", titolo, False, f)
    # "Castello di Acquaviva" conta una volta sola, non due
    assert f.citazioni("nel Castello di Acquaviva") == 1
    # atti ufficiali: mai da valutare
    o = Articolo("Ordinanza n.5-2026", "https://i/o", "Ordinanze", True, nome_fonte_config="Ordinanze Affari Interni")
    assert not citato_di_passaggio(o, "chiusura strada a Gualdicciolo", "Ordinanza n.5-2026", False, f)


def test_avviso_da_valutare():
    from scanner.__main__ import avviso_da_valutare
    t = avviso_da_valutare({"titolo": "Il Congresso vara", "fonte": "GiornaleSM", "url": "https://g/x",
                            "estratto": "…interventi edilizi a gualdicciolo…", "parola": "baldasserona"})
    assert t.startswith("📍 Da valutare") and "https://g/x" in t
    assert "nello specifico la parola «Baldasserona». Vuoi pubblicarla?" in t
