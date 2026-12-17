import crypto from "crypto";
import { exec } from "child_process";

export function render(container, html) {
  container.innerHTML = html;
}

export function runUserCode(input) {
  return eval(input);
}

export function legacyHash(value) {
  return crypto.createHash("md5").update(value).digest("hex");
}

export function runCommand(command) {
  return exec(command);
}
