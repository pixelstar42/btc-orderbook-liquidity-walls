# Les murs de liquidité tiennent-ils vraiment ?

Étude sur 15 jours de carnet d'ordres BTC/USDT. Environ 13 millions de messages de carnet et 45 millions de trades.

Je trade sur mon propre capital depuis 2021 et j'ai passé un nombre absurde d'heures à fixer des carnets d'ordres. Un gros bloc apparaît à un niveau, le prix vient le tester, et là tu retiens ton souffle. Est-ce qu'il tient ? Est-ce qu'il casse ? Après quelques années tu finis par croire que tu le sens. Ce projet existe parce que j'ai voulu savoir si je le sentais vraiment, ou si je me racontais des histoires.

Spoiler : les deux, un peu.

---

## Ce que je voulais savoir

Ma question de départ, écrite avant d'avoir touché la moindre donnée :

> Quand un mur de liquidité apparaît dans le carnet, sous quelles conditions est-il absorbé plutôt que balayé, et l'activité récente du marché aide-t-elle à le prévoir ?

Mon intuition était qu'un mur n'a pas de force absolue. Un bloc de 50 BTC ne veut pas dire la même chose un dimanche mort et un mercredi où le marché échange trois fois son volume normal. La force d'un mur devrait dépendre de l'énergie disponible pour venir le tester.

J'ai aussi écrit, avant de lancer quoi que ce soit, ce que je m'attendais à trouver. C'était pour m'empêcher de rationaliser après coup :

> Je m'attends à ce que les murs cassent plus souvent quand l'activité récente est forte. Je m'attends aussi à ce qu'une bonne partie de cet effet s'explique par la volatilité et pas par mon volume quotidien, ce qui rendrait mon idée initiale redondante. Et je m'attends à ce que la proportion d'annulations soit élevée, peut être majoritaire.

Les trois se sont vérifiées. La troisième de façon spectaculaire.

---

## Les données, et ce qu'elles ne permettent pas de voir

J'ai pris les archives publiques de Bybit sur BTC/USDT perpétuel, du 1er au 15 juillet 2026. Deux flux.

**Le carnet d'ordres**, en format snapshot plus deltas. Ça veut dire que le fichier ne te donne pas l'état du carnet à chaque instant. Il te donne un état complet au départ, puis uniquement ce qui change. Pour savoir à quoi ressemblait le carnet à 14h32, il faut rejouer tous les changements depuis le dernier état complet. C'est la première brique que j'ai codée et c'est là que la plupart des gens se plantent.

**Le tape des trades**, chaque exécution avec son prix et sa taille. Environ 3 millions de lignes par jour.

### La contrainte que j'ai découverte en route

Bybit publie le carnet sur 200 niveaux de profondeur de chaque côté. J'ai pris ça pour une couverture large. Puis j'ai affiché un carnet réel et j'ai compté les prix.

**200 niveaux couvrent environ 27 dollars de plage de prix.** Sur un BTC à 59 000, ça fait 0,046 %.

Ça change complètement la portée de l'étude. Le mur que j'avais en tête quand j'ai formulé ma question, celui que je voyais en regardant des graphiques, c'est un gros bloc à un niveau rond quelques centaines de dollars plus bas. Celui-là est invisible dans ces données. Il est hors du carnet.

Ce que j'étudie ici, c'est donc autre chose : des murs à l'échelle de la microstructure, posés à quelques dollars du prix, qui vivent quelques secondes. Ce n'est pas ce que je croyais étudier au départ. J'aurais pu faire semblant que c'était pareil. Ça ne l'est pas, et le dire coûte moins cher que de se faire prendre.

---

## Comment je définis un mur

Tout le projet repose sur ces définitions. Je les ai fixées à partir des données, une seule fois, et je ne les ai pas rejouées jusqu'à obtenir un résultat qui me plaisait.

D'abord j'ai mesuré la distribution réelle des tailles de niveaux sur une journée complète, 1,15 million d'observations.

| | taille du niveau (BTC) |
|---|---|
| médiane | 0,044 |
| p99 | 4,92 |
| p99,9 | 10,63 |
| maximum | 214,70 |

