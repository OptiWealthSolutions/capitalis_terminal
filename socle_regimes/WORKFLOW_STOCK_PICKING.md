# Socle & Régimes — Manuel Opérationnel de Recherche & Sélection Satellite

Ce document formalise :
1. Le **Template Standardisé de Présentation** pour soumettre une entreprise candidate à validation.
2. Le **Mode d'Emploi LLM** (instructions pas-à-pas pour exécuter la due diligence hebdomadaire).
3. Le **Workflow d'Arbitrage Mensuel** (matrice de comparaison et sélection de l'unique satellite).

---

## I. TEMPLATE STANDARD DE PRÉSENTATION D'UNE ENTREPRISE

Chaque analyse hebdomadaire soumise à Léo doit strictement respecter cette structure Markdown :

```markdown
# [TICKER] — [Nom de l'Entreprise]
**Date d'analyse :** YYYY-MM-DD · **Analyste :** [Nom du modèle / humain]
**Secteur / Industrie :** [Secteur GICS] / [Industrie]
**Cotation & Devise :** [Place boursière] ([DEV]) · **Éligibilité :** CTO IBKR (Fractionnable : Oui/Non)

---

### 1. SYNTHÈSE EXÉCUTIVE & CONFORMITÉ AU RÉGIME
*   **Quadrant Macro Actif :** [Boom défl. / Boom infl. / Bust infl. / Bust défl.]
*   **Poche Satellite Associée (R6) :** [Qualité-croissance / Actifs réels / Défense / Défensif]
*   **Adéquation du Titre :** [Justification en 2 phrases du rôle économique joué par le titre dans le quadrant en cours]
*   **Score Qualité :** **X / 10** (Seuil d'entrée R11 : ≥ 7)
*   **Score Composite :** **0.XXXX** (Pondération : Qualité 50% + Décote 30% + Momentum 20%)
*   **Recommandation Système :** [ACHAT ÉCHELONNÉ (4 tranches) / VEILLE (Attente repli) / REJET]

---

### 2. GATEKEEPER : FILTRES ÉLIMINATOIRES (§5.2)

| Critère | Seuil d'exclusion | Valeur Titre | Statut |
|---|---|---|---|
| **Dette Nette / EBITDA** | > 3,0x (ou > 6,0x si utilities/REIT) | X,XXx | PASS / FAIL |
| **Couverture des Intérêts** | < 5,0x (EBIT / Charges d'intérêts) | XX,Xx | PASS / FAIL |
| **Free Cash-Flow Négatif** | > 1 année sur les 3 dernières | X / 3 ans | PASS / FAIL |
| **Dilution (Share Count CAGR 3y)** | > +3,0 % / an | +X,X % / an | PASS / FAIL |
| **Capitalisation & Liquidité** | < 2 Md€ / ADV < 5 M€ | Cap: X,X Md$ / ADV: XX M$ | PASS / FAIL |

*Verdict Filtres Éliminatoires :* [CONFORME — Aucun critère violé / ÉLIMINÉ]

---

### 3. GRILLE DE QUALITÉ SUR 10 POINTS (R11 & §5.3)

| # | Famille | Critère Testé | Seuil pour 1 pt | Réalisation Titre | Point |
|---|---|---|---|---|:---:|
| 1 | Qualité | ROCE moyen 5 ans (ou 8 ans si cyclique) | > 15,0 % | XX,X % | 0 / 1 |
| 2 | Qualité | Bonus ROCE élevé | > 25,0 % | XX,X % | 0 / 1 |
| 3 | Qualité | Marge brute (ou > médiane secteur) | > 40,0 % | XX,X % | 0 / 1 |
| 4 | Qualité | Marge opérationnelle | > 15,0 % | XX,X % | 0 / 1 |
| 5 | Qualité | Conversion Cash (FCF / Résultat Net) | > 80,0 % | XX,X % | 0 / 1 |
| 6 | Solidité | Bonus Couverture des intérêts | > 15,0x | XX,Xx | 0 / 1 |
| 7 | Croissance | CAGR BPA sur 5 ans | ≥ 10,0 % / an | +XX,X % / an | 0 / 1 |
| 8 | Croissance | CAGR Chiffre d'Affaires sur 5 ans | ≥ 5,0 % / an | +XX,X % / an | 0 / 1 |
| 9 | Prix | Ratio PEG (P/E / Croissance BPA) | ≤ 1,50 | X,XX | 0 / 1 |
| 10| Prix | EV / EBIT (ou ≤ 20 si ROCE > 25%) | ≤ 12,0x | X,Xx | 0 / 1 |
| **TOTAL** | | **Score Global** | **Seuil R11 ≥ 7** | | **/ 10** |

---

### 4. DISCIPLINE DE VALORISATION (R13 AMENDÉE)
*   **Cours actuel :** XX,XX [DEV] (au YYYY-MM-DD)
*   **P/E TTM vs Historique 5 ans :** P/E actuel de **XX,Xx** vs Médiane 5 ans de **XX,Xx** (Percentile : XX%).
*   **Plafonds théoriques calculés :**
    *   $\text{Prix}_{\text{PEG}}$ : XX,XX [DEV]
    *   $\text{Prix}_{\text{EV/EBIT}}$ : XX,XX [DEV]
    *   $\text{Prix}_{\text{FCF}}$ : XX,XX [DEV] (exigeant un rendement FCF ≥ 3,5%)
*   **Prix Maximal Retenu ($\min$) :** **XX,XX [DEV]**
*   **Décote instantanée :** **+XX,X %** par rapport au prix plafond.
*   **Conformité R13 :** [VALIDÉ — Cours sous la médiane / REPLI DEMI-POIDS / BLOQUÉ]

---

### 5. SIGNAUX DE TIMING & MOMENTUM (R16, R17, R18)
*   **Filtre Marché R16 (MSCI ACWI) :** Clôture ACWI (XXX.X) [AU-DESSUS / EN-DESSOUS] de sa MM 10 mois (XXX.X). *(Si en-dessous : aucun achat satellite autorisé).*
*   **Tendance du Titre (R18) :** Cours [AU-DESSUS / EN-DESSOUS] de sa propre MM 10 mois.
*   **Momentum 12-1 :** +XX,X % (Rang centile dans l'univers : XXe percentile).
*   **Conditions d'achat simultanées (R18) :**
    1. Score ≥ 7 et 0 éliminatoire : [OUI / NON]
    2. Prix ≤ Prix maximal R13 : [OUI / NON]
    3. Tendance OK ou Décote ≥ 20% : [OUI / NON]
    4. R16 non déclenchée : [OUI / NON]

---

### 6. DUE DILIGENCE QUALITATIVE APPROFONDIE (5 PILIERS)

#### A. Moat & Avantage Concurrentiel (Poids 25%) — Note : X/5
*   *Nature du Moat :* [Effets de réseau / Coûts de transfert / Avantage de coût / Actifs intangibles / Taille efficiente].
*   *Preuves tangibles :* [Faits concrets extraits du 10-K ou des résultats, pas d'adjectifs creux].
*   *Test du concurrent bien financé :* [Pourquoi 5 Mds$ et 5 ans ne suffisent pas à répliquer l'avantage].

#### B. Allocation du Capital & Management (Poids 20%) — Note : X/5
*   *Historique M&A et Capex :* [Acquisitions créatrices de valeur ou destructrices de capital, ROCE historique].
*   *Politique de retour :* [Dividendes pérennes, rachats d'actions relutifs à cours décoté].
*   *Alignement des dirigeants :* [Détention d'actions en capital, critères de bonus ROIC/FCF vs BPA ajusté].

#### C. Qualité du Modèle Économique (Poids 25%) — Note : X/5
*   *Pouvoir de fixation des prix (Pricing Power) :* [Preuves de hausse de tarifs sans baisse de volume].
*   *Récurrence & Cyclicité :* [Part de revenus récurrents, comportement lors des récessions antérieures].
*   *Risque thématique pour le portefeuille :* [Facteur macro dominant : taux, pétrole, dollar, Chine].

#### D. Position Concurrentielle & Risque de Rupture (Poids 15%) — Note : X/5
*   *Parts de marché :* [Tendance sur 3 à 5 ans face aux rivaux nommés].
*   *Menace technologique ou réglementaire :* [Horizon et sévérité à 3 ans].

#### E. Gouvernance & Audit Comptable (Poids 15%) — Note : X/5
*   *Indépendance du Conseil :* [Part d'administrateurs indépendants, dissociation des rôles].
*   *Audit des états financiers :* [Écart CFO vs Résultat net, niveau de goodwill, capitalisation de R&D].
*   *Contrôle des Red Flags :* [Aucun Red Flag 'High' détecté / Liste des points de vigilance].

---

### 7. NARRATION : MARCHÉ VS THÈSE DIVERGENTE
*   **Perception Dominante (Consensus Presse / Analystes) :** [Ce que le marché croit et intègre déjà dans les cours].
*   **Perception Divergente (Notre Thèse) :** [Pourquoi le marché se trompe ou sous-estime la rentabilité/croissance future].

---

### 8. FICHE THÈSE À 18 MOIS & INVALIDATION (R20 — FORMAT JOURNAL)

Ce bloc doit être inséré tel quel dans `socle_regimes/journal/theses.yaml` :

```yaml
  [TICKER]:
    draft: false
    written: YYYY-MM-DD
    entry_price: XX.XX              # Cours d'entrée visé
    review_drawdown: 0.25           # Revue de thèse si −25%
    review_by: YYYY-MM-DD           # Horizon 18 mois
    thesis: >
      [Description précise en 3-4 lignes de ce que sera l'entreprise dans 18 mois :
      moteurs de profit, allocation du cash, rôle dans le portefeuille.]
    invalidate_if:
      - {metric: op_margin, below: 0.XX}
      - {metric: net_debt_ebitda, above: X.X}
      - {metric: interest_cover, below: X.X}
    sources:
      - "URL_1 (Document officiel 10-K / URD)"
      - "URL_2 (Transcript ou presse de référence)"
