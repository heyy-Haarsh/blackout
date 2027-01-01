# Blackout

[![Tests](https://github.com/heyy-Haarsh/blackout/actions/workflows/tests.yml/badge.svg)](https://github.com/heyy-Haarsh/blackout/actions/workflows/tests.yml)

**Blackout finds what stops a blind person from finishing a task on a website.**

An agent tries a real task using only what the browser announces, without seeing the page. If it gets stuck, Blackout
repairs one suspected problem in its own browser and repeats the same task. If the task now works every time, that
problem is reported as the barrier. If the evidence isn't clear, the result is "inconclusive" and the page isn't blamed.

![Live test: the agent hears only "Button, no name"](docs/live-test.png)

Made for **OpenVerse '26** by **Systematic Chaos** (Harshad Chavan, Pune Institute of Computer Technology).

| | |
|---|---|
| **Try the live demo** | [heyy-haarsh.github.io/blackout](https://heyy-haarsh.github.io/blackout/). It replays real recorded tests in your browser. |
| **Watch the video** | [Demo video, 91 seconds, with captions](https://heyy-haarsh.github.io/blackout/demo-video.mp4) |
| **Read the report** | [PDF](Blackout-Round-2-Report.pdf) or [Word](Blackout-Round-2-Report.docx) |
| **Use the demo offline** | Download [`demo/blackout-demo.html`](demo/blackout-demo.html) and open it in a browser. |
| **Run it** | [Two steps on Windows](#start) |

## Contents

[The idea](#the-idea) · [Start](#start) · [What it finds](#what-it-finds) · [Test results](#test-results) ·
[How a result is decided](#how-a-result-is-decided) · [Architecture](#architecture) · [AI model](#connect-an-ai-model) ·
[Safety](#safety) · [Limits](#limits)

## The idea

Scanners can list the accessibility errors on a page. They may not show **which one** stopped the task. Blackout tests
that directly, by changing one thing and trying again.

![The same task gets stuck 3 of 3 times, then finishes 3 of 3 times after one button is named](docs/repair-and-retry.png)

| Before and after one repair | The result and the suggested fix |
|---|---|
| ![The original page finished 0 of 3 attempts. After one repair it finished 3 of 3](docs/before-and-after.png) | ![Result: a button with no name blocked this task, with the code to change](docs/result.png) |

**Two problems at once?** If no single repair is enough, Blackout tries them together, and drops any that turn out not
to matter. It reports only the group that is needed.

<img src="docs/two-barriers.png" width="640" alt="Result: two problems together blocked this task, a field with no label and a button with no name">

## Start

**Windows**

1. Install [Python 3.11 or newer](https://www.python.org/downloads/) and download this project.
2. Double-click `start.bat`. The first start installs what is needed, then Blackout opens in your browser.

**Mac or Linux**

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m blackout.server
```

Blackout uses Playwright's Chromium, or the Edge or Chrome already on your computer. If it finds none of them, run
`python -m playwright install chromium`.

## What it finds

| Barrier | Temporary repair | Better permanent fix |
|---|---|---|
| Button with no name | Adds a name | Visible text, or `aria-label` if only an icon fits |
| Field with no label | Adds a name | A visible `<label>` connected to the field |
| Control the keyboard can't reach | Makes it work with the keyboard | A real button or link |
| Keyboard trap | Stops the page from blocking Tab | Don't block Tab |
| Update that isn't announced | Announces the new text | A status region that is on the page before the text changes |

## Test results

Thirteen demo pages with known answers, each tested in two ways of moving, with the rule-based agent:

| Measure | Result |
|---|---|
| Tests that gave the expected answer | 26 of 26 |
| Expected barriers found, with the correct cause | 7 of 7 |
| False barrier reports | 0 of 19 |
| Automated software tests passed | 31 of 31 |

![Benchmark screen in the app: 26 of 26 tests gave the expected answer](docs/benchmark.png)

The tests and the benchmark run automatically on Windows and Linux after every change.

The pages were made alongside the tool, and the agent was corrected after an earlier run matched 24 of 26. So this
checks that the method works. **It isn't accuracy on real websites.** The scholarship form and the two-barrier form are
extra demo tasks, and aren't counted here.

```bash
python -m pytest -q              # all automated tests
python -m benchmark.run          # the benchmark
python -m blackout.export        # record the offline demo again
```

## How a result is decided

1. **Mouse check:** the task must work with a mouse. If not, it isn't a valid test.
2. **Agent attempts:** three tries without seeing the page.
3. **Code checks:** facts about each control the task needs, plus axe-core as a second opinion.
4. **Repair test:** fix one problem and try three more times. If no single repair is enough, try them together.
5. **Result:** fixed rules decide. The agent and the AI model never do.

## Architecture

![Architecture: frontend, Python and FastAPI backend, storage, AI model and Chromium](docs/architecture.png)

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

## Connect an AI model

**This connection has only been tested with a stand-in service, not with a live model.** Without a model, the built-in
rule-based agent runs every demo.

Open **AI model** in the app and choose Ollama (on your computer), Google Gemini (needs an API key) or another service
with an OpenAI-compatible address. The key stays in memory until you close Blackout. It is never written to a file.

## Safety

- The app listens on this computer only and refuses requests from other websites.
- On real websites, it blocks form posts, uploads and live connections, and stops at logins, CAPTCHAs and payment forms.
  A search form can still send what is typed.
- The AI never receives screenshots, page code or the location of the right control.

## Limits

- Not tested yet: a live AI model, public websites, a real screen reader, and feedback from blind users.
- This is not a screen reader and does not recreate being blind. Check findings with a real screen reader and with blind users.
- "Item by item" is a rough version of a screen reader's reading mode.
- Chromium-based browsers only. Iframes and complex custom widgets aren't properly supported yet.
- A missing-name repair uses the wording in the task, so a person must choose it fairly.

Uses axe-core 4.14.1 (MPL-2.0) and Atkinson Hyperlegible Next (OFL 1.1). Their licences are beside the files.
