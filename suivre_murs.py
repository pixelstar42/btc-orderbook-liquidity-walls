"""
Suivi du cycle de vie des murs, avec fenetre d'observation et volume execute.

CE QUI CHANGE PAR RAPPORT A LA VERSION PRECEDENTE
-------------------------------------------------
Deux manques ont ete corriges.

1. FENETRE D'OBSERVATION
   Auparavant, un mur etait classe a l'instant ou sa taille passait sous le
   seuil. Or un mur en train d'etre consomme passe sous le seuil quelques
   secondes avant que le prix ne le franchisse. Il etait donc systematiquement
   classe comme ayant tenu, juste avant de ceder. Le taux de tenue s'en
   trouvait fortement surestime.

   Desormais, quand un mur passe sous le seuil, il n'est pas clos : il entre
   en observation pendant une duree parametrable. On continue de surveiller
   le prix pendant cette fenetre. S'il franchit le niveau, l'issue devient un
   balayage.

2. VOLUME EXECUTE
   La distinction entre un mur absorbe et un mur retire ne peut pas se faire
   avec le carnet seul. Un niveau qui disparait a la meme apparence dans les
   deux cas. Le tape des trades tranche : s'il y a eu du volume execute au
   prix du mur pendant sa vie, il a ete consomme. Sinon, il a ete retire.

CE QUI ETABLIT LE LIEN DE CAUSE A EFFET
---------------------------------------
Le prix milieu vaut la moyenne du meilleur bid et du meilleur ask. Il est
donc toujours superieur au meilleur bid et inferieur au meilleur ask. Tant
qu'un mur existe dans le carnet, le prix milieu ne peut pas franchir son
niveau : il faudrait un carnet croise, ce qui n'arrive pas.

Le franchissement est donc toujours posterieur a la disparition du mur, et
le delai ne peut jamais prouver a lui seul que le mur a cede sous le flux.
Un mur retire a vide dont le prix traverse le niveau quarante secondes plus
tard n'a pas ete balaye : il a ete annule, et le prix est passe ensuite.

Le lien de cause a effet est etabli par le volume execute au niveau, pas par
le delai. Un mur consomme laisse une trace dans le tape des trades. Un mur
annule n'en laisse aucune. La classification s'appuie donc d'abord sur le
volume, et le delai ne sert qu'a departager les murs effectivement consommes.

La fonction sensibilite() montre comment la repartition evolue selon la
fenetre retenue, et isole la categorie franchi_sans_volume qui rend visible
la part de franchissements dus a la seule derive du prix.

ISSUES
------
  balaye        le prix a franchi le niveau, pendant la vie du mur ou dans
                le delai retenu apres sa disparition.
  absorbe       le prix a teste le mur, du volume a ete execute au niveau, et
                le prix n'a pas franchi. Le mur a reellement encaisse le flux.
  retire        le mur a disparu apres avoir ete approche, mais sans volume
                execute significatif. L'ordre a ete annule, pas consomme.
  jamais_teste  le prix ne s'est jamais approche. Aucune information sur
                l'absorption, seulement sur le comportement du poseur d'ordre.
  sorti_carnet  le mur est sorti de la fenetre visible du carnet parce que le
                prix s'en est eloigne. Issue indeterminee.

USAGE
-----
    python suivre_murs.py
"""

import csv
import gzip
from bisect import bisect_left
from datetime import datetime, timezone
from pathlib import Path
import time

from carnet import lire_messages, CarnetOrdres

# ----------------------------------------------------------------------
# CONFIGURATION
# ----------------------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
DOSSIER_CARNET = BASE_DIR / "orderbook"
DOSSIER_TRADES = BASE_DIR / "trades"
DOSSIER_SORTIE = BASE_DIR / "evenements"

DATE = "2026-07-01"
SYMBOLE = "BTCUSDT"

# Seuil a partir duquel un niveau est un mur, en BTC.
# Environ 200 fois la mediane des tailles de niveaux, soit le percentile 99.9.
SEUIL_MUR_BTC = 8.8

# Duree minimale de presence pour retenir un mur, en secondes.
DUREE_MINIMALE_S = 5

# Distance au prix milieu en dessous de laquelle le mur est considere teste.
DISTANCE_TEST_DOLLARS = 1.0

# Duree maximale d'observation apres la disparition du mur. Le delai reel de
# franchissement est enregistre, ce qui permet de tester plusieurs fenetres
# a partir d'un seul parcours.
FENETRE_MAX_S = 120

