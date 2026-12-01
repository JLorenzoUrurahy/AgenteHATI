# Vendored source: Hermes Agent

This repository contains a **vendored (detached) copy** of Nous Research's
Hermes Agent. It was copied in wholesale, without upstream git history, so it
can be modified and rebranded freely.

| | |
|---|---|
| Upstream | <https://github.com/NousResearch/hermes-agent> |
| Upstream commit | `1823b3d2bb6c6322fa804cd3df6f58a0fe141cd4` |
| Upstream branch | `main` |
| Upstream commit date | 2026-12-01 |
| Vendored on | 2026-12-01 |
| Files | 28,295 (byte-identical to upstream at that commit) |
| License | MIT — see [`LICENSE`](LICENSE), © 2025 Nous Research |

## Re-syncing with upstream

There is no shared git history with upstream, so `git merge` will not work.
To pull in later upstream changes, diff against a fresh clone and apply
selectively:

```bash
git clone --depth 1 https://github.com/NousResearch/hermes-agent.git /tmp/hermes-upstream
```

```bash
diff -ru --exclude=.git /tmp/hermes-upstream /path/to/this/repo | less
```

Alternatively, generate a patch between two upstream commits and apply it here:

```bash
git -C /tmp/hermes-upstream diff 1823b3d2bb6c6322fa804cd3df6f58a0fe141cd4 HEAD > upstream.patch
```

```bash
git apply --3way upstream.patch
```

## Notes

- **GitHub Actions:** 49 upstream workflows came along in `.github/workflows/`.
  Those triggered by `push` are scoped to `main` and `wine2e*` branches; 14 run
  on `pull_request`. They expect upstream's secrets and runners, so they will
  likely fail here. Prune or disable the ones you do not need.
- **Force-added files:** six paths are tracked here despite matching patterns in
  upstream's `.gitignore`, mirroring upstream's own index exactly.
