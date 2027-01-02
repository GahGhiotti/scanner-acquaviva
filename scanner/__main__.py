"""Scanner Acquaviva Notizie.

Uso:
    python -m scanner              giro normale: cerca e pubblica
    python -m scanner --prova      cerca e mostra cosa pubblicherebbe, senza inviare né salvare
    python -m scanner --semina     segna come visto tutto ciò che c'è ora, senza pubblicare
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

import yaml

from . import fonti as F
from .doppioni import forse_stessa_notizia, priorita, stessa_notizia
from .filtro import Filtro, estratto
from .memoria import Memoria
from .telegram import NOME_BOT, ULTIMO_ERRORE, tastiera, categoria, chiama, invia, post_telegram, post_whatsapp

RADICE = Path(__file__).resolve().parent.parent


def carica_yaml(nome: str) -> dict:
    return yaml.safe_load((RADICE / "config" / nome).read_text(encoding="utf-8"))


def raccogli(cfg: dict, memoria: Memoria, forza_arengo: bool) -> list[F.Articolo]:
    tutti: list[F.Articolo] = []
    for fonte in cfg["fonti"]:
        nome = fonte["nome"]
        inizio = time.monotonic()
        try:
            if fonte["tipo"] == "rss":
                trovati = F.leggi_rss(fonte)
            elif fonte["tipo"] == "ordinanze":
                trovati = F.leggi_ordinanze(fonte, datetime.now(timezone.utc).year)
            elif fonte["tipo"] == "arengo":
                ore = memoria.ore_da("arengo")
                if not forza_arengo and ore < fonte.get("ogni_ore", 20):
                    print(f"- {nome}: controllate {ore:.0f} ore fa, salto")
                    continue
                anno = datetime.now(timezone.utc).year
                trovati = F.leggi_arengo(fonte, anno)
                memoria.segna_giro("arengo")
            else:
                print(f"- {nome}: tipo sconosciuto {fonte['tipo']!r}")
                continue
        except Exception as e:  # una fonte rotta non ferma le altre
            print(f"! {nome}: errore ({e})")
            FONTI_IN_ERRORE[nome] = spiega_errore_rete(str(e))
            continue
        nuova = f"fonte:{nome}" not in memoria.ultimo
        for art in trovati:
            art.nome_fonte_config = nome
            art.fonte_nuova = nuova  # fonte appena aggiunta: al primo giro non pubblica
        memoria.ultimo[f"fonte:{nome}"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        durata = time.monotonic() - inizio
        print(f"- {nome}: {len(trovati)} elementi letti in {durata:.0f} s" + (" (fonte nuova: semina)" if nuova else ""))
        tutti.extend(trovati)
    return tutti


def e_notte(cfg: dict, ora: datetime | None = None) -> bool:
    """True nelle ore di silenzio (config: silenzio_notturno), all'ora di San Marino."""
    sn = cfg.get("silenzio_notturno")
    if not sn:
        return False
    ora = ora or datetime.now(ZoneInfo("Europe/San_Marino"))
    h = ora.hour
    da, a = sn["dalle"], sn["alle"]
    return (da <= h or h < a) if da > a else (da <= h < a)


# Fonti in cui ogni citazione conta (atti ufficiali): mai "da valutare".
FONTI_UFFICIALI = ("Ordinanze Affari Interni", "Consiglio Grande e Generale")


def citato_di_passaggio(art: F.Articolo, testo: str, testa: str, sportivo: bool, filtro: Filtro) -> bool:
    """True se il castello non è nel titolo/prime righe: allora decide Gah con i pulsanti."""
    if sportivo or art.nome_fonte_config in FONTI_UFFICIALI:
        return False  # lo sport ha già le sue regole sul titolo; gli atti ufficiali contano sempre
    return not filtro.controlla(testa, art.sammarinese)


