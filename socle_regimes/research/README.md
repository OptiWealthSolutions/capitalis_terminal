# research/ — scripts qui produisent les preuves de l'annexe A (de l'ancienne STRATEGIE_SPEC.md, retirée le 2026-12-05 ; voir l'historique git)

Exécuter depuis ce dossier (Python 3.11+, pandas, numpy, scipy, statsmodels) :

    python3 backtest.py data out          # A.1 (base 1972-2026), robustesse, quadrants
    python3 strategy_tests.py data out    # A.2 pondération, A.3 rééquilibrage, A.8 objectif
    python3 proxy_tests.py data out       # A.4-A.7 proxys or/obligations, A.9 règle des 10 mois

Données : data/shiller.csv (S&P 500 + dividendes), gs10.csv (taux 10 ans), cpi.csv, gold.csv, wti.csv,
tbill_2009_2026.txt (FRED TB3MS) ; ibkr_monthly.py contient les clôtures mensuelles IBKR.
Ces scripts sont des prototypes de recherche, pas le code de production : Claude Code doit les réécrire proprement selon horacle_orchestrator/docs/DOCTRINE_INVESTISSEMENT.md.
