import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { sharedVersion, trusted } from "./release-manifest.mjs";

export const STABLE = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/;
export const BACKEND = "ghcr.io/madebywelch/guaca/guacad";
export const BROWSER = "ghcr.io/madebywelch/guaca/browser";
export const SECRETS = ["APPLE_CERTIFICATE_BASE64", "APPLE_CERTIFICATE_PASSWORD", "APPLE_ID", "APPLE_APP_SPECIFIC_PASSWORD", "GUACA_RELEASE_SIGNING_KEY"];
export const PLATFORMS = ["linux/amd64", "linux/arm64"];
const TERMINAL = new Set(["Accepted", "Invalid", "Rejected"]);
const INDEX_TYPES = ["application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json"];

export function releaseVersion(requested, shared) {
  if (!STABLE.test(requested ?? "")) throw new Error(`The version must be a stable X.Y.Z, not "${requested ?? ""}".`);
  if (requested !== shared) throw new Error(`The version ${requested} is not the ${shared} that package.json, Cargo.toml and tauri.conf.json carry.`);
  return requested;
}

export function pinned(image, repository) {
  if (!new RegExp(`^${repository.replaceAll(".", "\\.")}@sha256:[a-f0-9]{64}$`).test(image)) throw new Error(`${image || "An empty image"} is not ${repository} pinned by an immutable @sha256: digest.`);
  return image;
}

export function imagePlan(backend = "", browser = "") {
  const host = backend.trim();
  const page = browser.trim();
  if (!host && !page) return { build_images: "true", backend_image: "", browser_image: "" };
  if (!host || !page) throw new Error("Give both backend_image and browser_image from the same release image run, or neither to build them.");
  return { build_images: "false", backend_image: pinned(host, BACKEND), browser_image: pinned(page, BROWSER) };
}

export function missingSecrets(env) {
  return SECRETS.filter((name) => !env[name]);
}

export function releaseState({ status, stdout = "", stderr = "" }) {
  if (status !== 0) {
    if (/release not found/i.test(stderr)) return "absent";
    throw new Error(`Could not read the release: ${stderr.trim() || `gh exited ${status}`}`);
  }
  const { isDraft } = JSON.parse(stdout);
  if (isDraft === false) throw new Error("The release is already published. Prepare a new version instead of replacing a live release.");
  if (isDraft !== true) throw new Error("gh named no draft state for the release.");
  return "draft";
}

export function refOf({ status, stdout = "", stderr = "" }) {
  if (status !== 0) {
    if (/HTTP 404|Not Found/i.test(stderr)) return null;
    throw new Error(`Could not read the tag: ${stderr.trim() || `gh exited ${status}`}`);
  }
  const { object } = JSON.parse(stdout);
  if (!object || !/^[a-f0-9]{40}$/.test(object.sha ?? "")) throw new Error("gh named no object for the tag.");
  return { type: object.type, sha: object.sha };
}

export function tagFault(tag, peeled, sha) {
  if (peeled === null || peeled === sha) return null;
  return `The tag ${tag} already points at ${peeled}, not ${sha}. A release tag never moves; resolve it before releasing.`;
}

export function notaryResult(run) {
  const text = (run.stdout ?? "").trim();
  let value = null;
  try {
    value = text ? JSON.parse(text.slice(text.indexOf("{"))) : null;
  } catch {
    value = null;
  }
  const id = typeof value?.id === "string" && value.id ? value.id : null;
  const status = typeof value?.status === "string" ? value.status : null;
  if (run.status === 0 && status === "Accepted" && id) return { action: "accepted", id, value };
  if (id && status && TERMINAL.has(status)) return { action: "rejected", id, value };
  if (id) return { action: "wait", id, value };
  return { action: "resubmit", id: null, value };
}