def avviso_da_valutare(d: dict) -> str:
    return (
        "📍 Da valutare (non pubblicata sul canale)\n"
        f"«{d['titolo']}» — {d['fonte']}\n"
        f"{d.get('estratto', '')}\n"
        f"{d['url']}\n"
        f"Il castello non è nel titolo né nelle prime righe; citato {d.get('volte', 1)} volta/e, parola «{d.get('parola', '').title()}». "
        "Vuoi pubblicarla?"
    )


def adesso_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def leggi_pulsanti(token: str, privato: str, memoria: Memoria, notte: bool) -> list[F.Articolo]:
    """Legge i pulsanti Pubblica/Scarta premuti da Gah e aggiorna i suoi messaggi.

    Restituisce gli articoli da pubblicare. Il bot non è sempre acceso: i pulsanti
    vengono letti al giro successivo (al massimo un'ora dopo).
    """
    approvati = []
    # Avvisi inviati con i vecchi pulsanti: li trasformiamo in pulsanti-link (una volta sola).
    if NOME_BOT["username"]:
        for chiave, d in memoria.valutare_pendenti.items():
            if not d.get("link") and d.get("msg_id"):
                tasti = [("↩️ Ripensaci", f"rip:{chiave}")] if d.get("scartata") else pulsanti_valutare(chiave)
                if chiama(token, "editMessageReplyMarkup", {"chat_id": privato, "message_id": d["msg_id"],
                                                            "reply_markup": tastiera(tasti)}) is not None:
                    d["link"] = True
    # Quanti pulsanti/messaggi aspettano PRIMA che li leggiamo: se è 0 anche dopo
    # un tasto premuto, qualcun altro li ha già presi con lo stesso token.
    prima = (chiama(token, "getWebhookInfo", {}) or {}).get("pending_update_count")
    # Attesa di 20 secondi: se un altro programma sta leggendo lo stesso bot nello stesso
    # momento, Telegram risponde "Conflict" e lo sappiamo (diagnostica).
    aggiornamenti = chiama(token, "getUpdates", {
        "timeout": 20, "allowed_updates": ["message", "callback_query"],
    })
    if aggiornamenti is None and "webhook" in ULTIMO_ERRORE.get("getUpdates", "").lower():
        # Un webhook attivo impedisce getUpdates: lo togliamo e riproviamo.
        chiama(token, "deleteWebhook", {"drop_pending_updates": False})
        aggiornamenti = chiama(token, "getUpdates", {
            "timeout": 0, "allowed_updates": ["message", "callback_query"],
        })
    # Senza "offset" Telegram consegna tutto ciò che non è ancora confermato.
    # (Con l'offset salvato, quando Telegram ricomincia la numerazione da un numero
    # più basso, i nuovi tocchi venivano scartati senza mai arrivare.)
    # Ora confermiamo quelli ricevuti, così non tornano al giro dopo.
    if aggiornamenti:
        massimo = max(u.get("update_id", 0) for u in aggiornamenti)
        chiama(token, "getUpdates", {"offset": massimo + 1, "timeout": 0})
    info = chiama(token, "getWebhookInfo", {}) or {}
    memoria.diagnostica["pulsanti"] = {
        "quando": adesso_iso(),
        "webhook": info.get("url", ""),
        "in_coda_prima": prima,
        "in_coda": info.get("pending_update_count"),
        "tipi_permessi": info.get("allowed_updates"),
        "aggiornamenti": None if aggiornamenti is None else len(aggiornamenti),
        "tipi": sorted({k for u in (aggiornamenti or []) for k in u if k != "update_id"}),
        "messaggi": [((u.get("message") or {}).get("text") or "")[:40] for u in (aggiornamenti or []) if "message" in u][:5],
        "errore": ULTIMO_ERRORE.get("getUpdates", ""),
    }
    aggiornamenti = aggiornamenti or []
    for u in aggiornamenti:
        memoria.ultimo_update = u.get("update_id", 0)
        q = u.get("callback_query")
        msg = u.get("message") or {}
        testo = msg.get("text") or ""
        if q and str(q.get("from", {}).get("id")) == str(privato):
            azione, _, chiave = (q.get("data") or "").partition(":")
            chiama(token, "answerCallbackQuery", {"callback_query_id": q["id"]})
        elif testo.startswith("/start ") and str(msg.get("from", {}).get("id")) == str(privato):
            # pulsante-link: "/start pub_<chiave>". Il messaggio di servizio lo cancelliamo.
            azione, _, chiave = testo[7:].strip().partition("_")
            chiama(token, "deleteMessage", {"chat_id": privato, "message_id": msg.get("message_id")})
        else:
            continue
        d = memoria.valutare_pendenti.get(chiave)
        if not d:
            continue
        scartata = d.get("scartata", False)
        if azione == "rip" and scartata:
            # Ripensamento: torna l'avviso originale con Pubblica/Scarta.
            d.pop("scartata", None)
            print(f"  pulsante: ripensamento — {d['titolo']}")
            modifica(token, privato, d, avviso_da_valutare(d), pulsanti_valutare(chiave))
            continue
        if scartata or azione not in ("pub", "no"):
            continue  # pulsante vecchio, già gestito
        if azione == "pub":
            memoria.valutare_pendenti.pop(chiave)
            approvati.append(da_dizionario(d))
            esito = "✅ Sarà pubblicata al mattino" if notte else "✅ Pubblicata sul canale"
            pulsanti = None
        else:
            d["scartata"] = True  # resta in memoria 7 giorni, per poterci ripensare
            esito = "❌ Scartata"
            pulsanti = [("↩️ Ripensaci", f"rip:{chiave}")]
        print(f"  pulsante: {esito} — {d['titolo']}")
        modifica(token, privato, d, f"{esito}\n«{d['titolo']}» — {d['fonte']}\n{d['url']}", pulsanti)
    return approvati


