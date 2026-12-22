import crypto from "crypto";
import { execFile } from "child_process";

export function render(container, text) {
  container.textContent = text;
}

export function strongHash(value) {
  return crypto.createHash("sha256").update(value).digest("hex");
}

export function runCommand(command, args) {
  return execFile(command, args);
}
