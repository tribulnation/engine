# Security policy

## Reporting a vulnerability

Please don't open a public issue for a security problem. Report it privately on GitHub instead:

1. Go to the [Security tab](https://github.com/tribulnation/engine/security) of this repository.
2. Click **Report a vulnerability** and describe the problem: what is affected, how to reproduce it, and what an attacker could do.

Only the maintainers can see the report. We aim to reply within 5 working days, and we'll keep you updated in the same thread until it's fixed. Once a fix is released, we publish an advisory and credit you unless you'd rather stay anonymous.

Examples of what we want to hear about: API keys or secrets leaking into logs, the dashboard or `engine.db`, the dashboard or HTTP API being reachable from outside without the user opting in, a strategy placing, changing or cancelling orders it wasn't asked to, or a task ignoring a stop.

## Supported versions

Fixes go into the latest release of `tribulnation-engine` and `tribulnation-strategies`. Please upgrade before reporting.