Un niveau ordinaire, c'est 0,044 BTC. Autant dire de la poussière. Le p99,9 est à 10,63. J'ai donc retenu **8,8 BTC comme seuil de mur**, soit 200 fois la médiane, ce qui place la frontière juste sous le millième supérieur de la distribution. À ce seuil, il y a en moyenne 0,64 mur présent dans le carnet à un instant donné. Assez rare pour être un événement, assez fréquent pour faire un échantillon.

J'ai aussi exigé qu'un mur **persiste au moins 5 secondes**. Sans ce filtre, 97 % des détections sont du bruit algorithmique, des ordres qui apparaissent et disparaissent en une fraction de seconde.

Et je considère qu'un mur est **testé** quand le prix milieu s'approche à moins d'un dollar de son niveau.

Ce que ça donne sur les 15 jours.

| | |
|---|---|
| murs détectés et retenus | **16 262** |
| durée de vie médiane | 9,8 s |
| durée de vie maximale | 1 017 s |
| taille médiane | 13,3 BTC |
| plus gros mur | 415 BTC |
| distance médiane au prix | 3,75 $ |

---

## Les trois fois où je me suis planté

C'est la partie du projet dont je suis le plus content, alors je la mets au milieu plutôt qu'en annexe. J'ai écrit trois versions du classificateur. Les deux premières donnaient des résultats parfaitement crédibles et parfaitement faux.

### Erreur 1 : mes murs mouraient avant la fin de l'histoire

Première version. Un mur est classé au moment où sa taille passe sous le seuil.

Sauf que le scénario le plus banal d'un balayage, c'est un mur de 20 BTC qui se fait manger progressivement : 18, puis 15, puis 11, puis 8,7 BTC, et deux secondes plus tard le prix passe au travers. À l'instant où il tombe à 8,7 mon code le fermait et regardait si le prix avait traversé. Pas encore. Verdict : le mur a tenu.

Autrement dit, **tout mur en train d'être dévoré sortait par la porte « il a tenu », juste avant de céder.** Mon taux de tenue était de 73 %. Il était faux.

Correction : quand un mur passe sous le seuil, on ne le ferme pas. On continue de surveiller le prix pendant une fenêtre.

### Erreur 2 : j'ai remplacé le biais par son symétrique

Avec une fenêtre de 60 secondes, la part de balayages est passée de 11,5 % à 51 %. J'étais content deux minutes, puis j'ai regardé deux chiffres côte à côte.

Distance médiane d'un mur au prix : 8,90 $. Durée de ma fenêtre : 60 secondes.

Combien BTC bouge-t-il en 60 secondes ? Facilement 10, 20, 30 dollars. Du mouvement de fond parfaitement ordinaire.

Donc **n'importe quel mur finit par voir le prix passer sur son niveau dans les 60 secondes, juste par dérive.** Aucun rapport avec le fait qu'il ait été mangé. Un quadruplement du résultat, ce n'est pas une meilleure mesure, c'est une autre mesure.

### Erreur 3 : je cherchais une preuve qui ne peut pas exister

En essayant de corriger, j'ai voulu distinguer les murs traversés de leur vivant, pendant que leur taille dépassait encore le seuil. Le compteur affichait obstinément zéro. J'ai cru à un bug.

Ce n'était pas un bug. Le prix milieu vaut la moyenne du meilleur bid et du meilleur ask. Il est donc **toujours supérieur au meilleur bid, par construction**. Tant qu'un mur bid existe dans le carnet, le prix milieu ne peut pas passer en dessous. Il faudrait un carnet croisé, ce qui n'arrive pas.

Le franchissement est donc **toujours** postérieur à la disparition du mur. Le timing ne peut jamais, à lui seul, prouver que le mur a cédé sous le flux.

C'est un truc évident quand on le formule, et je ne l'avais pas vu. Je l'ai trouvé en butant dessus.

### Ce qui établit vraiment le lien de cause à effet

Le volume exécuté, pas le délai. Un mur consommé laisse une trace dans le tape des trades. Un mur annulé n'en laisse aucune. Un mur retiré à vide dont le prix traverse le niveau 40 secondes plus tard n'a pas été balayé : il a été annulé, et le prix est passé par là ensuite. Ce sont deux événements sans rapport.

La version finale classe donc d'abord sur le volume. Le délai ne sert plus qu'à départager les murs **effectivement consommés** entre ceux qui ont cédé et ceux qui ont tenu.

Et ça se vérifie : le nombre de murs consommés est rigoureusement constant quelle que soit la fenêtre choisie. Le paramètre arbitraire ne touche plus au dénominateur.

