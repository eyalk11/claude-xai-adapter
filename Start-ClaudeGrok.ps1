[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Model = "grok-4.5",
    [string]$Prompt,
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ClaudeArgs = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$claudeCommand = Get-Command claude.exe -ErrorAction SilentlyContinue
if (-not $claudeCommand) {
    throw "Claude Code is not installed or claude.exe is not available on PATH."
}

$adapterPath = Join-Path $PSScriptRoot "xai_claude_adapter.py"
if (-not (Test-Path -LiteralPath $adapterPath)) {
    throw "xAI compatibility adapter is missing: $adapterPath"
}

$pythonCommand = (python -c "import sys; print(sys.executable)").Trim()
if (-not (Test-Path -LiteralPath $pythonCommand)) {
    throw "Python executable was not found: $pythonCommand"
}

$controlApiKey = $env:XAICONTROL_API_KEY
$apiKey = if (-not [string]::IsNullOrWhiteSpace($controlApiKey)) { $controlApiKey } else { $env:XAI_API_KEY }
if ([string]::IsNullOrWhiteSpace($apiKey)) {
    $secureKey = Read-Host "Enter your XAI Control key (sk-Xvs...) or rotated xAI key (xai-...)" -AsSecureString
    $keyPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureKey)
    try {
        $apiKey = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($keyPointer)
    }
    finally {
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($keyPointer)
    }
}

if ([string]::IsNullOrWhiteSpace($apiKey)) {
    throw "An xAI API key is required."
}

$variableNames = @(
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_MODEL",
    "CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT",
    "DISABLE_AUTOUPDATER",
    "ALL_PROXY",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "XAI_API_KEY",
    "XAICONTROL_API_KEY"
)

$previousValues = @{}
foreach ($name in $variableNames) {
    $previousValues[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}

$adapterProcess = $null
$portFile = $null
try {
    $useXAIControl = $apiKey.StartsWith("sk-Xvs")
    $env:ANTHROPIC_AUTH_TOKEN = $apiKey
    Remove-Item Env:ANTHROPIC_API_KEY -ErrorAction SilentlyContinue
    $env:ANTHROPIC_MODEL = $Model
    $env:CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT = "1"
    $env:DISABLE_AUTOUPDATER = "1"

    if ($useXAIControl) {
        $env:ANTHROPIC_BASE_URL = "https://api.xaicontrol.com"
    }
    else {
        $env:XAI_API_KEY = $apiKey
        $env:ANTHROPIC_AUTH_TOKEN = "local-xai-adapter"
        $noProxyHosts = @("127.0.0.1", "localhost")
        $currentNoProxy = @(
            if (-not [string]::IsNullOrWhiteSpace($env:NO_PROXY)) {
                $env:NO_PROXY.Split(",") | ForEach-Object { $_.Trim() } | Where-Object { $_ }
            }
        )
        $env:NO_PROXY = (($currentNoProxy + $noProxyHosts) | Select-Object -Unique) -join ","
        $portFile = Join-Path ([System.IO.Path]::GetTempPath()) ("claude-xai-adapter-{0}.port" -f [guid]::NewGuid())
        $processInfo = [System.Diagnostics.ProcessStartInfo]::new()
        $processInfo.FileName = $pythonCommand
        $processInfo.UseShellExecute = $false
        $processInfo.CreateNoWindow = $true
        $processInfo.ArgumentList.Add($adapterPath)
        $processInfo.ArgumentList.Add("--port-file")
        $processInfo.ArgumentList.Add($portFile)
        if (-not [string]::IsNullOrWhiteSpace($env:XAI_ADAPTER_TRACE_FILE)) {
            $processInfo.ArgumentList.Add("--trace-file")
            $processInfo.ArgumentList.Add($env:XAI_ADAPTER_TRACE_FILE)
        }
        $adapterProcess = [System.Diagnostics.Process]::Start($processInfo)

        $deadline = [DateTime]::UtcNow.AddSeconds(10)
        while (-not (Test-Path -LiteralPath $portFile)) {
            if ($adapterProcess.HasExited) {
                throw "xAI compatibility adapter exited during startup."
            }
            if ([DateTime]::UtcNow -ge $deadline) {
                throw "Timed out starting the xAI compatibility adapter."
            }
            Start-Sleep -Milliseconds 100
        }
        $adapterPort = (Get-Content -Raw -LiteralPath $portFile).Trim()
        $env:ANTHROPIC_BASE_URL = "http://127.0.0.1:$adapterPort"
    }

    if (-not $useXAIControl) {
        # The adapter retains the original proxy environment; Claude only talks to localhost.
        Remove-Item Env:ALL_PROXY -ErrorAction SilentlyContinue
        Remove-Item Env:HTTP_PROXY -ErrorAction SilentlyContinue
        Remove-Item Env:HTTPS_PROXY -ErrorAction SilentlyContinue
    }

    if (-not [string]::IsNullOrWhiteSpace($Prompt)) {
        & $claudeCommand.Source --model $Model @ClaudeArgs -p $Prompt
    }
    else {
        & $claudeCommand.Source --model $Model @ClaudeArgs
    }
    $claudeExitCode = $LASTEXITCODE
}
finally {
    if ($null -ne $adapterProcess -and -not $adapterProcess.HasExited) {
        $adapterProcess.Kill()
        $adapterProcess.WaitForExit()
    }
    if ($null -ne $portFile -and (Test-Path -LiteralPath $portFile)) {
        Remove-Item -LiteralPath $portFile -Force
    }
    foreach ($name in $variableNames) {
        [Environment]::SetEnvironmentVariable($name, $previousValues[$name], "Process")
    }
    $apiKey = $null
}

exit $claudeExitCode
