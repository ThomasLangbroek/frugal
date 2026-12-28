# Security policy

## Supported versions

Only the latest release receives security fixes. Update the plugin before reporting.

## Reporting a vulnerability

Report privately through GitHub: [open a security advisory](https://github.com/ThomasLangbroek/frugal/security/advisories/new).

Do not open a public issue or pull request for a suspected vulnerability.

Include:

- the frugal version and your Claude Code version;
- what you did, what happened, and what you expected;
- the smallest configuration or prompt that reproduces it.

Remove secrets, tokens and personal data from anything you attach.

This is a single-maintainer project, so replies are best effort. A confirmed report is fixed in a new release and credited in the advisory unless you ask otherwise.

## Scope

In scope: the hooks in `hooks/`, the scripts in `scripts/`, and the agent and skill definitions this plugin ships, including any way to make them run unintended commands or send data to a worker that the sensitivity gate should have kept in the main loop.

Out of scope: vulnerabilities in Claude Code itself or in the models. Report those to Anthropic.
