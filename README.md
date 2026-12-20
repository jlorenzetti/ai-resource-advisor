# AI Resource Advisor

A small quota-aware [Agent Skill](https://agentskills.io/) for choosing where to work across AI tools, using [CodexBar](https://github.com/steipete/CodexBar) as the quota data source. It combines task suitability, model and tool availability, remaining allowances, reset times, and user preferences. It recommends a surface; it does not dispatch tasks or switch models automatically.

Early MVP, validated on macOS with CodexBar 0.87.1.

## Why

The best AI tool for a task is not necessarily the one with the largest remaining percentage. Different tools have different capabilities and limits; some quotas overlap. This skill makes the trade-off explicit while preserving user choice.

CodexBar already monitors these allowances. Rather than starting another polling service, the default data source consumes the app's existing `usage_updated` events. A separate, opt-in HTTP mode is available wherever the agent's execution environment permits loopback access.

## Setup (macOS, CodexBar 0.87.1)

Requires Python 3.9+ and CodexBar configured for the providers you use. No extra Python dependencies, daemon, separate polling, or provider credentials are needed. The initial supported providers are Codex, Grok Build (CodexBar ID `cursor`), and Warp. This version assumes **one account per provider**.

1. Install the folder `skills/ai-resource-advisor` in your agent's skill directory (for ChatGPT/Codex on macOS, `~/.codex/skills/ai-resource-advisor`). If upgrading, back up your existing skill first. Check that the agent discovers the installed skill.
2. In CodexBar, open **Settings → Hooks**, enable hooks, and add an enabled rule for `usage_updated`, with any provider. Set the executable to your absolute Python 3 path (`command -v python3`, e.g. `/usr/bin/python3`). Add one argument: the absolute path to the installed `scripts/capture_usage.py`. Leave the default timeout. The script ignores unsupported provider IDs. Do not configure `hooks watch` or a LaunchAgent.
3. Refresh via the CodexBar app. It writes one private JSON file per provider to `~/.local/share/ai-resource-advisor/snapshots/`. A real successful refresh must occur; CodexBar can suppress repeated hook delivery for up to 600 seconds per provider/account, so an immediate refresh may not produce a new file.
4. From the installed skill folder, run `python3 scripts/get_usage.py`. It should list available providers and show the capture time and each window's status. In a separate ordinary local ChatGPT conversation, ask a quota-aware question to confirm skill discovery and file access.

```text
Where should I implement a medium-complexity WordPress feature, considering
my current AI allowances and the need to preserve capacity for other work?
```

The agent must have read access to the snapshot directory. Cloud-only sessions cannot read local data automatically. If data is absent or inaccessible, the skill gives a qualified recommendation instead of requesting wider permissions.

## Optional live HTTP source

Enable the integrated HTTP server in CodexBar's advanced preferences, listening on `127.0.0.1` (default port 8080). In an environment allowed to access loopback, run:

```sh
python3 scripts/get_usage.py --source http
# If using a different loopback port:
python3 scripts/get_usage.py --source http --port 18765
```

Explicit HTTP mode requests `/usage?refresh=1`, uses a bounded timeout, never follows redirects, and does not fall back to another network destination. The skill defaults to **hook**, not HTTP. Tell the agent to use HTTP explicitly when you want live data and that environment supports it. Ordinary ChatGPT local conversations may deny socket access even when Codex works; do not disable sandbox protections to run this skill.

## Data and privacy

- Hook mode stores only provider ID, publication timestamp, positional quota percentages, window durations, and reset timestamps. No account identifiers, auth tokens, or API keys are written. Files are created with owner-only permissions and replaced atomically. Keep snapshots outside your repository and don't publish real snapshots.
- The hook contract exposes only the first two positional windows, not Codex extra credits, Grok Build's third-party and Grok Bot limits, or other extras. Missing fields are unknown. The HTTP mode captures additional supported fields when available.
- Hook data is a last successful observation, not a live query. Data older than 15 minutes (or past its reported reset) is stale; future or missing timestamps are unverified. The hook may be throttled; failed refreshes do not produce a successful observation. Adjust CodexBar's own refresh settings according to your needs. Multi-account aggregation, other providers, and cloud-only sessions are not supported by this initial release.
- Both sources return JSON with provider/window-level status and observation time. `available` and `exhausted` require a recent, valid observation; `missing`, `unavailable`, `stale`, and `unverified` mean unknown. `usedPercent` is on a 0–100 scale (or more for HTTP overages); `remainingPercent` is only emitted for usable observations, with a floor of zero. Percentages are not comparable as absolute allowances between providers.

## Development

```sh
python3 -m unittest discover -s tests -v
```

The tests use synthetic events and do not call provider APIs. The reader also accepts `--snapshot-dir PATH` for local tests. The capture script accepts the same option when running in a test directory; use matching directories for both processes.

This is an independent project, not affiliated with CodexBar or AI providers. The design is intentionally small. See Peter Steinberger's [CodexBar skill](https://github.com/steipete/agent-scripts/tree/main/skills/codexbar) for the complementary direct-CLI quota lookup approach.
