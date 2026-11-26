@echo off
rem Double-clic : lance la plateforme (Neo4j reste a demarrer dans Neo4j Desktop).
rem Options : lancer.bat -Port 8001   |   lancer.bat -Rebuild
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0lancer.ps1" %*
