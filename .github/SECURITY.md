# Security Policy

## Supported versions

Security fixes are provided for the latest published release of Bus Bot.
Older releases are not supported.

| Version         | Supported |
| --------------- | --------- |
| Latest release  | Yes       |
| Older releases  | No        |

## Reporting a vulnerability

Please report security vulnerabilities privately through GitHub's private
vulnerability reporting:

1. Open the repository's **Security** tab and select **Report a vulnerability**.
2. Include the affected version, commit, or deployment configuration, a
   description of the issue and its potential impact, reproduction steps or a
   proof of concept, and any suggested mitigation or fix.
3. Do not open a public issue, discussion, or pull request for a security
   vulnerability.

Do not include real secrets, such as Telegram bot tokens, Telegram session
strings, Atlasbus credentials, or MongoDB connection strings, or other people's
personal data in your report. Redact them before submitting.

## Scope

In scope:

- the Bus Bot application in `src/bus_bot`;
- repository automation in `.github/workflows` and `.github/dependabot.yml`;
- configuration and deployment files in this repository.

Out of scope:

- vulnerabilities in Telegram, Atlasbus, route.by, MongoDB, or other third-party
  services — report them to the relevant provider;
- social engineering and attacks that require access to the deployment host or
  maintainer accounts.

## Disclosure

Please allow reasonable time to investigate and release a fix before publicly
disclosing the vulnerability. The maintainer will coordinate disclosure with
you through the private report. No bug bounty is offered.
