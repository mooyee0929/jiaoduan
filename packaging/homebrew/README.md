# Homebrew Packaging (`homebrew-jiaoduan`)

1. Publish a release tag (`git tag v0.1.0 && git push origin v0.1.0`).
2. Generate PyPI resource stanzas with `homebrew-pypi-poet` and update `url`/`sha256` in `jiaoduan.rb`:

```bash
uv tool run homebrew-pypi-poet jiaoduan > resources.rb
```

3. Push `Formula/jiaoduan.rb` into a `mooyee0929/homebrew-jiaoduan` tap repository so users install via:

```bash
brew tap mooyee0929/jiaoduan
brew install jiaoduan
```

There is no `brew services` entry: the daemon starts on demand when an MCP client first calls a tool, and stops after 30 idle minutes.
