# Variante Gave : actions « refuge » corrélées au VIX (test du 2026-11-02)

Question (Léo) : des actions peu volatiles et liées au VIX, comme CME, peuvent-elles remplacer les obligations ?

## 1. Titres un par un, mensuel 2006-2026 (Yahoo 2006-2009, panel local ensuite ; rendements totaux)

| Titre | Corr. ΔVIX | Corr. S&P | Corr. obligations (TLT) | 2008 (sept.-févr.) | Covid | 2022 |
|---|---|---|---|---|---|---|
| CME | −0,26 | 0,38 | 0,02 | −44 % | −20 % | −23 % |
| CBOE (dès 2010) | −0,24 | 0,29 | 0,07 | n/d | −27 % | −2 % |
| ICE | −0,36 | 0,49 | 0,13 | −36 % | −19 % | −24 % |
| MKTX | −0,33 | 0,31 | 0,25 | −21 % | −6 % | −32 % |
| XLU/XLP 50/50 (spec) | −0,57 | 0,63 | 0,26 | −29 % | −17 % | −2 % |
| TLT | −0,08 | 0,08 | 1,00 | +11 % | +13 % | −33 % |

Aucune action n'a de corrélation positive au VIX. Les bourses perdent moins que le marché les mois de
forte hausse du VIX (−2 % contre −5,5 %), mais pas dans les krachs systémiques (CME −44 % en 2008).

## 2. Règle point-in-time (`gave_vix_rolling.py 10 0.5 0.22`), 2012-2026

Chaque mois : grandes capitalisations US (> 30 Md$), bêta 36 m dans ]0 ; 0,5], volatilité ≤ 22 %, les 10 dont la
corrélation aux variations du VIX est la moins négative, poids égaux.

| | CAGR | Vol. | Corr. TLT | Pire chute | 2018 T4 | Covid | 2022 |
|---|---|---|---|---|---|---|---|
| Panier Gave | 12,4 % | 13,1 % | 0,29 | −20 % | −3 % | −20 % | +3 % |
| XLU/XLP 50/50 | 7,0 % | 12,6 % | 0,32 | −17 % | −3 % | −17 % | −2 % |
| S&P 500 | 12,6 % | 14,0 % | 0,17 | −25 % | −14 % | −20 % | −19 % |

Biais : univers = capitalisations actuelles (survivants) ; pas de 2008 (historique journalier dès 2009 + 36 mois).
Un classement purement statistique sans plafond de volatilité choisit du bruit (biotechs, mineurs de crypto).

## Décision (2026-11-02)

Remplace la moitié « défensives » du rôle obligations (boom déflationniste). Bust déflationniste : 100 % cash (R9),
le panier a perdu 20 % au Covid. Ce n'est pas un substitut obligataire : la conclusion A.5 de la spec tient.
