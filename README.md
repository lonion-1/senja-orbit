# senja-orbit

Headless agent workflows that run on GitHub Actions only.

## Workflows

- **Antigravity agent** (`.github/workflows/antigravity.yml`) — manual dispatch, runs `agy -p` headless with a Gemini API key.
- **Gemini CLI agent** (`.github/workflows/gemini-cli.yml`) — manual dispatch, runs `gemini -p` headless with a Gemini API key.
- **Smoke test** (`.github/workflows/smoke.yml`) — installs both CLIs on the runner and prints their versions. Needs no secret.

## Setup

Add a repository secret named `GEMINI_API_KEY` (Settings → Secrets and variables → Actions → New repository secret) with a free key from Google AI Studio. Both agent workflows fail fast with a clear message until that secret exists. No other secrets are stored in this repo.
