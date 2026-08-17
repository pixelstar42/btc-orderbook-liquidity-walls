"""
Exploration de la structure du carnet, prealable a la definition des murs.

POURQUOI CE FICHIER EXISTE
--------------------------
Avant de detecter des murs, il faut savoir ce qu'est une taille anormale dans
ce carnet. Fixer un seuil au jugement produit un resultat indefendable : on
peut toujours ajuster le seuil jusqu'a obtenir la conclusion souhaitee.

Ce script mesure donc la distribution reelle des tailles de niveaux sur une
journee, puis compte combien de niveaux depasseraient differents seuils. Les
seuils du projet seront choisis a partir de ces chiffres, une fois, et
documentes dans le README.

Le carnet est echantillonne a intervalles reguliers plutot qu'a chaque
message. Pour une distribution, echantillonner suffit largement et evite de
manipuler des dizaines de millions de valeurs.

USAGE
-----
    python explorer_niveaux.py
"""

from array import array
from datetime import datetime, timezone
from pathlib import Path
import time

from carnet import lire_messages, CarnetOrdres

# ----------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DOSSIER_CARNET = BASE_DIR / "orderbook"

FICHIER = "2026-07-01_BTCUSDT_ob200.data.zip"

# Intervalle entre deux observations du carnet, en secondes.
INTERVALLE_SECONDES = 30

# Multiples de la taille mediane a tester comme seuils de mur.
MULTIPLES_TESTES = [10, 20, 50, 100, 200, 500]

# Limite de lecture. None pour la journee entiere.
LIMITE_MESSAGES = None


# ----------------------------------------------------------------------
# OUTILS STATISTIQUES
# ----------------------------------------------------------------------

def percentile(valeurs_triees, p):
    """Percentile par interpolation lineaire. p entre 0 et 100."""
    if not valeurs_triees:
        return None
    if p <= 0:
        return valeurs_triees[0]
    if p >= 100:
        return valeurs_triees[-1]
    position = (len(valeurs_triees) - 1) * p / 100
    bas = int(position)
    haut = min(bas + 1, len(valeurs_triees) - 1)
    poids = position - bas
    return valeurs_triees[bas] * (1 - poids) + valeurs_triees[haut] * poids


# ----------------------------------------------------------------------
# COLLECTE
# ----------------------------------------------------------------------

def explorer(chemin_zip, intervalle_s, limite=None):
    """
    Parcourt une journee en observant le carnet a intervalles reguliers.

    Renvoie un dictionnaire de mesures agregees.
    """
    intervalle_ms = intervalle_s * 1000

    carnet = CarnetOrdres()
    prochain_echantillon = None

    # Toutes les tailles de niveaux observees, tous echantillons confondus.
    # array('f') plutot qu'une liste Python : quatre octets par valeur au lieu
    # d'une trentaine, ce qui compte quand on en accumule des millions.
    tailles = array('f')

    # Mesures relevees une fois par echantillon.
    spreads = []
    plages_bid = []      # ecart de prix couvert par les niveaux acheteurs
    plages_ask = []
    nb_niveaux_bid = []
    nb_niveaux_ask = []
    prix_milieux = []

    # Plus gros niveaux rencontres, avec leur distance au prix milieu.
    plus_gros = []       # (taille, distance_en_dollars, cote, horodatage)

    nb_echantillons = 0
    nb_messages = 0
    debut_horloge = time.time()

    for message in lire_messages(chemin_zip, limite=limite):
        carnet.appliquer(message)
        nb_messages += 1

        ts = carnet.timestamp
        if ts is None:
            continue

        if prochain_echantillon is None:
            prochain_echantillon = ts + intervalle_ms
            continue

        if ts < prochain_echantillon:
            continue

        # On a franchi une frontiere d'echantillon : on observe le carnet.
        prochain_echantillon = ts + intervalle_ms
        nb_echantillons += 1

        if nb_echantillons % 200 == 0:
            import sys
            dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
            print(f"  Progress: {nb_messages:,} messages, {nb_echantillons} echantillons ({dt.strftime('%H:%M:%S')} UTC)")
            sys.stdout.flush()

        milieu = carnet.prix_milieu()
        if milieu is None or not carnet.bids or not carnet.asks:
            continue

        prix_milieux.append(milieu)
        spreads.append(carnet.spread())
        nb_niveaux_bid.append(len(carnet.bids))
        nb_niveaux_ask.append(len(carnet.asks))

        meilleur_b, pire_b = max(carnet.bids), min(carnet.bids)
        meilleur_a, pire_a = min(carnet.asks), max(carnet.asks)
        plages_bid.append(meilleur_b - pire_b)
        plages_ask.append(pire_a - meilleur_a)

        for prix, taille in carnet.bids.items():
            tailles.append(taille)
            if taille > 5:
                plus_gros.append((taille, milieu - prix, "bid", ts))
        for prix, taille in carnet.asks.items():
            tailles.append(taille)
            if taille > 5:
                plus_gros.append((taille, prix - milieu, "ask", ts))

    duree = time.time() - debut_horloge

    return {
        "tailles": tailles,
        "spreads": spreads,
        "plages_bid": plages_bid,
        "plages_ask": plages_ask,
        "nb_niveaux_bid": nb_niveaux_bid,
        "nb_niveaux_ask": nb_niveaux_ask,
        "prix_milieux": prix_milieux,
        "plus_gros": plus_gros,
        "nb_echantillons": nb_echantillons,
        "nb_messages": nb_messages,
        "duree": duree,
    }


