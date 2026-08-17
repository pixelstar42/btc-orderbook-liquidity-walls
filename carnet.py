"""
Reconstruction du carnet d'ordres a partir des archives Bybit.

POURQUOI CE FICHIER EXISTE
--------------------------
Les archives ne contiennent pas l'etat du carnet a chaque instant. Elles
contiennent une sequence de messages de deux types :

  - "snapshot" : l'etat complet du carnet a un moment donne. Il remplace
    entierement ce qu'on avait avant.
  - "delta"    : uniquement les niveaux de prix qui ont change depuis le
    message precedent. Une quantite de zero signifie que le niveau a
    disparu du carnet.

Pour connaitre le carnet a un instant T, il faut donc partir du dernier
snapshot et rejouer tous les deltas jusqu'a T. C'est ce que fait ce fichier.

Rien n'est decompresse sur le disque. On lit directement dans l'archive zip,
ligne par ligne, ce qui permet de traiter des fichiers de plusieurs Go sans
saturer la memoire.

USAGE
-----
    python carnet.py

Modifier la section CONFIGURATION plus bas pour choisir le fichier et
l'instant a inspecter.
"""

import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path

# ----------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DOSSIER_CARNET = BASE_DIR / "orderbook"

# Fichier a inspecter.
FICHIER = "2026-07-01_BTCUSDT_ob200.data.zip"

# Instant auquel on veut voir le carnet, en UTC.
# Les archives Bybit couvrent une journee complete en UTC.
INSTANT = datetime(2026, 7, 1, 14, 30, 0, tzinfo=timezone.utc)

# Nombre de niveaux a afficher de chaque cote lors de l'inspection.
NIVEAUX_AFFICHES = 15

# Securite pour l'exploration : nombre maximum de messages a lire.
# Mettre a None pour lire le fichier entier. Un jour complet represente
# plusieurs millions de messages, donc commencer avec une limite est
# conseille le temps de valider que tout fonctionne.
LIMITE_MESSAGES = None


# ----------------------------------------------------------------------
# LECTURE DES ARCHIVES
# ----------------------------------------------------------------------

import io

def lire_messages(chemin_zip, limite=None):
    """
    Parcourt une archive Bybit et produit les messages un par un.

    Fonctionne en generateur : les messages sont produits au fur et a mesure
    de la lecture, jamais tous charges en memoire en meme temps. C'est ce qui
    permet de traiter un fichier de plusieurs Go.

    Produit des dictionnaires ayant la forme :
        {"topic": ..., "type": "snapshot" ou "delta", "ts": ..., "data": {...}}
    """
    chemin_zip = Path(chemin_zip)

    with zipfile.ZipFile(chemin_zip) as archive:
        noms = archive.namelist()
        if not noms:
            raise ValueError(f"L'archive {chemin_zip.name} est vide.")

        # Les archives Bybit contiennent un seul fichier de donnees.
        nom_interne = noms[0]

        with archive.open(nom_interne) as flux_brut:
            with io.BufferedReader(flux_brut, buffer_size=1024 * 1024) as flux:
                for numero, ligne_brute in enumerate(flux):
                    if limite is not None and numero >= limite:
                        return

                    ligne = ligne_brute.strip()
                    if not ligne:
                        continue

                    try:
                        yield json.loads(ligne)
                    except json.JSONDecodeError:
                        print(f"  ligne {numero} illisible, ignoree")
                        continue


# ----------------------------------------------------------------------
# ETAT DU CARNET
# ----------------------------------------------------------------------

class CarnetOrdres:
    """
    Maintient l'etat du carnet en appliquant les messages dans l'ordre.

    Les deux cotes sont stockes dans des dictionnaires prix -> quantite.
    Le dictionnaire est le bon choix ici parce que les deltas designent les
    niveaux par leur prix, pas par leur position dans le carnet.
    """

    def __init__(self):
        self.bids = {}          # prix -> quantite, cote acheteur
        self.asks = {}          # prix -> quantite, cote vendeur
        self.timestamp = None   # horodatage du dernier message applique, en ms
        self.nb_snapshots = 0
        self.nb_deltas = 0

    def appliquer(self, message):
        """Applique un message au carnet."""
        donnees = message.get("data", {})
        type_message = message.get("type")

        if type_message == "snapshot":
            # Un snapshot remplace tout. On repart de zero.
            self.bids = {}
            self.asks = {}
            self.nb_snapshots += 1
        else:
            self.nb_deltas += 1

        self._appliquer_cote(self.bids, donnees.get("b", []))
        self._appliquer_cote(self.asks, donnees.get("a", []))

        self.timestamp = message.get("ts")

    @staticmethod
    def _appliquer_cote(cote, niveaux):
        """
        Applique une liste de niveaux a un cote du carnet.

        Chaque niveau arrive sous la forme ["prix", "quantite"], en texte.
        Une quantite nulle signifie que le niveau doit disparaitre du carnet.
        """
        for prix_txt, quantite_txt in niveaux:
            prix = float(prix_txt)
            quantite = float(quantite_txt)

            if quantite == 0:
                cote.pop(prix, None)
            else:
                cote[prix] = quantite

    # --- lectures utiles -------------------------------------------------

    def meilleur_bid(self):
        return max(self.bids) if self.bids else None

    def meilleur_ask(self):
        return min(self.asks) if self.asks else None

    def prix_milieu(self):
        """Moyenne du meilleur bid et du meilleur ask."""
        b, a = self.meilleur_bid(), self.meilleur_ask()
        if b is None or a is None:
            return None
        return (b + a) / 2

    def spread(self):
        b, a = self.meilleur_bid(), self.meilleur_ask()
        if b is None or a is None:
            return None
        return a - b

    def niveaux_bids(self, n=None):
        """Niveaux acheteurs du meilleur au moins bon."""
        tries = sorted(self.bids.items(), key=lambda x: -x[0])
        return tries[:n] if n else tries

    def niveaux_asks(self, n=None):
        """Niveaux vendeurs du meilleur au moins bon."""
        tries = sorted(self.asks.items(), key=lambda x: x[0])
        return tries[:n] if n else tries

    def profondeur_totale(self):
        """Quantite totale affichee de chaque cote."""
        return sum(self.bids.values()), sum(self.asks.values())

    def datetime_utc(self):
        if self.timestamp is None:
            return None
        return datetime.fromtimestamp(self.timestamp / 1000, tz=timezone.utc)


