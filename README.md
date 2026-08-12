# Claude Code to xAI adapter

A localhost HTTP compatibility adapter that lets Claude Code use the official xAI Anthropic-compatible endpoint in normal mode.

It normalizes inline `system` messages, repairs strict tool schemas where `required` is `null`, and removes the unsupported stop sequence from Auto-mode classifier side queries. Transient upstream failures (`429`, `5xx`, and `529`) are retried up to four times with bounded exponential backoff.

## Setup

### PowerShell

```powershell
python -m pip install -r requirements.txt
$env:XAI_API_KEY = "your-rotated-xai-key"
.\Start-ClaudeGrok.ps1
```

### Bash (untested)

The Bash launcher is an untested equivalent intended for Linux, macOS, WSL, or Git Bash:

```bash
python3 -m pip install -r requirements.txt
export XAI_API_KEY="your-rotated-xai-key"
./Start-ClaudeGrok.sh
```

Override its default model with `CLAUDE_GROK_MODEL`, if needed:

```bash
CLAUDE_GROK_MODEL="grok-4.5" ./Start-ClaudeGrok.sh --permission-mode auto
```

The launchers listen only on `127.0.0.1` using a temporary random port and stop the adapter when Claude Code exits. They do not write or log your key.

## Pass Claude Code arguments

Arguments not recognized by the PowerShell launcher are forwarded unchanged to `claude.exe`:

```powershell
.\Start-ClaudeGrok.ps1 --permission-mode auto --effort high
.\Start-ClaudeGrok.ps1 -Prompt "Run the tests" --permission-mode auto
```

PowerShell launcher-specific options remain available as `-Model` and `-Prompt`.

The Bash launcher forwards every argument unchanged to `claude` using `"$@"`:

```bash
./Start-ClaudeGrok.sh --permission-mode auto --effort high
./Start-ClaudeGrok.sh -p "Run the tests" --permission-mode auto
```

## Test

```powershell
python -m unittest -v test_xai_claude_adapter.py
```
