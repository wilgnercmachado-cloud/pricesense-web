@echo off
rem ---------------------------------------------------------------------------
rem  PriceSense: na primeira vez cria o atalho "PriceSense" na Area de trabalho e no Menu Iniciar.
rem  Depois, abra sempre pelo atalho (janela propria, sem navegador e sem esta janela preta).
rem ---------------------------------------------------------------------------
set "RAIZ=%~dp0"
if not exist "%RAIZ%python\pythonw.exe" (
  echo  Nao encontrei o Python do pacote. Descompacte o PriceSense.zip inteiro antes de abrir.
  pause
  exit /b 1
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%RAIZ%app\ferramentas\criar_atalho.ps1" -Raiz "%RAIZ%." >nul 2>&1
start "" "%RAIZ%python\pythonw.exe" "%RAIZ%app\desktop.py"
exit /b 0
