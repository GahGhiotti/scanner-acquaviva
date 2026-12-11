"""Decide se un testo parla del Castello di Acquaviva."""

import re
import unicodedata


def normalizza(testo: str) -> str:
    """Minuscole, senza accenti né apostrofi, parole separate da un solo spazio.

    "Cà Martino", "Ca' Martino" e "CA MARTINO" diventano tutti " ca martino ".
    Gli spazi ai bordi permettono di cercare solo parole intere.
    """
    testo = unicodedata.normalize("NFKD", testo or "")
    testo = "".join(c for c in testo if not unicodedata.combining(c)).lower()
    testo = re.sub(r"[^a-z0-9]+", " ", testo)
    return " " + " ".join(testo.split()) + " "


class Filtro:
    def __init__(self, parole: dict):
        def lista(chiave):
            valori = [normalizza(p) for p in (parole.get(chiave) or [])]
            return [v for v in valori if v.strip()]

        self.forti = lista("forti")
        self.acquaviva = lista("acquaviva")
        self.deboli = lista("deboli")
        self.deboli_acquaviva = lista("deboli_acquaviva")
        self.contesto = lista("contesto")
        self.esclusioni = lista("esclusioni")
        sport = parole.get("sport") or {}
        self.squadre_di_casa = [normalizza(p) for p in sport.get("squadre_di_casa") or []]
        self.ospiti_ammessi = [normalizza(p) for p in sport.get("ospiti_ammessi") or []]
        self.solo_campo = [normalizza(p) for p in sport.get("solo_campo") or []]
        self.passaggio = [normalizza(p) for p in sport.get("passaggio") or []]

    def controlla(self, testo: str, sammarinese: bool, sportivo: bool = False, testa: str = "",
                  titolo: str = "") -> str | None:
        """Restituisce la parola che ha fatto scattare la pubblicazione, oppure None.

        Con sportivo=True (notizia di sport) "Acquaviva" da sola non basta:
        servono la squadra di casa, oppure un ospite ammesso che gioca ad Acquaviva.
        Contano comunque le località forti (es. un rally che passa da Gualdicciolo).
        "testa" è titolo + prime righe: nello sport squadre e luoghi devono stare lì,
        non solo in fondo all'articolo (classifiche, risultati delle altre partite).
        """
        t = normalizza(testo)
        for frase in self.esclusioni:
            while frase in t:
                t = t.replace(frase, " ")

        if sportivo:
            return self._controlla_sport(t, testa, sammarinese, titolo)

        for parola in self.forti:
            if parola in t:
                return parola.strip()

        contesto = any(c in t for c in self.contesto)

        for parola in self.acquaviva:
            if parola in t and (sammarinese or contesto):
                return parola.strip()

        if contesto:
            for parola in self.deboli:
                if parola in t:
                    return parola.strip()
        if " acquaviva " in t:
            for parola in self.deboli_acquaviva:
                if parola in t:
                    return parola.strip()
        return None


    def citazioni(self, testo: str) -> int:
        """Quante volte l'articolo cita il castello (località, vie, nomi)."""
        t = self._togli_esclusioni(normalizza(testo))
        parole = self.forti + self.acquaviva + self.deboli + self.deboli_acquaviva
        return _conta_in(t, [p for p in parole if p not in self.squadre_di_casa])

    def _togli_esclusioni(self, t: str) -> str:
        for frase in self.esclusioni:
            while frase in t:
                t = t.replace(frase, " ")
        return t

    def _controlla_sport(self, t: str, testa: str, sammarinese: bool, titolo: str = "") -> str | None:
        """Regole per lo sport.

        - squadra di casa (Virtus, Bocciofila Montecerreto) nel titolo;
        - ospite ammesso (Nazionale, partite di beneficenza...) nel titolo o nelle prime righe,
          e Acquaviva nominata nell'articolo (si gioca lì);
        - località forte o "Acquaviva" (non come semplice campo di gioco) nel titolo o nelle prime righe.
        """
        h = self._togli_esclusioni(normalizza(testa)) if testa else t
        # La squadra di casa deve essere nel TITOLO: nelle prime righe dei riepiloghi
        # di giornata ("Folgore prima da sola...") la Virtus è citata solo tra i risultati.
        ht = self._togli_esclusioni(normalizza(titolo)) if titolo else h
        contesto = any(c in t for c in self.contesto)
        for squadra in self.squadre_di_casa:
            if squadra in ht and (sammarinese or contesto):
                return squadra.strip()
        ad_acquaviva = " acquaviva " in t
        for ospite in self.ospiti_ammessi:
            if ospite in h and ad_acquaviva:
                return f"{ospite.strip()} ad acquaviva"
        for frase in self.solo_campo:
            while frase in h:
                h = h.replace(frase, " ")
        for parola in self.forti:
            if parola in h:
                return parola.strip()
        # "Acquaviva" da sola, nello sport, di solito dice solo dove si gioca
        # ("ad Acquaviva", "sul campo di Acquaviva"): conta solo se si parla di
        # un percorso che passa dal castello (gare ciclistiche, rally, corse).
        if any(p in h for p in self.passaggio):
            for parola in self.acquaviva:
                if parola in h and parola not in self.squadre_di_casa and (sammarinese or contesto):
                    return parola.strip()
        return None


def _conta_in(t: str, parole: list[str]) -> int:
    """Quante volte compaiono le parole (le frasi più lunghe prima, senza contare
    due volte "castello di acquaviva" e "acquaviva")."""
    n = 0
    for p in sorted(set(parole), key=len, reverse=True):
        while p in t:
            n += 1
            t = t.replace(p, " ", 1)
    return n


def estratto(testo: str, parola: str, larghezza: int = 70) -> str:
    """Il pezzo di testo intorno alla parola trovata, per capire perché è scattato."""
    t = normalizza(testo)
    i = t.find(" " + parola + " ")
    if i < 0:
        return ""
    return "…" + t[max(0, i - larghezza): i + len(parola) + larghezza].strip() + "…"