def pulsanti_valutare(chiave: str) -> list[tuple[str, str]]:
    return [("✅ Pubblica", f"pub:{chiave}"), ("❌ Scarta", f"no:{chiave}")]


def modifica(token: str, privato: str, d: dict, testo: str, pulsanti: list[tuple[str, str]] | None) -> None:
    dati = {"chat_id": privato, "message_id": d.get("msg_id"), "text": testo,
            "link_preview_options": {"is_disabled": True}}
    if pulsanti:
        dati["reply_markup"] = tastiera(pulsanti)
    chiama(token, "editMessageText", dati)


def forse_doppione(art: F.Articolo, pubblicati: list[dict]) -> dict | None:
    """Un post già uscito che forse parla della stessa notizia (solo per avvisare)."""
    nuovo = f"{art.titolo} {art.etichette}"
    for p in reversed(pubblicati):
        for a in p["articoli"]:
            if forse_stessa_notizia(nuovo, f"{a['titolo']} {a.get('etichette', '')}"):
                return {**a, "data": p.get("data", "")}
    return None


def avviso_doppione(sospetto: dict) -> str:
    quando = ""
    try:
        d = datetime.fromisoformat(sospetto["data"]).astimezone(ZoneInfo("Europe/San_Marino"))
        quando = f", {d:%d/%m alle %H:%M}"
    except (KeyError, ValueError):
        pass
    return (
        "⚠️ Possibile doppione\n"
        "Il prossimo post forse parla della stessa notizia già pubblicata:\n"
        f"«{sospetto['titolo']}» ({sospetto['fonte']}{quando})\n"
        "Se è così, su WhatsApp puoi saltarlo."
    )


FONTI_IN_ERRORE: dict[str, str] = {}
GIRI_PRIMA_DI_AVVISARE = 3  # una fonte che non risponde per 3 giri di fila (3 ore)
RIPETI_OGNI_ORE = 24  # stesso errore già segnalato: promemoria ogni 24 ore


