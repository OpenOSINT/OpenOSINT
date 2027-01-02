# Releasing

1. **Bump the version** (the docs-consistency test fails if these drift):
   - `pyproject.toml` (`[project] version`)
   - `.claude-plugin/plugin.json` (`version`) and the `openosint==X.Y.Z` pin in `skills/*/SKILL.md`, `skills/osint/references/*.md` and `.mcp.json`; `tests/test_agent_skill.py` fails if either differs from `pyproject.toml`
   - `.mcp/server.json` (`version` and `packages[0].version`)
   - `CONTRIBUTING.md` (the `openosint==X.Y.Z` pin in the permissions example; no test checks it)
   - `README.md` images: nothing to bump. They already use absolute `https://raw.githubusercontent.com/OpenOSINT/OpenOSINT/main/...` URLs, because PyPI cannot resolve relative paths; keep it that way for new images.
1a. **Rebuild the site**: `python scripts/build_site.py`. The docs pages show the version from `pyproject.toml`, so `scripts/check_site.py` (and CI) fails until you do. Refresh `stars` in `site/data/site.yaml` if you want the home page count current.
   - Changed `docs/favicon.svg`? Run `python scripts/render_favicons.py` (needs Pillow and Chrome) to regenerate the ICO and PNG icons.
1b. **Railway template pin**: change the image tag in `docs/deploy/railway.md` to `X.Y.Z` (`tests/test_railway_template.py` fails until you do). The template itself is updated in step 7.
2. **CHANGELOG.md**: rename `[Unreleased]` to `[X.Y.Z] — YYYY-MM-DD` and open a fresh `[Unreleased]`.
3. **Refresh the lock**: `uv lock`, commit it. CI runs `uv lock --check`, so a stale lock fails it.
4. **Check locally**: `pytest tests -q` and `ruff check openosint tests --extend-ignore I001`. Merge to `main` once CI is green.
5. **Tag**: `git tag vX.Y.Z && git push origin vX.Y.Z`. The tag starts two publishing workflows, and both check it against `pyproject.toml`:
   - **Release** (`release.yml`): publishes to PyPI, creates the GitHub Release, then publishes to the MCP Registry.
   - **Docker image** (`docker-image.yml`): runs the tests, then pushes `ghcr.io/openosint/openosint` as `X.Y.Z`, `X.Y` and `latest`.
6. **Check the publications**:
   - PyPI: `pip index versions openosint` lists X.Y.Z, then `uvx openosint@X.Y.Z web` starts from a clean directory.
   - GitHub Release: `gh release view vX.Y.Z` lists the wheel and the sdist.
   - MCP Registry: `https://registry.modelcontextprotocol.io/v0/servers?search=io.github.OpenOSINT/openosint&version=latest` shows X.Y.Z.
   - Docker: `docker manifest inspect ghcr.io/openosint/openosint:X.Y.Z` finds the image.
7. **Railway template**: once the Docker image workflow of the tag is green, set the image in the Railway dashboard to `ghcr.io/openosint/openosint:X.Y.Z` and deploy it once. Nothing does this for you: until then every one-click deploy installs the previous version. Values and checks: [docs/deploy/railway.md](docs/deploy/railway.md).
