; Instalador do PriceSense para Windows (gerado com NSIS).
; Instala para o usuario, sem precisar de administrador, em %LOCALAPPDATA%\Programs\PriceSense.
; Uso: makensis -DORIGEM=<pasta com python\ e app\> -DVERSAO=1.0.0 PriceSense.nsi
Unicode true
SetCompressor /SOLID lzma
RequestExecutionLevel user

!ifndef VERSAO
  !define VERSAO "1.0.0"
!endif
!define NOME "PriceSense"
!define EMPRESA "Time Price - Grupo Mateus"
!define CHAVE_UNINST "Software\Microsoft\Windows\CurrentVersion\Uninstall\PriceSense"

Name "${NOME}"
OutFile "PriceSense-Setup-${VERSAO}.exe"
InstallDir "$LOCALAPPDATA\Programs\PriceSense"
InstallDirRegKey HKCU "Software\PriceSense" "Pasta"
BrandingText "${NOME} ${VERSAO}"
VIProductVersion "${VERSAO}.0"
VIAddVersionKey "ProductName" "${NOME}"
VIAddVersionKey "CompanyName" "${EMPRESA}"
VIAddVersionKey "FileDescription" "Instalador do ${NOME}"
VIAddVersionKey "FileVersion" "${VERSAO}"
VIAddVersionKey "ProductVersion" "${VERSAO}"
VIAddVersionKey "LegalCopyright" "${EMPRESA}"

!include "MUI2.nsh"
!define MUI_ICON "${ORIGEM}\app\assets\pricesense.ico"
!define MUI_UNICON "${ORIGEM}\app\assets\pricesense.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TITLE "Instalar o ${NOME}"
!define MUI_WELCOMEPAGE_TEXT "PriceMetrics, Market Metrics, Metrics Promo e PriceBot no seu computador.$\r$\n$\r$\nNao precisa de internet, navegador nem Python. Os seus dados ficam em $PROFILE\PriceSense e sao mantidos nas atualizacoes.$\r$\n$\r$\nClique em Instalar para continuar."
!define MUI_FINISHPAGE_RUN "$INSTDIR\python\pythonw.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS "$\"$INSTDIR\app\desktop.py$\""
!define MUI_FINISHPAGE_RUN_TEXT "Abrir o ${NOME} agora"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "PortugueseBR"

Section "PriceSense" SecPrincipal
  SetShellVarContext current
  ; fecha um PriceSense aberto a partir desta pasta antes de trocar os arquivos
  nsExec::Exec 'powershell -NoProfile -Command "Get-Process pythonw,python -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like \"$INSTDIR\*\" } | Stop-Process -Force"'
  Sleep 800
  ; versao anterior sai inteira (os dados do usuario ficam em outra pasta e nao sao tocados)
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  SetOutPath "$INSTDIR"
  File /r "${ORIGEM}\python"
  File /r "${ORIGEM}\app"
  SetOutPath "$INSTDIR\app"

  CreateShortCut "$DESKTOP\${NOME}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\desktop.py"' "$INSTDIR\app\assets\pricesense.ico" 0 SW_SHOWNORMAL "" "${NOME}"
  CreateDirectory "$SMPROGRAMS\${NOME}"
  CreateShortCut "$SMPROGRAMS\${NOME}\${NOME}.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\desktop.py"' "$INSTDIR\app\assets\pricesense.ico" 0 SW_SHOWNORMAL "" "${NOME}"
  CreateShortCut "$SMPROGRAMS\${NOME}\Desinstalar ${NOME}.lnk" "$INSTDIR\Desinstalar.exe"

  WriteUninstaller "$INSTDIR\Desinstalar.exe"
  WriteRegStr HKCU "Software\PriceSense" "Pasta" "$INSTDIR"
  WriteRegStr HKCU "${CHAVE_UNINST}" "DisplayName" "${NOME}"
  WriteRegStr HKCU "${CHAVE_UNINST}" "DisplayVersion" "${VERSAO}"
  WriteRegStr HKCU "${CHAVE_UNINST}" "Publisher" "${EMPRESA}"
  WriteRegStr HKCU "${CHAVE_UNINST}" "DisplayIcon" "$INSTDIR\app\assets\pricesense.ico"
  WriteRegStr HKCU "${CHAVE_UNINST}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${CHAVE_UNINST}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKCU "${CHAVE_UNINST}" "NoModify" 1
  WriteRegDWORD HKCU "${CHAVE_UNINST}" "NoRepair" 1
SectionEnd

Section "Uninstall"
  SetShellVarContext current
  nsExec::Exec 'powershell -NoProfile -Command "Get-Process pythonw,python -ErrorAction SilentlyContinue | Where-Object { $$_.Path -like \"$INSTDIR\*\" } | Stop-Process -Force"'
  Sleep 800
  Delete "$DESKTOP\${NOME}.lnk"
  RMDir /r "$SMPROGRAMS\${NOME}"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\Desinstalar.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${CHAVE_UNINST}"
  DeleteRegKey HKCU "Software\PriceSense"
  ; os dados (pasta PriceSense do usuario) ficam: reinstalar recupera tudo
SectionEnd
