# Pipeline scalping ATR sur compte démo FTMO (MetaTrader 5)

Issue : #16. Pipeline **séparé** du duel momentum (étape 3), qui continue de tourner sans changement.

## Ce qu'il y a dans ce dossier

| Élément | Rôle |
|---|---|
| `src/trading_agents/scalping/strategy.py` | Signaux : tendance EMA 50, cassure des 6 dernières bougies, ATR au-dessus de sa moyenne, filtre de session et de spread |
| `src/trading_agents/scalping/guard.py` | Garde-fous FTMO codés en dur (plus stricts que FTMO), refus d'un compte réel |
| `src/trading_agents/scalping/sizing.py` | Taille en lots MT5 pour risquer 0,25 % du solde initial par trade |
| `src/trading_agents/scalping/backtest.py` | Backtest bougie par bougie : spread, commission, glissement, stop compté en premier si doute |
| `src/trading_agents/scalping/mt5_broker.py` | Connexion MT5 (paquet officiel `MetaTrader5`), ordres toujours avec stop |
| `src/trading_agents/scalping/runner.py` | Boucle par bougie clôturée, dry-run par défaut, journal `journal/scalp/*.jsonl` |
| `src/trading_agents/scalping/pineconnector.py` | Format des commandes PineConnector |
| `pine/atr_scalp.pine` | Même stratégie en Pine v5, alertes au format PineConnector |

## Marché : l'or (XAUUSD) uniquement pour l'instant