def spiega_errore_rete(errore: str) -> str:
    """Errore tecnico di un sito → frase semplice in italiano."""
    e = errore.lower()
    m = re.search(r"\b([45]\d\d)\b", e)
    if "timeout" in e or "timed out" in e or "connecttimeout" in e:
        return "il sito non risponde (tempo scaduto)"
    if "name or service" in e or "nameresolution" in e or "getaddrinfo" in e or "resolve" in e:
        return "il sito non si trova (indirizzo non raggiungibile)"
    if "connection refused" in e or "connection reset" in e or "connection aborted" in e:
        return "il sito rifiuta la connessione"
    if "ssl" in e or "certificate" in e:
        return "il sito ha un problema con il certificato di sicurezza"
    if m and m.group(1) in ("403", "401"):
        return "il sito blocca l'accesso allo scanner"
    if m and m.group(1) == "404":
        return "la pagina non esiste più (forse il sito ha cambiato indirizzo)"
    if m and m.group(1).startswith("5"):
        return "il sito ha un guasto interno"
    if "parse" in e or "xml" in e or "syntax" in e:
        return "il sito risponde ma in un formato che lo scanner non riesce a leggere"
    return "errore sconosciuto: " + errore[:80]


def spiega_errore_telegram(errore: str) -> str:
    e = errore.lower()
    m = re.search(r"(?:^|risposto )(\d{3})\b", e)
    codice = m.group(1) if m else ""
    if codice == "401":
        return ("il token del bot Telegram non è valido (revocato o copiato male). "
                "Va aggiornato il segreto TELEGRAM_BOT_TOKEN su GitHub.")
    if codice == "403":
        return "il bot non ha più il permesso di scrivere nel canale (forse non è più amministratore)."
    if codice == "400" and "chat not found" in e:
        return "il canale Telegram non viene trovato: controlla il segreto TELEGRAM_CHAT_ID."
    if codice == "429":
        return "Telegram ha bloccato temporaneamente il bot per troppi messaggi."
    return f"Telegram non risponde come dovrebbe ({errore[:120]})."


def controlla_fonti(memoria: Memoria, cfg: dict | None = None, adesso: datetime | None = None) -> list[str]:
    """Conta da quanti giri di fila ogni fonte è in errore e decide se avvisare.

    Si avvisa quando la fonte supera la soglia (3 ore, o quella della fonte nel config).
    Poi: se l'errore è lo stesso già segnalato, un promemoria ogni 24 ore;
    se l'errore cambia, un avviso subito."""
    adesso = adesso or datetime.now(timezone.utc)
    ko = memoria.diagnostica.setdefault("fonti_ko", {})
    avvisi = memoria.diagnostica.setdefault("avvisi_fonti", {})
    for nome in list(ko):
        if nome not in FONTI_IN_ERRORE:
            del ko[nome]  # tornata a funzionare
            avvisi.pop(nome, None)
    problemi = []
    for nome, errore in FONTI_IN_ERRORE.items():
        ko[nome] = ko.get(nome, 0) + 1
        limite = next((f.get("avviso_dopo_ore") for f in (cfg or {}).get("fonti", []) if f.get("nome") == nome), None)
        if ko[nome] < (limite or GIRI_PRIMA_DI_AVVISARE):
            continue
        prec = avvisi.get(nome)
        if prec and prec.get("errore") == errore:
            try:
                passate = (adesso - datetime.fromisoformat(prec["quando"])).total_seconds() / 3600
            except (KeyError, ValueError):
                passate = RIPETI_OGNI_ORE
            if passate < RIPETI_OGNI_ORE - 0.5:  # mezz'ora di margine sugli orari dei giri
                continue
        avvisi[nome] = {"errore": errore, "quando": adesso.isoformat(timespec="seconds")}
        problemi.append(f"la fonte «{nome}» non risponde da {ko[nome]} ore ({errore}).")
    return problemi


