# Whiteboard sandbox image

Toolchain for [r-baggioII/whiteabord](https://github.com/r-baggioII/whiteabord): Node, Chromium and
Playwright (from the official Playwright image), git and ripgrep. It has no code and no secrets: the
runner mounts the workspace at `/work/repo` and links `node_modules` to `/opt/sfai/deps/node_modules`,
so tests run with `--network none`.

```bash
make sandbox-image
```

Keep `package.json` here in step with the target repo's test dependencies.
