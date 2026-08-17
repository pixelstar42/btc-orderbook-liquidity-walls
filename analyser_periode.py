"""
Analyse de la periode complete et test de l'hypothese.

CE QUE FAIT CE FICHIER
----------------------
Applique le suivi des murs a chaque journee disponible, calcule pour chaque
jour les variables de contexte, et rapproche le comportement des murs du
regime de marche.

DEUX PRECAUTIONS INSCRITES DANS LA METHODE
------------------------------------------
1. LE TAUX D'ABSORPTION EST RAPPORTE COMME UNE FONCTION DE L'HORIZON

   Le nombre de murs consommes ne depend pas de la fenetre d'observation,
   mais le partage entre murs ayant tenu et murs ayant cede en depend
   fortement. Retenir une seule fenetre reviendrait a choisir son resultat.
   Le taux est donc calcule a plusieurs horizons et presente comme une
   courbe, pas comme un nombre.

2. L'UNITE D'OBSERVATION DE L'HYPOTHESE EST LA JOURNEE, PAS LE MUR

   La variable explicative testee est le regime de marche, qui varie d'un
   jour a l'autre. Les murs d'une meme journee partagent ce regime et ne
   constituent donc pas des observations independantes. Le nombre de points
   utiles pour l'hypothese est le nombre de jours, quelques dizaines au
   mieux. L'analyse reste descriptive et ne conclut pas a une significativite.

USAGE
-----
    python analyser_periode.py

Compter environ deux minutes par journee.
"""

import csv
import math
from datetime import datetime, timezone
from pathlib import Path
import time

from suivre_murs import (
    charger_trades, volume_au_niveau, suivre,
    SEUIL_MUR_BTC, DUREE_MINIMALE_S, DISTANCE_TEST_DOLLARS,
    FRACTION_ABSORPTION, TOLERANCE_PRIX, FENETRE_MAX_S,
)

# ----------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DOSSIER_CARNET = BASE_DIR / "orderbook"
DOSSIER_TRADES = BASE_DIR / "trades"
DOSSIER_SORTIE = BASE_DIR / "evenements"

SYMBOLE = "BTCUSDT"

# Horizons auxquels le taux d'absorption est evalue, en secondes.
HORIZONS = [0, 5, 30, 120]

# Intervalle d'echantillonnage du prix pour la volatilite realisee, en secondes.
PAS_VOLATILITE_S = 60


# ----------------------------------------------------------------------
# VARIABLES DE CONTEXTE
# ----------------------------------------------------------------------

def contexte_journalier(horodatages, details, pas_s):
    """
    Calcule le volume echange et la volatilite realisee d'une journee.

    La volatilite est l'ecart type des rendements logarithmiques calcules sur
    des intervalles reguliers, ramene a la journee. Elle est incluse parce que
    le volume echange lui est fortement correle : sans elle, un effet attribue
    au volume pourrait n'etre qu'un effet de volatilite.
    """
    if not horodatages:
        return None

    volume_total = sum(taille for _, taille in details)

    # Serie de prix echantillonnee a pas regulier.
    pas_ms = pas_s * 1000
    prix_serie = []
    prochain = horodatages[0]
    for ts, (prix, _) in zip(horodatages, details):
        if ts >= prochain:
            prix_serie.append(prix)
            prochain = ts + pas_ms

    if len(prix_serie) < 3:
        return {"volume": volume_total, "volatilite": None,
                "prix_ouverture": details[0][0], "prix_cloture": details[-1][0],
                "nb_trades": len(horodatages)}

    rendements = [math.log(prix_serie[i] / prix_serie[i - 1])
                  for i in range(1, len(prix_serie))
                  if prix_serie[i - 1] > 0 and prix_serie[i] > 0]

    if len(rendements) < 2:
        volatilite = None
    else:
        moyenne = sum(rendements) / len(rendements)
        variance = sum((r - moyenne) ** 2 for r in rendements) / (len(rendements) - 1)
        # Ecart type par intervalle, ramene a la journee.
        intervalles_par_jour = 86400 / pas_s
        volatilite = math.sqrt(variance) * math.sqrt(intervalles_par_jour)

    return {
        "volume": volume_total,
        "volatilite": volatilite,
        "prix_ouverture": details[0][0],
        "prix_cloture": details[-1][0],
        "nb_trades": len(horodatages),
    }


# ----------------------------------------------------------------------
# TRAITEMENT D'UNE JOURNEE
# ----------------------------------------------------------------------

def traiter_journee(date, chemin_ob, chemin_tr):
    """Renvoie les murs de la journee et son contexte de marche."""
    horodatages, details = charger_trades(chemin_tr)
    contexte = contexte_journalier(horodatages, details, PAS_VOLATILITE_S)

    resultat = suivre(chemin_ob, SEUIL_MUR_BTC, FENETRE_MAX_S)

    murs = [m for m in resultat["murs"]
            if m.duree_vie_s() is not None and m.duree_vie_s() >= DUREE_MINIMALE_S]

    for m in murs:
        m.volume_execute = volume_au_niveau(
            horodatages, details, m.ts_debut, m.ts_sous_seuil,
            m.prix, TOLERANCE_PRIX)

    return murs, contexte


