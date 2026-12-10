# Cria os atalhos "PriceSense" na Area de trabalho e no Menu Iniciar (com o icone do aplicativo).
param([string]$Raiz)
$Raiz = [IO.Path]::GetFullPath($Raiz)
$w = New-Object -ComObject WScript.Shell
$destinos = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
foreach ($pasta in $destinos) {
    if (-not $pasta) { continue }
    $s = $w.CreateShortcut((Join-Path $pasta 'PriceSense.lnk'))
    $s.TargetPath = Join-Path $Raiz 'python\pythonw.exe'
    $s.Arguments = '"' + (Join-Path $Raiz 'app\desktop.py') + '"'
    $s.WorkingDirectory = Join-Path $Raiz 'app'
    $s.IconLocation = (Join-Path $Raiz 'app\assets\pricesense.ico') + ',0'
    $s.Description = 'PriceSense'
    $s.Save()
}