---

## Ce que j'ai trouvé

### D'abord, la grande majorité des murs sont du décor

Répartition des 16 262 murs.

| issue | nombre | part |
|---|---|---|
| jamais testé, le prix ne s'en est jamais approché | 6 615 | 40,7 % |
| retiré, disparu après approche sans volume exécuté | 5 849 | 36,0 % |
| balayé, consommé puis franchi | 1 811 | 11,1 % |
| franchi sans volume, dérive du prix sans rapport | 1 659 | 10,2 % |
| absorbé, consommé et a tenu | 328 | 2,0 % |

**Trois murs sur quatre disparaissent sans que rien n'ait été exécuté à leur niveau.** Ils sont retirés, pas mangés.

Je ne vais pas écrire le mot spoofing, parce que je n'ai aucun moyen de connaître l'intention. Un ordre retiré avant d'être touché peut être de la manipulation, mais aussi de la gestion d'inventaire, un market maker qui repositionne, une couverture devenue inutile. Ce que les données disent, c'est que le niveau a disparu sans exécution. Point.

Mais quand même. Quand tu regardes un carnet et que tu vois un gros bloc, il y a une chance sur quatre seulement qu'il finisse par encaisser quoi que ce soit.

### Ensuite, l'absorption ne dure pas

Parmi les 2 139 murs qui ont réellement encaissé du flux, voici combien retiennent encore le prix après un certain temps.