# Fenetres testees dans l'analyse de sensibilite.
FENETRES_TESTEES = [0, 2, 5, 10, 20, 30, 60, 120]

# Fenetre retenue pour le rapport principal et le fichier CSV.
FENETRE_RETENUE_S = 5

# Fraction de la taille maximale du mur qui doit avoir ete executee au niveau
# pour parler d'absorption plutot que de retrait.
FRACTION_ABSORPTION = 0.25

# Tolerance de prix pour rattacher un trade a un niveau, en dollars.
TOLERANCE_PRIX = 0.05

LIMITE_MESSAGES = None


# ----------------------------------------------------------------------
# CHARGEMENT DU TAPE DES TRADES
# ----------------------------------------------------------------------

def _trouver(colonnes, candidats):
    """Trouve la premiere colonne dont le nom correspond, sans tenir compte
    de la casse. Les noms de colonnes varient selon les periodes."""
    bas = {c.lower(): c for c in colonnes}
    for cand in candidats:
        if cand.lower() in bas:
            return bas[cand.lower()]
    return None


def charger_trades(chemin_gz):
    """
    Charge le tape des trades d'une journee.

    Renvoie deux listes paralleles triees par horodatage : les horodatages en
    millisecondes, et les couples (prix, taille). Deux listes plutot qu'une
    liste de tuples, parce que la recherche dichotomique a besoin d'une liste
    de cles pure.
    """
    horodatages = []
    details = []

    with gzip.open(chemin_gz, "rt", encoding="utf-8") as f:
        lecteur = csv.DictReader(f)
        colonnes = lecteur.fieldnames or []

        col_ts = _trouver(colonnes, ["timestamp", "time", "ts"])
        col_prix = _trouver(colonnes, ["price", "prix"])
        col_taille = _trouver(colonnes, ["size", "qty", "quantity", "volume",
                                         "homeNotional"])

        if not (col_ts and col_prix and col_taille):
            raise ValueError(
                f"Colonnes non reconnues dans {chemin_gz.name}. "
                f"Colonnes presentes : {colonnes}"
            )

        for ligne in lecteur:
            try:
                ts_brut = float(ligne[col_ts])
                # Bybit exprime l'horodatage en secondes avec decimales.
                # Au dela de 10^11, la valeur est deja en millisecondes.
                ts_ms = ts_brut if ts_brut > 1e11 else ts_brut * 1000
                horodatages.append(ts_ms)
                details.append((float(ligne[col_prix]), float(ligne[col_taille])))
            except (ValueError, TypeError, KeyError):
                continue

    # Le fichier peut ne pas etre trie. La recherche dichotomique l'exige.
    if any(horodatages[i] > horodatages[i + 1] for i in range(len(horodatages) - 1)):
        paires = sorted(zip(horodatages, details), key=lambda x: x[0])
        horodatages = [p[0] for p in paires]
        details = [p[1] for p in paires]

    return horodatages, details


def volume_au_niveau(horodatages, details, ts_debut, ts_fin, prix, tolerance):
    """
    Somme les tailles des trades executes a un prix donne sur une periode.

    Recherche dichotomique pour trouver le debut de la fenetre, puis parcours
    lineaire jusqu'a la fin. Sans cela, chaque mur exigerait de parcourir le
    tape entier de la journee.
    """
    i = bisect_left(horodatages, ts_debut)
    total = 0.0
    n = len(horodatages)
    while i < n and horodatages[i] <= ts_fin:
        p, taille = details[i]
        if abs(p - prix) <= tolerance:
            total += taille
        i += 1
    return total


# ----------------------------------------------------------------------
# SUIVI D'UN MUR
# ----------------------------------------------------------------------

