@echo off
REM Session de scalping (Windows), à planifier chaque jour de semaine vers 07:55 heure de Paris.
REM La boucle tourne jusqu'à la fermeture (18:00 heure serveur FTMO = 17:00 Paris) puis s'arrête seule.
REM Dry-run par défaut : aucun ordre. Pour envoyer sur la démo, ajouter --execute (seulement après validation).
cd /d "%~dp0\.."
if not exist logs mkdir logs
call .venv\Scripts\activate.bat
echo ===== %date% %time% ===== >> logs\scalp.log
trading-agents scalp-run >> logs\scalp.log 2>&1
set RC=%errorlevel%
echo code retour : %RC% >> logs\scalp.log
exit /b %RC%