```

---

### 9. PLAN D'EXÉCUTION PROPOSÉ (R15, R19 & §11)
*   **Allocation Cible :** X,X % du portefeuille total (Max R15 : 5,0 % par titre, 10,0 % par secteur).
*   **Montants Répartis par Compte IBKR (Total 37 500 €) :**
    *   `IBKR_20k` : XXX €
    *   `IBKR_10k` : XXX €
    *   `IBKR_risk` : XXX €
*   **Calendrier des 4 Tranches (R19) :**
    *   *Tranche 1 (25%) :* Semaine 1 — Ordre limite à XX,XX [DEV]
    *   *Tranche 2 (25%) :* Semaine 2 (J+7) — Sous réserve de confirmation R18
    *   *Tranche 3 (25%) :* Semaine 3 (J+14) — Sous réserve de confirmation R18
    *   *Tranche 4 (25%) :* Semaine 4 (J+21) — Sous réserve de confirmation R18
*   **Garde-fous §11 validés :** Pas d'achat sous panique (-3% en séance), pas d'emballement (>50% en 6 mois), cours strictement sous prix plafond.
```

---

## II. MODE D'EMPLOI OPÉRATIONNEL POUR LES LLM (LLM RESEARCH PROMPT)

Tout modèle d'IA devant réaliser l'étude hebdomadaire doit suivre rigoureusement les directives suivantes :