export function defaultNotes({ version, commit, backend, browser }) {
  return [
    `Guaca ${version} for macOS, one universal disk image for Apple Silicon and Intel Macs, signed with Developer ID, notarized and stapled.`,
    "",
    `- Source commit: ${commit}`,
    `- Backend image: \`${backend}\``,
    `- Browser image: \`${browser}\``,
    "- **On this Mac** needs Docker. **Remote host** needs a backend running the image above.",
    "",
    "Check the download with `shasum -a 256 -c` on its `.sha256` file. `guaca-release.json` and its signature verify against `release-keys.pub` at this tag.",
    "",
  ].join("\n");
}

export function manifestFault(bytes, said, keys, { version, commit, image }) {
  if (!trusted(bytes, said, keys)) return "The signature does not verify against release-keys.pub.";
  const value = JSON.parse(bytes);
  if (value.version !== version || value.commit !== commit) return `The manifest names ${value.version} at ${value.commit}, not ${version} at ${commit}.`;
  if (value.image !== image) return `The manifest pins ${value.image}, not ${image}.`;
  return null;
}

export function indexFault(image, body, platforms = PLATFORMS) {
  const digest = image.slice(image.indexOf("@") + 1);
  if (`sha256:${createHash("sha256").update(body).digest("hex")}` !== digest) return `The registry served ${image} with a body whose digest differs.`;
  const index = JSON.parse(body.toString("utf8"));
  if (!Array.isArray(index.manifests)) return `${image} is not a multi-platform index.`;
  const has = new Set(index.manifests.map(({ platform }) => `${platform?.os}/${platform?.architecture}`));
  const absent = platforms.filter((platform) => !has.has(platform));
  return absent.length ? `${image} has no ${absent.join(" or ")} image.` : null;
}

export async function anonymousFault(image, fetcher = fetch) {
  const repository = image.slice("ghcr.io/".length, image.indexOf("@"));
  const digest = image.slice(image.indexOf("@") + 1);
  const grant = await fetcher(`https://ghcr.io/token?scope=repository:${repository}:pull&service=ghcr.io`);
  if (!grant.ok) return `GHCR gave no anonymous pull token for ${repository} (HTTP ${grant.status}). Set the package's visibility to Public.`;
  const { token } = await grant.json();
  const answer = await fetcher(`https://ghcr.io/v2/${repository}/manifests/${digest}`, {
    headers: { Authorization: `Bearer ${token}`, Accept: INDEX_TYPES.join(", ") },
  });
  if (!answer.ok) return `An anonymous pull of ${image} failed (HTTP ${answer.status}). Set the package's visibility to Public.`;
  return indexFault(image, Buffer.from(await answer.arrayBuffer()));
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, { encoding: "utf8", maxBuffer: 1 << 26, ...options });
  if (result.error) throw result.error;
  return result;
}

function gh(...args) {
  return run("gh", args);
}

export function peeledTag(repo, tag) {
  let ref = refOf(gh("api", `repos/${repo}/git/ref/tags/${tag}`));
  for (let depth = 0; ref && ref.type === "tag" && depth < 8; depth += 1) ref = refOf(gh("api", `repos/${repo}/git/tags/${ref.sha}`));
  if (ref && ref.type !== "commit") throw new Error(`The tag ${tag} does not resolve to a commit.`);
  return ref ? ref.sha : null;
}

function notarize(file, out, env) {
  const credentials = ["--apple-id", env.APPLE_ID, "--password", env.APPLE_APP_SPECIFIC_PASSWORD, "--team-id", env.APPLE_TEAM_ID];
  const submit = (...extra) => run("xcrun", ["notarytool", "submit", file, ...credentials, "--no-progress", "--output-format", "json", "--wait", "--timeout", "20m", ...extra], { stdio: ["ignore", "pipe", "inherit"] });
  let result = notaryResult(submit());
  if (result.action === "resubmit") {
    console.error(`notarytool ended before confirming the upload of ${file}; retrying once without S3 acceleration.`);
    result = notaryResult(submit("--no-s3-acceleration"));
  }
  if (result.action === "wait") {
    console.error(`Waiting again for submission ${result.id}.`);
    result = notaryResult(run("xcrun", ["notarytool", "wait", result.id, ...credentials, "--output-format", "json", "--timeout", "20m"], { stdio: ["ignore", "pipe", "inherit"] }));
  }
  if (result.value) writeFileSync(out, `${JSON.stringify(result.value, null, 2)}\n`);
  if (result.id && result.action !== "accepted") run("xcrun", ["notarytool", "log", result.id, ...credentials], { stdio: ["ignore", "inherit", "inherit"] });
  if (result.action !== "accepted") throw new Error(result.id ? `Notarization of ${file} was not accepted: ${result.value?.status ?? "no status"} (submission ${result.id}).` : `notarytool never confirmed the upload of ${file}, twice.`);
  console.log(`Notarization of ${file} accepted as submission ${result.id}.`);
}

