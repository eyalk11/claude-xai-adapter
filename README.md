# Claude Code to xAI adapter

A localhost HTTP compatibility adapter that lets Claude Code use the official xAI Anthropic-compatible endpoint in normal mode.

It normalizes inline `system` messages, repairs strict tool schemas where `required` is `null`, and removes the unsupported stop sequence from Auto-mode classifier side queries. Transient upstream failures (`429`, `5xx`, and `529`) are retried up to four times with bounded exponential backoff.

## Setup

```powershell
python -m pip install -r requirements.txt
$env:XAI_API_KEY = "your-rotated-xai-key"
.\Start-ClaudeGrok.ps1
```

The launcher listens only on `127.0.0.1` using a temporary random port and stops the adapter when Claude Code exits. It does not write or log your key.

## Pass Claude Code arguments

Arguments not recognized by the launcher are forwarded unchanged to `claude.exe`:

```powershell
.\Start-ClaudeGrok.ps1 --permission-mode auto --effort high
.\Start-ClaudeGrok.ps1 -Prompt "Run the tests" --permission-mode auto
```

Launcher-specific options remain available as `-Model` and `-Prompt`.

## Test

```powershell
python -m unittest -v test_xai_claude_adapter.py
```
