# Security

## Reporting a vulnerability

Please report vulnerabilities in qn85ctl itself privately, through GitHub's
**Security → Report a vulnerability** on this repository, not in a public
issue. Examples:

- a way to make qn85ctl run commands outside its allowlist
- a way to make the monitor receiver accept unauthenticated data
- a way to make it leak the DUID or other identifiers

Vulnerabilities in **Samsung TV firmware** should go to Samsung's own security
program, not here. This project doesn't accept or host exploit code.

## Design summary

See [docs/safety-model.md](docs/safety-model.md). In short: an allowlisted
argv-only SDB client, read-only by default, a typed-confirmation gate for
anything destructive, identifier redaction, and a token-authenticated receiver
that listens only on the local network.
