# Socle & Régimes — spécification pour Claude Code

Version 1.0 · 1er novembre 2026 · Auteur : Léo Lombardini (Horacle Capital)

Ce fichier est la **ligne directrice** d'une stratégie d'investissement long terme. Il sert de cahier des charges à Claude Code pour construire un outil Python qui :

1. détecte le **régime économique** (où en est-on ?) ;
2. **screene** et **note** les entreprises (lesquelles sont bonnes ?) ;
3. **classe** et **pondère** les lignes (combien de chaque ?) ;
4. dit **quand** acheter, alléger, rééquilibrer (à quel moment ?) ;
5. vérifie que l'**objectif** reste atteignable (est-ce que ça marche ?).

Tous les seuils sont dans `config.yaml`. Les preuves chiffrées de chaque règle sont dans l'annexe A ; les scripts qui les ont produites sont dans `research/`.

---

## 0. Instructions pour Claude Code

### 0.1 Ce qu'on attend

- Un projet Python modulaire, testé (`pytest`), où **chaque règle de ce document correspond à une fonction** et à au moins un test unitaire.
- Une exécution mensuelle (`python -m socle run --date YYYY-MM-DD`) qui produit un **rapport** : régime, signaux, liste notée des entreprises, poids cibles, ordres proposés, contrôles de risque.
- Un moteur de **backtest** qui rejoue exactement le même code sur l'historique, sans regarder le futur.
- **Aucun ordre envoyé automatiquement** : l'outil propose, l'humain valide (règle de prudence, voir §11).

### 0.2 Principes non négociables

