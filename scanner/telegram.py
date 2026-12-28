"""Invio dei messaggi tramite il bot Telegram e formato dei post."""

from __future__ import annotations

import html
import time

import requests

from .filtro import normalizza
from .fonti import Articolo


def categoria(art: Articolo, cfg: dict) -> tuple[str, str]:
    """(emoji, nome) della categoria del post, secondo config.yaml."""
    testo = normalizza(f"{art.titolo} {art.parola} {art.etichette}")
    for c in cfg.get("categorie") or []:
        if art.fonte in (c.get("fonti") or []) or getattr(art, "nome_fonte_config", "") in (c.get("fonti") or []):
            return c["emoji"], c["nome"]
        if any(pezzo in art.url for pezzo in (c.get("link") or [])):
            return c["emoji"], c["nome"]
        if any(normalizza(p) in testo for p in (c.get("parole") or [])):
            return c["emoji"], c["nome"]
    d = cfg.get("categoria_predefinita") or {"emoji": "📰", "nome": "Notizie"}
    return d["emoji"], d["nome"]


def categoria_post(art: Articolo, cfg: dict) -> tuple[str, str]:
    """Categoria del post: se titolo e prime righe dicono solo "Sport",
    cerca nel testo dell'articolo quale sport (calcio, pattinaggio, ...)."""
    emoji, nome = categoria(art, cfg)
    if nome == "Sport" and art.corpo:
        testo = normalizza(art.corpo)
        for c in cfg.get("categorie") or []:
            if c["nome"].startswith("Sport ·") and any(normalizza(p) in testo for p in (c.get("parole") or [])):
                return c["emoji"], c["nome"]
    return emoji, nome


def post_telegram(art: Articolo, cfg: dict, altri: list[Articolo] | None = None) -> str:
    """Post per il canale Telegram (HTML). Il footer rimanda a WhatsApp.

    "altri" sono gli stessi articoli pubblicati da altri giornali.
    """
    c, g = cfg["canale"], cfg["giunta"]
    e = html.escape
    emoji, nome = categoria_post(art, cfg)
    anche = ""
    if altri:
        link = " · ".join(f"<a href=\"{e(a.url, quote=True)}\">{e(a.fonte)}</a>" for a in altri)
        anche = f"Anche su: {link}\n"
    return (
        f"{emoji} {e(nome.upper())}\n"
        f"<b>{e(art.titolo)}</b>\n"
        f"🔗 <a href=\"{e(art.url, quote=True)}\">Leggi l'articolo</a>\n"
        f"Fonte: {e(art.fonte)}\n"
        f"{anche}"
        f"\n———\n"
        f"📲 {e(c['nome'])} anche su WhatsApp:\n{e(c['whatsapp'])}\n"
        f"\n🏰 {e(g['nome'])}\n"
        f"Facebook: {e(g['facebook'])}\n"
        f"Instagram: {e(g['instagram'])}"
    )


def post_whatsapp(art: Articolo, cfg: dict) -> str:
    """Stesso post in testo semplice per WhatsApp. Il footer ha i link di entrambi i canali,
    così chi riceve il post inoltrato può iscriversi a quello che preferisce."""
    c, g = cfg["canale"], cfg["giunta"]
    emoji, nome = categoria_post(art, cfg)
    return (
        f"{emoji} {nome.upper()}\n"
        f"*{art.titolo}*\n"
        f"{art.url}\n"
        f"Fonte: {art.fonte}\n"
        f"\n———\n"
        f"📲 Segui {c['nome']}\n"
        f"WhatsApp: {c['whatsapp']}\n"
        f"Telegram: {c['telegram']}\n"
        f"\n🏰 {g['nome']}\n"
        f"Facebook: {g['facebook']}\n"
        f"Instagram: {g['instagram']}"
    )


def invia(token: str, chat_id: str, testo: str, anteprima: str | None = None, html_mode: bool = True,
          modifica_id: int | None = None, pulsanti: list[tuple[str, str]] | None = None) -> int | None:
    """Invia un messaggio (o modifica quello con id "modifica_id"). Restituisce l'id del messaggio.

    "pulsanti" = [(testo, dato), ...]: pulsanti sotto il messaggio; premendoli Telegram
    registra il "dato", che lo scanner legge al giro successivo.
    """
    dati = {"chat_id": chat_id, "text": testo}
    if pulsanti:
        dati["reply_markup"] = tastiera(pulsanti)
    metodo = "sendMessage"
    if modifica_id:
        dati["message_id"] = modifica_id
        metodo = "editMessageText"
    if html_mode:
        dati["parse_mode"] = "HTML"
    if anteprima:
        dati["link_preview_options"] = {"url": anteprima, "prefer_large_media": True}
    else:
        dati["link_preview_options"] = {"is_disabled": True}
    for tentativo in range(4):
        r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=dati, timeout=30)
        if r.status_code == 429:
            attesa = r.json().get("parameters", {}).get("retry_after", 5)
            time.sleep(attesa + 1)
            continue
        if not r.ok:
            raise RuntimeError(f"Telegram ha risposto {r.status_code}: {r.text[:300]}")
        risultato = r.json().get("result")
        return risultato.get("message_id") if isinstance(risultato, dict) else modifica_id
    raise RuntimeError("Telegram: troppi tentativi")


ULTIMO_ERRORE: dict = {}


NOME_BOT = {"username": ""}  # impostato da main() con getMe


def tastiera(pulsanti: list[tuple[str, str]]) -> dict:
    """Pulsanti sotto un messaggio. Se conosciamo il nome del bot, ogni pulsante è un
    link t.me/<bot>?start=<azione>_<chiave>: premendolo Telegram manda al bot il
    messaggio "/start <azione>_<chiave>". I messaggi arrivano sempre allo scanner,
    mentre i pulsanti "callback" classici andavano persi."""
    u = NOME_BOT["username"]
    if u:
        riga = [{"text": t, "url": f"https://t.me/{u}?start={d.replace(':', '_')}"} for t, d in pulsanti]
    else:
        riga = [{"text": t, "callback_data": d} for t, d in pulsanti]
    return {"inline_keyboard": [riga]}


def chiama(token: str, metodo: str, dati: dict) -> dict | list | None:
    """Chiamata generica all'API dei bot; gli errori non fermano lo scanner,
    ma l'ultimo viene ricordato (ULTIMO_ERRORE) per la diagnostica."""
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{metodo}", json=dati,
                          timeout=30 + int(dati.get("timeout", 0) or 0))
        if r.ok:
            return r.json().get("result")
        ULTIMO_ERRORE[metodo] = f"{r.status_code}: {r.text[:300]}"
        print(f"  ! Telegram {metodo}: {ULTIMO_ERRORE[metodo]}")
        return None
    except Exception as e:
        ULTIMO_ERRORE[metodo] = str(e)[:300]
        print(f"  ! Telegram {metodo}: {e}")
        return None
