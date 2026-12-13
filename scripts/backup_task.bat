@echo off
REM Dipanggil oleh Windows Task Scheduler. Ganti path python.exe sesuai hasil:
REM   (Get-Command python).Source     (di PowerShell)
cd /d C:\BI\resonara-bigdata
"C:\Users\User\miniconda3\python.exe" scripts\dr.py backup >> backup\task_output.txt 2>&1