### 1. Directives Impératives
1. **Sourcing d'Outsiders Hors Portefeuille Existant** : Ne JAMAIS recycler des entreprises déjà détenues ou listées dans le tableau de bord de référence (`tableau_de_bord.html`). La valeur ajoutée réside dans la détection d'outsiders / mid-caps prometteuses (capitalisation entre 2 Md€ et 30 Md€) non présentes dans les grands indices passifs.
2. **Recherche Active sur le Web (/browser & Presse Financière)** : Utiliser impérativement la recherche web (/browser) pour scanner les write-ups récents (Value Investors Club, Substack financiers, Seeking Alpha), les dépêches de résultats (Quartr, SEC EDGAR, Reuters, Zonebourse) et les catalyseurs d'actualité. Zéro invention de données chiffrées : tout ratio doit être corroboré par les états financiers récents.
3. **Respect absolu du décalage de publication (Pas de look-ahead bias).** Ne tenir compte que des chiffres publiés et disponibles publiquement.
4. **Validation obligatoire du quadrant de régime (R6).** Avant d'analyser un dossier, consulter l'état courant dans `socle_regimes/reports/.../tableau_de_bord.html` (onglet Régime). Rejeter d'office toute entreprise hors de la poche active.
5. **Triangulation des sources.** Une affirmation stratégique doit être appuyée par au moins deux sources indépendantes (ex. 10-K officiel + transcript d'earnings call).
6. **Critères d'invalidation falsifiables.** Interdiction d'écrire des critères vagues comme *"si l'activité décline"*. Écrire impérativement : `op_margin below 0.15` ou `net_debt_ebitda above 2.5`.

### 2. Déroulé d'Exécution en 5 Étapes
*   **Étape 1 : Sourcing d'outsiders via le web (/browser)** : recherche de write-ups indépendants (Value Investors Club, Substack, Seeking Alpha) et revues d'actualités financières récentes pour identifier des entreprises non détenues.
*   **Étape 2 : Extraction et calcul des ratios quantitatifs** :
    *   Dette Nette / EBITDA, Couverture des intérêts, FCF sur 3 ans, Dilution 3 ans.
    *   ROCE 5 ans (ou 8 ans pour les cycliques), Marges brute et d'exploitation, Conversion en cash, Croissance BPA/CA sur 5 ans, PEG, EV/EBIT.
*   **Étape 3 : Application stricte de la grille sur 10 (R11)**. Si le score est $< 7$, arrêter et documenter le motif d'échec.
*   **Étape 4 : Calcul du Prix Maximal d'Achat (R13)** et vérification du P/E face à sa médiane 5 ans.
*   **Étape 5 : Rédaction intégrale** selon le Template de la Section I.

---

## III. WORKFLOW D'ARBITRAGE DE FIN DE MOIS (LE SHOWDOWN SATELLITE)

À chaque clôture mensuelle (dernier jour de bourse du mois), le comité d'arbitrage traite le vivier de 4 à 8 entreprises candidates accumulées au fil des semaines.

### 1. Procédure de Décision Pas-à-Pas

```
[Pool Mensuel (4 à 8 fiches)]
         │
         ▼
[Étape 1 : Contrôle Filtre Marché R16]
   └─ Si MSCI ACWI < MM10 mois ──> GEL DES ACHATS (Cash préservé)
   └─ Si MSCI ACWI ≥ MM10 mois ──> Poursuite du Showdown
         │
         ▼
[Étape 2 : Tableau Comparatif Multi-Critères]
   └─ Remplissage de la matrice de sélection (Score, P/E vs Méd., Décote, Momentum, Composite)
         │
         ▼
[Étape 3 : Filtre de Non-Redondance & Plafonds]
   └─ Plafond sectoriel satellites ≤ 10% ?
   └─ Corrélation croisée avec le portefeuille ρ < 0,85 ?
   └─ Absence de Red Flag qualitatif ?
         │
         ▼
[Étape 4 : Élection de l'Unique Satellite]
   └─ Sélection du meilleur score composite respectant les contraintes
         │
         ▼
[Étape 5 : Mise en Production des Ordres]
   └─ Inscription dans journal/theses.yaml (retrait draft: true)
   └─ Programmation de la Tranche 1 (25%) dans les ordres du mois
   └─ Candidats non retenus versés dans la Watchlist active
```

### 2. Matrice d'Arbitrage Mensuelle (Tableau Comparatif)

Remplir ce tableau lors de la réunion de fin de mois pour trancher factuellement :

| Candidat | Secteur | Score /10 | Décote vs Prix Max | Momentum 12-1 | P/E vs Médiane 5 ans | Score Composite | Corrélation Max Portefeuille | Verdict |
|---|---|:---:|:---:|:---:|:---:|:---:|:---:|---|
| **Candidat 1** | Matériaux | 9/10 | +57 % | +41 % | 7,3x vs 11,5x | **0,7915** | ρ = 0,38 (COP) | **ÉLU SATELLITE DU MOIS** |
| **Candidat 2** | Santé | 9/10 | +14 % | +48 % | Repli prix max | 0,6685 | ρ = 0,18 (MRK) | Watchlist (attente repli) |
| **Candidat 3** | Énergie | 8/10 | 0 % | +33 % | 18,5x vs 20,1x | 0,5615 | ρ = 0,81 (XOM) | Watchlist (secteur saturé) |
| **Candidat 4** | Industrie | 7/10 | +35 % | +15 % | 14,4x vs 17,2x | 0,6334 | ρ = 0,42 (CAT) | Watchlist |

### 3. Règle de Gestion des Écartés
Les candidats ayant un score $\ge 7$ mais non retenus ne sont pas perdus : ils restent dans la **Watchlist dynamique**. Si un candidat du mois précédent voit son cours se replier vers un niveau de décote supérieur lors d'un mois ultérieur, il peut être réintroduit directement dans le Showdown sans réécrire l'analyse fondamentale (sous réserve de vérification de l'absence de dégradation des fondamentaux).