# ----------------------------------------------------------------------
# RECONSTRUCTION A UN INSTANT DONNE
# ----------------------------------------------------------------------

import sys
import time

def carnet_a_instant(chemin_zip, instant, limite=None):
    """
    Rejoue les messages jusqu'a l'instant demande et renvoie le carnet.

    Renvoie (carnet, nb_messages_lus). Si l'instant demande se situe apres
    la fin des messages lus, le carnet renvoye correspond au dernier etat
    disponible et il faut le verifier via carnet.datetime_utc().
    """
    cible_ms = int(instant.timestamp() * 1000)
    carnet = CarnetOrdres()
    nb_lus = 0
    t0 = time.time()

    for message in lire_messages(chemin_zip, limite=limite):
        ts = message.get("ts")
        if ts is not None and ts > cible_ms:
            break
        carnet.appliquer(message)
        nb_lus += 1

        if nb_lus % 100_000 == 0:
            duree_sec = time.time() - t0
            print(f"  Progress: {nb_lus:,} messages lus ({duree_sec:.1f}s, dernier ts: {carnet.datetime_utc()})")
            sys.stdout.flush()

    return carnet, nb_lus


# ----------------------------------------------------------------------
# INSPECTION VISUELLE
# ----------------------------------------------------------------------

def afficher_carnet(carnet, n=15):
    """Affiche le carnet en texte, asks au dessus, bids en dessous."""
    milieu = carnet.prix_milieu()

    print()
    print(f"  Horodatage  : {carnet.datetime_utc()}")
    print(f"  Prix milieu : {milieu:,.2f}" if milieu else "  Prix milieu : indisponible")
    print(f"  Spread      : {carnet.spread():.2f}" if carnet.spread() else "")
    print(f"  Niveaux     : {len(carnet.bids)} bids, {len(carnet.asks)} asks")
    print()
    print(f"  {'PRIX':>12}  {'QUANTITE':>12}   cote")
    print("  " + "-" * 40)

    # Asks affiches du plus eloigne au plus proche, pour que le carnet
    # se lise verticalement comme sur une plateforme de trading.
    for prix, quantite in reversed(carnet.niveaux_asks(n)):
        print(f"  {prix:>12,.2f}  {quantite:>12,.3f}   ask")

    if milieu:
        print(f"  {'':>12}  {'':>12}   <<< milieu {milieu:,.2f}")

    for prix, quantite in carnet.niveaux_bids(n):
        print(f"  {prix:>12,.2f}  {quantite:>12,.3f}   bid")

    print("  " + "-" * 40)
    tot_b, tot_a = carnet.profondeur_totale()
    print(f"  Profondeur affichee : {tot_b:,.1f} en bids, {tot_a:,.1f} en asks")
    print(f"  Messages appliques  : {carnet.nb_snapshots} snapshots, "
          f"{carnet.nb_deltas} deltas")
    sys.stdout.flush()


def main():
    chemin = DOSSIER_CARNET / FICHIER

    if not chemin.exists():
        print(f"Fichier introuvable : {chemin}")
        print("\nFichiers disponibles dans le dossier orderbook :")
        for f in sorted(DOSSIER_CARNET.glob("*.zip")):
            print(f"  {f.name}")
        return

    taille_mo = chemin.stat().st_size / (1024 ** 2)
    print(f"Fichier : {chemin.name}  ({taille_mo:.0f} Mo compresse)")
    print(f"Instant demande : {INSTANT}")
    if LIMITE_MESSAGES:
        print(f"Limite de lecture : {LIMITE_MESSAGES:,} messages")
    print("Lecture en cours, cela peut prendre un moment...")
    sys.stdout.flush()

    t_debut = time.time()
    carnet, nb_lus = carnet_a_instant(chemin, INSTANT, limite=LIMITE_MESSAGES)
    t_duree = time.time() - t_debut

    print(f"\n{nb_lus:,} messages lus en {t_duree:.2f} secondes ({t_duree/60:.2f} minutes).")

    if carnet.timestamp is None:
        print("Aucun message applique. Verifier le format du fichier.")
        return

    afficher_carnet(carnet, NIVEAUX_AFFICHES)

    # Avertissement si la limite a coupe avant l'instant demande.
    atteint = carnet.datetime_utc()
    if atteint and atteint < INSTANT:
        print()
        print("  ATTENTION : la lecture s'est arretee avant l'instant demande.")
        print(f"  Dernier etat disponible : {atteint}")
        print("  Augmenter LIMITE_MESSAGES ou la mettre a None.")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
