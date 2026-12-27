# Blackout

Finds what stops blind people from finishing a task on a website.

An agent attempts a task using only what is announced, without seeing the page. If it gets stuck, Blackout repairs one
suspected problem in its own browser and repeats the same task. It reports a barrier only if that single repair turns
failure into success. Otherwise the result is "inconclusive" and the page isn't blamed.

## Start

**Windows:** double-click `start.bat`. The first start installs what is needed, then Blackout opens in your browser.

**Mac or Linux:**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m blackout.server
```

Blackout uses Playwright's Chromium, or the Edge or Chrome already on your computer. If it finds none of them, run
`python -m playwright install chromium`.

**No setup:** open `demo/blackout-demo.html`. It replays real recorded tests and works offline.

## Connect an AI model

Open **AI model** in the app and choose one:

- **Ollama:** runs on your computer, free and offline.
- **Google Gemini:** needs an API key from Google AI Studio.
- **Another service:** any OpenAI-compatible address.

The key stays in memory until you close Blackout. It is never written to a file. Without a model, the built-in
rule-based agent runs every demo.

## How a result is decided

1. **Mouse check:** the task must work with a mouse. If not, it isn't a valid test.
2. **Agent attempts:** three tries without seeing the page.
3. **Code checks:** facts about each control the task needs, plus axe-core as a second opinion.
4. **Repair test:** fix one problem and try three more times.
5. **Result:** fixed rules decide. The AI never does.

## Code

| Path | Purpose |
|---|---|
| `blackout/browser.py` | Reads Chromium's accessibility data and presses keys |
| `blackout/policy.py` | Rule-based agent and AI agent |
| `blackout/runner.py` | One attempt: limits, loop detection and evidence |
| `blackout/checks.py` | Code checks, temporary repairs and suggested fixes |
| `blackout/verdict.py` | The rules that decide the result |
| `blackout/server.py` | Local web app |
| `blackout/export.py` | Builds the offline demo |
| `blackout/web/` | Interface |
| `benchmark/` | Fictional demo site with known answers |
| `tests/` | Engine, app, safety, interface and accessibility tests |

```bash
python -m pytest -q              # all tests
python -m benchmark.run          # benchmark with the rule-based agent
python -m blackout.export        # record the offline demo again
```

## Safety

- The app listens on this computer only and refuses requests from other websites.
- On real websites, it blocks every request that would send data, and stops at logins, CAPTCHAs and payment forms.
- The AI never receives screenshots, page code or the location of the right control.

## Limits

- This is not a screen reader and does not recreate being blind. Check findings with a real screen reader and with blind users.
- "Item by item" is a rough version of a screen reader's reading mode.
- Chromium-based browsers only. Iframes and complex custom widgets aren't properly supported yet.
- The benchmark pages were made alongside the tool, so the results aren't accuracy on real websites.
- A missing-name repair uses the wording in the task, so a person must choose it fairly.

Uses axe-core 4.14.1 (MPL-2.0) and Atkinson Hyperlegible Next (OFL 1.1). Their licences are beside the files.