![Décroissance de l'absorption](figures/01_decroissance.png)

| au bout de | murs retenant encore le prix |
|---|---|
| 0 s | 28,9 % |
| 5 s | 15,3 % |
| 30 s | 9,0 % |
| 120 s | 5,6 % |

**Un mur absorbé sur vingt tient encore deux minutes plus tard.**

C'est le résultat que je trouve le plus utile, parce qu'il contredit frontalement la façon dont j'utilisais moi-même les murs il y a quelques années. Un gros bloc, ce n'est pas un support. C'est un ralentisseur. Il achète du temps, il ne change pas la direction.

Ça ne veut pas dire qu'un mur ne sert à rien. Ça veut dire que sa valeur informationnelle a une durée de vie de quelques secondes, pas de quelques heures.

### Et enfin, le truc que je ne cherchais pas

C'est là que ça devient intéressant. J'ai regardé le taux d'absorption jour par jour, en fonction du volume échangé.

![Plat au contact, en pente cinq secondes plus tard](figures/02_plat_vs_pente.png)

Au moment du contact, aucun lien. Le taux oscille entre 24,7 % et 34,4 % quel que soit le volume de la journée. Corrélation de +0,10, c'est-à-dire rien.

Cinq secondes plus tard, un lien net. Corrélation de −0,53. Les journées calmes tiennent à 19 ou 21 %, les journées les plus actives à 12 ou 13 %.

**L'activité du marché ne change pas la probabilité qu'un mur absorbe le flux. Elle change la durée pendant laquelle cette absorption tient.**

Un mur bloque le prix aussi souvent un dimanche mort qu'un mercredi de panique. Mais le dimanche ce blocage dure, et le mercredi il se dissout en quelques secondes.

Mon hypothèse de départ était donc juste dans sa direction, mais pour une raison plus fine que ce que j'avais imaginé. Je pensais que l'activité déterminait **si** un mur cède. En fait elle détermine **à quelle vitesse**.

Voici les quinze journées.

![Les quinze journées](figures/03_quinze_jours.png)

---

## Ce que ces résultats ne permettent pas de dire

Cette section est aussi importante que la précédente. Si je la sautais, quelqu'un me poserait la question, et il aurait raison.

**Je ne peux pas séparer le volume de la volatilité.** Sur ces 15 jours, les deux corrèlent à **+0,977**. C'est pratiquement la même variable. Toute tentative de les distinguer par corrélation partielle donne des coefficients instables qui changent de signe selon l'horizon, ce qui est le symptôme classique de la colinéarité. Je parle donc d'**activité de marché** et pas de volume, parce que c'est tout ce que les données supportent.

**Quinze jours, c'est quinze points.** Ma variable explicative varie au niveau de la journée. Les murs d'une même journée partagent le même régime, les mêmes participants, la même volatilité. Ce ne sont pas des observations indépendantes. Avoir 16 000 murs ne donne pas la puissance statistique de 16 000 observations : elle est celle de 15. Une corrélation de −0,53 sur 15 points reste compatible avec le hasard. **Ce travail décrit une tendance, il ne l'établit pas.**

**Le dénominateur change de taille selon les jours.** La part de murs qui franchissent le seuil de consommation varie de 7,3 % à 20,1 %, corrélée à +0,57 avec le volume. J'ai testé si ça biaisait le résultat en comparant le ratio de volume médian des murs consommés entre jours calmes et jours agités : 0,940 contre 0,945. Les murs ajoutés les jours actifs ne sont pas d'une autre nature. Le biais de composition est donc écarté, mais la variation de taille reste à signaler.

**Je ne vois que 27 dollars de carnet.** Les niveaux plus éloignés, ceux que la plupart des traders regardent réellement, sont hors de portée de ces données.

**La taille affichée n'est pas la taille réelle.** Les ordres iceberg cachent leur volume. Un mur peut avoir une capacité d'absorption bien supérieure à ce qu'il montre, et je n'ai aucun moyen de le détecter.

**Les murs n'apparaissent pas au hasard.** Ils sont posés là où quelqu'un anticipe un support ou une résistance. Ce que j'observe est conditionné à la décision de poser le mur, pas à un tirage aléatoire.

---

## Ce que je ferais ensuite

La question qui m'intéresse vraiment, et à laquelle ces données ne répondent pas : pourquoi le prix rebondit à certains endroits précis sur un graphique et pas à d'autres. Les zones de plusieurs heures et plusieurs centaines de dollars, pas les murs de 27 dollars et 9 secondes.

Le carnet ne peut pas y répondre, il est trop étroit. Mais le tape des trades, si. Avec 45 millions d'exécutions sur 15 jours, chacune avec son prix, on peut construire un profil de volume : combien de BTC ont réellement changé de main à chaque niveau de prix. Et là on peut tester une question précise : **les zones où le prix rebondit coïncident-elles avec les niveaux où beaucoup de volume s'est accumulé auparavant ?**

C'est la suite naturelle, avec des données que j'ai déjà sur mon disque. C'est ce sur quoi je veux travailler.

---

## Le code

Cinq fichiers, à lancer dans cet ordre.

| fichier | rôle |
|---|---|
| `telecharger_donnees.py` | récupère carnet et trades depuis les archives publiques Bybit, sans rien décompresser |
| `carnet.py` | rejoue snapshots et deltas, reconstruit l'état du carnet à n'importe quel instant |
| `explorer_niveaux.py` | mesure la distribution des tailles de niveaux, sert à fixer le seuil de mur |
| `suivre_murs.py` | suit chaque mur de son apparition à sa disparition et classe son issue |
| `analyser_periode.py` | applique le tout aux 15 jours et calcule les variables de contexte |

Aucune dépendance externe, uniquement la bibliothèque standard de Python. Les fichiers de carnet font environ 400 Mo compressés par jour et ne sont jamais décompressés sur le disque : tout est lu en flux depuis les archives. Une journée complète se traite en une centaine de secondes.

```bash
python telecharger_donnees.py    # ajuster les dates en haut du fichier
python explorer_niveaux.py       # pour choisir le seuil
python analyser_periode.py       # produit evenements/ et resume_journalier.csv
```

---

## Ce que ce projet m'a appris

Trois choses, dans l'ordre où elles me sont tombées dessus.

Un résultat crédible n'est pas un résultat correct. Mes deux premières versions donnaient des chiffres parfaitement présentables. La seule raison pour laquelle je les ai attrapées, c'est qu'à chaque fois un chiffre me paraissait bizarre et que je suis allé voir pourquoi au lieu de passer à la suite.

Le paramètre qu'on choisit est souvent le résultat qu'on obtient. Mon taux d'absorption variait de 26 % à 5 % selon la fenêtre retenue. La sortie honnête n'était pas de mieux choisir la fenêtre, c'était de renoncer à en choisir une et de rapporter le taux comme une courbe.

Et ce que je croyais savoir sur les murs après quatre ans à les regarder était à moitié faux. La moitié juste, c'est que l'activité du marché compte. La moitié fausse, c'est que je les prenais pour des supports alors que ce sont des ralentisseurs.

C'est plutôt un bon score, mais je ne l'aurais jamais su sans écrire le code.