def segnala_manutenzione(token: str, privato: str, problemi: list[str], silenzioso: bool = False) -> None:
    """Avviso ogni giro finché c'è il problema: su Telegram in privato (se il bot funziona)
    e come errore del giro su GitHub, che manda una email."""
    testo = "🛠 MANUTENZIONE RICHIESTA\nScanner in sospeso perché:\n" + "\n".join(f"• {p}" for p in problemi)
    for p in problemi:
        print(f"::error title=Manutenzione richiesta::Scanner in sospeso perché {p}")
    if token and privato:
        try:
            if silenzioso:  # di notte: arriva senza suono né vibrazione
                chiama(token, "sendMessage", {"chat_id": privato, "text": testo, "disable_notification": True})
            else:
                invia(token, privato, testo, html_mode=False)
        except Exception:
            pass  # se Telegram è il problema, resta l'email di GitHub


def in_dizionario(art: F.Articolo) -> dict:
    return {"titolo": art.titolo, "url": art.url, "fonte": art.fonte,
            "nome_fonte_config": art.nome_fonte_config, "parola": art.parola, "etichette": art.etichette,
            "corpo": art.corpo}


def da_dizionario(d: dict) -> F.Articolo:
    return F.Articolo(d["titolo"], d["url"], d["fonte"], True,
                      parola=d.get("parola", ""), nome_fonte_config=d.get("nome_fonte_config", ""),
                      etichette=d.get("etichette", ""), corpo=d.get("corpo", ""))


