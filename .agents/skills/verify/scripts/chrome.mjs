// Headless Chrome for the verify drivers. --use-mock-keychain keeps macOS from showing a keychain
// dialog (as Chromium's test launcher does). The child is stopped on exit, which covers a normal
// end and an uncaught error, and on SIGINT or SIGTERM.
import {spawn} from "node:child_process";
import {constants} from "node:os";

export const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

export function launchChrome(args) {
  const child = spawn(CHROME, ["--headless=new", "--use-mock-keychain", ...args], {stdio: ["ignore", "ignore", "pipe"]});
  process.once("exit", () => {
    if (child.exitCode === null && child.signalCode === null) child.kill("SIGTERM");
  });
  for (const sig of ["SIGINT", "SIGTERM"]) process.once(sig, () => process.exit(128 + constants.signals[sig]));
  return child;
}
