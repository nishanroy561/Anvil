import { execSync } from "node:child_process";
import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import { join } from "node:path";

execSync("npm run build", { stdio: "inherit" });

const outDir = join(process.cwd(), "dist-cf");
rmSync(outDir, { recursive: true, force: true });
mkdirSync(join(outDir, "_next"), { recursive: true });

cpSync(join(".next", "server", "app", "index.html"), join(outDir, "index.html"));
cpSync(join(".next", "server", "app", "_not-found.html"), join(outDir, "404.html"));
cpSync(join(".next", "static"), join(outDir, "_next", "static"), { recursive: true });

if (existsSync("public")) {
  cpSync("public", outDir, { recursive: true });
}

console.log("Built Cloudflare static landing bundle in apps/web/dist-cf/");
