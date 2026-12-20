---
name: ai-resource-advisor
description: >-
  Recommend which AI tool or execution surface to use for a task, based on
  its capabilities, available models, remaining allowances from CodexBar,
  reset times, and the user's preferences. Use for quota-aware tool choice,
  deciding whether to wait for a reset, or splitting work across AI tools.
---

# AI Resource Advisor

Recommend where to work; leave tool selection and execution to the user. Do not start a different agent or transfer the task automatically.

## Read quotas when relevant

If the user asks about allowances, or availability could materially change the recommendation, run `python3 scripts/get_usage.py` once from this skill's directory. It reads local snapshots published by CodexBar's `usage_updated` hook without network access. The optional `--source http` mode queries CodexBar on loopback; use it only if the user has selected that mode and the environment permits it. Do not repeatedly retry a blocked network request, change permissions, or fetch credentials. If data is inaccessible, continue with a qualified recommendation.

Interpret `source`, `updatedAt`, and each window's `status`. `available` and `exhausted` describe a usable recent observation, not a guarantee of current availability. `missing`, `unavailable`, `stale`, and `unverified` mean unknown, not zero. Data older than 15 minutes, or a window whose reset has passed, is stale. State when the data was observed; do not report stale figures as current. A hook supplies the primary and secondary windows only; absence of other windows or balances does not imply depletion.

- **Codex** (`codex`): `fiveHour` and `weekly` constrain the included quota; `extraCredits` is a separate balance. ChatGPT and Codex are distinct execution surfaces which may share allowances for particular activities. Use Codex quota only for applicable ChatGPT activities; not all ChatGPT usage is metered identically.
- **Grok Build** (`cursor`): `total`, `cursor`, `thirdParty`, and `grokBot` describe different, potentially overlapping limits. Consider only those relevant to the selected model or feature.
- **Warp** (`warp`): `monthlyCredits` and `additionalCredits` are distinct credit pools. Consider the applicable balance(s), without assuming they are interchangeable.

## Make the recommendation

1. Identify the work, required tooling and access, and model suitability. Consider ChatGPT for analysis, conversation and artifact preparation; Codex for repository changes, testing and review; Grok Build for coding workflows where its available tools and models fit; Warp for terminal-centered work. These are starting points, not fixed rankings. Use the actual capabilities and account entitlements if known, and make the choice conditional if a decisive capability is uncertain. Other tools can be considered, but their allowances are unknown unless independently supplied.
2. Balance expected effort, complexity, risk, verification, relevant quota headroom, time until reset, and the user's preferences (including reserves for other work). Percentages across providers are not directly comparable in absolute capacity; overlapping limits must not be added. Do not infer cost or tokens from allowance percentages.
3. Prefer continuing with existing context if suitable. Split planning, implementation, testing or review between tools only if the benefits justify the transfer and verification overhead.

State the first choice and decisive reasons. Mention only the relevant observed allowances or resets and identify uncertainties that could change the decision. Give an alternative or a wait-for-reset condition when useful. Answer in the user's language.