| Principe | Traduction technique |
| --- | --- |
| Pas de regard vers le futur | Chaque donnée porte une date de disponibilité ; les fondamentaux ne sont utilisables que 90 jours après la clôture de l'exercice ou du trimestre (`as_of_lag_days_fundamentals`). |
| Pas de nombre magique | Tout seuil vient de `config.yaml`. |
| Traçabilité | Chaque décision du rapport cite la règle (R1…R24) et les valeurs qui l'ont déclenchée. |
| Robustesse avant optimisation | Aucun paramètre n'est optimisé sur le backtest ; on teste plusieurs valeurs et on garde une valeur « au milieu du plateau ». |
| Simplicité | Si une méthode complexe ne bat pas sa version simple hors échantillon, on garde la simple (voir §7 : HRP n'a pas battu les poids égaux). |

### 0.3 Structure de projet attendue

```
socle/
  config.yaml
  data/            # chargeurs : prix IBKR, FRED, fondamentaux, univers
  regime/          # §3  ratios de Gave, quadrant
  roles/           # §4  correspondance rôles -> actifs (mode A ou B), proxys or/obligations
  screening/       # §5  filtres éliminatoires, grille sur 10, prix d'achat maximal
  ranking/         # §6  score composite
  weighting/       # §7  poids base / satellites / lignes (HRP, inverse vol)
  timing/          # §8  filtres de tendance, entrée en 4 tranches
  rebalancing/     # §9  bandes, bascules, flux
  risk/            # §10-11 objectif, bootstrap, garde-fous pré-ordre
  backtest/        # §12 moteur walk-forward, coûts, placebos
  report/          # rapport mensuel (markdown + CSV)
  tests/
research/          # scripts ayant produit les preuves de l'annexe A
```

---

## 1. La logique économique en une page

**Idée centrale** : un portefeuille long terme doit survivre aux quatre régimes économiques, puis chercher du rendement en plus. On sépare donc une **base** à règles fixes (la quille du voilier, qui l'empêche de chavirer) et des **satellites** actifs (les voiles, réglées selon le vent).

Les quatre régimes viennent de deux questions (Charles Gave, *The General Theory of Portfolio Construction*, 2024) :

| | La monnaie garde sa valeur | La monnaie se déprécie |
| --- | --- | --- |
| **L'économie transforme bien l'énergie (croissance)** | Boom déflationniste (+2) : actions de croissance | Boom inflationniste (0) : or, matières premières, value |
| **L'énergie coûte trop cher (pas de croissance)** | Bust déflationniste (0) : obligations d'État, cash | Bust inflationniste (−2) : cash, énergie, or |

Les cinq principes qui guident tout le reste :

1. **Construction avant sélection** : la répartition entre rôles décide l'essentiel du résultat (Gave, Dalio).
2. **Exclure plutôt que prédire** : on écarte l'actif qui n'a aucune chance au lieu de deviner l'avenir (Gave).
3. **Qualité mesurable à prix plafonné** : rentabilité du capital élevée, payée sous un prix maximal calculé (Smith, Lynch, Eveillard).
4. **Règles écrites avant l'argent** : entrée, sortie, rééquilibrage décidés à froid (Druckenmiller, Tudor Jones).
5. **Tenir la méthode pendant les années de retard**, sauf si le critère d'échec écrit est atteint (Eveillard, Train ; contre-exemple Fundsmith 2026).

---

## 2. Architecture du portefeuille

| Bloc | Poids | Contenu | Pilotage |
| --- | --- | --- | --- |
| **Base** | 70 % | 40 % croissance (dont ≥ 20 % énergie) ; antifragile 25 % si or, 30 % si obligations ; cash = le reste (35 % ou 30 %) (1/3 chacun avant le 2026-11-02) | Poids fixes ; antifragile = or OU obligations selon §3 ; bandes §9 |
| **Satellites** | 30 % (max 40 %) | 0 à 3 poches actives selon le quadrant | §4.3, §5-8 |

**R1** — La base pèse au moins 60 % et n'est modifiée que par ses propres règles.
*Amendement 2026-11-02 :* croissance 40 %, cash 30 %, antifragile 30 % (au lieu de 1/3 chacun). Balayage 15-75 % de croissance, reste partagé à parts égales : Sharpe maximal à 40 % sur 1972-2026 (0,725 contre 0,707 à 1/3), plateau 30-45 % ; 2015-2026 après impôts 1,021 (max 1,026 à 1/3). Coût : 2008 réel −16 % au lieu de −12 %.

*Amendement 2026-11-02 (b) :* poids antifragile distinct selon l'actif : or 25 %, obligations 30 %, cash = le reste. Grille 0-55 % sur chaque poids, croissance 40 % : Sharpe 1972-2026 plat entre 20 et 25 % d'or (0,730 contre 0,725 à 30 %), perte maximale réelle −24,0 % contre −27,5 % ; l'optimum or varie selon la sous-période (30 / 50 / 35 %). Le Sharpe croît avec le poids obligataire jusqu'au bord de la grille dans chaque sous-période, effet de la baisse des taux 1982-2020 non reproductible : poids obligataire maintenu à 30 %.
**R2** — Les satellites ne dépassent jamais 40 % (au-delà, la pire chute sort du budget, §10).
**R3** — Au moins 20 % du rôle « croissance » est investi en producteurs d'énergie (l'énergie ne pèse plus que ~4 % du S&P 500, contre 30 % en 1980).

---

## 3. Module régime : où en est l'économie ?

### 3.1 Les deux signaux (vérifiés le 1er jour ouvré de chaque mois)

```
S_energie = +1 si  SP500 / WTI                       > MM_84 mois(SP500 / WTI)   sinon -1
S_monnaie = +1 si  TR_obligation_US_10ans / Or_USD   > MM_84 mois(TR / Or)       sinon -1
```

- `TR_obligation_US_10ans` : indice de rendement total d'une obligation à duration constante 10 ans. S'il n'est pas disponible, le reconstruire depuis le taux 10 ans (FRED `GS10`) : chaque mois, on achète une obligation au pair de 10 ans au taux `y_{t-1}` et on la revalorise au taux `y_t` (formule dans `research/backtest.py`, fonction `bond_tr`).
- Les moyennes mobiles sont simples, sur 84 observations mensuelles de fin de mois.

### 3.2 Le quadrant

| S_energie | S_monnaie | Quadrant | Score |
| --- | --- | --- | --- |
| +1 | +1 | Boom déflationniste | +2 |
| +1 | −1 | Boom inflationniste | 0 |
| −1 | +1 | Bust déflationniste | 0 |
| −1 | −1 | Bust inflationniste | −2 |

Signal de contrôle (alerte seulement) : `SP500 / Or` sous sa MM 84 mois → « marché baissier au sens de Gave ». Historiquement, cette cassure précède de quelques mois celle de `SP500 / WTI`.

### 3.3 Règles

**R4** — Poche antifragile de la base : **or (25 %) si S_monnaie = −1, obligations (30 %) si S_monnaie = +1**, le cash prend le reste. Jamais les deux (en mode B, voir §4.2).
**R5** — La bascule s'exécute à la fin du mois du signal, sans attendre de rééquilibrage (7 bascules en 54 ans).
**R6** — Le quadrant choisit la poche satellite active (§4.3).

### 3.4 Version euros (signal fantôme)

Calculer chaque mois les mêmes ratios en euros (MSCI World ou Europe en EUR / Brent en EUR ; Bund ou OAT 10 ans TR / or en EUR) et les **journaliser sans les utiliser**. Ils remplacent les signaux US seulement si un backtest montre un écart placebo au moins aussi net (annexe A.1).

---

## 4. Module rôles : que détenir pour chaque rôle ?

Le code ne manipule pas « de l'or » ou « des obligations », mais des **rôles**. Chaque rôle a une implémentation en mode A (multi-actifs) et en mode B (100 % actions). Changer de compte, c'est changer `meta.mode`, pas le code.

### 4.1 Mode A — multi-actifs

| Rôle | Implémentation |
| --- | --- |
| Croissance | ETF actions monde (+ panier énergie ≥ 20 %) |
| Cash | Fonds monétaire EUR ou cash rémunéré |
| Or | ETC or physique |
| Obligations | ETF obligations d'État 7-10 ans |

> **Mise en œuvre 2026-11-02.** Mode A codé (`roles_mode_A` dans config.yaml, ETF / ETC UCITS cotés en EUR ; PRIIPs interdit les ETF domiciliés aux États-Unis aux clients de détail UE). Rôle croissance : panier d'actions conservé (décision du 2026-11-02), option `growth: etf`. Or = ETC adossé à l'or physique, rôle entier (pas d'ajustement k). Obligations = ETF d'État zone euro 7-10 ans, y compris en bust déflationniste (R9 « 100 % cash » vaut pour le mode B, faute d'actions qui protègent). Cash = fonds monétaire EUR, tampon de 5 % en compte. `meta.mode` reste B tant que les autorisations IBKR ne sont pas accordées ; le tableau de bord montre les deux modes.

### 4.2 Mode B — 100 % actions

Conclusion des tests (annexe A.4-A.6) : **l'or se simule correctement avec des actions, les obligations non**.

| Rôle | Implémentation en actions | Preuve |
| --- | --- | --- |
| Croissance | ETF actions ou panier ≥ 20 actions | — |
| Cash | Le cash du compte (toujours autorisé) | — |
| Or | 50 % sociétés de redevances (« royalties / streaming » : elles financent les mines contre une part de la production) + 50 % grandes minières, **ajusté en volatilité**, le reste en cash | Corrélation 0,83 avec l'or, volatilité 15,7 % contre 16,2 % pour l'or (2011-2026) |
| Obligations | 50 % cash + 50 % défensives (services publics + consommation de base) ; **100 % cash en bust déflationniste** | Les défensives ont une corrélation de 0,29 seulement avec les obligations longues, et ont perdu 29 % en 2008 quand les obligations gagnaient 17 % |
| Énergie | Panier de producteurs d'énergie | — |

**Ajustement en volatilité (rôle or)** — image : une minière d'or est un levier sur l'or (bêta ≈ 2). Pour retrouver le « poids » de l'or, on n'en achète qu'une fraction `k` et on garde le reste en cash.

```
k_t = min(1, vol_36m(or) / vol_36m(panier_proxy))      # calculé avec des données jusqu'à t-1
rendement_role_or = k_t * rendement_panier + (1 - k_t) * rendement_cash
```

En moyenne, `k ≈ 0,45` sur 2011-2026.

**R7** — Un titre n'entre dans le panier « or » que si, sur 36 mois : corrélation avec l'or ≥ 0,60 et bêta au marché actions ≤ 0,70.
**R8** — Au moins 3 noms par sous-panier (redevances, minières) pour ne pas dépendre d'une seule société.
**R9** — En bust déflationniste, le rôle « obligations » est 100 % cash (aucune action ne protège dans ce régime).

### 4.3 Poches satellites selon le quadrant

| Quadrant | Poche active | Secteurs privilégiés | Filtres prioritaires |
| --- | --- | --- | --- |
| Boom déflationniste (+2) | Qualité-croissance | Technologie hors spéculation, santé, consommation à pricing power, logiciels | ROCE, croissance BPA, PEG |
| Boom inflationniste (0) | Actifs réels | Énergie, matériaux, minières, redevances, industriels, émergents | EV/EBIT, bilan |
| Bust inflationniste (−2) | Défense | Énergie, redevances or, cash | Bilan, tendance |
| Bust déflationniste (0) | Défensif | Consommation de base, santé, cash | Dette faible, conversion cash |

**R10** — La poche qui devient inactive est vendue en 4 tranches hebdomadaires ; son produit va en cash jusqu'à ce que la nouvelle poche soit construite selon §8.

---

## 5. Module screening : quelles entreprises ?

### 5.1 Univers

Actions cotées dans les pays développés (US, Europe, Canada, Japon) avec capitalisation ≥ 2 Md€ et volume quotidien moyen ≥ 5 M€. Banques et assurances exclues de la grille (traitées par ETF ou grille séparée, comme le fait Terry Smith).

### 5.2 Filtres éliminatoires (un seul suffit à exclure)

| Critère | Exclusion si |
| --- | --- |
| Dette nette / EBITDA | > 3 |
| Couverture des intérêts (EBIT / charges d'intérêts) | < 5 |
| Free cash-flow négatif | 2 des 3 dernières années |
| Croissance annuelle du nombre d'actions sur 3 ans | > 3 % (dilution) |

### 5.3 Grille de qualité sur 10 points

| Famille | Critère | 1 point si | Origine |
| --- | --- | --- | --- |
| Qualité | ROCE moyen 5 ans | > 15 % (+1 point si > 25 %) | Terry Smith |
| Qualité | Marge brute | > 40 % | Smith |
| Qualité | Marge opérationnelle | > 15 % | Smith |
| Qualité | Conversion cash (FCF / résultat net) | > 80 % | Smith |
| Solidité | Couverture des intérêts | > 15 | Smith |
| Croissance | BPA, croissance annuelle 5 ans | ≥ 10 % | Comgest |
| Croissance | Chiffre d'affaires, croissance annuelle 5 ans | ≥ 5 % | Smith |
| Prix | PEG | ≤ 1,5 | Peter Lynch |
| Prix | EV / EBIT | ≤ 12 (≤ 20 si ROCE > 25 %) | J.-M. Eveillard, ajusté qualité |

Formules :

```
ROCE            = EBIT / (capitaux propres + dette nette)
Conversion cash = FCF / résultat net
PEG             = PER / (croissance annuelle du BPA en points de %)
EV / EBIT       = (capitalisation + dette nette) / EBIT
Rendement FCF   = FCF / capitalisation
```

**Ajustements** :
- Secteurs à faibles marges structurelles (énergie, matériaux, industrie, services publics) : les seuils de marge et de ROCE deviennent « quartile supérieur du secteur ».
- Catégorie de Lynch déterminée avant la note : croissance rapide (BPA ≥ 20 %/an), valeur solide, cyclique, retournement, actif sous-évalué. Les cycliques sont notés sur la moyenne de 8 ans, jamais sur le pic.

**R11** — Entrée possible si score ≥ 7/10 et aucun éliminatoire. **R12** — Sortie si score < 5/10 ou thèse invalidée.

### 5.4 Prix d'achat maximal

Le prix maximal est le **plus bas** des prix suivants (ceux qui s'appliquent à la catégorie) :

```
Prix_PEG     = 1,5 × g(%) × BPA                          # PER maximal = 1,5 × croissance
Prix_EV_EBIT = (EV_EBIT_max × EBIT − dette nette) / nombre d'actions
Prix_FCF     = FCF par action / (inflation attendue + 1 %)   # rendement FCF ≥ 3,5 %
```

Image : le recrutement. Les éliminatoires sont le casier judiciaire, la grille est l'entretien, le prix maximal est le salaire au-delà duquel on n'embauche pas, même un excellent candidat.

**R13** — Jamais d'achat au-dessus du prix maximal.

> **Amendement 2026-11-02 (Léo).** R13 ne s'applique plus à la base (filtres de santé seulement). Pour les satellites, R13 devient relative : P/E du mois au plus égal à sa propre médiane sur 60 mois (BPA TTM connu à la date ; pour un cyclique, BPA normalisé = moyenne des 8 derniers BPA annuels). Moins de 36 mois de P/E positif (hors US, BPA ≤ 0) : repli sur le prix maximal ci-dessus, ligne à demi-poids. Paramètres : `timing.relative_valuation` dans config.yaml.

---

## 6. Module classement

Score composite pour les titres qui passent §5 :

```
composite = 0,5 × qualité_normalisée + 0,3 × décote_vs_prix_max + 0,2 × momentum_12-1
```

- `qualité_normalisée` = score sur 10 / 10.
- `décote_vs_prix_max` = 1 − prix / prix maximal, borné à [0, 1].
- `momentum_12-1` = rendement sur 12 mois en excluant le dernier mois, converti en rang centile dans l'univers.

Pourquoi un terme de momentum : en 2026, Terry Smith a reconnu qu'acheter des entreprises de qualité en pleine chute revenait à « attraper un couteau qui tombe » dans un marché dominé par les fonds indiciels. Le momentum ne choisit pas les entreprises ; il retarde l'achat de celles qui chutent encore.

**R14** — Dans chaque secteur, on retient les 1 ou 2 meilleurs composites.

---

## 7. Module pondération

### 7.1 Ce qu'ont montré les tests (annexe A.2)

Sur les classes d'actifs, aucune méthode statistique n'a battu les poids égaux en Sharpe : poids égaux 0,65 ; parité de risque 0,63 ; Markowitz 0,58 (avec la pire chute, −49 %) ; HRP 0,54. La base garde donc des **poids fixes**.

### 7.2 Règles

| Niveau | Méthode |
| --- | --- |
| Base / satellites | Poids fixes 70 / 30 |
| Dans la base | croissance 40, or 25 / obligations 30, cash le reste + R4 |
| Entre les poches satellites | Selon le quadrant (§4.3) |
| Dans une poche satellite | **HRP** sur 36 mois de rendements, covariance avec rétrécissement de Ledoit-Wolf ; repli : inverse de la volatilité |

**R15** — Plafonds : 5 % du portefeuille total par entreprise, 10 % des satellites par secteur, plancher 1 % (sinon la ligne n'en vaut pas les frais).

### 7.3 Markowitz : à quelle condition

Autorisé seulement dans une poche satellite, avec plafonds R15, covariance rétrécie et rendements espérés rétrécis vers la moyenne de la poche. Il doit battre poids égaux et HRP **hors échantillon** dans le backtest (§12) ; sinon il reste désactivé.

---

## 8. Module timing : les bons moments

Trois niveaux, du plus lent au plus rapide.

### 8.1 Niveau économie (mensuel)
Le quadrant (§3) décide quelles poches existent et la bascule or/obligations. Rien d'autre ne bouge la base.

### 8.2 Niveau marché (mensuel, satellites seulement)

Règle de Paul Tudor Jones sur la moyenne mobile de 10 mois (≈ 200 jours), testée sur les clôtures de fin de mois du S&P 500 de 1999 à 2026 : même rendement que l'achat-conservation (8,6 % contre 8,8 % par an), mais pire chute divisée par plus de deux (−22 % contre −51 %).

**R16** — Si l'indice actions monde clôture le mois sous sa moyenne 10 mois : aucun nouvel achat dans les satellites. Les lignes existantes passent au contrôle R17.

### 8.3 Niveau titre

**R17** — Une ligne satellite qui clôture le mois sous sa propre moyenne 10 mois est « en alerte » : pas de renforcement, revue de thèse. Elle est vendue si, en plus, son score a baissé ou si sa thèse est invalidée.

**R18** — Conditions d'achat simultanées :
1. score ≥ 7 et aucun éliminatoire ;
2. prix ≤ prix maximal (§5.4) ;
3. prix au-dessus de sa moyenne 10 mois **ou** décote ≥ 20 % sous le prix maximal (exception contrariante limitée) ;
4. R16 non déclenchée.

**R19** — Entrée en 4 tranches égales, une par semaine. Si une condition de R18 tombe pendant l'entrée, les tranches restantes sont annulées.

**R20** — Raisonner à 18 mois : la thèse écrite décrit ce que l'entreprise sera dans 18 mois, pas son dernier trimestre (Druckenmiller).

---

## 9. Module rééquilibrage

Test (annexe A.3) : sur la base, une bande relative de ±20 % a donné le meilleur Sharpe (0,80) avec 0,75 rééquilibrage par an, contre 4 pour le trimestriel et 12 pour le mensuel.

```
rééquilibrer si  |w_i - w_i_cible| / w_i_cible > 20 %   pour au moins un rôle i
```

Exemple : cible 33,3 % → on agit si le poids sort de 26,7 % – 40 %.

**R21** — Base : contrôle mensuel, rééquilibrage seulement si la bande est franchie ; bascule R5 immédiate.
**R22** — Satellites : revue annuelle ; une ligne est allégée si elle dépasse 1,5 fois son poids cible ou 5 % du total.
**R23** — Les apports, dividendes et ventes vont d'abord au rôle le plus en retard sur sa cible, avant toute vente (économie de frais et d'impôts).

---

## 10. Module objectif et risque

### 10.1 L'objectif fiable

Un objectif = **trois chiffres**, recalculés chaque année par bootstrap par blocs (20 000 décennies simulées en tirant des blocs de 12 mois réels de 1972 à aujourd'hui) :

| Élément | Valeur actuelle | Sens |
| --- | --- | --- |
| Central | 9 % par an nominal | Médiane des simulations (70/30, satellites +3 points) |
| Plancher | 4,5 % par an sur 10 ans | Mauvais cas sur dix |
| Ambition | 10-12 % | Seulement si les satellites battent leur repère |

Probabilités actuelles (70/30, satellites +3 points/an) : 48 % d'atteindre 10 %, 25 % pour 12 %, 6 % pour 15 %. **15 % n'est pas un objectif, c'est un pari.**

Rendement exigé des satellites pour un objectif donné :

```
r_satellites = (r_cible − w_base × r_base) / (1 − w_base)
```

Avec w_base = 70 % et r_base ≈ 8,3 % : 10 % demande ~14 % par an aux satellites ; 15 % en demanderait ~31 %.

### 10.2 Budget de risque

- Pire chute du portefeuille total : −15 % en scénario médian, −25 % toléré dans le mauvais cas sur dix.
- **Critère d'échec** (R24) : si le rendement annualisé sur 5 ans glissants passe sous 4,5 %, on rouvre la méthode. C'est le seul cas où la méthode change.
- Argent nécessaire dans 2-3 ans : jamais dans les satellites ; il reste dans le cash et l'antifragile de la base.

---

## 11. Garde-fous avant chaque ordre

Le module `risk/pretrade.py` bloque un ordre si une seule réponse est « oui ».

| Contrôle | Règle source |
| --- | --- |
| L'achat suit-il une hausse > 50 % sur 6 mois sans que le score ait été recalculé ? | Acheter la performance d'hier (Carmignac 2009-2013) |
| Une règle écrite est-elle contournée ? | Druckenmiller, mars 2000 : −3 Md$ |
| Dette nette / EBITDA > 3 ou couverture < 5 ? | Bilans fragiles (Bolton) |
| Renforcement d'une ligne dont la thèse est invalidée ? | Tudor Jones |
| Or ET obligations dans la poche antifragile ? | Gave |
| Prix > prix maximal ? | Comgest, Lynch, Eveillard |
| Ligne > 5 % du total ou secteur > 10 % des satellites ? | R15 |
| Changement de méthode sans critère d'échec atteint ? | Fundsmith 2026 |
| Indice en baisse de plus de 3 % aujourd'hui, ou information de moins de 48 h ? | Pas de décision à chaud |
| Argent à 2-3 ans placé en satellites ? | §10.2 |

Chaque ordre validé est écrit dans un **journal** : date, ligne, montant, règle(s) appliquée(s), thèse, ce qui invaliderait la décision.

---

## 12. Protocole de validation (backtest)

Le backtest doit respecter :

1. **Walk-forward** : à chaque date, on n'utilise que les données disponibles à cette date.
2. **Délai des fondamentaux** : 90 jours après la clôture.
3. **Biais du survivant** : l'univers historique inclut les sociétés disparues ou délistées ; à défaut, le rapport le signale en tête.
4. **Coûts** : 0,1 % par transaction ; flat tax de 30 % sur plus-values en compte-titres dans une variante.
5. **Placebos** : chaque signal est aussi testé inversé ; un signal n'est retenu que si le placebo fait nettement moins bien (référence : 5,8 % contre 2,4 % réel pour R4).
6. **Robustesse** : chaque fenêtre de moyenne mobile testée à plusieurs valeurs (ex. 36, 60, 84, 120 mois) ; on garde une valeur au milieu d'un plateau de résultats.
7. **Épisodes de stress** obligatoires dans le rapport : 1973-74, 2000-02, 2008, 2013 (krach de l'or), mars 2020, 2022.
8. **Prix de fin de mois** (pas de moyennes mensuelles) pour toutes les règles de tendance.

**Mise en œuvre (2026-11-02)** : `socle/backtest.py`, base seule en mode A, 2015-01 → dernier mois clos, onglet « Bêta et backtest » du tableau de bord. Régime recalculé chaque fin de mois sur les seules clôtures connues (or prolongé avant GLD par la série de recherche), poids appliqués au mois suivant ; croissance = indices (IWDA, XDW0) faute de capitalisations historiques sans biais ; bande R21, frais 0,1 %, variante flat tax (prix moyen pondéré, report des moins-values) ; placebo signal inversé ; comparaison base sans régime, MSCI World, 60/40. Pas encore couverts : satellites, 1972-2014 en ETF réels, épisodes 1973-74 / 2000-02 / 2008 (fenêtre 2015-2026).

Critères d'acceptation de la version 1 :

| Mesure | Seuil minimal |
| --- | --- |
| Rendement réel annualisé de la base (mode A, 1972-2026) | ≥ 5 % |
| Pire perte réelle de la base | ≥ −30 % |
| Écart mode B vs mode A (Sharpe, 2011-2026) | ≤ 0,10 |
| Reproduction des chiffres de l'annexe A | ± 0,3 point |

---

## 13. Rapport mensuel attendu

1. Régime : valeurs des trois ratios, de leurs moyennes, quadrant, changement éventuel.
2. Base : poids actuels, poids cibles, bande franchie ou non, bascule or/obligations.
3. Satellites : poche active, liste notée (score, prix maximal, décote, momentum, statut tendance), entrées et sorties proposées.
4. Ordres proposés, en tranches, avec règle citée.
5. Risque : pire chute en cours, rendement 5 ans glissants vs critère d'échec, probabilités de l'objectif.
6. Journal des décisions du mois.

---

## 14. Questions ouvertes (à trancher par Léo avant la mise en production)

| Sujet | Question |
| --- | --- |
| Enveloppes | Quelle part en PEA (actions UE, ETF UCITS) et quelle part en compte-titres IBKR ? Le PEA change l'univers du mode B. |
| Signaux en euros | Après backtest §3.4, bascule-t-on sur les signaux EUR ? |
| Couche saisonnière | Garde-t-on la repondération selon le cycle de consommation annuel, ou le quadrant la remplace-t-il ? |
| Source de fondamentaux | IBKR (Reuters), SEC EDGAR, ou un fournisseur payant ? La qualité point-in-time en dépend. |
| Repères | Satellites jugés contre MSCI ACWI en EUR ; base contre 4 % réel : à confirmer. |

---

## Annexe A — Preuves chiffrées

Scripts : `research/backtest.py`, `research/strategy_tests.py`, `research/proxy_tests.py`. Données : S&P 500 et dividendes (Shiller, dépôt `datasets/s-and-p-500`), taux 10 ans, CPI, or, WTI (dépôts `datasets/*`), T-bill 3 mois (FRED `TB3MS`), clôtures mensuelles IBKR (SPY, GLD, TLT, GDX, XLU, XLP, FNV). Tout en USD, sans frais sauf mention.

### A.1 La base (1972-2026)

| Portefeuille | Réel / an | Pire perte réelle | Sharpe |
| --- | --- | --- | --- |
| S&P 500 | 7,0 % | −52 % | 0,56 |
| Browne 25 × 4 | 4,3 % | −24 % | 0,63 |
| Gave 3 actifs (R4) | 5,8 % | −28 % | 0,76 |
| Placebo (signal inversé) | 2,4 % | −27 % | 0,40 |

Fenêtre de la moyenne mobile : 3 ans 5,9 % ; 5 ans 5,7 % ; 7 ans 5,8 % (7 bascules) ; 10 ans 5,5 %.

### A.2 Pondération (actions / obligations 10 ans / or, 1972-2026, estimation sur 5 ans glissants)

| Méthode | Réel / an | Sharpe | Pire perte réelle |
| --- | --- | --- | --- |
| Poids égaux | 5,3 % | 0,65 | −32 % |
| Parité de risque | 4,4 % | 0,63 | −24 % |
| HRP | 3,7 % | 0,54 | −30 % |
| Markowitz max Sharpe | 7,1 % | 0,58 | −49 % |

### A.3 Rééquilibrage de la base (1972-2026)

| Méthode | Réel / an | Sharpe | Rééquilibrages / an |
| --- | --- | --- | --- |
| Mensuel | 5,6 % | 0,75 | 12 |
| Trimestriel | 5,8 % | 0,76 | 4,1 |
| Bande ±20 % | 6,2 % | 0,80 | 0,75 |
| Jamais | 6,1 % | 0,56 (pire perte −51 %) | 0,1 |

### A.4 Peut-on imiter l'or avec des actions ? (oct. 2011 – août 2026, fin de mois)

| Proxy | Corrélation avec l'or | Bêta à l'or | Bêta au S&P 500 | Volatilité | Pire chute |
| --- | --- | --- | --- | --- | --- |
| Or (GLD) | 1,00 | 1,00 | 0,13 | 16,2 % | −41 % |
| Minières (GDX) | 0,84 | 1,95 | 0,58 | 37,5 % | −76 % |
| Minières ajustées en vol | 0,83 | 0,90 | 0,25 | 17,6 % | −53 % |
| Redevances (FNV) | 0,75 | 1,48 | 0,46 | 31,9 % | −39 % |
| Redevances ajustées en vol | 0,75 | 0,70 | 0,21 | 15,1 % | −19 % |
| 50 % redevances + 50 % minières, ajustées | 0,83 | 0,80 | 0,23 | 15,7 % | −34 % |

Lecture : les minières seules sont un levier dangereux sur l'or (−76 %) ; l'ajustement en volatilité ramène le comportement près de celui de l'or ; les redevances ont le meilleur profil. Limite : une seule société de redevances testée (FNV) ; la règle R8 impose 3 noms minimum.

### A.5 Peut-on imiter les obligations avec des actions ? Non.

| Proxy | Corrélation avec TLT (2016-2026) | Corrélation avec obligation 20 ans reconstruite (2006-2026) | Bêta au S&P 500 |
| --- | --- | --- | --- |
| Services publics (XLU) | 0,31 | 0,10 | 0,49 |
| Consommation de base (XLP) | 0,22 | 0,07 | 0,55 |
| 50/50 | 0,29 | 0,10 | 0,52 |

### A.6 Épisodes de stress (rendement cumulé)

| Épisode | S&P 500 | Or | Minières | Proxy or ajusté | Obligations 20 ans | Défensives | Cash |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Krach 2008 (sept. 08 – févr. 09) | −42 % | +13 % | −11 % | −1 % (minières ajustées ; redevances non cotées aux US) | +17 % | −29 % | +0,2 % |
| Krach de l'or 2013 | +32 % | −28 % | −54 % | −27 % | −15 % | +19 % | +0,1 % |
| Covid (févr.-mars 2020) | −20 % | −1 % | −20 % | −8 % | +17 % | −16 % | +0,3 % |
| Inflation 2022 | −18 % | −1 % | −10 % | 0 % | −27 % | +1 % | +1,7 % |

### A.7 Portefeuilles complets : multi-actifs vs 100 % actions (base Gave, bande ±20 %, oct. 2011 – août 2026)

| Portefeuille | Rendement / an | Volatilité | Sharpe | Pire chute | 2022 |
| --- | --- | --- | --- | --- | --- |
| A. Multi-actifs (or / obligations) | 8,0 % | 7,3 % | 0,89 | −11,6 % | −6,2 % |
| B1. 100 % actions brut (minières / défensives) | 8,8 % | 12,3 % | 0,61 | −20,1 % | −9,4 % |
| B2. Minières ajustées / défensives | 7,7 % | 8,2 % | 0,75 | −12,3 % | −6,8 % |
| **B3. Redevances + minières ajustées / défensives** | **8,5 %** | **7,8 %** | **0,88** | **−11,4 %** | **−6,1 %** |
| B5. Redevances + minières ajustées / 50 cash 50 défensives (retenu) | 7,9 % | 7,4 % | 0,85 | −11,4 % | −6,1 % |
| S&P 500 seul | 15,7 % | 14,2 % | 0,99 | −23,7 % | −18,0 % |

Sur juin 2008 – août 2026 (sans redevances) : A 7,7 % / Sharpe 0,80 / −15 % ; B1 7,8 % / 0,51 / −27 % ; B2 6,5 % / 0,61 / −17 %.

Pourquoi B5 plutôt que B3 : sur 2011-2026, le rôle « obligations » n'a été actif qu'en 2014-2019, une période calme où les défensives ont bien marché. En 2008, elles ont perdu 29 %. B5 sacrifie 0,6 point dans l'échantillon pour ne pas dépendre de cette chance ; R9 passe en 100 % cash en bust déflationniste.

### A.8 Objectif (bootstrap 10 ans, inflation recentrée 2,5 %)

| Base / satellites | Surperf. satellites | Médiane | P10 | P(≥ 10 %) | P(≥ 15 %) |
| --- | --- | --- | --- | --- | --- |
| 100 / 0 | — | 8,3 % | 4,7 % | 28 % | 2 % |
| 70 / 30 | 0 pt | 8,8 % | 4,6 % | 36 % | 3 % |
| 70 / 30 | +3 pts | 9,8 % | 5,5 % | 48 % | 6 % |
| 60 / 40 | +3 pts | 10,3 % | 5,7 % | 54 % | 8 % |

### A.9 Règle des 10 mois (clôtures de fin de mois du SPY, oct. 1999 – août 2026, 0,1 % de coût par bascule)

| Stratégie | Rendement / an | Volatilité | Sharpe | Pire chute |
| --- | --- | --- | --- | --- |
| Acheter et garder | 8,8 % | 15,2 % | 0,50 | −51 % |
| Règle 10 mois | 8,6 % | 10,0 % | 0,68 | −22 % |

1,5 bascule par an en moyenne.

### Limites connues

- Dividendes des ETF approximés par un rendement annuel constant (SPY 1,8 %, XLU 3,3 %, XLP 2,7 %, GDX et FNV 1 %, TLT 3 %).
- Les tests 1972-2026 utilisent des prix moyens mensuels (Shiller) ; les tests A.4-A.9 des clôtures de fin de mois.
- Les obligations longues avant 2016 sont reconstruites à partir du taux 10 ans.
- Aucun test sur un univers réel d'actions individuelles : c'est le premier travail du backtest §12.

## Annexe B — Sources des règles

- Charles Gave, *The General Theory of Portfolio Construction*, Gavekal, 2024 — ch. 2-4 (quadrants, ratios), ch. 7 (Browne), ch. 8 (or vs obligations), ch. 10 (énergie).
- Bridgewater, *The All Weather Story*, 2012 — équilibre du risque par environnement.
- Fundsmith, *Owner's Manual* et lettres annuelles 2025-2026 — ROCE, marges, conversion cash, rendement FCF ; abandon partiel du « ne rien faire » en 2026.
- Comgest — croissance du BPA ≥ 10 % par an sur 5 ans.
- Peter Lynch, *One Up on Wall Street* — six catégories, PEG.
- Jean-Marie Eveillard (First Eagle) — marge de sécurité, fourchettes EV/EBIT, or comme assurance.
- Anthony Bolton (Fidelity) — bilans fragiles, thèse écrite, contrarianisme.
- Stanley Druckenmiller, conférence du Lost Tree Club (2015) — horizon 18 mois, liquidité, erreur de mars 2000.
- Paul Tudor Jones — moyenne mobile 200 jours, ne jamais moyenner à la baisse.
- Warren Buffett, lettre 2013 — 90 / 10 et coûts bas.
