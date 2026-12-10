@echo off
rem Cria o atalho "PriceSense" (com o ícone da raposa) na área de trabalho, apontando para esta pasta.
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p='%~dp0'; $s=(New-Object -ComObject WScript.Shell).CreateShortcut([Environment]::GetFolderPath('Desktop')+'\PriceSense.lnk'); $s.TargetPath=$p+'python\pythonw.exe'; $s.Arguments='\"'+$p+'app\desktop.py\"'; $s.WorkingDirectory=$p+'app'; $s.IconLocation=$p+'pricesense.ico'; $s.Save()"
echo Atalho criado na area de trabalho.
pause
