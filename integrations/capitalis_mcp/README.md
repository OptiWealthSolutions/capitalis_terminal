# Capitalis MCP : brancher Gemini (CLI / Antigravity) sur l'app

Gemini fait la recherche qualitative avec sa propre recherche web, puis soumet un rapport
structuré que Capitalis valide, note et stocke. Le rapport alimente le veto et l'inclinaison
des poids dans `/decision`. Une clé agent ne peut ni valider un plan, ni modifier un mandat, ni passer d'ordre.

## 1. Prérequis

- Backend lancé : `uvicorn backend.main:app --port 8002` (ou `./start.sh`).
- Paquet `mcp` dans le venv backend : `.venv/bin/pip install "mcp>=1.2" httpx`.

## 2. Clé agent

App > Plan d'action > onglet **Agent IA** > Créer la clé (affichée une seule fois), puis :

```bash
mkdir -p ~/.capitalis && printf '%s' 'cap_xxx' > ~/.capitalis/agent_key && chmod 600 ~/.capitalis/agent_key
```

Révocation depuis le même onglet. Seul le hash SHA-256 est stocké côté serveur.

## 3. Déclarer le serveur MCP

Gemini CLI, `~/.gemini/settings.json` :

```json
{
  "mcpServers": {
    "capitalis": {
      "command": "/ABS/PATH/capitalis_terminal/.venv/bin/python",
      "args": ["-m", "integrations.capitalis_mcp.server"],
      "cwd": "/ABS/PATH/capitalis_terminal",
      "env": { "CAPITALIS_API_URL": "http://127.0.0.1:8002" },
      "timeout": 180000
    }
  }
}
```

Antigravity, `~/.gemini/config/mcp_config.json` (global) ou `.agents/mcp_config.json` (projet) : même bloc
`mcpServers.capitalis`, sans `timeout`. L'onglet Agent IA affiche les deux blocs avec vos chemins réels.

Redémarrer le client, vérifier avec `/mcp` que `capitalis` expose 8 outils et 3 prompts.

## 4. Utilisation

| Commande | Effet |
|---|---|
| `/research_company ASML.AS` | Brief Capitalis, recherche web, rapport JSON, soumission, correction si rejet |
| `/research_queue` | Traite la file : positions sans rapport, rapports rejetés ou périmés |
| `/monthly_review tracker:<id>` | Explique le plan du mois (lecture seule) |

Outils : `list_portfolios`, `get_action_plan`, `get_research_queue`, `get_research_brief`,
`submit_qualitative_report`, `get_qualitative_report`, `get_household`, `get_diversification`.

## 5. Règles d'acceptation d'un rapport

- 3 sources distinctes minimum, 60 % du poids des piliers évalués.
- Preuve datée dans le futur : retirée ; pilier sans preuve valide : `unknown`.
- Red flag `high` sourcé : veto, la ligne sort des plans (vente proposée si détenue).
- Composite = moyenne pondérée par la confiance (moat 25 %, business 25 %, management 20 %,
  position concurrentielle 15 %, gouvernance 15 %).

Le score qualitatif n'est jamais traité comme un signal de rendement : un LLM connaît la suite
de l'histoire via ses données d'entraînement, donc aucun backtest n'est valide. Usage limité à
un filtre (veto) et à une inclinaison bornée des poids HRP (kappa <= 0.5).

## Alternative serveur (API Gemini)

`GEMINI_API_KEY` dans `.env`, puis bouton « API Gemini » dans l'onglet Recherche.
Deux passes : recherche avec Google Search grounding, puis structuration JSON où chaque preuve
référence une source du grounding (URL inventée impossible). Modèles : `GEMINI_RESEARCH_MODEL`,
`GEMINI_STRUCTURE_MODEL`.
