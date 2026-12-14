"""Elenco degli articoli già visti, salvato in data/seen.json."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .filtro import normalizza

GIORNI_MEMORIA = 180
GIORNI_DOPPIONI = 3


def chiavi(url: str, titolo: str) -> list[str]:
    """Un articolo è "già visto" se coincide il link oppure il titolo.

    Il titolo serve a non ripubblicare la stessa notizia arrivata sia dal
    giornale sia da Google News.
    """
    return ["u:" + url.strip(), "t:" + normalizza(titolo).strip()]


class Memoria:
    def __init__(self, percorso: Path):
        self.percorso = percorso
        if percorso.exists():
            dati = json.loads(percorso.read_text(encoding="utf-8"))
        else:
            dati = {}
        self.visti: dict[str, str] = dati.get("visti", {})
        self.ultimo: dict[str, str] = dati.get("ultimo", {})
        self.inizializzata: bool = dati.get("inizializzata", False)
        # Post usciti negli ultimi giorni: servono a riconoscere i doppioni.
        self.pubblicati: list[dict] = dati.get("pubblicati", [])
        # Notizie trovate di notte (o oltre il limite per giro), da pubblicare al prossimo giro utile.
        self.in_attesa: list[dict] = dati.get("in_attesa", [])
        # Notizie "da valutare" trovate di notte: si mandano a Gah al mattino.
        self.valutare_in_attesa: list[dict] = dati.get("valutare_in_attesa", [])
        # Notizie "da valutare" già mandate a Gah, in attesa che prema Pubblica/Scarta.
        self.valutare_pendenti: dict[str, dict] = dati.get("valutare_pendenti", {})
        # Ultimo aggiornamento letto dal bot (pulsanti premuti).
        self.ultimo_update: int = dati.get("ultimo_update", 0)
        # Informazioni tecniche sull'ultimo giro (per capire eventuali problemi).
        self.diagnostica: dict = dati.get("diagnostica", {})

    def gia_visto(self, url: str, titolo: str) -> bool:
        return any(k in self.visti for k in chiavi(url, titolo))

    def segna(self, url: str, titolo: str) -> None:
        oggi = datetime.now(timezone.utc).date().isoformat()
        for k in chiavi(url, titolo):
            self.visti[k] = oggi

    def dimentica(self, url: str, titolo: str) -> None:
        for k in chiavi(url, titolo):
            self.visti.pop(k, None)

    def ore_da(self, nome: str) -> float:
        if nome not in self.ultimo:
            return float("inf")
        prima = datetime.fromisoformat(self.ultimo[nome])
        return (datetime.now(timezone.utc) - prima).total_seconds() / 3600

    def segna_giro(self, nome: str) -> None:
        self.ultimo[nome] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    def salva(self) -> None:
        limite = (datetime.now(timezone.utc) - timedelta(days=GIORNI_MEMORIA)).date().isoformat()
        self.visti = {k: v for k, v in self.visti.items() if v >= limite}
        self.percorso.parent.mkdir(parents=True, exist_ok=True)
        da = (datetime.now(timezone.utc) - timedelta(days=GIORNI_DOPPIONI)).isoformat()
        self.pubblicati = [p for p in self.pubblicati if p.get("data", "") >= da]
        sette = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat()
        self.valutare_pendenti = {k: v for k, v in self.valutare_pendenti.items() if v.get("inviato", "") >= sette}
        dati = {
            "inizializzata": self.inizializzata,
            "ultimo": self.ultimo,
            "pubblicati": self.pubblicati,
            "in_attesa": self.in_attesa,
            "valutare_in_attesa": self.valutare_in_attesa,
            "valutare_pendenti": self.valutare_pendenti,
            "ultimo_update": self.ultimo_update,
            "diagnostica": self.diagnostica,
            "visti": dict(sorted(self.visti.items())),
        }
        self.percorso.write_text(json.dumps(dati, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