Choix du 2026-12-02. Premier essai sur EURUSD (un an de données FTMO, coupure au 2026-07-01) : aucun avantage,
profit factor hors échantillon 0,58 en M5 et 0,49 en M10, pertes même avant coûts. Même stratégie, mêmes
paramètres, testée maintenant sur l'or, sans réglage supplémentaire. `scalp-download` enregistre la vraie
spécification MT5 du symbole (taille du point, valeur du tick) dans `<csv>.spec.json` ; la commission (6 $ par lot
aller-retour par défaut sur l'or) est une estimation à vérifier sur le premier trade démo.

## Les deux voies

```
Voie A (recommandée, gratuite)   Python --MetaTrader5--> terminal MT5 (démo FTMO)
                                   └ chaque ordre passe par FtmoGuard

Voie B (demandée)                TradingView (Pine) --webhook--> PineConnector --> EA PineConnector dans MT5
                                   └ Python ne voit pas l'ordre avant : il surveille et coupe (scalp-run en dry-run)
```

Pourquoi A d'abord : TradingView n'a pas d'API publique pour qu'un script Python « l'appelle ». Dans la voie B,
c'est TradingView qui déclenche, et l'ordre arrive dans MT5 sans passer par nos garde-fous (comme l'outil `trading`
du MCP Alpaca, qu'on a désactivé pour cette raison). La voie B demande aussi un TradingView payant (webhooks) et
un abonnement PineConnector. Elle reste utile pour voir la stratégie sur le graphique et la tester dans le
Strategy Tester de TradingView.

## Garde-fous

| Règle | FTMO | Ce code |
|---|---|---|
| Perte journalière | 5 % du solde initial, depuis le solde de minuit (heure serveur) | arrêt et fermeture à 3 % |
| Perte totale | 10 % du solde initial | arrêt définitif à 6 % |
| Risque par trade | - | 0,25 % du solde initial |
| Positions simultanées | - | 1 |
| Trades par jour | - | 10 |
| Nuit | - | tout est fermé à 18:00 heure serveur |
| Type de compte | - | refus si MT5 n'annonce pas un compte DÉMO |

Un nouveau trade n'est accepté que si, stoppé en même temps que les positions ouvertes, le compte reste au-dessus
des planchers.

## Installation (Windows, sur ton PC)

1. Compte démo FTMO : https://ftmo.com > Free Trial (ou démo). Dans l'email ou la Client Area : login, mot de passe, serveur (souvent `FTMO-Demo`).
2. Installer le terminal MetaTrader 5 de FTMO, se connecter une fois à la main, activer « Algo Trading ».
3. Dans le dépôt :
   ```bash
   pip install -e ".[dev,mt5]"
   ```
4. Dans `.env` (jamais dans le chat, jamais commité) : `MT5_LOGIN`, `MT5_PASSWORD`, `MT5_SERVER`, `FTMO_INITIAL_BALANCE`, `SCALP_SYMBOL`.
5. Vérifier :
   ```bash
   trading-agents scalp-status
   ```

## Ordre de marche (ne pas sauter d'étape)

1. **Backtest sur de vraies données MT5**, 6 mois minimum, avec un hors-échantillon :
   ```bash
   trading-agents scalp-download --days 365          # data/scalp_XAUUSD_m5.csv (+ .spec.json lu dans MT5)
   trading-agents scalp-backtest data/scalp_XAUUSD_m5.csv --split 2026-07-01
   trading-agents scalp-backtest data/scalp_XAUUSD_m5.csv --split 2026-07-01 --timeframe 10
   ```
   Critère pour continuer : R moyen net > 0 et profit factor ≥ 1,1 **sur le hors-échantillon**, avec au moins 100 trades.
   Sinon on s'arrête là, comme pour le momentum.
2. **Dry-run en direct** une à deux semaines : `trading-agents scalp-run` (aucun ordre, tout est journalisé).
3. **Exécution sur la démo** : `trading-agents scalp-run --execute`. Toujours la démo.

Le PC doit rester allumé pendant la session (09:00-18:00 heure serveur, soit 08:00-17:00 à Paris). Le scalping ne
rattrape pas une bougie ratée.

### Lancement automatique chaque jour (Planificateur de tâches)

`scripts\run_daily_scalp.bat` lance `scalp-run` (dry-run) et s'arrête seul à la fin de session. Sortie dans `logs\scalp.log`,
décisions dans `journal\scalp\`. À créer une fois, dans une console Windows (adapter le chemin) :

```
schtasks /Create /TN "trading-agents-scalp" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 07:55 /TR "\"C:\Users\lenovo\Desktop\Trading\trading-agents\scripts\run_daily_scalp.bat\""
schtasks /Run /TN "trading-agents-scalp"
```

Le terminal MT5 doit pouvoir démarrer seul : si besoin, renseigner `MT5_PATH` dans `.env`. Sur un portable, dans les
propriétés de la tâche : « Sortir l'ordinateur du mode veille », et décocher « seulement sur secteur ».

## Voie B : TradingView + PineConnector

1. Coller `pine/atr_scalp.pine` dans l'éditeur Pine, l'ajouter sur XAUUSD 5 min.
2. Dans les paramètres : License ID PineConnector (à garder pour toi), risque 0,25.
3. PineConnector : installer l'EA dans MT5 démo, régler le mode de taille sur « risque % du solde » et sl/tp en
   **distance de prix**, comme les messages du script. Vérifier sur la doc PineConnector que `closeall` ferme bien
   seulement ce symbole.
4. Créer une alerte : condition = la stratégie, message = `{{strategy.order.alert_message}}`, webhook = URL PineConnector.
5. Laisser `trading-agents scalp-run` tourner à côté (sans `--execute`) : il ne passe pas d'ordre mais signale
   le coupe-circuit dans le journal. Pour fermer, c'est à la main ou via `--execute`, qui ferme aussi les positions
   ouvertes par ce pipeline (magic 5100516). Les positions de l'EA PineConnector ont un autre magic : à fermer à la main.

## MCP

À ma connaissance, il n'existe pas de serveur MCP officiel pour TradingView, PineConnector ou FTMO. Il existe des
serveurs MCP MetaTrader 5 communautaires, mais ils exposent l'envoi d'ordres : brancher l'un d'eux permettrait à un
agent de trader sans passer par `FtmoGuard`. Rien n'est ajouté à `.mcp.json` pour l'instant ; les commandes
`scalp-status` et le journal suffisent pour qu'un agent lise l'état du compte.

## Ce qui peut mal tourner (à lire avant de s'emballer)

- **Les coûts.** Sur l'or en 5 min, le spread s'écarte fort autour des annonces américaines (14:30 heure de Paris)
  et à la réouverture. Sur EURUSD, spread + commission faisaient 10 à 20 % du stop. Sur des données aléatoires, ce backtest perd surtout à cause d'eux.
- **Le surajustement.** Ne pas chercher « les meilleurs » paramètres sur toute la période. Une seule variante,
  validée hors échantillon, ou rien.
- **L'écart backtest / réel.** Glissement sur les annonces macro, spread qui s'écarte à l'ouverture de Londres et
  le soir, requêtes refusées par le serveur.
- **FTMO.** Règles susceptibles de changer : relire les conditions du compte démo et du challenge (trading
  pendant les news, durée minimale, interdictions de certaines pratiques HFT) avant de passer à un challenge payant.