# ----------------------------------------------------------------------
# RESTITUTION
# ----------------------------------------------------------------------

def moyenne(valeurs):
    return sum(valeurs) / len(valeurs) if valeurs else None


def rapport(mesures, multiples):
    tailles = sorted(mesures["tailles"])
    n_ech = mesures["nb_echantillons"]

    print()
    print("=" * 62)
    print("STRUCTURE GENERALE")
    print("=" * 62)
    print(f"  Messages parcourus     : {mesures['nb_messages']:,}")
    print(f"  Observations du carnet : {n_ech:,}")
    print(f"  Duree de traitement    : {mesures['duree']:.0f} s")
    print(f"  Prix milieu moyen      : {moyenne(mesures['prix_milieux']):,.2f}")
    print(f"  Spread moyen           : {moyenne(mesures['spreads']):.3f}")
    print(f"  Niveaux par cote       : {moyenne(mesures['nb_niveaux_bid']):.0f} bids, "
          f"{moyenne(mesures['nb_niveaux_ask']):.0f} asks")

    plage_b = moyenne(mesures["plages_bid"])
    plage_a = moyenne(mesures["plages_ask"])
    milieu_moy = moyenne(mesures["prix_milieux"])
    print(f"  Plage de prix couverte : {plage_b:.1f} $ cote bid, {plage_a:.1f} $ cote ask")
    print(f"                           soit {plage_b / milieu_moy * 100:.3f} % "
          f"et {plage_a / milieu_moy * 100:.3f} % du prix")
    print()
    print("  Lecture : c'est la fenetre de prix a l'interieur de laquelle un mur")
    print("  peut etre observe. Tout ce qui est au dela est invisible.")

    print()
    print("=" * 62)
    print("DISTRIBUTION DES TAILLES DE NIVEAUX (en BTC)")
    print("=" * 62)
    print(f"  Niveaux mesures : {len(tailles):,}")
    for p in [1, 10, 25, 50, 75, 90, 95, 99, 99.9, 99.99]:
        v = percentile(tailles, p)
        etiquette = f"p{p}" if p != 50 else "p50 (mediane)"
        print(f"  {etiquette:>14} : {v:>12.4f}")
    print(f"  {'maximum':>14} : {tailles[-1]:>12.4f}")

    mediane = percentile(tailles, 50)

    print()
    print("=" * 62)
    print("CANDIDATS MURS SELON LE SEUIL")
    print("=" * 62)
    print(f"  Mediane de reference : {mediane:.4f} BTC")
    print()
    print(f"  {'seuil':>10}  {'taille min':>12}  {'niveaux':>10}  {'% du total':>11}  {'par obs.':>9}")
    print("  " + "-" * 58)
    for m in multiples:
        seuil = mediane * m
        compte = sum(1 for t in tailles if t >= seuil)
        pct = compte / len(tailles) * 100
        par_obs = compte / n_ech if n_ech else 0
        print(f"  {m:>9}x  {seuil:>12.3f}  {compte:>10,}  {pct:>10.3f}%  {par_obs:>9.2f}")

    print()
    print("  Lecture : la derniere colonne indique combien de niveaux depassent")
    print("  le seuil a un instant donne. Un chiffre proche de zero signifie un")
    print("  evenement rare, un chiffre eleve signifie que le seuil ne selectionne")
    print("  rien de particulier.")

    # Les plus gros niveaux et leur eloignement du prix.
    gros = sorted(mesures["plus_gros"], key=lambda x: -x[0])[:15]
    if gros:
        print()
        print("=" * 62)
        print("PLUS GROS NIVEAUX OBSERVES")
        print("=" * 62)
        print(f"  {'taille':>10}  {'distance':>10}  {'cote':>5}  {'horodatage':>21}")
        print("  " + "-" * 52)
        for taille, distance, cote, ts in gros:
            dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc)
            print(f"  {taille:>10.3f}  {distance:>9.2f}$  {cote:>5}  "
                  f"{dt.strftime('%H:%M:%S'):>21}")
        print()
        print("  Lecture : la distance indique a quelle distance du prix milieu se")
        print("  trouvait le niveau. Un gros niveau tres proche du prix a une")
        print("  chance d'etre teste, un niveau eloigne beaucoup moins.")


def main():
    chemin = DOSSIER_CARNET / FICHIER

    if not chemin.exists():
        print(f"Fichier introuvable : {chemin}")
        print("\nFichiers disponibles :")
        for f in sorted(DOSSIER_CARNET.glob("*.zip")):
            print(f"  {f.name}")
        return

    print(f"Fichier      : {chemin.name}")
    print(f"Echantillon  : une observation toutes les {INTERVALLE_SECONDES} s")
    print("Lecture en cours, compter une a deux minutes pour une journee...")

    mesures = explorer(chemin, INTERVALLE_SECONDES, limite=LIMITE_MESSAGES)

    if mesures["nb_echantillons"] == 0:
        print("Aucune observation collectee. Verifier le fichier.")
        return

    rapport(mesures, MULTIPLES_TESTES)


if __name__ == "__main__":
    main()
