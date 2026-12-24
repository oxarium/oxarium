# Contributing

Thank you for helping. This repository takes the questions, bug reports and ideas for all of Oxarium. The code lives in the
repositories that the [README](README.md#repositories) lists; each of them says how to build and test it.

## Reporting a bug

[Open an issue](https://github.com/oxarium/oxarium/issues/new/choose) and tell us what you did, what happened and what you expected.
The output of `sh install.sh status` and the lines around the error help most. Remove passwords, tokens and your users' data first.

Security problems do not belong in an issue: see [SECURITY.md](SECURITY.md).

## Changing something

- For anything larger than a small fix, open an issue first, so that we agree on the way before you spend an evening on it.
- One topic per pull request, with tests for what it changes.
- Run the checks from the repository's README before you push.
- **Nothing gets slower.** A change to a router or to a busy path of the control plane is measured against the version before it, with 10, 60 and
  600 clients. If you are not sure whether yours needs that, say so in the pull request and we run it.
- **Security comes before memory, and speed does too.** A change that saves memory by weakening a check or by slowing an answer is not merged.

## Licence of your contribution

Each repository names its licence in `LICENSE`. By contributing you agree that your contribution is under the same licence
("inbound = outbound").

## Sign your commits (DCO)

Every commit must carry a `Signed-off-by` line. It certifies the [Developer Certificate of Origin 1.1](https://developercertificate.org/):
that you wrote the change, or otherwise have the right to submit it under the repository's licence.

```sh
git commit -s -m "Describe the change"
```

This adds `Signed-off-by: Your Name <you@example.com>`; use your real name and an address you can be reached at. Commits without it cannot be
merged. To sign off commits you already made: `git rebase --signoff main`.
