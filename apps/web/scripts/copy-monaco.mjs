import { cpSync, existsSync, mkdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const root = dirname(fileURLToPath(import.meta.url));
const projectRoot = join(root, "..");
const source = join(projectRoot, "node_modules", "monaco-editor", "min", "vs");
const destination = join(projectRoot, "public", "monaco", "vs");

if (!existsSync(source)) {
  console.error("monaco-editor package is missing; run pnpm install");
  process.exit(1);
}
mkdirSync(dirname(destination), { recursive: true });
cpSync(source, destination, { recursive: true, force: true });
console.log("copied local monaco assets");