def test_messaggio(cfg: dict) -> int:
    """Verifica i segreti: il bot scrive in privato a Gah un esempio di post per WhatsApp."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    privato = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")
    print("TELEGRAM_BOT_TOKEN:", "presente" if token else "MANCANTE")
    print("TELEGRAM_CHAT_ID:", "presente" if os.environ.get("TELEGRAM_CHAT_ID") else "MANCANTE")
    print("TELEGRAM_ADMIN_CHAT_ID:", "presente" if privato else "MANCANTE")
    if not (token and privato):
        return 1
    esempio = F.Articolo(
        "Esempio: Virtus-Tre Fiori 2-1", "https://www.sanmarinortv.sm/sport", "San Marino RTV", True, parola="virtus"
    )
    try:
        invia(token, privato, "✅ Test riuscito: d'ora in poi ricevi qui la versione per WhatsApp di ogni post.", html_mode=False)
        invia(token, privato, post_whatsapp(esempio, cfg), html_mode=False)
    except Exception as e:
        print(f"Invio non riuscito: {e}")
        return 1
    print("Messaggio di prova inviato.")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--prova", action="store_true", help="non invia e non salva")
    ap.add_argument("--semina", action="store_true", help="segna tutto come visto senza pubblicare")
    ap.add_argument("--test-messaggio", action="store_true", help="manda un messaggio di prova in privato")
    args = ap.parse_args()

    if args.test_messaggio:
        return test_messaggio(carica_yaml("config.yaml"))

    cfg = carica_yaml("config.yaml")
    filtro = Filtro(carica_yaml("keywords.yaml"))
    memoria = Memoria(RADICE / "data" / "seen.json")
    # Al primo giro vero non si pubblica nulla: si segna come visto ciò che esiste già.
    semina = args.semina or (not memoria.inizializzata and not args.prova)
    if semina:
        print("MODALITÀ SEMINA: segno come già visto tutto ciò che esiste ora, senza pubblicare.")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    canale = os.environ.get("TELEGRAM_CHAT_ID", "")
    privato = os.environ.get("TELEGRAM_ADMIN_CHAT_ID", "")  # facoltativo: copia per WhatsApp
    if not args.prova and not semina and not (token and canale):
        segnala_manutenzione("", "", ["mancano i segreti TELEGRAM_BOT_TOKEN e/o TELEGRAM_CHAT_ID su GitHub."])
        return 1
    problemi: list[str] = []
    io = None if args.prova else chiama(token, "getMe", {})
    if io:
        NOME_BOT["username"] = io.get("username", "")
    if not args.prova and io is None:
        # Senza bot non si può pubblicare: si salta il giro, così le notizie restano
        # da pubblicare e usciranno appena il bot torna a funzionare.
        segnala_manutenzione(token, privato, [spiega_errore_telegram(ULTIMO_ERRORE.get("getMe", ""))])
        return 1

    # Le fonti presenti fin dal primo giro (20/11/2026) sono già state seminate.
    if memoria.inizializzata and not any(k.startswith("fonte:") for k in memoria.ultimo):
        for n in ("San Marino RTV", "GiornaleSM", "Insider", "Libertas", "Google News", "Consiglio Grande e Generale"):
            memoria.ultimo[f"fonte:{n}"] = "2026-11-20T14:44:12+00:00"

    articoli = raccogli(cfg, memoria, forza_arengo=semina or args.prova)
    limite_eta = datetime.now(timezone.utc) - timedelta(days=cfg.get("eta_massima_giorni", 3))

    t0 = time.monotonic()
    da_valutare: list[dict] = []
    da_pubblicare: list[tuple[F.Articolo, str]] = []
    visti_ora: set[str] = set()
    for art in articoli:
        if memoria.gia_visto(art.url, art.titolo) or art.url in visti_ora:
            continue
        visti_ora.add(art.url)
        if semina or (art.fonte_nuova and not args.prova):
            memoria.segna(art.url, art.titolo)
            continue
        if art.controlla_eta and art.data and art.data < limite_eta:
            memoria.segna(art.url, art.titolo)
            continue
        sportivo = categoria(art, cfg)[1].startswith("Sport")
        testa = f"{art.titolo} {art.etichette}"  # titolo + prime righe del giornale
        testo = f"{art.titolo}\n{art.testo}"
        parola = filtro.controlla(testo, art.sammarinese, sportivo, testa, art.titolo)
        if not parola and art.testo_completo:
            time.sleep(0.5)
            completo = art.testo_completo()
            art.corpo = completo[:1500]
            testo = f"{art.titolo}\n{completo}"
            parola = filtro.controlla(testo, art.sammarinese, sportivo, testa, art.titolo)
        memoria.segna(art.url, art.titolo)
        if parola:
            art.parola = parola
            if citato_di_passaggio(art, testo, testa, sportivo, filtro):
                print(f"  [da valutare] {art.fonte}: {art.titolo}")
                da_valutare.append({**in_dizionario(art), "estratto": estratto(testo, parola), "volte": filtro.citazioni(testo)})
                continue
            da_pubblicare.append((art, f"{parola}: {estratto(testo, parola)}"))

    print(f"Controllo degli articoli finito in {time.monotonic() - t0:.0f} s")
    da_pubblicare.sort(key=lambda x: x[0].data or datetime.min.replace(tzinfo=timezone.utc))

    # Citazioni di passaggio: non vanno sul canale, Gah le riceve in privato.
    if e_notte(cfg) and not args.prova:
        memoria.valutare_in_attesa.extend(da_valutare)
    elif not args.prova:
        for d in memoria.valutare_in_attesa + da_valutare:
            if privato:
                chiave = hashlib.md5(d["url"].encode()).hexdigest()[:12]
                try:
                    mid = invia(token, privato, avviso_da_valutare(d), html_mode=False,
                                pulsanti=pulsanti_valutare(chiave))
                    memoria.valutare_pendenti[chiave] = {**d, "msg_id": mid, "inviato": adesso_iso(), "link": bool(NOME_BOT["username"])}
                except Exception as e:
                    print(f"  ! avviso 'da valutare' non inviato ({e})")
        memoria.valutare_in_attesa = []

    # Pulsanti premuti da Gah sugli avvisi "da valutare" (dal giro precedente a ora).
    if not args.prova and privato:
        for art in leggi_pulsanti(token, privato, memoria, e_notte(cfg)):
            da_pubblicare.append((art, "pubblicata da Gah"))

    if e_notte(cfg) and not args.prova:
        for art, _ in da_pubblicare:
            memoria.in_attesa.append(in_dizionario(art))
        print(f"Silenzio notturno: {len(da_pubblicare)} notizie messe da parte, "
              f"in attesa in tutto: {len(memoria.in_attesa)}. Escono al mattino.")
        da_pubblicare = []
    elif memoria.in_attesa:
        print(f"Pubblico anche {len(memoria.in_attesa)} notizie rimaste in attesa.")
        da_pubblicare = [(da_dizionario(d), d.get("parola", "in attesa")) for d in memoria.in_attesa] + da_pubblicare
        if not args.prova:
            memoria.in_attesa = []

    massimo = cfg.get("max_post_per_giro", 10)
    if len(da_pubblicare) > massimo:
        print(f"Trovati {len(da_pubblicare)} articoli: ne pubblico {massimo}, gli altri al prossimo giro.")
        if not args.prova:
            memoria.in_attesa.extend(in_dizionario(art) for art, _ in da_pubblicare[massimo:])
        da_pubblicare = da_pubblicare[:massimo]

    print(f"\nDa pubblicare: {len(da_pubblicare)}")
    # Le fonti più importanti per prime: se la stessa notizia arriva da più giornali,
    # il post è quello della fonte principale e gli altri compaiono come "Anche su".
    da_pubblicare.sort(key=lambda x: priorita(x[0].nome_fonte_config, cfg))
    adesso = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for art, motivo in da_pubblicare:
        print(f"  [{motivo}] {art.fonte}: {art.titolo}\n    {art.url}")
        gia = next(
            (p for p in memoria.pubblicati if any(stessa_notizia(a["titolo"], art.titolo) for a in p["articoli"])),
            None,
        )
        if gia:
            gia["articoli"].append(in_dizionario(art))
            gia["articoli"].sort(key=lambda a: priorita(a.get("nome_fonte_config", ""), cfg))
            print(f"    stessa notizia di un post già uscito: aggiungo la fonte \"{art.fonte}\" a quel post")
            if args.prova:
                continue
            articoli_post = [da_dizionario(a) for a in gia["articoli"]]
            principale = articoli_post[0]
            try:
                invia(token, canale, post_telegram(principale, cfg, articoli_post[1:]),
                      anteprima=principale.url, modifica_id=gia["id"])
            except Exception as e:  # es. post cancellato a mano: non riprovare all'infinito
                print(f"  ! non riesco a modificare il post esistente ({e})")
            time.sleep(cfg.get("pausa_messaggi", 3))
            continue
        if args.prova:
            memoria.pubblicati.append({"id": None, "data": adesso, "articoli": [in_dizionario(art)]})
            continue
        sospetto = forse_doppione(art, memoria.pubblicati)
        if sospetto:
            print(f"    forse doppione di: {sospetto['titolo']} ({sospetto['fonte']})")
        try:
            mid = invia(token, canale, post_telegram(art, cfg), anteprima=art.url)
            memoria.pubblicati.append({"id": mid, "data": adesso, "articoli": [in_dizionario(art)]})
            if privato:
                if sospetto:  # messaggio separato, così la copia per WhatsApp resta pulita
                    invia(token, privato, avviso_doppione(sospetto), html_mode=False)
                invia(token, privato, post_whatsapp(art, cfg), html_mode=False)
        except Exception as e:
            print(f"  ! invio non riuscito, riprovo al prossimo giro ({e})")
            memoria.dimentica(art.url, art.titolo)
            motivo = spiega_errore_telegram(str(e))
            if motivo not in problemi:
                problemi.append(motivo)
        time.sleep(cfg.get("pausa_messaggi", 3))

    if args.prova:
        print("\nProva finita: nessun messaggio inviato, memoria non salvata.")
        return 0
    memoria.inizializzata = True
    fonti_giu = controlla_fonti(memoria, cfg)
    memoria.salva()
    print("Memoria salvata.")
    if problemi:  # problemi di Telegram: il giro fallisce e GitHub manda anche l'email
        segnala_manutenzione(token, privato, problemi + fonti_giu, silenzioso=e_notte(cfg))
        return 1
    if fonti_giu:  # una fonte giù: basta l'avviso su Telegram, niente email
        segnala_manutenzione(token, privato, fonti_giu, silenzioso=e_notte(cfg))
    return 0


if __name__ == "__main__":
    sys.exit(main())