class Mur:
    __slots__ = ("cote", "prix", "ts_debut", "ts_sous_seuil", "ts_fin",
                 "taille_initiale", "taille_max", "distance_initiale",
                 "distance_min", "franchi_pendant_vie", "ts_franchissement",
                 "sorti_carnet", "volume_execute")

    def __init__(self, cote, prix, ts, taille, milieu):
        self.cote = cote
        self.prix = prix
        self.ts_debut = ts
        self.ts_sous_seuil = None    # moment ou la taille passe sous le seuil
        self.ts_fin = None           # fin de l'observation
        self.taille_initiale = taille
        self.taille_max = taille
        self.distance_initiale = abs(milieu - prix)
        self.distance_min = self.distance_initiale
        # Franchissement survenu alors que le niveau etait encore un mur.
        # C'est le seul cas ou le lien entre le flux et la rupture est direct.
        self.franchi_pendant_vie = False
        # Premier franchissement observe, quel que soit le moment. Sert a
        # calculer le delai et donc a tester plusieurs fenetres.
        self.ts_franchissement = None
        self.sorti_carnet = False
        self.volume_execute = 0.0

    def observer(self, taille, milieu, encore_mur):
        if taille > self.taille_max:
            self.taille_max = taille

        distance = abs(milieu - self.prix)
        if distance < self.distance_min:
            self.distance_min = distance

        franchi = (milieu < self.prix) if self.cote == "bid" else (milieu > self.prix)
        if franchi:
            if self.ts_franchissement is None:
                self.ts_franchissement = self.ts_sous_seuil if not encore_mur else None
            if encore_mur:
                self.franchi_pendant_vie = True

    def noter_franchissement(self, ts):
        """Enregistre le premier franchissement observe apres la disparition."""
        if self.ts_franchissement is None:
            self.ts_franchissement = ts

    def duree_vie_s(self):
        """Duree pendant laquelle le niveau a depasse le seuil."""
        if self.ts_sous_seuil is None:
            return None
        return (self.ts_sous_seuil - self.ts_debut) / 1000

    def delai_franchissement_s(self):
        """
        Secondes entre la disparition du mur et le premier franchissement.

        Renvoie 0 si le franchissement a eu lieu du vivant du mur, et None
        si le niveau n'a jamais ete franchi dans la fenetre maximale.
        """
        if self.franchi_pendant_vie:
            return 0.0
        if self.ts_franchissement is None or self.ts_sous_seuil is None:
            return None
        return (self.ts_franchissement - self.ts_sous_seuil) / 1000

    def ratio_volume(self):
        return self.volume_execute / self.taille_max if self.taille_max else 0.0

    def issue(self, fenetre_s, distance_test, fraction_absorption):
        """
        Classe le mur pour une fenetre d'observation donnee.

        L'ordre des tests traduit la hierarchie des preuves. Le volume execute
        vient en premier parce qu'il est la seule trace directe d'un mur
        reellement consomme. Le franchissement ne sert qu'ensuite, pour
        departager un mur consomme qui a cede d'un mur consomme qui a tenu.
        """
        consomme = self.ratio_volume() >= fraction_absorption
        delai = self.delai_franchissement_s()
        franchi = delai is not None and delai <= fenetre_s

        if self.distance_min > distance_test and not consomme:
            return "jamais_teste"

        if consomme:
            # Le mur a encaisse du flux. Reste a savoir s'il a cede.
            return "balaye" if franchi else "absorbe"

        if self.sorti_carnet:
            return "sorti_carnet"

        if franchi:
            # Le niveau a ete franchi mais rien n'y a ete execute. Le mur
            # avait deja disparu quand le prix est passe. Categorie a part,
            # justement pour ne pas la confondre avec un balayage.
            return "franchi_sans_volume"

        return "retire"


# ----------------------------------------------------------------------
# PARCOURS
# ----------------------------------------------------------------------

