@echo off
rem Il solo avvio di Janice: un ambiente Python, un punto d'ingresso (python -m janice <modo>).
rem Senza modo apre il terminale. "Janice.bat aiuto" elenca i modi: terminale, voce, piano, approva, esporta...
chcp 65001 >nul
cd /d "%~dp0"
if not defined JANICE_PROGRAMMI set JANICE_PROGRAMMI=C:\Janice-programmi
rem Voce: con le cuffie metti 1 (ogni voce interrompe Janice), con le casse lascia 0.
if not defined JANICE_CUFFIE set JANICE_CUFFIE=0
if not defined JANICE_ORECCHIO set JANICE_ORECCHIO=int8_float16
rem Righe [misura]: cosa sente, cosa scarta e quanto ci mette. 0 per toglierle.
if not defined JANICE_MISURE set JANICE_MISURE=1
title Janice %1
"%JANICE_PROGRAMMI%\ambiente\Scripts\python.exe" -m janice %*
pause
