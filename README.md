# frugal

[![ci](https://github.com/ThomasLangbroek/frugal/actions/workflows/ci.yml/badge.svg)](https://github.com/ThomasLangbroek/frugal/actions/workflows/ci.yml)

A cost-optimised agent router for [Claude Code](https://code.claude.com). Frugal teaches the main loop to send every sub-task to the cheapest execution strategy that can succeed, and to escalate only on verified failure:

```
deterministic tool → haiku worker → sonnet worker → opus worker → main model → fable (escalation ceiling)
```

The expensive reasoning model plans and judges; commodity work (locating files, extracting data, mechanical edits) runs on cheap tiers. No framework, no runtime, no API keys: frugal is a plugin made of a routing skill, six agent definitions, and two small hooks. The harness does the rest.

## Install

```
/plugin marketplace add ThomasLangbroek/frugal
/plugin install frugal@frugal-marketplace
```

## How it works

The main model already reads every request, so it acts as the router at zero marginal cost. The routing skill gives it one decision table:

| Task | Agent | Model |
|---|---|---|
| locate, grep, map structure, find usages | `scout` | Haiku |
| extract, classify, summarise one source | `extractor` | Haiku |
| web research: docs lookup, vendor facts, read URLs | `researcher` | Haiku |
| mechanical edits from a complete spec | `mechanic` | Sonnet |
| implement one scoped task from an approved plan | `builder` | Sonnet |
| bounded reasoning from a complete brief (review a diff, root-cause a reproduced bug, compare options), when the main loop runs above Opus | `analyst` | Opus |
| open-ended design, debugging, ambiguity, risk, final decisions | main loop | whatever you run |
| beyond the main loop's tier, or isolated deep reviews | `sage` | Fable |

`analyst` is the Opus tier. On a Fable main loop it does bounded thinking at roughly half the rate and keeps the reading out of the main context; the main loop still judges the result. On an Opus or Sonnet main loop it saves nothing and is only worth it for context isolation. A failed sonnet worker is retried once on Opus (same worker, `model: opus`) before a Fable main loop takes over.

Plus a tool-first rule: if grep, jq, git, terraform or any deterministic command solves the task, no model is called at all.

### Escalation (verification first)

Workers do not self-grade their way up the ladder. Every worker ends with a fixed footer:

```
RESULT: <one line>
CHECKS-RUN: <commands run and outcomes, or "none">
UNCERTAINTIES: <or "none">
ESCALATE: yes|no - <reason>
```

The router then applies four rules:

1. If a deterministic check exists (tests, compiler, schema validation, `terraform validate`), run it. Pass = done. Fail = escalate one tier, maximum one retry, then the main loop takes over.
2. No check available: the main model spot-reads the result. It receives it anyway, so judging it costs almost nothing.
3. The worker's `ESCALATE: yes` is advisory input, never the sole trigger. Self-reported confidence from a cheap model is poorly calibrated; observable failure is not.
4. Never start at an expensive tier unless the decision table requires it. `sage` (Fable) is reached only via high-risk table rows or after escalation exhausts, one attempt, final.

## Metrics and the cost report

A `SubagentStop` hook logs one jsonl line per worker run (agent, model, token usage) to `~/.claude/frugal/metrics.jsonl`. Run:

```
/frugal:router-stats
```

to get cost per tier and estimated savings versus running the same work on your session's actual main-loop model (recorded per run; older records without it are compared against the top tier). Prices live in `scripts/stats.py` (`PRICES`, plus `CACHE_READ` for models that discount cache reads below 0.1x input); update them when Anthropic pricing changes. `python3 scripts/stats.py --days 30` limits the report to recent runs, and a long agent table folds agents with fewer than three runs into one `other` row per model. The per-session table also shows what the main loop itself spent and the delegated share of the session's bill, so you can see whether routing moves the real total and not only the worker slice. Model ids whose price was never checked are flagged as **unverified** in the report and at session start, because a new generation otherwise inherits its predecessor's rate silently; `VERIFIED` in `scripts/stats.py` is that list. The report also prints a **delegation floor** per agent: a spawn costs roughly the same whether the task is trivial or large, so the report divides your measured net cost per spawn by your main-loop input rate to say how much reading a delegation has to save before it pays for itself. Under that, do it inline. Learning is deliberately offline: read the report, edit the decision table.

## Enforcement

Routing policy in a skill is advisory: the model follows it well, but a prompt cannot *forcibly* prevent anything. Frugal therefore enforces on four levels, three active out of the box and the fourth as soon as you set a budget:

1. **Policy injection.** A `SessionStart` hook puts the routing policy in context at every session start; a `UserPromptSubmit` hook re-pins a one-line reminder on every prompt. No drift, nothing to invoke manually.
2. **Inline-exploration budget.** A `PreToolUse` guard counts search-type tool calls (Read, Grep, Glob, search-y Bash) in the main loop. Past the budget (default 5 per prompt) further ones are denied with a pointer to the cheap workers. The budget resets on any delegation or new prompt; worker agents are never throttled. Non-search commands (git, test runners, builds) are never blocked.
3. **Expensive-tier guard.** `hooks/guard_expensive.sh` blocks reasoning-tier spawns — `sage`, plus the generic `general-purpose`, `Explore`, `Plan`, `claude` and `fork` agents, and bare `Agent` calls that name no `subagent_type`. It is registered in the plugin's own `hooks.json` as a `PreToolUse` hook with matcher `Agent`, so it is active on install with nothing to wire up. A generic agent that pins a cheap tier through the Agent tool's `model` parameter (`haiku` or `sonnet`) passes; `fork` never does, because it ignores `model`. Cheap workers (`scout`, `extractor`, `mechanic`, `builder`) are never blocked; set `FRUGAL_ALLOW_EXPENSIVE=1` to lift the ceiling for a session.

4. **Budget thermostat.** Set `FRUGAL_BUDGET_USD` and `hooks/guard_budget.py` meters the session against it, counting main-loop spend as well as delegated spend, because the main loop is the bigger line item and a thermostat that watches only workers reads 5% while the plan is empty. Under 80% it says nothing. From 80% a `UserPromptSubmit` warning arrives with each prompt. At 100% the notice turns into a stop-and-confirm, and reasoning-tier spawns are denied even with `FRUGAL_ALLOW_EXPENSIVE=1`. Cheap workers stay allowed throughout: blocking them would push work back into the main loop that emptied the budget.

Two smaller guards ride along. `hooks/guard_tier.py` denies an `analyst` spawn when the main loop runs Opus or lower, where an opus worker saves nothing; the per-prompt reminder names the main-loop model so the router knows which case it is in. And the `SubagentStop` hook sends a frugal worker back once when its final reply runs over its word cap, because that reply is re-read at main-loop rates and a cap stated only in the agent prompt does not hold.

Judgement lives in prompts; enforcement lives in hooks.

## Knobs

| Knob | Default | Effect |
|---|---|---|
| `FRUGAL_INLINE_BUDGET` | `5` | Inline search ops allowed per prompt before the guard denies |
| `FRUGAL_ALLOW_INLINE=1` | unset | Disables the inline-exploration guard for the session |
| `FRUGAL_ALLOW_EXPENSIVE=1` | unset | Allows `sage`, `fork` and other reasoning-tier spawns past the expensive-tier guard, and `analyst` on an Opus or lower main loop |
| `FRUGAL_REPLY_CAP_WORDS` | per agent (250 to 800) | Word cap on every frugal worker's final reply; over it the worker is sent back once to shorten. `0` disables |
| `FRUGAL_METRICS_PATH` | `~/.claude/frugal/metrics.jsonl` | Where worker-run metrics are written |
| `FRUGAL_BUDGET_USD` | unset | Per-session spend ceiling: warns from 80%, stop-and-confirm plus no reasoning-tier spawns at 100% |
| prompt `frugal off` / `frugal on` | on | Switches routing and its cost guards off or back on for this session |
| `/frugal:models` | agent defaults | Per-project model overrides, e.g. `/frugal:models scout=sonnet` |
| `.claude/routing-overrides.md` | none | Per-project routing rules; read first, win over the decision table, never over the never-delegate list, the sensitivity gate or the budget |

Not this session? Say so in a prompt: `frugal off` (also `stop frugal`, `disable frugal`, `pause frugal`, `don't use frugal`). The routing policy stops applying and the inline and expensive-tier guards let everything through until you say `frugal on` or the session ends. Nothing to export, no restart. The sensitivity gate and `FRUGAL_BUDGET_USD` stay enforced: they guard data and a spend limit, not routing.

Too aggressive for your taste? `FRUGAL_ALLOW_INLINE=1` in your environment turns the hard guard off while keeping the advisory policy. Want it gone entirely? `/plugin uninstall frugal` — frugal keeps no state outside the metrics file and the `budget-*.json` cursors beside it.

## Configuration

- Defaults are the decision table in `skills/routing/SKILL.md`.
- Per-project overrides: create `.claude/routing-overrides.md` in your project. The skill reads it first and its routing rules win over the decision table. It cannot relax the never-delegate list, the sensitivity gate or the budget.
- Per-project model mapping: `/frugal:models` shows it, `/frugal:models scout=sonnet builder=opus` changes it, `/frugal:models reset` restores defaults. Overrides live in the project, not the plugin, and survive updates.
- No Fable access on your plan? `/frugal:models sage=opus`, or edit `agents/sage.md` frontmatter.
- Multi-provider: see [docs/litellm-recipe.md](docs/litellm-recipe.md).

## Statusline segment (optional)

Run once:

```
/frugal:setup-statusline
```

It adds a `frugal $0.03/$1.20 saved` badge (session/lifetime) to your statusline: it creates a minimal statusline if you have none, or merges the segment into your existing one (with your consent, smallest possible edit). A plugin cannot configure `statusLine` automatically - that field is user-owned - so this one-time command is as close as it gets.

Manual alternative: call `scripts/statusline.py` from your own statusline command, passing the session id from the statusline stdin JSON:

```bash
FRUGAL_TXT=$(python3 "$(ls -dt ~/.claude/plugins/cache/frugal-marketplace/frugal/*/scripts/statusline.py 2>/dev/null | head -1)" \
  ${SESSION_ID:+--session "$SESSION_ID"} 2>/dev/null)
```

It prints nothing when no metrics exist yet, so your statusline stays clean.

## Evaluating routing quality

Deliberately no synthetic eval harness: headless scenario evals proved flaky (other plugins' skills win trigger races, model nondeterminism) while measuring little. Evaluate with real usage instead: work normally for a few days, then run `/frugal:router-stats` and read delegation rate, tier mix and savings per agent. An agent on the "loses money" line is routed too high or given jobs too small; near-zero savings means work is not being delegated.

## Privacy

Metrics are agent names, model ids, token counts and the session's running main-loop spend in dollars — one local jsonl line per worker run, written to `~/.claude/frugal/metrics.jsonl`. No prompt content, no file paths from your projects, no telemetry, nothing leaves your machine. Beside it sit small `budget-<session>.json` files: scan cursors (a byte offset and a running total) so the session transcript is never re-read from the top. Delete the file at any time; the report simply starts over.

## For teams

Rollout is two commands per person (see Install) and no workflow change; routing is automatic. Work normally for a week, then review `/frugal:router-stats` together and tune the decision table or `FRUGAL_INLINE_BUDGET` if the guard fires too often or too rarely.

Be precise about the cost claim when you pitch it internally: in our measurements delegated work costs **~85% less** than the same work on the top-tier model — cents instead of dollars per task. That saving applies to the *delegated* portion of a session, not the whole bill. Design, debugging and review stay on the expensive model on purpose; what frugal removes is paying reasoning rates for grep. Every install measures itself locally, so nobody has to take this README's word for anything.

## Honest trade-offs

- **Advisory unless the guard hook is enabled.** The skill steers routing; only the hook enforces it.
- **Claude Code only.** The router leans on the harness (Agent tool, hooks, parallel delegation). Multi-provider is a documented recipe, not a tested code path.
- **Metrics are limited** to fields hook events and transcripts expose. Escalations are not counted: nothing in a hook event marks a re-dispatch as one. Main-loop spend is as of each session's last worker run, so spend after it is not counted.

## Extending

Adding a model tier is one agent file plus one table row; see [docs/extending.md](docs/extending.md).

## Releases

Releases are automated with [release-please](https://github.com/googleapis/release-please). Merges to `main` accumulate into a release PR that bumps `.claude-plugin/plugin.json` and regenerates the changelog from conventional-commit history; merging that PR tags the version and publishes a GitHub Release. Contributors never touch the version by hand, and PR titles must be valid conventional commits (a `pr-title` CI check enforces it). See [CONTRIBUTING.md](CONTRIBUTING.md).

## Licence

MIT.
