---
name: guaca-release
description: Build, version, sign, notarize, and upload Guaca macOS releases, or refresh an existing GitHub draft from main. Use for Guaca release work, not ordinary local app installation.
---

# Guaca releases

Read [the release procedure](../../../docs/RELEASING.md) in the Guaca checkout.
It is the source of truth for commands, version files, verification, and retries.
Locate the checkout through the current workspace and its `origin`; do not rely
on a past worktree path. If this skill is installed through a symlink, resolve it
before following the relative documentation link.

## Decide what is being released

- Fetch `origin` and inspect the release and its tag before selecting a source.
  Compare its recorded commit with `origin/main` for an update request.
- Refreshing a draft keeps its unpublished version. A new release updates the
  package, Tauri, and Cargo versions together, including Cargo's lockfile entry.
  Merge that change before building from `main`.
- A live release is no longer a draft candidate. Use a new version for subsequent
  builds unless the operator explicitly requests repair of the published release.
- Carry forward the operator's authorization: a draft request stays a draft;
  publishing requires authorization to publish. Do not ask again for actions
  already authorized in the current task.

## Build and verify

Prefer the `release macOS` workflow on `main` (see *Release with GitHub Actions*
in the release procedure): it builds, signs, notarizes, staples, verifies and
uploads the draft, and never publishes. Follow the steps below by hand only for
a local build or a repair, and still do the second-Mac check before publishing.

Use a clean detached worktree at the recorded full SHA. Run `scripts/ci.sh` and
relevant live checks for changed integrations; record real results. Build the
universal app (`--bundles app` only, since Tauri's disk image step drives
Finder) with locked dependencies, not `scripts/install.sh`, which installs and
may re-sign the operator's local app.

The local signing identity is `Developer ID Application: Robert Welch (LN79XLHFLT)`.
Verify it is still valid using `security find-identity -v -p codesigning`.
The notarization Keychain profile is `guaca-notary`. Reuse it; never read or export
its password or private key. These names are public metadata, not credentials.
If a system prompt appears, distinguish a Mac login Keychain unlock from Apple's
app-specific password setup rather than asking for a password in chat.

The desktop also needs its matching backend image. Verify anonymous multi-platform
pulls and pin `GUACA_BACKEND_IMAGE` to its digest for distribution. A signed app
with an unavailable image cannot complete local setup. A draft can document that
unresolved condition; signing is not evidence that Docker or remote-host flows work.

A ticket stapled to the app after it was packaged never reaches the packaged
copy, so the order is fixed. Notarize the app first as a zip, retain each
submission ID, and require acceptance. A pending submission is not a reason to
upload again. The release procedure includes the bounded retry for an upload
crash. Staple and validate the app, then package that stapled app into the
release DMG with `scripts/package-dmg.py`, which writes the Finder layout itself
and opens no window. Sign, notarize, staple and validate the release DMG.

Then mount the final DMG read-only and run `xcrun stapler validate` on the
`Guaca.app` inside it. It must print "The validate action worked!" and exit 0;
exit 65, "does not have a ticket stapled to it", means the DMG was packaged too
early. This check is required. A stapled app in the build directory is a
different copy, and Gatekeeper accepts an unstapled app through its online
lookup, so neither stands in for it. The second-Mac download check repeats it,
and also opens the downloaded image in Finder: the window must be the arranged
660 by 400 one with Guaca left of Applications.
Create the checksum after stapling. Keep artifacts and receipts in
`~/guaca-releases/v<version>-<short sha>/`, outside the build worktree, so
removing the worktree does not delete them.

## Upload and report

Use `gh` for the current GitHub origin. Re-read release state before mutating it.
Check existing tags resolve to the built SHA; `--target` does not retarget a tag.
Preserve previous draft assets before replacement. Upload only the verified DMG,
its checksum and the signed `guaca-release.json` pair, all made from the same
worktree; write notes from a file with the source, changes, backend image,
installation requirements, migration steps, and actual validation results.

Verify the remote state, source, notes, and all four asset digests after upload.
Before any publish, `node scripts/release-manifest.mjs --check <tag>` must pass.
Recheck `main` if the operator requested the latest commit. Report the release
URL, built SHA, absolute artifact directory, publication state, and any material
installation gaps. A rebase or edited release description does not update a binary.
