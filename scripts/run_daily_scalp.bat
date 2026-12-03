@echo off
REM Session de scalping (Windows), à planifier chaque jour de semaine vers 07:55 heure de Paris.
REM La boucle tourne jusqu'à la fermeture (18:00 heure serveur FTMO = 17:00 Paris) puis s'arrête seule.
REM Dry-run par défaut : aucun ordre. Pour envoyer sur la DÉMO, mettre SCALP_EXECUTE=1 dans .env.
cd /d "%~dp0\.."
if not exist logs mkdir logs
call .venv\Scripts\activate.bat
set PYTHONIOENCODING=utf-8
echo ===== %date% %time% ===== >> logs\scalp.log
set EXEC=
for /f "tokens=1,* delims==" %%A in ('findstr /b /c:"SCALP_EXECUTE=" .env 2^>nul') do set EXEC=%%B
if "%EXEC%"=="1" (
  echo mode : EXECUTION sur la demo >> logs\scalp.log
  trading-agents scalp-run --execute >> logs\scalp.log 2>&1
) else (
  echo mode : dry-run >> logs\scalp.log
  trading-agents scalp-run >> logs\scalp.log 2>&1
)
set RC=%errorlevel%
echo code retour : %RC% >> logs\scalp.log
exit /b %RC%
