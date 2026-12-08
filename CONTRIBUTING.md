# Contributing

Open an issue describing the problem, affected claim IDs, and intended validation.
Claim an unassigned issue with an assignee and a coordination comment naming the
branch and scope; check existing claims before starting. Submit focused PRs using
the template. Review follows [GOVERNANCE.md](GOVERNANCE.md).

Submit original code and engineering documentation under the applicable
[path license](LICENSE-MAP.md), normally Apache-2.0. Identify all copied, adapted,
generated, dataset, and model materials, with sources, terms, notices, and changes.
Do not submit private manuscript content or restricted inputs. Confirm that you
have authority to contribute, including relevant employer/institutional permission.
Do not assume a GitHub account or project membership establishes ownership.

## Developer Certificate of Origin 1.1

Read the verbatim [DCO](DCO) before certifying your contribution. Add a sign-off
using your own name and an email address you may publish:

```sh
git config user.name 'Your Name'
git config user.email 'your-public-email@example.org'
git commit -s
```

A GitHub-provided noreply address is acceptable. Contribution history, names,
emails, and sign-offs are public, maintained indefinitely, and may be redistributed.
Never add another person's certification without their authorization.

A `Signed-off-by: Name <email>` trailer certifies the DCO; it is not copyright
assignment, a cryptographic signature (`git commit -S` is separate), or automatic
legal verification. CI requires a matching trailer for each commit author and
each `Co-authored-by` identity. Do not sign off another author's work for them.

For an unpublished latest commit, read the DCO then use:

```sh
git commit --amend --no-edit --signoff
```

For earlier commits on your own PR branch, coordinate with collaborators, use
`git rebase -i <base>` and amend each affected commit, then push with
`git push --force-with-lease`. History rewriting changes commit IDs and signatures.
Ask maintainers for help when rewriting shared history is inappropriate. The
initial upstream commit predates this policy; the check covers new PR commits.

### Merge commits and "Update branch"

The `dco` check covers every commit between the PR base and head, including
merge commits, with one exception: a two-parent merge whose tree is exactly the
clean automatic merge of its parents (what `git merge-tree` produces with no
conflicts) carries no content of its own and needs no `Signed-off-by` trailer.
GitHub's web **Update branch** button produces such a merge when the branch has
no conflicts, so it no longer fails `dco`. Every commit such a merge brings in
is still checked.

A merge that resolves conflicts (including in GitHub's web editor) or changes
anything beyond the automatic result is authored content and must be signed
off. Resolve conflicts locally:

```sh
git fetch origin main
git merge --signoff origin/main
```

or rebase your own commits with `git rebase --signoff origin/main`.

If an unsigned merge with its own content is already on your branch, replace it
with a local signed-off merge or rebase and push with `git push --force-with-lease`.
Only the author of a commit may add its sign-off; nobody repairs another
person's commit by signing for them.

Bot commits get no exemption. Dependabot signs off as
`dependabot[bot] <support@github.com>` while authoring as
`49699333+dependabot[bot]@users.noreply.github.com`, so its PRs fail `dco`.
Accepting that exact identity pair would be a maintainer policy decision
(OS-19, #207), not a technical finding; until one is recorded, a maintainer
re-creates an accepted bot change as their own signed-off commit (see
[docs/DEPENDENCY-UPDATES.md](docs/DEPENDENCY-UPDATES.md)).

PRs must link validation commands and actual artifacts, failures and untested
conditions, affected specifications/claims, and license/provenance impact. Adding
assets requires manifest and terms review before benchmark use. Credit follows
[docs/CREDIT.md](docs/CREDIT.md). A future CLA needs a separate documented project
need and reviewed agreement; no CLA or rights transfer is introduced here.