def suivre(chemin_zip, seuil, fenetre_max_s, limite=None):
    """
    Parcourt une journee et renvoie les murs observes.

    Trois etats successifs pour un mur :
      actif     la taille depasse le seuil
      observe   la taille est repassee sous le seuil, on surveille le prix
      termine   la fenetre maximale est ecoulee, ou le niveau a ete franchi

    L'observation se poursuit jusqu'a la fenetre maximale, meme si la fenetre
    finalement retenue pour l'analyse est plus courte. Le delai reel etant
    enregistre, toute fenetre inferieure peut etre evaluee ensuite sans
    reparcourir le fichier.
    """
    fenetre_ms = fenetre_max_s * 1000

    carnet = CarnetOrdres()
    actifs = {}       # (cote, prix) -> Mur
    observes = []     # murs en fenetre d'observation
    termines = []
    nb_messages = 0
    debut_horloge = time.time()

    for message in lire_messages(chemin_zip, limite=limite):
        carnet.appliquer(message)
        nb_messages += 1

        if nb_messages % 100_000 == 0:
            import sys
            dt = carnet.datetime_utc()
            str_dt = dt.strftime('%H:%M:%S') if dt else "00:00:00"
            print(f"  Progress: {nb_messages:,} messages, {len(actifs)} murs actifs, {len(observes)} en obs., {len(termines)} termines ({str_dt} UTC)")
            sys.stdout.flush()

        if not carnet.bids or not carnet.asks:
            continue

        milieu = (max(carnet.bids) + min(carnet.asks)) / 2
        ts = carnet.timestamp
        pire_bid = min(carnet.bids)
        pire_ask = max(carnet.asks)

        # --- murs en fenetre d'observation --------------------------------
        # On surveille le niveau apres la disparition du mur, uniquement pour
        # dater le premier franchissement. Le mur est clos des qu'il survient,
        # puisque les franchissements ulterieurs n'apportent rien.
        if observes:
            encore = []
            for mur in observes:
                franchi = ((milieu < mur.prix) if mur.cote == "bid"
                           else (milieu > mur.prix))
                if franchi:
                    mur.noter_franchissement(ts)
                    mur.ts_fin = ts
                    termines.append(mur)
                elif ts - mur.ts_sous_seuil >= fenetre_ms:
                    mur.ts_fin = ts
                    termines.append(mur)
                else:
                    encore.append(mur)
            observes = encore

        # --- murs actifs ---------------------------------------------------
        for cle in list(actifs):
            cote, prix = cle
            mur = actifs[cle]
            source = carnet.bids if cote == "bid" else carnet.asks
            taille = source.get(prix)

            if taille is None or taille < seuil:
                mur.ts_sous_seuil = ts
                mur.observer(taille or 0.0, milieu, encore_mur=False)

                # Un mur sorti de la fenetre visible ne peut plus etre suivi.
                hors_fenetre = (prix < pire_bid) if cote == "bid" else (prix > pire_ask)
                if hors_fenetre:
                    mur.sorti_carnet = True
                    mur.ts_fin = ts
                    termines.append(mur)
                elif mur.franchi_pendant_vie:
                    mur.ts_fin = ts
                    termines.append(mur)
                else:
                    observes.append(mur)

                del actifs[cle]
                continue

            mur.observer(taille, milieu, encore_mur=True)

        # --- detection des nouveaux murs -----------------------------------
        # On ne regarde que les niveaux modifies par ce message, pas tout le
        # carnet, sinon le cout devient prohibitif.
        donnees = message.get("data", {})
        for cote, niveaux in (("bid", donnees.get("b", [])),
                              ("ask", donnees.get("a", []))):
            source = carnet.bids if cote == "bid" else carnet.asks
            for prix_txt, _ in niveaux:
                prix = float(prix_txt)
                taille = source.get(prix)
                if taille is None or taille < seuil:
                    continue
                if (cote, prix) in actifs:
                    continue
                actifs[(cote, prix)] = Mur(cote, prix, ts, taille, milieu)

        # Un snapshot remplace tout le carnet : les niveaux qu'il apporte
        # doivent aussi etre examines.
        if message.get("type") == "snapshot":
            for cote, source in (("bid", carnet.bids), ("ask", carnet.asks)):
                for prix, taille in source.items():
                    if taille >= seuil and (cote, prix) not in actifs:
                        actifs[(cote, prix)] = Mur(cote, prix, ts, taille, milieu)

    # Les murs encore actifs ou en observation en fin de fichier sont ecartes :
    # leur issue est inconnue et les compter fausserait la repartition.
    nb_inacheves = len(actifs) + len(observes)

    return {
        "murs": termines,
        "nb_inacheves": nb_inacheves,
        "nb_messages": nb_messages,
        "duree_traitement": time.time() - debut_horloge,
    }


# ----------------------------------------------------------------------
# RESTITUTION
# ----------------------------------------------------------------------

def mediane(valeurs):
    if not valeurs:
        return None
    t = sorted(valeurs)
    n = len(t)
    m = n // 2
    return t[m] if n % 2 else (t[m - 1] + t[m]) / 2


def percentile(tries, p):
    if not tries:
        return None
    idx = min(int(len(tries) * p / 100), len(tries) - 1)
    return tries[idx]