def taux_par_horizon(murs, horizons, fraction, distance_test):
    """
    Taux d'absorption a chaque horizon, parmi les murs consommes.

    Le denominateur est constant : ce sont les murs ayant reellement encaisse
    du volume. Seul le partage entre tenue et rupture depend de l'horizon.
    """
    consommes = [m for m in murs if m.ratio_volume() >= fraction]
    resultats = {}
    for h in horizons:
        if not consommes:
            resultats[h] = None
            continue
        absorbes = sum(1 for m in consommes
                       if m.issue(h, distance_test, fraction) == "absorbe")
        resultats[h] = absorbes / len(consommes)
    return resultats, len(consommes)


# ----------------------------------------------------------------------
# RESTITUTION
# ----------------------------------------------------------------------

def ecrire_evenements(lignes, chemin):
    chemin.parent.mkdir(exist_ok=True)
    with open(chemin, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["date", "horodatage_debut", "cote", "prix", "duree_vie_s",
                    "taille_max", "distance_initiale", "distance_min",
                    "volume_execute", "ratio_volume", "delai_franchissement_s",
                    "consomme", "volume_jour", "volatilite_jour"])
        w.writerows(lignes)


def ecrire_resume(jours, chemin, horizons):
    chemin.parent.mkdir(exist_ok=True)
    with open(chemin, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        entetes = ["date", "volume_jour", "volatilite_jour", "nb_trades",
                   "nb_murs", "nb_consommes"]
        entetes += [f"taux_absorption_{h}s" for h in horizons]
        w.writerow(entetes)
        for j in jours:
            ligne = [
                j["date"],
                f"{j['contexte']['volume']:.1f}",
                "" if j["contexte"]["volatilite"] is None
                else f"{j['contexte']['volatilite']:.5f}",
                j["contexte"]["nb_trades"],
                j["nb_murs"],
                j["nb_consommes"],
            ]
            for h in horizons:
                t = j["taux"][h]
                ligne.append("" if t is None else f"{t:.4f}")
            w.writerow(ligne)


def correlation(x, y):
    """Coefficient de correlation de Pearson. Renvoie None si indefini."""
    paires = [(a, b) for a, b in zip(x, y) if a is not None and b is not None]
    n = len(paires)
    if n < 3:
        return None
    mx = sum(p[0] for p in paires) / n
    my = sum(p[1] for p in paires) / n
    num = sum((p[0] - mx) * (p[1] - my) for p in paires)
    dx = math.sqrt(sum((p[0] - mx) ** 2 for p in paires))
    dy = math.sqrt(sum((p[1] - my) ** 2 for p in paires))
    if dx == 0 or dy == 0:
        return None
    return num / (dx * dy)


def rapport(jours, horizons):
    print()
    print("=" * 78)
    print("RESUME PAR JOURNEE")
    print("=" * 78)
    entete = f"  {'date':<12} {'volume':>10} {'volat.':>8} {'murs':>6} {'consom.':>8}"
    for h in horizons:
        entete += f" {'abs' + str(h) + 's':>8}"
    print(entete)
    print("  " + "-" * 74)

    for j in jours:
        vol = j["contexte"]["volume"]
        vola = j["contexte"]["volatilite"]
        ligne = (f"  {j['date']:<12} {vol:>10,.0f} "
                 f"{'n/d' if vola is None else f'{vola:>7.4f}'} "
                 f"{j['nb_murs']:>6,} {j['nb_consommes']:>8,}")
        for h in horizons:
            t = j["taux"][h]
            ligne += f" {'n/d' if t is None else f'{t * 100:>7.1f}%'}"
        print(ligne)

    # --- courbe agregee du taux selon l'horizon -------------------------
    print()
    print("=" * 78)
    print("TAUX D'ABSORPTION SELON L'HORIZON, TOUS JOURS CONFONDUS")
    print("=" * 78)
    total_consommes = sum(j["nb_consommes"] for j in jours)
    for h in horizons:
        absorbes = sum(j["taux"][h] * j["nb_consommes"]
                       for j in jours if j["taux"][h] is not None)
        if total_consommes:
            print(f"  a {h:>4} s : {absorbes / total_consommes * 100:>5.1f} % "
                  f"des murs consommes retiennent encore le prix")
    print()
    print("  Lecture : la decroissance de cette courbe mesure a quel point")
    print("  l'absorption retarde le mouvement plutot qu'elle ne l'empeche.")

    # --- hypothese : lien avec le regime de marche ----------------------
    print()
    print("=" * 78)
    print("HYPOTHESE : LE REGIME DE MARCHE PREDIT-IL LA TENUE DES MURS ?")
    print("=" * 78)

    volumes = [j["contexte"]["volume"] for j in jours]
    volatilites = [j["contexte"]["volatilite"] for j in jours]

    print(f"  Nombre de journees observees : {len(jours)}")
    print()
    for h in horizons:
        taux = [j["taux"][h] for j in jours]
        r_vol = correlation(volumes, taux)
        r_vola = correlation(volatilites, taux)
        print(f"  Horizon {h:>4} s   "
              f"correlation avec le volume : "
              f"{'n/d' if r_vol is None else f'{r_vol:+.3f}'}   "
              f"avec la volatilite : "
              f"{'n/d' if r_vola is None else f'{r_vola:+.3f}'}")

    r_vv = correlation(volumes, volatilites)
    print()
    print(f"  Correlation entre volume et volatilite : "
          f"{'n/d' if r_vv is None else f'{r_vv:+.3f}'}")
    print()
    print("  AVERTISSEMENT SUR L'INTERPRETATION")
    print(f"  Ces correlations reposent sur {len(jours)} points, un par journee.")
    print("  Les murs d'une meme journee partagent le meme regime et ne sont pas")
    print("  des observations independantes : le nombre de murs ne renforce pas")
    print("  la puissance du test. Avec un tel effectif, un coefficient meme")
    print("  eleve reste compatible avec le hasard. Ces chiffres decrivent une")
    print("  tendance, ils ne l'etablissent pas.")
    if r_vv is not None and abs(r_vv) > 0.5:
        print()
        print("  Volume et volatilite sont fortement lies sur cette periode. Un")
        print("  effet attribue au volume pourrait n'etre qu'un effet de")
        print("  volatilite, et les donnees ne permettent pas de les separer.")


def main():
    fichiers = sorted(DOSSIER_CARNET.glob(f"*_{SYMBOLE}_ob*.data.zip"))
    if not fichiers:
        print(f"Aucun fichier de carnet trouve dans {DOSSIER_CARNET}")
        return

    print(f"{len(fichiers)} journees a traiter")
    print(f"Seuil mur {SEUIL_MUR_BTC} BTC, duree minimale {DUREE_MINIMALE_S} s")
    print(f"Fraction d'absorption {FRACTION_ABSORPTION}")
    print()

    jours = []
    lignes_evenements = []
    debut = time.time()

    for i, chemin_ob in enumerate(fichiers, 1):
        date = chemin_ob.name.split("_")[0]
        chemin_tr = DOSSIER_TRADES / f"{SYMBOLE}{date}.csv.gz"

        if not chemin_tr.exists():
            print(f"[{i}/{len(fichiers)}] {date} : trades manquants, journee ignoree")
            continue

        print(f"[{i}/{len(fichiers)}] {date} ...", end=" ", flush=True)
        murs, contexte = traiter_journee(date, chemin_ob, chemin_tr)
        taux, nb_consommes = taux_par_horizon(
            murs, HORIZONS, FRACTION_ABSORPTION, DISTANCE_TEST_DOLLARS)

        jours.append({
            "date": date,
            "contexte": contexte,
            "nb_murs": len(murs),
            "nb_consommes": nb_consommes,
            "taux": taux,
        })

        for m in murs:
            delai = m.delai_franchissement_s()
            lignes_evenements.append([
                date,
                datetime.fromtimestamp(m.ts_debut / 1000, tz=timezone.utc).isoformat(),
                m.cote,
                f"{m.prix:.2f}",
                f"{m.duree_vie_s():.1f}",
                f"{m.taille_max:.3f}",
                f"{m.distance_initiale:.2f}",
                f"{m.distance_min:.2f}",
                f"{m.volume_execute:.3f}",
                f"{m.ratio_volume():.3f}",
                "" if delai is None else f"{delai:.1f}",
                "oui" if m.ratio_volume() >= FRACTION_ABSORPTION else "non",
                f"{contexte['volume']:.1f}",
                "" if contexte["volatilite"] is None else f"{contexte['volatilite']:.5f}",
            ])

        print(f"{len(murs):,} murs, {nb_consommes:,} consommes")

    if not jours:
        print("Aucune journee traitee.")
        return

    print(f"\nTraitement termine en {(time.time() - debut) / 60:.1f} min")

    rapport(jours, HORIZONS)

    ecrire_evenements(lignes_evenements, DOSSIER_SORTIE / "murs_periode.csv")
    ecrire_resume(jours, DOSSIER_SORTIE / "resume_journalier.csv", HORIZONS)
    print()
    print(f"  Evenements : {DOSSIER_SORTIE / 'murs_periode.csv'}")
    print(f"  Resume     : {DOSSIER_SORTIE / 'resume_journalier.csv'}")


if __name__ == "__main__":
    main()
