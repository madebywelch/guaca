import assert from "node:assert/strict";
import { execFile, spawnSync } from "node:child_process";
import { createHash, generateKeyPairSync } from "node:crypto";
import { chmodSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { sharedVersion, signature } from "./release-manifest.mjs";
import {
  anonymousFault,
  defaultNotes,
  fetchPeeledTag,
  fetchReleaseState,
  imagePlan,
  indexFault,
  manifestFault,
  missingSecrets,
  notaryResult,
  releaseVersion,
  SECRETS,
  tagFault,
} from "./release-macos.mjs";

const script = fileURLToPath(new URL("./release-macos.mjs", import.meta.url));
const workflow = (name) => readFileSync(new URL(`../.github/workflows/${name}.yml`, import.meta.url), "utf8");
const macos = workflow("release-macos");
const image = workflow("release-image");
const ci = workflow("ci");
const jobOf = (text, name) => {
  const start = text.indexOf(`\n  ${name}:\n`);
  assert.notEqual(start, -1, `no job ${name}`);
  const next = text.slice(start + 1).search(/\n  [a-z][\w-]*:\n/);
  return next === -1 ? text.slice(start) : text.slice(start, start + 1 + next);
};
const preflight = jobOf(macos, "preflight");
const images = jobOf(macos, "images");
const mac = jobOf(macos, "macos");
const stepsOf = (job) => job.slice(job.indexOf("\n    steps:\n")).split(/\n      - /).slice(1);
const stepNamed = (job, name) => {
  const found = stepsOf(job).filter((step) => step.startsWith(`name: ${name}\n`));
  assert.equal(found.length, 1, `one step named ${name}`);
  return found[0];
};
const runOf = (step) => step.match(/run: \|\n((?: {10}.*\n?|\n)+)/)?.[1] ?? step.match(/run: (.+)/)?.[1];
const digest = (hex) => `sha256:${hex.repeat(64)}`;
const backend = `ghcr.io/madebywelch/guaca/guacad@${digest("a")}`;
const browser = `ghcr.io/madebywelch/guaca/browser@${digest("b")}`;
const sha = "c".repeat(40);

function fakeBin(t, scripts) {
  const directory = mkdtempSync(join(tmpdir(), "guaca-release-macos-"));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const bin = join(directory, "bin");
  mkdirSync(bin);
  for (const [name, body] of Object.entries(scripts)) {
    writeFileSync(join(bin, name), `#!/usr/bin/env bash\n${body}`);
    chmodSync(join(bin, name), 0o755);
  }
  return { directory, path: `${bin}:${process.env.PATH}` };
}

function cli(args, env) {
  return spawnSync(process.execPath, [script, ...args], { encoding: "utf8", env: { PATH: process.env.PATH, ...env } });
}

test("the version must be stable and the one every manifest carries", () => {
  assert.throws(() => releaseVersion("1.2.3-rc.1", "1.2.3"), /stable X\.Y\.Z/);
  assert.throws(() => releaseVersion("v1.2.3", "1.2.3"), /stable X\.Y\.Z/);
  assert.throws(() => releaseVersion("", "1.2.3"), /stable X\.Y\.Z/);
  assert.throws(() => releaseVersion("1.2.4", "1.2.3"), /not the 1\.2\.3/);
  assert.equal(releaseVersion("1.2.3", "1.2.3"), "1.2.3");
});

test("images are both built, or both given pinned by digest", () => {
  assert.throws(() => imagePlan(backend, ""), /both backend_image and browser_image/);
  assert.throws(() => imagePlan("", browser), /both backend_image and browser_image/);
  assert.throws(() => imagePlan("ghcr.io/madebywelch/guaca/guacad:0.6.0", browser), /immutable @sha256: digest/);
  assert.throws(() => imagePlan(backend.replace("a", "A"), browser), /immutable @sha256: digest/);
  assert.throws(() => imagePlan(browser, backend), /immutable @sha256: digest/);
  assert.throws(() => imagePlan(`ghcr.io/someone/guaca/guacad@${digest("a")}`, browser), /immutable @sha256: digest/);
  assert.throws(() => imagePlan(`${backend}x`, browser), /immutable @sha256: digest/);
  assert.deepEqual(imagePlan("", " "), { build_images: "true", backend_image: "", browser_image: "" });
  assert.deepEqual(imagePlan(backend, browser), { build_images: "false", backend_image: backend, browser_image: browser });
});

test("the secrets check names each missing secret and never its value", () => {
  const all = Object.fromEntries(SECRETS.map((name) => [name, `value-of-${name}`]));
  assert.deepEqual(missingSecrets(all), []);
  assert.deepEqual(missingSecrets({ ...all, APPLE_ID: "", GUACA_RELEASE_SIGNING_KEY: undefined }), ["APPLE_ID", "GUACA_RELEASE_SIGNING_KEY"]);
  const run = cli(["secrets"], { ...all, APPLE_APP_SPECIFIC_PASSWORD: "" });
  assert.equal(run.status, 1);
  assert.match(run.stderr, /missing APPLE_APP_SPECIFIC_PASSWORD\./);
  assert.doesNotMatch(run.stderr, /value-of-/);
  assert.equal(cli(["secrets"], all).status, 0);
});

const repo = "madebywelch/guaca";
const apiUrl = "https://github.example/api/v3";
const token = "test-token";
const apiTag = "release/v1.2.3";
const releaseRef = "/releases/tags/release%2Fv1.2.3";
const releasePage = (page) => `/releases?per_page=100&page=${page}`;
const tagRef = "/git/ref/tags/release%2Fv1.2.3";
const tagObject = (type, sha) => ({ object: { type, sha } });
const annotated = "e".repeat(40);
const published = /already published\. Prepare a new version instead of replacing a live release\./;

function fetchReplies(...replies) {
  return async (url, { method, headers }) => {
    assert.ok(replies.length, `unexpected request: ${url}`);
    const [path, status, body = {}] = replies.shift();
    assert.equal(url, `${apiUrl}/repos/${repo}${path}`);
    assert.equal(method, "GET");
    assert.deepEqual(headers, {
      Authorization: `Bearer ${token}`,
      Accept: "application/vnd.github+json",
      "X-GitHub-Api-Version": "2022-11-28",
      "User-Agent": "guaca-release-macos",
    });
    return Response.json(body, { status });
  };
}

const releaseLookup = (...replies) => fetchReleaseState(repo, apiTag, token, apiUrl, fetchReplies(...replies));
const tagLookup = (...replies) => fetchPeeledTag(repo, apiTag, token, apiUrl, fetchReplies(...replies));

test("a published release is never replaced, and an unreadable one is not taken as absent", async () => {
  await assert.rejects(releaseLookup([releaseRef, 200]), published);
  await assert.rejects(releaseLookup([releaseRef, 401]), /HTTP 401/);
  await assert.rejects(releaseLookup([releaseRef, 404], [releasePage(1), 503]), /HTTP 503/);
  await assert.rejects(releaseLookup([releaseRef, 404], [releasePage(1), 200, [{ tag_name: apiTag, draft: false }]]), published);
  await assert.rejects(releaseLookup([releaseRef, 404], [releasePage(1), 200, [{ tag_name: apiTag }]]), /no draft state/);
});

test("only a completed search of the releases distinguishes a draft from absence", async () => {
  const other = { tag_name: "another-tag", draft: false };
  const draft = { tag_name: apiTag, draft: true };
  const full = Array(100).fill(other);
  assert.equal(await releaseLookup([releaseRef, 404], [releasePage(1), 200, [other]]), "absent");
  assert.equal(await releaseLookup([releaseRef, 404], [releasePage(1), 200, [draft]]), "draft");
  assert.equal(await releaseLookup([releaseRef, 404], [releasePage(1), 200, full], [releasePage(2), 200, [draft]]), "draft");
  const pages = Array.from({ length: 100 }, (_, i) => [releasePage(i + 1), 200, full]);
  await assert.rejects(releaseLookup([releaseRef, 404], ...pages), /pagination limit exceeded/);
});

test("only a missing ref is an absent tag; failed or invalid peeling stops the release", async () => {
  assert.equal(await tagLookup([tagRef, 404]), null);
  await assert.rejects(tagLookup([tagRef, 500]), /HTTP 500/);
  await assert.rejects(tagLookup([tagRef, 200]), /no object for the tag/);
  await assert.rejects(tagLookup([tagRef, 200, tagObject("tree", sha)]), /does not resolve to a commit/);
  const annotation = [tagRef, 200, tagObject("tag", annotated)];
  await assert.rejects(tagLookup(annotation, [`/git/tags/${annotated}`, 404]), /HTTP 404/);
  const loop = [`/git/tags/${annotated}`, 200, tagObject("tag", annotated)];
  await assert.rejects(tagLookup(annotation, ...Array(8).fill(loop)), /does not resolve to a commit/);
});

test("a lightweight or annotated tag peels to the commit being built", async () => {
  const nested = "f".repeat(40);
  const commit = tagObject("commit", sha);
  assert.equal(await tagLookup([tagRef, 200, commit]), sha);
  assert.equal(await tagLookup(
    [tagRef, 200, tagObject("tag", annotated)],
    [`/git/tags/${annotated}`, 200, tagObject("tag", nested)],
    [`/git/tags/${nested}`, 200, commit],
  ), sha);
  assert.match(tagFault("v1.2.3", "d".repeat(40), sha), /already points at d{40}, not c{40}/);
  assert.equal(tagFault("v1.2.3", sha, sha), null);
  assert.equal(tagFault("v1.2.3", null, sha), null);
});

const execute = promisify(execFile);

async function githubCli(args, replies, env = {}) {
  const server = createServer((req, res) => {
    if (req.headers.authorization !== `Bearer ${env.GH_TOKEN || token}`) {
      res.writeHead(401).end();
      return;
    }
    const [status, body = {}] = replies[req.url.replace(`/repos/${repo}/`, "/")] ?? [500];
    res.writeHead(status).end(JSON.stringify(body));
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  try {
    const run = await execute(process.execPath, [script, ...args], {
      env: { PATH: "", GITHUB_API_URL: `http://127.0.0.1:${server.address().port}`, GITHUB_REPOSITORY: repo, GITHUB_TOKEN: token, ...env },
    });
    return { ...run, status: 0 };
  } catch (error) {
    return { stdout: error.stdout, stderr: error.stderr, status: error.code };
  } finally {
    server.close();
  }
}

function runPreflight({ release, tag = null, version = sharedVersion(), backendImage = "", browserImage = "", ref = "commit" }) {
  const name = `v${version}`;
  return githubCli(["preflight"], {
    [`/releases/tags/${name}`]: [release === false ? 200 : 404],
    [releasePage(1)]: [200, release === null ? [] : [{ tag_name: name, draft: release }]],
    [`/git/ref/tags/${name}`]: tag === null ? [404] : [200, tagObject(ref, ref === "tag" ? annotated : tag)],
    [`/git/tags/${annotated}`]: [200, tagObject("commit", tag)],
  }, { VERSION: version, BACKEND_IMAGE: backendImage, BROWSER_IMAGE: browserImage, GITHUB_SHA: sha, GH_TOKEN: "preflight-token" });
}

test("preflight stops before building anything for a live release, a moved tag or a bad input", async () => {
  const live = await runPreflight({ release: false });
  assert.equal(live.status, 1);
  assert.match(live.stderr, published);
  for (const ref of ["commit", "tag"]) {
    const moved = await runPreflight({ release: null, tag: "d".repeat(40), ref });
    assert.equal(moved.status, 1);
    assert.match(moved.stderr, /already points at/);
  }
  assert.equal((await runPreflight({ release: null, version: "99.0.0" })).status, 1);
  assert.equal((await runPreflight({ release: null, backendImage: backend })).status, 1);
});

test("preflight writes the plan without gh for a new release or a draft whose tag is this commit", async () => {
  const version = sharedVersion();
  const fresh = await runPreflight({ release: null });
  assert.equal(fresh.status, 0, fresh.stderr);
  assert.equal(fresh.stdout, `build_images=true\nbackend_image=\nbrowser_image=\nversion=${version}\ntag=v${version}\n`);
  const draft = await runPreflight({ release: true, tag: sha, ref: "tag", backendImage: backend, browserImage: browser });
  assert.equal(draft.status, 0, draft.stderr);
  assert.equal(draft.stdout, `build_images=false\nbackend_image=${backend}\nbrowser_image=${browser}\nversion=${version}\ntag=v${version}\n`);
});

test("the upload step re-reads the release and refuses a published one", async () => {
  const run = await githubCli(["release-state", "v1.2.3"], { "/releases/tags/v1.2.3": [200] });
  assert.equal(run.status, 1);
  assert.match(run.stderr, published);
  assert.equal(run.stdout, "");
});

test("notarytool's answer decides between acceptance, one resubmission, waiting and failure", () => {
  assert.deepEqual(notaryResult({ status: 0, stdout: '{"id":"one","status":"Accepted"}' }).action, "accepted");
  assert.equal(notaryResult({ status: 1, stdout: '{"id":"one","status":"Invalid"}' }).action, "rejected");
  assert.equal(notaryResult({ status: 1, stdout: '{"id":"one","status":"Rejected"}' }).action, "rejected");
  assert.equal(notaryResult({ status: 1, stdout: '{"id":"one","status":"In Progress"}' }).action, "wait");
  assert.equal(notaryResult({ status: null, signal: "SIGBUS", stdout: '{"id":"one"' }).action, "resubmit");
  assert.equal(notaryResult({ status: null, signal: "SIGBUS", stdout: "" }).action, "resubmit");
  assert.equal(notaryResult({ status: 0, stdout: '{"status":"Accepted"}' }).action, "resubmit");
});

function notarize(t, answers) {
  const { directory, path } = fakeBin(t, {
    xcrun: `
echo "$*" >> "$CALLS"
n=$(grep -c . "$CALLS")
answer=$(sed -n "\${n}p" "$ANSWERS")
case "$answer" in
  crash) kill -BUS $$ ;;
  log) echo "the notary log" ;;
  *) echo "$answer"; [[ "$answer" == *Accepted* ]] ;;
esac
`,
  });
  const calls = join(directory, "calls");
  const answersFile = join(directory, "answers");
  writeFileSync(answersFile, `${answers.join("\n")}\n`);
  const out = join(directory, "notary.json");
  const run = cli(["notarize", "Guaca.app.zip", out], {
    PATH: path,
    CALLS: calls,
    ANSWERS: answersFile,
    APPLE_ID: "someone@example.com",
    APPLE_APP_SPECIFIC_PASSWORD: "app-password",
    APPLE_TEAM_ID: "LN79XLHFLT",
  });
  return { run, calls: existsSync(calls) ? readFileSync(calls, "utf8").trim().split("\n") : [], out: existsSync(out) ? JSON.parse(readFileSync(out, "utf8")) : null };
}

test("notarization submits with the team's credentials and saves the accepted answer", (t) => {
  const { run, calls, out } = notarize(t, ['{"id":"one","status":"Accepted"}']);
  assert.equal(run.status, 0, run.stderr);
  assert.deepEqual(calls, ["notarytool submit Guaca.app.zip --apple-id someone@example.com --password app-password --team-id LN79XLHFLT --no-progress --output-format json --wait --timeout 20m"]);
  assert.deepEqual(out, { id: "one", status: "Accepted" });
  assert.doesNotMatch(run.stdout + run.stderr, /app-password/);
});

test("an upload crash is retried once without S3 acceleration, and never again", (t) => {
  const retried = notarize(t, ["crash", '{"id":"two","status":"Accepted"}']);
  assert.equal(retried.run.status, 0, retried.run.stderr);
  assert.equal(retried.calls.length, 2);
  assert.match(retried.calls[1], /^notarytool submit .* --no-s3-acceleration$/);
  const twice = notarize(t, ["crash", "crash", '{"id":"three","status":"Accepted"}']);
  assert.equal(twice.run.status, 1);
  assert.equal(twice.calls.length, 2);
  assert.equal(twice.out, null);
});

test("a confirmed upload is waited on, not resubmitted", (t) => {
  const { run, calls, out } = notarize(t, ['{"id":"four","status":"In Progress"}', '{"id":"four","status":"Accepted"}']);
  assert.equal(run.status, 0, run.stderr);
  assert.match(calls[1], /^notarytool wait four /);
  assert.equal(calls.filter((call) => call.startsWith("notarytool submit")).length, 1);
  assert.equal(out.status, "Accepted");
});

test("a rejected submission prints its log and fails", (t) => {
  const { run, calls, out } = notarize(t, ['{"id":"five","status":"Invalid"}', "log"]);
  assert.equal(run.status, 1);
  assert.match(calls[1], /^notarytool log five /);
  assert.match(run.stdout, /the notary log/);
  assert.match(run.stderr, /not accepted: Invalid \(submission five\)/);
  assert.equal(out.status, "Invalid");
});

test("the manifest must verify and name this version, commit and backend", () => {
  const { privateKey, publicKey } = generateKeyPairSync("ed25519");
  const keys = publicKey.export({ type: "spki", format: "der" }).subarray(-32).toString("base64");
  const bytes = Buffer.from(JSON.stringify({ version: "1.2.3", commit: sha, image: backend }));
  const said = signature(bytes, privateKey);
  const expected = { version: "1.2.3", commit: sha, image: backend };
  assert.match(manifestFault(bytes, said, generateKeyPairSync("ed25519").publicKey.export({ type: "spki", format: "der" }).subarray(-32).toString("base64"), expected), /does not verify/);
  assert.match(manifestFault(bytes, said, keys, { ...expected, version: "1.2.4" }), /names 1\.2\.3/);
  assert.match(manifestFault(bytes, said, keys, { ...expected, image: backend.replace("a", "f") }), /pins/);
  assert.equal(manifestFault(bytes, said, keys, expected), null);
});

function served(platforms) {
  const body = Buffer.from(JSON.stringify({ schemaVersion: 2, mediaType: "application/vnd.oci.image.index.v1+json", manifests: platforms.map((platform) => ({ platform: { os: platform.split("/")[0], architecture: platform.split("/")[1] } })) }));
  return { body, image: `ghcr.io/madebywelch/guaca/guacad@sha256:${createHash("sha256").update(body).digest("hex")}` };
}

test("an image must be a multi-platform index for both architectures, served under its own digest", () => {
  const both = served(["linux/amd64", "linux/arm64", "unknown/unknown"]);
  assert.equal(indexFault(both.image, both.body), null);
  const one = served(["linux/amd64"]);
  assert.match(indexFault(one.image, one.body), /no linux\/arm64 image/);
  assert.match(indexFault(backend, both.body), /digest differs/);
  const single = Buffer.from('{"schemaVersion":2,"config":{}}');
  assert.match(indexFault(`x@sha256:${createHash("sha256").update(single).digest("hex")}`, single), /not a multi-platform index/);
});

test("the GHCR check pulls anonymously and names a private package", async () => {
  const { body, image: pinnedImage } = served(["linux/amd64", "linux/arm64"]);
  const asked = [];
  const registry = (tokenStatus, manifestStatus) => async (url, options = {}) => {
    asked.push([url, options.headers?.Authorization]);
    if (url.startsWith("https://ghcr.io/token")) return { ok: tokenStatus === 200, status: tokenStatus, json: async () => ({ token: "anonymous" }) };
    return { ok: manifestStatus === 200, status: manifestStatus, arrayBuffer: async () => body };
  };
  assert.match(await anonymousFault(pinnedImage, registry(401, 200)), /no anonymous pull token .* Public/);
  assert.match(await anonymousFault(pinnedImage, registry(200, 401)), /anonymous pull .* failed \(HTTP 401\)/);
  asked.length = 0;
  assert.equal(await anonymousFault(pinnedImage, registry(200, 200)), null);
  assert.deepEqual(asked, [
    ["https://ghcr.io/token?scope=repository:madebywelch/guaca/guacad:pull&service=ghcr.io", undefined],
    [`https://ghcr.io/v2/madebywelch/guaca/guacad/manifests/${pinnedImage.split("@")[1]}`, "Bearer anonymous"],
  ]);
});

test("the default notes name the commit and both images", () => {
  const notes = defaultNotes({ version: "1.2.3", commit: sha, backend, browser });
  for (const part of ["Guaca 1.2.3", sha, backend, browser, "Docker"]) assert.ok(notes.includes(part), part);
});

test("the macOS release runs only when dispatched on main, never for a pull request", () => {
  const on = macos.slice(macos.indexOf("\non:\n"), macos.indexOf("\nconcurrency:"));
  assert.match(on, /^\non:\n  workflow_dispatch:\n/);
  assert.doesNotMatch(macos, /pull_request|push:|schedule:|workflow_run|repository_dispatch/);
  assert.match(on, /      version:\n        description: [^\n]+\n        required: true\n        type: string\n/);
  for (const input of ["backend_image", "browser_image", "notes"]) {
    assert.match(on, new RegExp(`      ${input}:\\n        description: [^\\n]+\\n        required: false\\n        type: string\\n        default: ""\\n`));
  }
  assert.match(macos, /\nconcurrency:\n  group: release-macos-\$\{\{ inputs\.version \}\}\n  cancel-in-progress: false\n/);
  assert.match(macos, /\npermissions:\n  contents: read\n\n/);
  for (const job of [preflight, mac]) {
    assert.match(runOf(stepNamed(job, "Release only from main")), /if \[ "\$GITHUB_REF" != refs\/heads\/main \]; then\n[^\n]*\n {12}exit 1\n/);
    assert.ok(stepsOf(job)[0].startsWith("name: Release only from main"));
  }
});

test("preflight checks everything from a small runner that can only read", () => {
  assert.match(preflight, /\n    runs-on: \[self-hosted, ring0, small\]\n    timeout-minutes: 10\n    permissions:\n      contents: read\n/);
  for (const output of ["build_images", "backend_image", "browser_image", "version", "tag"]) {
    assert.match(preflight, new RegExp(`\\n      ${output}: \\$\\{\\{ steps\\.plan\\.outputs\\.${output} \\}\\}\\n`));
  }
  const plan = stepNamed(preflight, "Check the version, the images, the release and its tag");
  assert.match(plan, /GH_TOKEN: \$\{\{ secrets\.GITHUB_TOKEN \}\}/);
  assert.match(plan, /run: node scripts\/release-macos\.mjs preflight >> "\$GITHUB_OUTPUT"/);
});

test("images are built through the release image workflow only when none were given", () => {
  assert.equal(
    images,
    "\n  images:\n    needs: preflight\n    if: needs.preflight.outputs.build_images == 'true'\n    uses: ./.github/workflows/release-image.yml\n    with:\n      version: ${{ needs.preflight.outputs.version }}\n    permissions:\n      contents: read\n      packages: write\n",
  );
  assert.match(mac, /GUACA_BACKEND_IMAGE: \$\{\{ needs\.images\.outputs\.backend_image \|\| needs\.preflight\.outputs\.backend_image \}\}/);
  assert.match(mac, /GUACA_BROWSER_IMAGE: \$\{\{ needs\.images\.outputs\.browser_image \|\| needs\.preflight\.outputs\.browser_image \}\}/);
});

test("signing runs on a fresh hosted Mac inside the protected release environment", () => {
  assert.match(
    mac,
    /\n  macos:\n    needs: \[preflight, images\]\n    if: always\(\) && needs\.preflight\.result == 'success' && \(needs\.images\.result == 'success' \|\| needs\.images\.result == 'skipped'\)\n    environment: release\n    runs-on: macos-15\n    timeout-minutes: 90\n    permissions:\n      contents: write\n/,
  );
  assert.match(mac, /APPLE_SIGNING_IDENTITY: "Developer ID Application: Robert Welch \(LN79XLHFLT\)"\n/);
  assert.match(mac, /APPLE_TEAM_ID: LN79XLHFLT\n/);
});

test("Apple's credentials reach only the steps that need them, never the build", () => {
  const jobEnv = mac.slice(mac.indexOf("\n    env:\n"), mac.indexOf("\n    steps:\n"));
  assert.doesNotMatch(jobEnv, /secrets\./);
  assert.doesNotMatch(macos.slice(0, macos.indexOf("\njobs:")), /secrets\./);
  const allowed = {
    APPLE_CERTIFICATE_BASE64: ["Check the release environment's secrets", "Import the signing certificate into a temporary keychain"],
    APPLE_CERTIFICATE_PASSWORD: ["Check the release environment's secrets", "Import the signing certificate into a temporary keychain"],
    APPLE_ID: ["Check the release environment's secrets", "Notarize and staple the app", "Notarize and staple the disk image"],
    APPLE_APP_SPECIFIC_PASSWORD: ["Check the release environment's secrets", "Notarize and staple the app", "Notarize and staple the disk image"],
    GUACA_RELEASE_SIGNING_KEY: ["Check the release environment's secrets", "Sign the release manifest"],
  };
  for (const [secret, steps] of Object.entries(allowed)) {
    const using = stepsOf(mac).filter((step) => step.includes(`secrets.${secret} }}`)).map((step) => step.match(/^name: (.+)/)?.[1]);
    assert.deepEqual(using, steps, secret);
  }
  const build = stepNamed(mac, "Build the universal app");
  assert.match(build, /run: pnpm tauri build --target universal-apple-darwin --bundles app -- --locked\n?$/);
  assert.match(build, /GUACA_RELEASE: "1"/);
  assert.match(build, /GUACA_COMMIT: \$\{\{ github\.sha \}\}/);
  assert.doesNotMatch(build, /APPLE_ID|APPLE_PASSWORD|APPLE_APP_SPECIFIC_PASSWORD|APPLE_API|secrets\./);
  assert.doesNotMatch(macos, /APPLE_PASSWORD/);
});

test("every action is pinned to the commit ci.yml uses, and Node is set up before pnpm", () => {
  const pins = new Map([...ci.matchAll(/uses: ([\w./-]+)@([0-9a-f]{40}) # (v[\d.]+)/g)].map(([, action, commit, tag]) => [action, `${commit} # ${tag}`]));
  const uses = [...macos.matchAll(/uses: (\S+)(.*)/g)];
  assert.ok(uses.length >= 6);
  for (const [, target, rest] of uses) {
    if (target === "./.github/workflows/release-image.yml") continue;
    const [action, commit] = target.split("@");
    assert.equal(`${commit}${rest}`, pins.get(action), target);
  }
  for (const job of [preflight, mac]) {
    const node = job.indexOf("uses: actions/setup-node@");
    assert.notEqual(node, -1);
    const pnpm = job.indexOf("uses: pnpm/action-setup@");
    assert.ok(pnpm === -1 || pnpm > node);
    assert.match(job.slice(node, job.indexOf("\n      - ", node)), /node-version: 22\n/);
  }
  assert.match(mac, /uses: Swatinem\/rust-cache@[0-9a-f]{40} # v[\d.]+\n        with:\n          workspaces: src-tauri\n/);
  for (const checkout of macos.split("uses: actions/checkout@").slice(1)) assert.match(checkout, /^[^\n]+\n        with:\n          persist-credentials: false\n/);
});

test("the Mac job follows the release procedure's fixed order", () => {
  const names = stepsOf(mac).map((step) => step.match(/^name: (.+)/)?.[1] ?? step.match(/^(?:uses|run): (\S+)/)?.[1]);
  const order = [
    "Release only from main",
    "actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1",
    "Start from a clean checkout",
    "actions/setup-node@949feb2413d6458794dcd2491c4babbbce0c15c1",
    "Check that both images pull anonymously for both architectures",
    "Check the release environment's secrets",
    "pnpm/action-setup@73e46992e05b19abd31f2f3c20e0e7370d762115",
    "pnpm",
    "Install Rust for both Mac architectures",
    "Swatinem/rust-cache@d1527c8f67ef9af357290475d4af4b0fab8f12e0",
    "Check the packaging, the manifest and the notification actions",
    "Import the signing certificate into a temporary keychain",
    "Build the universal app",
    "Verify the app's signature and architectures",
    "Notarize and staple the app",
    "Package the stapled app",
    "Sign the disk image",
    "Notarize and staple the disk image",
    "Check the app inside the final disk image",
    "Write the checksum",
    "Sign the release manifest",
    "Create or refresh the draft release",
    "Check the draft the way a release is checked before publishing",
    "actions/upload-artifact@043fb46d1a93c77aae656e7c1c64a875d1fc6a0a",
    "Summarize the draft",
    "Remove the keychain and every secret file",
  ];
  assert.deepEqual(names, order);
  assert.match(runOf(stepNamed(mac, "Start from a clean checkout")), /git status --porcelain/);
  assert.match(runOf(stepNamed(mac, "Install Rust for both Mac architectures")), /rustup toolchain install\n\s+rustup target add aarch64-apple-darwin x86_64-apple-darwin/);
  assert.equal(
    runOf(stepNamed(mac, "Check the packaging, the manifest and the notification actions")),
    "          python3 scripts/package-dmg.test.py\n          node --test scripts/release-manifest.test.mjs\n          python3 scripts/test-notification-actions.py\n",
  );
});

test("the temporary keychain is the only place the certificate lives, and it is removed", () => {
  const keychain = runOf(stepNamed(mac, "Import the signing certificate into a temporary keychain"));
  assert.match(mac, /echo "KEYCHAIN=\$RUNNER_TEMP\/guaca-signing\.keychain-db"/);
  for (const command of [
    /password=\$\(openssl rand -hex 32\)\n\s+echo "::add-mask::\$password"/,
    /security create-keychain -p "\$password" "\$KEYCHAIN"/,
    /security set-keychain-settings -lut 21600 "\$KEYCHAIN"/,
    /security unlock-keychain -p "\$password" "\$KEYCHAIN"/,
    /printf '%s' "\$APPLE_CERTIFICATE_BASE64" \| tr -d '\[:space:\]' \| base64 --decode > "\$RUNNER_TEMP\/cert\.p12"/,
    /security import "\$RUNNER_TEMP\/cert\.p12" -k "\$KEYCHAIN" -f pkcs12 -P "\$APPLE_CERTIFICATE_PASSWORD"/,
    /security set-key-partition-list -S apple-tool:,apple: -s -k "\$password" "\$KEYCHAIN"/,
    /security list-keychains -d user -s "\$KEYCHAIN" "\$\{existing\[@\]\}"/,
    /security find-identity -v -p codesigning "\$KEYCHAIN" \| grep -qF "\\"\$APPLE_SIGNING_IDENTITY\\""/,
  ]) assert.match(keychain, command);
  const cleanup = stepsOf(mac).at(-1);
  assert.match(cleanup, /^name: Remove the keychain and every secret file\n        if: always\(\)\n/);
  assert.match(cleanup, /security delete-keychain "\$KEYCHAIN"/);
  for (const file of ["cert.p12", "release-signing-key.pem", "Guaca.app.zip"]) assert.ok(cleanup.includes(file), file);
});

test("the app, then the disk image, are each verified, notarized and stapled before the next step", () => {
  const app = runOf(stepNamed(mac, "Verify the app's signature and architectures"));
  for (const check of ["codesign --verify --deep --strict --all-architectures --verbose=2 \"$GUACA_APP\"", "codesign --display --verbose=4 \"$GUACA_APP\"", "TeamIdentifier=$APPLE_TEAM_ID", "runtime", "^Timestamp=", "lipo -archs", "arm64", "x86_64"]) {
    assert.ok(app.includes(check), check);
  }
  const notarizeApp = runOf(stepNamed(mac, "Notarize and staple the app"));
  const at = (text, part) => {
    const index = text.indexOf(part);
    assert.notEqual(index, -1, part);
    return index;
  };
  assert.ok(at(notarizeApp, 'ditto -c -k --keepParent "$GUACA_APP"') < at(notarizeApp, 'notarize "$OUT/Guaca.app.zip" "$OUT/notary-app.json"'));
  assert.ok(at(notarizeApp, "notary-app.json") < at(notarizeApp, 'xcrun stapler staple "$GUACA_APP"'));
  assert.ok(at(notarizeApp, 'xcrun stapler staple "$GUACA_APP"') < at(notarizeApp, 'xcrun stapler validate "$GUACA_APP"'));
  assert.equal(runOf(stepNamed(mac, "Package the stapled app")), 'python3 scripts/package-dmg.py "$GUACA_APP" "$GUACA_DMG"');
  const sign = runOf(stepNamed(mac, "Sign the disk image"));
  assert.match(sign, /codesign --force --timestamp --sign "\$APPLE_SIGNING_IDENTITY" --keychain "\$KEYCHAIN" "\$GUACA_DMG"\n\s+codesign --verify --verbose=2 "\$GUACA_DMG"\n\s+hdiutil verify "\$GUACA_DMG"/);
  const disk = runOf(stepNamed(mac, "Notarize and staple the disk image"));
  assert.match(disk, /notarize "\$GUACA_DMG" "\$OUT\/notary-dmg\.json"\n\s+xcrun stapler staple "\$GUACA_DMG"\n\s+xcrun stapler validate "\$GUACA_DMG"\n\s+spctl --assess --type open --context context:primary-signature --verbose=2 "\$GUACA_DMG"/);
  const mounted = runOf(stepNamed(mac, "Check the app inside the final disk image"));
  const checks = [
    'trap \'hdiutil detach "$mount"',
    'hdiutil attach -readonly -nobrowse -noautoopen -mountpoint "$mount" "$GUACA_DMG"',
    '[ -f "$mount/.DS_Store" ]',
    'xcrun stapler validate "$mount/Guaca.app"',
    'codesign --verify --deep --strict --all-architectures --verbose=2 "$mount/Guaca.app"',
    'lipo -archs "$mount/Guaca.app/Contents/MacOS/guac"',
    'spctl --assess --type execute --verbose=2 "$mount/Guaca.app"',
    'xcrun syspolicy_check distribution "$mount/Guaca.app"',
    'cmp "$GUACA_APP/Contents/MacOS/guac" "$mount/Guaca.app/Contents/MacOS/guac"',
    'hdiutil detach "$mount"\n',
  ];
  checks.reduce((last, check) => {
    const index = at(mounted, check);
    assert.ok(index > last, check);
    return index;
  }, -1);
});

test("the draft carries the four assets, is checked like a release, and only small evidence is kept", () => {
  const checksum = runOf(stepNamed(mac, "Write the checksum"));
  assert.match(checksum, /shasum -a 256 "\$name" > "\$name\.sha256"\n\s+shasum -a 256 -c "\$name\.sha256"/);
  assert.match(mac, /echo "GUACA_DMG=\$RUNNER_TEMP\/guaca-release\/Guaca_\$\{VERSION\}_universal\.dmg"/);
  const manifest = runOf(stepNamed(mac, "Sign the release manifest"));
  assert.match(manifest, /key="\$RUNNER_TEMP\/release-signing-key\.pem"/);
  assert.match(manifest, /printf '%s\\n' "\$\{SIGNING_KEY\/\/\$'\\r'\/\}" > "\$key"/);
  assert.match(manifest, /chmod 600 "\$key"/);
  assert.match(manifest, /GUACA_RELEASE_SIGNING_KEY="\$key" node scripts\/release-manifest\.mjs "\$OUT\/guaca-release\.json"/);
  assert.match(manifest, /node scripts\/release-macos\.mjs verify-manifest "\$OUT"/);
  const upload = runOf(stepNamed(mac, "Create or refresh the draft release"));
  assert.match(upload, /assets=\("\$GUACA_DMG" "\$GUACA_DMG\.sha256" "\$OUT\/guaca-release\.json" "\$OUT\/guaca-release\.json\.sig"\)/);
  assert.ok(upload.indexOf("release-state") < upload.indexOf("gh release create"));
  assert.match(upload, /gh release create "\$TAG" "\$\{assets\[@\]\}" --repo "\$GITHUB_REPOSITORY" --draft \\\n\s+--target "\$GITHUB_SHA"/);
  assert.match(upload, /gh release upload "\$TAG" "\$\{assets\[@\]\}" --repo "\$GITHUB_REPOSITORY" --clobber/);
  assert.match(upload, /gh release edit "\$TAG" --repo "\$GITHUB_REPOSITORY" --draft \\\n\s+--target "\$GITHUB_SHA"/);
  assert.doesNotMatch(macos, /--draft=false|--latest|gh release delete/);
  const check = runOf(stepNamed(mac, "Check the draft the way a release is checked before publishing"));
  assert.match(check, /node scripts\/release-manifest\.mjs --check "\$TAG"/);
  assert.match(check, /grep -qxF "Backend image: \$GUACA_BACKEND_IMAGE"/);
  const evidence = stepsOf(mac).find((step) => step.startsWith("uses: actions/upload-artifact@"));
  const paths = evidence.match(/path: \|\n((?: {12}.*\n)+)/)[1].trim().split(/\n\s+/).map((path) => path.split("/").at(-1));
  assert.deepEqual(paths, ["*.sha256", "guaca-release.json", "guaca-release.json.sig", "notary-app.json", "notary-dmg.json"]);
  assert.doesNotMatch(evidence, /\.dmg\n|\.pem|\.p12|keychain/);
  assert.match(runOf(stepNamed(mac, "Summarize the draft")), /\$GITHUB_STEP_SUMMARY/);
});

test("the release image workflow is still dispatched by hand and can be called for its digests", () => {
  assert.match(image, /^name: release image\n\non:\n  workflow_dispatch:\n    inputs:\n      version:\n        description: Version in the release checkout\n        required: true\n        type: string\n  workflow_call:\n/);
  const call = image.slice(image.indexOf("  workflow_call:"), image.indexOf("\npermissions:"));
  assert.match(call, /    inputs:\n      version:\n        description: [^\n]+\n        required: true\n        type: string\n/);
  assert.match(call, /      backend_image:\n        description: [^\n]+\n        value: \$\{\{ jobs\.publish\.outputs\.backend_image \}\}\n/);
  assert.match(call, /      browser_image:\n        description: [^\n]+\n        value: \$\{\{ jobs\.publish\.outputs\.browser_image \}\}\n/);
  const publish = jobOf(image, "publish");
  assert.match(publish, /\n    outputs:\n      backend_image: \$\{\{ steps\.digests\.outputs\.backend_image \}\}\n      browser_image: \$\{\{ steps\.digests\.outputs\.browser_image \}\}\n/);
});

test("the recorded digests reach both the summary and the calling workflow", (t) => {
  const directory = mkdtempSync(join(tmpdir(), "guaca-release-digests-"));
  t.after(() => rmSync(directory, { recursive: true, force: true }));
  const step = stepNamed(jobOf(image, "publish"), "Record the published digests");
  assert.match(step, /^name: Record the published digests\n        id: digests\n/);
  const record = (answer) =>
    spawnSync("bash", ["-e", "-o", "pipefail", "-c", `docker() { case "$4" in *guacad*) echo '{"digest":"${answer}a"}' ;; *) echo '{"digest":"${answer}b"}' ;; esac; }\n${runOf(step)}`], {
      encoding: "utf8",
      env: { PATH: process.env.PATH, IMAGE: "ghcr.io/madebywelch/guaca/guacad", BROWSER: "ghcr.io/madebywelch/guaca/browser", VERSION: "1.2.3", GITHUB_OUTPUT: join(directory, "output"), GITHUB_STEP_SUMMARY: join(directory, "summary") },
    });
  const good = record(`sha256:${"0".repeat(63)}`);
  assert.equal(good.status, 0, good.stderr);
  const a = `ghcr.io/madebywelch/guaca/guacad@sha256:${"0".repeat(63)}a`;
  const b = `ghcr.io/madebywelch/guaca/browser@sha256:${"0".repeat(63)}b`;
  assert.equal(readFileSync(join(directory, "summary"), "utf8"), `GUACA_BACKEND_IMAGE=${a}\nGUACA_BROWSER_IMAGE=${b}\n`);
  assert.equal(readFileSync(join(directory, "output"), "utf8"), `backend_image=${a}\nbrowser_image=${b}\n`);
  rmSync(join(directory, "output"));
  assert.equal(record("null").status, 1);
  assert.equal(existsSync(join(directory, "output")), false);
});
