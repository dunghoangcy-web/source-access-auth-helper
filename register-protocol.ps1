param(
    [Parameter(Mandatory=$true)][string]$ExecutablePath,
    [string]$PythonModule = ""
)

$resolved = (Resolve-Path -LiteralPath $ExecutablePath).Path
$root = "HKCU:\Software\Classes\ebs-auth"
New-Item -Path $root -Force | Out-Null
Set-ItemProperty -Path $root -Name "(default)" -Value "URL:EBS Source Access Authentication"
Set-ItemProperty -Path $root -Name "URL Protocol" -Value ""
New-Item -Path "$root\shell\open\command" -Force | Out-Null
$command = if ($PythonModule) {
    '"{0}" -m {1} "%1"' -f $resolved, $PythonModule
} else {
    '"{0}" "%1"' -f $resolved
}
Set-ItemProperty -Path "$root\shell\open\command" -Name "(default)" -Value $command
