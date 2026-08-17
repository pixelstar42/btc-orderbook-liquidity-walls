"""
Telechargement des donnees de carnet d'ordres et de trades BTCUSDT depuis Bybit.

Deux sources, toutes deux gratuites et sans inscription :
  1. Carnet niveau par niveau (profondeur 400), format snapshot + deltas.
     https://quote-saver.bycsi.com/orderbook/linear/BTCUSDT/DATE_BTCUSDT_ob400.data.zip
  2. Tape des trades executes.
     https://public.bybit.com/trading/BTCUSDT/BTCUSDTDATE.csv.gz

Le carnet pese environ 400 Mo par jour une fois zippe. On garde tout compresse
et on ne decompresse jamais l'integralite sur le disque. La lecture se fera plus
tard, a la demande, directement depuis les archives.

Pour lancer : sauvegarder ce fichier dans le dossier club de trading, puis
    python telecharger_donnees.py
Les donnees arrivent dans les sous dossiers orderbook/ et trades/ a cote du script.
"""

import os
import sys
import time
import shutil
import urllib.request
from datetime import date, timedelta
from pathlib import Path

# ----------------------------------------------------------------------
# CONFIGURATION. C'est la seule partie a modifier.
# ----------------------------------------------------------------------

SYMBOL = "BTCUSDT"

# Fenetre a telecharger. Fenetre continue conseillee.
# Choisir une periode qui contient des jours calmes et des jours agites,
# reperables a l'oeil sur un graphique de volume BTC. Cette fenetre est
# volontairement dans le passe pour garantir que les fichiers existent deja.
DATE_DEBUT = date(2026, 7, 1)
DATE_FIN = date(2026, 7, 15 )   # inclusive

# Le script s'arrete si l'espace libre passe sous ce seuil, en Go.
# Le carnet fait environ 0.4 Go par jour. Garder une marge confortable.
MIN_ESPACE_LIBRE_GO = 10

# Les donnees sont ecrites a cote de ce script.
BASE_DIR = Path(__file__).resolve().parent

# ----------------------------------------------------------------------
# Rien a modifier en dessous.
# ----------------------------------------------------------------------

OB_URL = "https://quote-saver.bycsi.com/orderbook/linear/{sym}/{d}_{sym}_ob400.data.zip"
TRADES_URL = "https://public.bybit.com/trading/{sym}/{sym}{d}.csv.gz"


def liste_dates(debut, fin):
    jours = []
    j = debut
    while j <= fin:
        jours.append(j)
        j += timedelta(days=1)
    return jours


def espace_libre_go(chemin):
    return shutil.disk_usage(chemin).free / (1024 ** 3)


def taille_lisible(octets):
    for unite in ["o", "Ko", "Mo", "Go"]:
        if octets < 1024:
            return f"{octets:.1f} {unite}"
        octets /= 1024
    return f"{octets:.1f} To"


def telecharger(url, destination):
    """Telecharge une URL vers un fichier. Retourne (succes, message)."""
    destination = Path(destination)

    if destination.exists() and destination.stat().st_size > 0:
        return True, f"deja present ({taille_lisible(destination.stat().st_size)})"

    libre = espace_libre_go(destination.parent)
    if libre < MIN_ESPACE_LIBRE_GO:
        return False, f"espace insuffisant, {libre:.1f} Go restants"

    # Ecriture dans un fichier temporaire, renomme seulement si complet.
    # Cela evite de laisser un fichier a moitie telecharge en cas de coupure.
    temp = destination.with_suffix(destination.suffix + ".partiel")
    requete = urllib.request.Request(url, headers={"User-Agent": "recherche-orderflow"})

    try:
        with urllib.request.urlopen(requete, timeout=60) as reponse:
            total = reponse.length or 0
            recu = 0
            bloc = 1024 * 256
            debut = time.time()
            with open(temp, "wb") as f:
                while True:
                    morceau = reponse.read(bloc)
                    if not morceau:
                        break
                    f.write(morceau)
                    recu += len(morceau)
                    if total:
                        pct = recu / total * 100
                        vitesse = recu / max(time.time() - debut, 0.001) / (1024 ** 2)
                        sys.stdout.write(
                            f"\r    {pct:5.1f} %  {taille_lisible(recu)}  {vitesse:5.1f} Mo/s"
                        )
                        sys.stdout.flush()
        if total:
            sys.stdout.write("\r" + " " * 60 + "\r")
        temp.rename(destination)
        return True, f"telecharge ({taille_lisible(destination.stat().st_size)})"

    except urllib.error.HTTPError as e:
        if temp.exists():
            temp.unlink()
        if e.code == 404:
            return False, "fichier introuvable pour cette date (pas encore publie ?)"
        return False, f"erreur HTTP {e.code}"
    except Exception as e:
        if temp.exists():
            temp.unlink()
        return False, f"echec, {e}"


def main():
    dossier_ob = BASE_DIR / "orderbook"
    dossier_trades = BASE_DIR / "trades"
    dossier_ob.mkdir(exist_ok=True)
    dossier_trades.mkdir(exist_ok=True)

    dates = liste_dates(DATE_DEBUT, DATE_FIN)

    print(f"Symbole      : {SYMBOL}")
    print(f"Periode      : {DATE_DEBUT} au {DATE_FIN}  ({len(dates)} jours)")
    print(f"Destination  : {BASE_DIR}")
    print(f"Espace libre : {espace_libre_go(BASE_DIR):.1f} Go")
    print(f"Estimation   : environ {len(dates) * 0.42:.1f} Go pour le carnet")
    print("-" * 60)

    resume = {"ok": 0, "saute": 0, "echec": 0}

    for d in dates:
        ds = d.isoformat()
        print(f"{ds}")

        url_ob = OB_URL.format(sym=SYMBOL, d=ds)
        dest_ob = dossier_ob / f"{ds}_{SYMBOL}_ob400.data.zip"
        print("  carnet :", end=" ")
        ok, msg = telecharger(url_ob, dest_ob)
        print(msg)
        resume["ok" if ok else "echec"] += 1 if "deja" not in msg else 0
        if "deja" in msg:
            resume["saute"] += 1

        url_tr = TRADES_URL.format(sym=SYMBOL, d=ds)
        dest_tr = dossier_trades / f"{SYMBOL}{ds}.csv.gz"
        print("  trades :", end=" ")
        ok, msg = telecharger(url_tr, dest_tr)
        print(msg)

        # Arret propre si le disque se remplit.
        if espace_libre_go(BASE_DIR) < MIN_ESPACE_LIBRE_GO:
            print("\nArret : espace disque sous le seuil de securite.")
            break

    print("-" * 60)
    print("Termine.")
    print(f"Espace libre restant : {espace_libre_go(BASE_DIR):.1f} Go")


if __name__ == "__main__":
    main()
