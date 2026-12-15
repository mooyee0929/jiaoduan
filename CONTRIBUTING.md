# Contributing

This page is how work moves from an idea to a release. Report security problems privately instead, as [SECURITY.md](SECURITY.md) explains.

## Set up

```bash
uv sync --extra dev --extra pdf          # add --extra mac on macOS
cd macos/JiaoduanMenu && swift build     # only if you change the menu bar app
```

## Branches

| Branch | Lives | Purpose |
| --- | --- | --- |
| `main` | always | The next release. It must pass CI at every commit, so a release can be tagged from it at any time. |
| `feat/…`, `fix/…`, `refactor/…`, `docs/…`, `chore/…` | until merged | One piece of work each, branched from `main` and merged back by pull request. |
| `release/X.Y` | while X.Y gets fixes | Patch releases of a published minor version, cut from its `vX.Y.0` tag. |

Nobody pushes to `main` or `release/*` directly; every change arrives through a pull request with green CI.

## Make a change

1. Branch from an up-to-date `main`: `git switch main && git pull && git switch -c fix/short-name`.
2. Commit in small steps. Write messages in the imperative mood ("Keep Chrome's profile inside JIAODUAN_HOME"), with no `feat:`-style prefix, and say why in the body when it is not obvious.
3. Run the checks below, push, and open a pull request against `main`. Say what changed and how you tested it, and add a line to `CHANGELOG.md` under `[Unreleased]` when users would notice.
4. Merge when CI is green. The branch is deleted after the merge.

A pull request may target another open pull request's branch when it builds on it. Merge the lower one first; GitHub then moves the upper one onto `main`.

## Checks

CI runs these on every pull request, on Linux (Python 3.11 to 3.13) and macOS. Run them before you push:

```bash
uv run ruff check src tests bench
uv run mypy                          # also: uv run mypy --platform linux
uv run pytest                        # unit tests, no browser
uv run pytest -m chrome              # headless Chrome end-to-end
uv run pytest -m mac                 # macOS Accessibility; needs the permission
./macos/scripts/build_app.sh --no-open
```

## Where code goes

`src/jiaoduan` is split into layer packages, and a package imports only from layers below it. [docs/architecture.md](docs/architecture.md) lists the layers and what belongs in each. `tests/test_layers.py` fails when an import points upward; a new package needs a layer there. New functions come with tests, and code is fully typed (mypy runs in strict mode).

## Release

Releases are tagged; the [release workflow](.github/workflows/release.yml) does the rest. It checks that the tag matches the version in `pyproject.toml` and sits on `main` or a `release/*` branch, publishes to PyPI, and attaches the wheel, the sdist and a universal build of the menu bar app to a GitHub release.

### A minor release (X.Y.0)

1. On a branch, set `version` in `pyproject.toml`, and in `CHANGELOG.md` turn `[Unreleased]` into `[X.Y.0] - YYYY-MM-DD` with a fresh `[Unreleased]` above it. Merge it into `main`.
2. Tag the merge commit and push the tag:

   ```bash
   git switch main && git pull
   git tag -a vX.Y.0 -m "jiaoduan X.Y.0" && git push origin vX.Y.0
   ```

3. Cut the release branch from the tag, for later fixes: `git switch -c release/X.Y vX.Y.0 && git push -u origin release/X.Y`.

### A patch release (X.Y.Z)

1. Fix the bug on `main` first, by a normal pull request.
2. Bring the fix to the release branch: branch from `release/X.Y`, run `git cherry-pick -x <commit>`, bump the version and the changelog, and open a pull request against `release/X.Y`. If the code no longer exists on `main`, fix it on the release branch directly and say so in the pull request.
3. After the merge, tag the release branch: `git tag -a vX.Y.Z -m "jiaoduan X.Y.Z" origin/release/X.Y && git push origin vX.Y.Z`.
4. Copy the changelog entry for X.Y.Z onto `main` as well.

Only the newest minor version gets patch releases while jiaoduan is at 0.x.
