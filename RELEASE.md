# Release Process

The release version is `1.1.0`. Updating the version and pushing or merging
Git branches does not publish packages or create release tags. External
publication requires the checks and explicit approval below.

1. Update `src/dashscope_agenticx/_version.py`; all metadata consumes this
   value.
2. Run the full Python/OS CI matrix and App Catalog validation.
3. Run `scripts/release_check.py` for version, wheel, `dashscope_agenticx`
   imports, the `agenticx` CLI, bundled Apps, and the `dashscope-agenticx`
   protocol/package identity.
4. Generate the SBOM and run dependency/security scans.
5. Confirm the source commit, vendored commit metadata, proposed tag, wheel
   metadata, and `agenticx --version` agree.
6. Only when external publication is explicitly approved, tag `v<version>` and
   publish the `dashscope-agenticx` wheel/sdist plus checksums and SBOM. The
   `dashscope-agenticx-platform` wheel/sdist is published by the same tag, only
   after the Runtime upload succeeds, because it requires
   `dashscope-agenticx>=1.1,<2`.
7. Archive the migration guide and final benchmark/eval reports for `1.1.0`.

Main-branch pushes and pull requests run unit tests and pre-commit checks.
Before pushing a release tag, confirm the tagged source passed those checks.
The tag workflow builds the Python distributions for both packages and the
platform binaries, smoke tests the binaries, and uploads assets plus SHA-256
checksums to a draft GitHub Release. Use the version's CHANGELOG entry as its
release notes and publish the draft only after reviewing the build results and
assets.

Publication is gated by the `verify` job, not by the draft Release: it checks
the tag against the Core and platform versions, re-verifies every recorded
SHA-256 sum, smoke-installs exactly the wheel pair that will be uploaded, and
records their digests in a receipt. The `pypi` and `pypi-platform` jobs
publish only artifacts whose digests match that receipt.

PyPI publication uses the tag workflow's `pypi` and `pypi-platform` jobs with
trusted publishing (OIDC), so no API token is stored in the repository.
One-time setup: on PyPI, add a trusted publisher for
`dashscope/dashscope-agenticx` with workflow `release.yml` and environment
`pypi`, and a pending publisher for `dashscope-agenticx-platform` with the
same workflow and environment `pypi-platform`; in the GitHub repository,
create the `pypi` and `pypi-platform` environments and require manual approval
so every upload stays an explicitly authorized step. The source distributions
include only public documents; the internal `md/` and `bench/` directories are
pruned.

To publish manually instead, build and verify the exact artifacts first:

```
python -m build
python -m build --outdir dist packages/platform
twine check dist/*
python scripts/release_check.py
twine upload dist/dashscope_agenticx-<version>*
twine upload dist/dashscope_agenticx_platform-<version>*
```