def ecrire_csv(murs, chemin, fenetre, distance_test, fraction):
    chemin.parent.mkdir(exist_ok=True)
    with open(chemin, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["horodatage_debut", "cote", "prix", "duree_vie_s",
                    "taille_initiale", "taille_max", "distance_initiale",
                    "distance_min", "volume_execute", "ratio_volume",
                    "franchi_pendant_vie", "delai_franchissement_s", "issue"])
        for m in murs:
            delai = m.delai_franchissement_s()
            w.writerow([
                datetime.fromtimestamp(m.ts_debut / 1000, tz=timezone.utc).isoformat(),
                m.cote,
                f"{m.prix:.2f}",
                f"{m.duree_vie_s():.1f}",
                f"{m.taille_initiale:.3f}",
                f"{m.taille_max:.3f}",
                f"{m.distance_initiale:.2f}",
                f"{m.distance_min:.2f}",
                f"{m.volume_execute:.3f}",
                f"{m.ratio_volume():.3f}",
                "oui" if m.franchi_pendant_vie else "non",
                "" if delai is None else f"{delai:.1f}",
                m.issue(fenetre, distance_test, fraction),
            ])


def sensibilite(murs, fenetres, distance_test, fraction):
    """
    Montre comment la repartition des issues varie avec la fenetre retenue.

    C'est le test decisif. Une part de balayes qui croit sans se stabiliser
    quand la fenetre s'allonge indique que la mesure capte la derive du prix
    plutot que la rupture du mur.
    """
    print()
    print("=" * 70)
    print("SENSIBILITE A LA FENETRE D'OBSERVATION")
    print("=" * 70)
    print(f"  {'fenetre':>9}  {'balaye':>8}  {'absorbe':>8}  {'retire':>8}"
          f"  {'sansvol':>8}  {'jamais':>8}  {'sorti':>8}")
    print("  " + "-" * 70)

    for fen in fenetres:
        comptes = {}
        for m in murs:
            i = m.issue(fen, distance_test, fraction)
            comptes[i] = comptes.get(i, 0) + 1
        total = len(murs)
        ligne = f"  {fen:>8}s"
        for issue in ["balaye", "absorbe", "retire", "franchi_sans_volume",
                      "jamais_teste", "sorti_carnet"]:
            pct = comptes.get(issue, 0) / total * 100
            ligne += f"  {pct:>7.1f}%"
        print(ligne)

    consommes = sum(1 for m in murs
                    if m.ratio_volume() >= fraction)
    print()
    print(f"  Murs reellement consommes : {consommes:,} "
          f"({consommes / len(murs) * 100:.1f} %)")
    print()
    print("  Lecture : les colonnes balaye et absorbe ne contiennent que des")
    print("  murs consommes, leur somme est donc constante quelle que soit la")
    print("  fenetre. Seul le partage entre les deux bouge. La colonne sansvol")
    print("  regroupe les niveaux franchis sans qu'aucun volume n'y ait ete")
    print("  execute : c'est la derive du prix, pas une rupture de mur.")

    # Distribution des delais, pour voir s'il existe un regime rapide distinct.
    delais = sorted(d for d in (m.delai_franchissement_s() for m in murs)
                    if d is not None and d > 0)
    if delais:
        print()
        print("  Delai entre disparition du mur et franchissement, en secondes")
        print("  (murs non franchis de leur vivant) :")
        for p in [10, 25, 50, 75, 90]:
            print(f"    p{p:<3} : {percentile(delais, p):.1f}")
        print()
        print("  Lecture : un delai median de quelques secondes suggere un lien")
        print("  avec la rupture du mur. Un delai median de plusieurs dizaines")
        print("  de secondes suggere une derive independante.")


