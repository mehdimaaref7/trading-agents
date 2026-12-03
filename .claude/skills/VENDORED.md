# Skills tiers (copiés, licence MIT)

Copiés plutôt qu'installés en plugin pour figer une version relue et ne garder que ce qui sert le projet.
Pour mettre à jour : recopier depuis l'amont et relire le diff avant de commiter.

| Skill | Source | Commit | Données |
|---|---|---|---|
| backtest-expert | tradermonty/claude-trading-skills | d8e71ce | aucune (méthodologie) |
| position-sizer | tradermonty/claude-trading-skills | d8e71ce | aucune (calcul local) |
| market-breadth-analyzer | tradermonty/claude-trading-skills | d8e71ce | CSV publics tradermonty.github.io |
| uptrend-analyzer | tradermonty/claude-trading-skills | d8e71ce | CSV publics raw.githubusercontent.com/tradermonty |
| walk-forward-validation | agiprolabs/claude-trading-skills | 981e1d7 | aucune |
| trader-scanner, trader-news, trader-entry, trader-exit, trader-timemachine, trader-risk, trader-budget, trader-alerts, trader-analyst | jakeschincariol/day-trader-skill | 3d0f4ef | Yahoo Finance, Stooq, Nasdaq Trader, SEC EDGAR (publics, sans clé) |

Audit de day-trader-skill (2026-11-30) : Python standard uniquement, aucune dépendance, aucun `eval`/`exec`,
aucune lecture de clés hors `SEC_USER_AGENT`, réseau limité aux sources publiques ci-dessus. Les skills écrivent
dans `trader/` (ignoré par git). Ils visent les actions US en séance de New York, pas le forex MT5 : ils servent
au repérage et à la méthode (plan de sortie, « time machine »), pas au pipeline FTMO.
Non retenus : `trader-broker` (son mode d'emploi active l'outil `trading` du MCP Alpaca, ce qu'on a désactivé
exprès) et `trader-pelosi` (hors sujet). Tests amont non copiés (776 Ko de fixtures).

Refusé : skill `scalp` de eternahybridexchange/mcp-trading-agent. Il demande à Claude de passer lui-même des ordres
en levier x10 sur des perpétuels Bybit via un serveur MCP hébergé par un tiers (mcp.eterna.exchange), avec dépôt de
fonds réels chez ce tiers. Aucun rapport avec MT5/FTMO, pas de compte démo, pas d'ATR, et contraire à la règle
« aucun skill ne passe d'ordre ».

Aucun de ces skills ne passe d'ordre. Les ordres passent uniquement par `AlpacaBroker.submit` et le `RiskManager` (duel), ou par `Mt5Broker` après `FtmoGuard` (scalping démo).

Non retenus pour l'instant : les skills crypto/DeFi d'agiprolabs (phase crypto plus tard, via le marketplace déclaré
dans `.claude/settings.json`, non activé), et les skills tradermonty qui demandent une clé FMP ou FINVIZ payante.