const root = fileURLToPath(new URL("../", import.meta.url));
const running = process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url);

async function main([command, ...args], env) {
  switch (command) {
    case "preflight": {
      const version = releaseVersion(env.VERSION, sharedVersion());
      const plan = imagePlan(env.BACKEND_IMAGE, env.BROWSER_IMAGE);
      const tag = `v${version}`;
      const state = releaseState(gh("release", "view", tag, "--repo", env.GITHUB_REPOSITORY, "--json", "isDraft"));
      const fault = tagFault(tag, peeledTag(env.GITHUB_REPOSITORY, tag), env.GITHUB_SHA);
      if (fault) throw new Error(fault);
      console.error(`${tag}: release ${state}; ${plan.build_images === "true" ? "building both images" : "using the given images"}.`);
      for (const [key, value] of Object.entries({ ...plan, version, tag })) console.log(`${key}=${value}`);
      return;
    }
    case "images": {
      pinned(env.GUACA_BACKEND_IMAGE ?? "", BACKEND);
      pinned(env.GUACA_BROWSER_IMAGE ?? "", BROWSER);
      const faults = (await Promise.all([env.GUACA_BACKEND_IMAGE, env.GUACA_BROWSER_IMAGE].map((image) => anonymousFault(image)))).filter(Boolean);
      if (faults.length) throw new Error(faults.join("\n"));
      console.log("Both images pull anonymously from GHCR for linux/amd64 and linux/arm64.");
      return;
    }
    case "secrets": {
      const missing = missingSecrets(env);
      if (missing.length) throw new Error(`The release environment is missing ${missing.join(", ")}. Add ${missing.length === 1 ? "it" : "them"} under Settings > Environments > release.`);
      return;
    }
    case "release-state": {
      console.log(releaseState(gh("release", "view", args[0], "--repo", env.GITHUB_REPOSITORY, "--json", "isDraft")));
      return;
    }
    case "notarize": {
      notarize(args[0], args[1], env);
      return;
    }
    case "notes": {
      process.stdout.write(defaultNotes({ version: env.VERSION, commit: env.GITHUB_SHA, backend: env.GUACA_BACKEND_IMAGE, browser: env.GUACA_BROWSER_IMAGE }));
      return;
    }
    case "verify-manifest": {
      const [dir] = args;
      const fault = manifestFault(readFileSync(resolve(dir, "guaca-release.json")), readFileSync(resolve(dir, "guaca-release.json.sig"), "utf8"), readFileSync(resolve(root, "release-keys.pub"), "utf8"), {
        version: env.VERSION,
        commit: env.GITHUB_SHA,
        image: env.GUACA_BACKEND_IMAGE,
      });
      if (fault) throw new Error(fault);
      console.log(`guaca-release.json verifies against release-keys.pub and names ${env.VERSION} at ${env.GITHUB_SHA} with ${env.GUACA_BACKEND_IMAGE}.`);
      return;
    }
    default:
      throw new Error("Usage: node scripts/release-macos.mjs preflight|images|secrets|release-state TAG|notarize FILE OUT.json|notes|verify-manifest DIR");
  }
}

if (running) {
  main(process.argv.slice(2), process.env).catch((error) => {
    console.error(`::error::${error.message.replaceAll("\n", "%0A")}`);
    process.exitCode = 1;
  });
}