def rapport(murs, nb_inacheves, nb_messages, duree, fenetre,
            distance_test, fraction):
    print()
    print("=" * 70)
    print("BILAN")
    print("=" * 70)
    print(f"  Messages parcourus       : {nb_messages:,}")
    print(f"  Duree de traitement      : {duree:.0f} s")
    print(f"  Inacheves en fin de jour : {nb_inacheves:,}")
    print(f"  MURS RETENUS             : {len(murs):,}")

    if not murs:
        print("\n  Aucun mur retenu. Abaisser le seuil ou la duree minimale.")
        return

    durees = [m.duree_vie_s() for m in murs]
    tailles = [m.taille_max for m in murs]
    distances = [m.distance_initiale for m in murs]

    print()
    print("=" * 70)
    print("CARACTERISTIQUES")
    print("=" * 70)
    print(f"  Duree de vie mediane     : {mediane(durees):.1f} s")
    print(f"  Duree de vie maximale    : {max(durees):.0f} s")
    print(f"  Taille maximale mediane  : {mediane(tailles):.2f} BTC")
    print(f"  Plus gros mur            : {max(tailles):.2f} BTC")
    print(f"  Distance initiale med.   : {mediane(distances):.2f} $")

    print()
    print("=" * 70)
    print(f"ISSUES, fenetre retenue de {fenetre} s")
    print("=" * 70)
    comptes = {}
    for m in murs:
        i = m.issue(fenetre, distance_test, fraction)
        comptes[i] = comptes.get(i, 0) + 1

    for issue in ["balaye", "absorbe", "retire", "franchi_sans_volume",
                  "jamais_teste", "sorti_carnet"]:
        n = comptes.get(issue, 0)
        print(f"  {issue:<20} : {n:>6,}  ({n / len(murs) * 100:>5.1f} %)")

    utiles = comptes.get("balaye", 0) + comptes.get("absorbe", 0)
    print()
    print(f"  Echantillon utile        : {utiles:,} murs balayes ou absorbes")
    if utiles:
        print(f"  Taux d'absorption        : "
              f"{comptes.get('absorbe', 0) / utiles * 100:.1f} %")

    # Le ratio de volume est la mesure continue derriere la classification
    # binaire absorbe contre retire. Sa distribution dit si le seuil separe
    # deux populations distinctes ou s'il coupe arbitrairement un continuum.
    ratios = sorted(m.ratio_volume() for m in murs
                    if m.taille_max
                    and m.distance_min <= distance_test
                    and m.issue(fenetre, distance_test, fraction) in ("absorbe", "retire"))
    if ratios:
        print()
        print("  Ratio volume execute sur taille du mur")
        print("  (murs testes, non franchis, non sortis) :")
        for p in [10, 25, 50, 75, 90]:
            print(f"    p{p:<3} : {percentile(ratios, p):.3f}")
        print(f"    seuil retenu pour l'absorption : {fraction}")
        print()
        print("  Lecture : si la distribution est etalee sans creux, le seuil")
        print("  coupe un continuum et la frontiere absorbe / retire est")
        print("  conventionnelle. A signaler dans les limites.")


def main():
    chemin_ob = DOSSIER_CARNET / f"{DATE}_{SYMBOLE}_ob200.data.zip"
    chemin_tr = DOSSIER_TRADES / f"{SYMBOLE}{DATE}.csv.gz"

    for chemin, nom in ((chemin_ob, "carnet"), (chemin_tr, "trades")):
        if not chemin.exists():
            print(f"Fichier {nom} introuvable : {chemin}")
            return

    print(f"Date             : {DATE}")
    print(f"Seuil mur        : {SEUIL_MUR_BTC} BTC")
    print(f"Duree minimale   : {DUREE_MINIMALE_S} s")
    print(f"Distance test    : {DISTANCE_TEST_DOLLARS} $")
    print(f"Fenetre max      : {FENETRE_MAX_S} s")
    print(f"Fenetre retenue  : {FENETRE_RETENUE_S} s")
    print()

    print("Chargement du tape des trades...")
    horodatages, details = charger_trades(chemin_tr)
    print(f"  {len(horodatages):,} trades charges")

    print("Parcours du carnet...")
    resultat = suivre(chemin_ob, SEUIL_MUR_BTC, FENETRE_MAX_S,
                      limite=LIMITE_MESSAGES)

    murs = [m for m in resultat["murs"]
            if m.duree_vie_s() is not None and m.duree_vie_s() >= DUREE_MINIMALE_S]

    print(f"  {len(murs):,} murs retenus, calcul du volume execute...")
    for m in murs:
        m.volume_execute = volume_au_niveau(
            horodatages, details, m.ts_debut, m.ts_sous_seuil,
            m.prix, TOLERANCE_PRIX)

    rapport(murs, resultat["nb_inacheves"], resultat["nb_messages"],
            resultat["duree_traitement"], FENETRE_RETENUE_S,
            DISTANCE_TEST_DOLLARS, FRACTION_ABSORPTION)

    sensibilite(murs, FENETRES_TESTEES, DISTANCE_TEST_DOLLARS,
                FRACTION_ABSORPTION)

    if murs:
        sortie = DOSSIER_SORTIE / f"murs_{DATE}.csv"
        ecrire_csv(murs, sortie, FENETRE_RETENUE_S,
                   DISTANCE_TEST_DOLLARS, FRACTION_ABSORPTION)
        print()
        print(f"  Evenements ecrits dans {sortie}")


if __name__ == "__main__":
    main()
