# CLAUDE.md — choi88andys/skills

Repo language is English: commits, `CHANGELOG.md`, PR bodies, and this file.

## Release procedure

Gitflow. `develop` integrates unreleased work; `main` is what marketplace clients pull.

1. Branch off `develop` → PR → **squash-merge** into `develop`.
2. **`--no-ff`** merge `develop` → `main`, message `Merge branch 'develop' into main for vX.Y.Z release`. Push `main` directly — develop→main takes no PR.
3. Tag the merge commit and push the lightweight release tag, e.g. `git tag immutable--vX.Y.Z <sha>`. The release workflow accepts `<plugin>--vX.Y.Z`. It moves `<plugin>--latest` for the newest version of that plugin and `<plugin>--vX` for the newest version of its major.

**Push channel tags by hand only to roll consumers back.** For example, `git push origin +<sha>:refs/tags/immutable--latest` changes which revision consumers run on their next invocation.

`develop` is never merged back from `main`; it stays at the last feature squash.

Maintain each version in `<plugin>/.claude-plugin/plugin.json` and release notes in `<plugin>/CHANGELOG.md`. For immutable changes, including edits to its catalog entry, read `immutable/CLAUDE.md`.
