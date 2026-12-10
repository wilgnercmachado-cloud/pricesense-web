; Instalador do PriceSense para Windows (Inno Setup 6). Montado pelo GitHub Actions (.github/workflows/instalador.yml).
; Instala para o usuário (não pede administrador) em %LOCALAPPDATA%\Programs\PriceSense.
; Os dados NÃO ficam aqui: ficam em C:\Users\<usuário>\PriceSense e continuam ao atualizar ou desinstalar.
#define Versao GetEnv("PS_VERSAO")
#if Versao == ""
  #define Versao "1.0.0"
#endif

[Setup]
AppId={{6E0F6C1A-8B1F-4C9E-9C52-5A3F2B7D9E10}
AppName=PriceSense
AppVersion={#Versao}
AppVerName=PriceSense {#Versao}
AppPublisher=Pricing Grupo Mateus
DefaultDirName={localappdata}\Programs\PriceSense
DefaultGroupName=PriceSense
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\saida
OutputBaseFilename=PriceSense_Setup_{#Versao}
SetupIconFile=pricesense.ico
UninstallDisplayIcon={app}\pricesense.ico
UninstallDisplayName=PriceSense
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=force

[Languages]
Name: "pt"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "atalho"; Description: "Criar atalho na área de trabalho"; GroupDescription: "Atalhos:"

[Files]
Source: "..\montagem\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\montagem\app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "pricesense.ico"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
Type: filesandordirs; Name: "{app}\app"

[Icons]
Name: "{autoprograms}\PriceSense"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\desktop.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\pricesense.ico"; Comment: "PriceSense: PriceMetrics, Market Metrics, Promo e PriceBot"
Name: "{autodesktop}\PriceSense"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\desktop.py"""; WorkingDir: "{app}\app"; IconFilename: "{app}\pricesense.ico"; Tasks: atalho

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\app\desktop.py"""; WorkingDir: "{app}\app"; Description: "Abrir o PriceSense agora"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\app"
