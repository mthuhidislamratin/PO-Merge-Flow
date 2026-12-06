import { readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";

const frontendDir = resolve(fileURLToPath(new URL(".", import.meta.url)), "..");
const androidDir = resolve(frontendDir, "src-tauri/gen/android");
const gradlePropertiesPath = resolve(androidDir, "gradle.properties");
const appGradlePath = resolve(androidDir, "app/build.gradle.kts");
const tauriCliPath = resolve(frontendDir, "node_modules/@tauri-apps/cli/tauri.js");
const buildFormat = process.argv[2];

if (!["apk", "release-apk", "aab"].includes(buildFormat)) {
  throw new Error("Specify an Android build format: apk, release-apk, or aab.");
}

let gradleProperties = readFileSync(gradlePropertiesPath, "utf8");
if (/^kotlin\.incremental=/m.test(gradleProperties)) {
  gradleProperties = gradleProperties.replace(
    /^kotlin\.incremental=.*$/m,
    "kotlin.incremental=false",
  );
} else {
  gradleProperties = `${gradleProperties.trimEnd()}\nkotlin.incremental=false\n`;
}
writeFileSync(gradlePropertiesPath, gradleProperties);

const formatArgs =
  buildFormat === "apk"
    ? ["--apk", "--debug", "--target", "aarch64", "armv7"]
    : buildFormat === "release-apk"
      ? ["--apk", "--target", "aarch64"]
    : ["--aab"];
const environment = { ...process.env };
if (buildFormat === "apk") {
  environment.RUSTFLAGS = `${environment.RUSTFLAGS ?? ""} -C link-arg=-Wl,-s`.trim();
}

if (buildFormat === "release-apk") {
  const requiredSigningVariables = [
    "ANDROID_KEYSTORE_PATH",
    "ANDROID_KEYSTORE_PASSWORD",
    "ANDROID_KEY_ALIAS",
    "ANDROID_KEY_PASSWORD",
  ];
  const missingSigningVariables = requiredSigningVariables.filter(
    (name) => !environment[name],
  );
  if (missingSigningVariables.length) {
    throw new Error(
      `Android release signing is not configured: ${missingSigningVariables.join(", ")}`,
    );
  }

  let appGradle = readFileSync(appGradlePath, "utf8");
  if (!appGradle.includes('create("poMergeFlowReleaseSigning")')) {
    const signingBlock = `    signingConfigs {
        create("poMergeFlowReleaseSigning") {
            storeFile = file(System.getenv("ANDROID_KEYSTORE_PATH") ?: error("ANDROID_KEYSTORE_PATH is required"))
            storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD") ?: error("ANDROID_KEYSTORE_PASSWORD is required")
            keyAlias = System.getenv("ANDROID_KEY_ALIAS") ?: error("ANDROID_KEY_ALIAS is required")
            keyPassword = System.getenv("ANDROID_KEY_PASSWORD") ?: error("ANDROID_KEY_PASSWORD is required")
        }
    }

`;
    if (!appGradle.includes("    buildTypes {")) {
      throw new Error(`Could not locate buildTypes in ${appGradlePath}`);
    }
    appGradle = appGradle.replace("    buildTypes {", `${signingBlock}    buildTypes {`);
    const releaseBuildType = /getByName\("release"\) \{\s*\n/;
    if (!releaseBuildType.test(appGradle)) {
      throw new Error(`Could not locate the release build type in ${appGradlePath}`);
    }
    appGradle = appGradle.replace(
      releaseBuildType,
      (match) => `${match}            signingConfig = signingConfigs.getByName("poMergeFlowReleaseSigning")\n`,
    );
    writeFileSync(appGradlePath, appGradle);
  }

  environment.RUSTFLAGS = `${environment.RUSTFLAGS ?? ""} -C strip=symbols`.trim();
}

const result = spawnSync(
  process.execPath,
  [tauriCliPath, "android", "build", ...formatArgs],
  { cwd: frontendDir, env: environment, stdio: "inherit" },
);

if (result.error) {
  throw result.error;
}
if (result.status !== 0) {
  process.exit(result.status ?? 1);
}
process.exit(result.status ?? 1);