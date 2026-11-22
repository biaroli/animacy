param(
    [Parameter(Mandatory)][string] $ModDirectory,
    [Parameter(Mandatory)][string] $MantellaModDirectory,
    [string] $Python = (Get-Command python.exe -ErrorAction Stop).Source,
    [string] $DataDirectory = (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'My Games\Animacy'),
    [ValidateRange(1, 65535)][int] $Port = 4999
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..\..')).Path
$pythonExe = (Get-Item -LiteralPath $Python).FullName
$pythonw = (Get-Item -LiteralPath (Join-Path (Split-Path -Parent $pythonExe) 'pythonw.exe')).FullName
$mantella = (Resolve-Path -LiteralPath $MantellaModDirectory).Path.TrimEnd('\')
$bridge = [IO.Path]::GetFullPath($ModDirectory).TrimEnd('\')
$data = [IO.Path]::GetFullPath($DataDirectory)
if ($bridge -eq $mantella -or $bridge.StartsWith($mantella + '\', 'OrdinalIgnoreCase') -or
    $mantella.StartsWith($bridge + '\', 'OrdinalIgnoreCase')) {
    throw 'Choose a separate MO2 mod folder for the Animacy bridge.'
}

$extender = Join-Path $bridge 'SKSE\Plugins\MantellaSoftware'
$config = Join-Path $extender 'animacy-launch.ini'
if ((Test-Path -LiteralPath $bridge) -and -not (Test-Path -LiteralPath $config -PathType Leaf)) {
    throw 'The mod folder already exists. Choose an empty path for the Animacy bridge.'
}
$voice = 'Sound\Voice\Mantella.esp'
$originalSlots = Join-Path $mantella "$voice\MantellaVoice00"
$slots = foreach ($topic in @('00001D8B', '0018B644')) {
    foreach ($ext in @('wav', 'lip')) {
        Get-Item -LiteralPath (Join-Path $originalSlots "MantellaDi_MantellaDialogu_$($topic)_1.$ext")
    }
}

$compiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'The .NET Framework C# compiler is missing.' }
Push-Location -LiteralPath $repo
try {
    & $pythonExe -m animacy check
    if ($LASTEXITCODE -ne 0) { throw 'Animacy or its dependencies could not be loaded.' }
} finally { Pop-Location }

$temp = Join-Path ([IO.Path]::GetTempPath()) ('animacy-bridge-' + [guid]::NewGuid().ToString('N') + '.exe')
try {
    & $compiler /nologo /target:winexe "/out:$temp" (Join-Path $PSScriptRoot 'AnimacyLauncher.cs')
    if ($LASTEXITCODE -ne 0) { throw 'Could not build the Animacy launcher.' }
    $voicePath = Join-Path $bridge $voice
    $voiceSlots = Join-Path $voicePath 'MantellaVoice00'
    [void][IO.Directory]::CreateDirectory($voiceSlots)
    [void][IO.Directory]::CreateDirectory($extender)
    [IO.File]::WriteAllLines($config, [string[]]@("source=$repo", "python=$pythonw", "data=$data", "port=$Port"))
    foreach ($slot in $slots) {
        $destination = Join-Path $voiceSlots $slot.Name
        if (-not (Test-Path -LiteralPath $destination)) { [IO.File]::Copy($slot.FullName, $destination) }
    }
    [IO.File]::Copy($temp, (Join-Path $extender 'Mantella.exe'), $true)
    Write-Output "MO2 mod folder: $bridge"
    Write-Output "Animacy voice folder: $voicePath"
} finally {
    if (Test-Path -LiteralPath $temp) { Remove-Item -LiteralPath $temp }
}
