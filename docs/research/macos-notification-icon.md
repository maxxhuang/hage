# macOS notifications with the hage icon

> Research for ticket [#1238](https://github.com/maxxhuang/hage/issues/1238). Measured on this
> machine on 2026-12-26 (Asia/Taipei) on macOS 27.3.1 (build 26C91), Apple silicon, with
> Homebrew `terminal-notifier 3.1.0`. hage code is cited at commit `e856e6c`.

**Status:** COMPLETE for the four questions of the ticket. Not measured: how the banner looks on
screen. Notifications for terminal-notifier are denied on this machine, and a first post from a
new bundle makes macOS ask the user for permission, so no banner was shown (§6).

Each fact has a tag:

- **[M]** measured here. The probes are in §6.
- **[S]** read from the installed tool: `terminal-notifier -help`, its bundled
  `README.markdown`, `Info.plist`, `codesign`, or the `StandardAdditions.sdef` dictionary.
- **[D]** not used: the web reader did not finish (§7).
- **[I]** inferred from the above. Not measured.

## Summary

| Question | Answer |
|---|---|
| Does `-appIcon` work? | No, not in terminal-notifier 3.x. 3.0.0 removed it. 3.1.0 accepts it, prints a warning and ignores it **[M]**. In 2.0.0 it set a private property **[S]**; do not rely on it (§1, §7) |
| What does `-contentImage` show? | An image attachment inside the notification, not the icon **[S]**. Local PNG, JPEG or GIF only in 3.x **[S]**. The app icon stays the sender's (§2) |
| Can `osascript` set an icon? | No. `display notification` has four parameters: body, title, subtitle, sound name **[S]**. The icon is that of the app that posts (§3) |
| Other routes | A copy of the notifier app with its own bundle id and icon. terminal-notifier documents it as the only custom-icon route (`make icon`) **[S]**. A hand-made copy, ad-hoc signed, builds and verifies with only the stock tools **[M]**. Other routes in §4 |
| Recommendation | hage builds a branded copy of the installed terminal-notifier 3.x app on demand (§5) |

## 1. `-appIcon`

- **[S]** `README.markdown` bundled with Homebrew terminal-notifier 3.1.0 (the repo README, <https://github.com/julienXX/terminal-notifier>), "Differences from version 2": version 3 is rebuilt on Apple's
  `UserNotifications` framework "because the `NSUserNotification` API it used before was
  deprecated in macOS 11". `-appIcon` is removed: it "set a private, undocumented property.
  Notification content has no icon property at all in the public API, the icon always comes
  from the sending bundle."
- **[S]** Same README: `-sender` is removed too. It swizzled the tool's bundle id at runtime,
  and "`UNUserNotificationCenter` reads the real signed identity so there is nothing to
  override". Both flags are still accepted with a warning, so old scripts keep running.
- **[M]** 3.1.0 prints the warning and ignores `-appIcon` (§6).
- **[I]** On a machine with terminal-notifier 2.0.0, `-appIcon` would use the private property.
  Reports that it fails on macOS 11 and later are common, but this note did not check them
  against the repo's issues (§7). hage must not depend on it in either version.

## 2. `-contentImage`

- **[S]** `README.markdown` bundled with Homebrew terminal-notifier 3.1.0 (the repo README, <https://github.com/julienXX/terminal-notifier>), `-contentImage PATH`: "Attach an image shown inside the notification." Local
  PNG, JPEG or GIF only; 3.x rejects remote URLs and `.icns`. A missing or unusable file is
  reported and the notification is sent without it. The README sends readers who want to
  change the icon to its "Custom icons" section instead.
- **[I]** In the `UserNotifications` API this is a notification attachment. macOS shows it as a
  thumbnail on the trailing side of the banner and larger when the notification is expanded.
  The leading app icon does not change. Not seen on screen here (§6).
- **[I]** As a cheap stop-gap, `-contentImage <hage-mark.png>` puts the hage mark in every
  banner next to the Terminal icon. It is one more argv pair in `show()`, plus a PNG shipped in
  the package.

## 3. `osascript display notification`

- **[S]** The scripting dictionary (`/System/Library/ScriptingAdditions/StandardAdditions.osax`)
  gives `display notification` a body, `with title` ("default is the name of the calling
  application"), `subtitle` and `sound name`. There is no icon or image parameter.
- **[I]** The banner carries the icon of the process that macOS credits with the post. For
  `osascript` run from a shell or a daemon that is commonly Script Editor, which matches the
  ticket's report. No parameter or flag changes it. The only way to change it is to post from
  another app bundle, which is §4 route B or C.

## 4. Routes to a hage icon

Every route rests on one fact: the icon comes from the bundle that posts **[S]** (`README.markdown` bundled with Homebrew terminal-notifier 3.1.0 (the repo README, <https://github.com/julienXX/terminal-notifier>), "Custom
icons": "The icon on a notification always comes from the bundle that sent it and macOS offers no
way to override it per notification. A custom icon therefore means a custom copy of the app").

| Route | What the user sees | Cost |
|---|---|---|
| A. `-contentImage` on today's call | Terminal icon, plus the hage mark as a thumbnail | One argv pair and a packaged PNG. No new permission. Does nothing for the `osascript` path **[I]** |
| B. Branded copy of terminal-notifier 3.x | hage icon and app name "hage" **[I]** | hage builds it from the installed app: `sips`, `iconutil`, `PlistBuddy`, ad-hoc `codesign`, all stock on macOS **[M]**. Or upstream `make icon ICON=… APP_NAME=…` from source **[S]**. New bundle id, so a separate entry in System Settings → Notifications and a separate permission prompt on first use **[S]**. Needs terminal-notifier ≥ 3.0 installed **[I]**. Locally built, so no quarantine and no notarization **[S]** (the README says only downloaded copies are quarantined) |
| C. Own small Swift helper app on `UNUserNotificationCenter` | hage icon and name | Full control, but hage owns the code. Built on the user's machine it needs the Command Line Tools (`swiftc`); shipped prebuilt it needs a Developer ID and notarization (an Apple Developer account) to pass Gatekeeper **[I]**. Same permission prompt as B |
| D. alerter or another CLI notifier | Its own icon | Same constraint as terminal-notifier: a custom icon still needs a custom bundle **[I]**. Not checked against its source here (§7) |

- **[S]** The README also says the copy's permission is reset with
  `tccutil reset UserNotification <bundle id>`, which resolves the id through LaunchServices,
  so the app must stay in `/Applications` or `~/Applications`. A copy kept under `~/.hage`
  works for posting **[I]** but is harder to reset.
- **[S]** Notifications need a logged-in GUI session. They cannot be posted over SSH or from a
  launchd daemon that runs as root. terminal-notifier exits 4 in that case.

## 5. Recommendation

Route B. hage builds `~/Applications/hage.app` (bundle id such as `dev.hage.notifier`) from the
installed terminal-notifier 3.x app on demand: from a `hage doctor` fix, or the first time `show()`
needs it. `show()` then calls that copy's binary with the same flags it uses today, so `-open` and
`-group` keep working. Each step in §6 is a stock macOS tool, so hage needs no Xcode, no Apple
account and no new dependency.

Cost: about one function and a doctor check. The user answers one permission prompt for "hage".
The copy must be rebuilt when terminal-notifier is upgraded, because Homebrew moves the Cellar
path. A version check on `Info.plist` covers that. Keep `-contentImage` (route A) as the fallback
while the copy is missing.

Two follow-ups for the same change:

- `show()` drops the exit code. On this machine terminal-notifier is denied (exit 3) and hage
  shows no banner while `hage doctor` reports the feature as fine (§6). A doctor check could run
  `<notifier> -diagnose` and turn exit 3 into a warning that names the `tccutil` fix.
- Route C is worth it only if hage needs something the terminal-notifier binary cannot give.

## 7. Not answered from a primary source

The web reader for this note did not finish, so these stay open:

- The terminal-notifier GitHub issues on `-appIcon` failing on macOS 11+, and the latest release
  date on GitHub (the installed 3.1.0 README is the source used here).
- Apple's documentation pages for `UNUserNotificationCenter`, `UNNotificationAttachment` and the
  `NSUserNotification` deprecation. The deprecation is cited from the terminal-notifier README.
- Any change specific to macOS 14, 15 or 26.
- alerter's icon options and the API it uses.

## 6. Probes

All probes ran on 2026-12-26 (Asia/Taipei). The evidence files are in
`~/Data/hage-evidence/notification-icon/` (not in the repo).

- **[M]** `terminal-notifier -help` prints `terminal-notifier (3.1.0)`. Its `Removed:` list
  names `-sender` ("overriding this tool's own bundle identifier, which the UserNotifications
  framework does not permit") and `-appIcon` ("macOS has no API to override a notification's
  icon; the icon always comes from the app bundle").
- **[M]** `codesign -dv` on `/opt/homebrew/Cellar/terminal-notifier/3.1.0/terminal-notifier.app`:
  `Identifier=fr.julienxx.oss.terminal-notifier`, `Signature=adhoc`, `TeamIdentifier=not set`,
  arm64 only. `Info.plist`: `CFBundleIconFile` is `Terminal`. The Homebrew binary is a shell
  wrapper that `exec`s `terminal-notifier.app/Contents/MacOS/terminal-notifier`.
- **[M]** `terminal-notifier -diagnose`: `authorization denied`, `alert style banners`,
  exit 3. So on this machine terminal-notifier posts nothing. hage calls it with `check=False`
  and does not read the exit code (`notify.py` `show()`), and `hage doctor` checks only that
  the binary is on the PATH. The clickable banner is therefore silently absent here.
- **[M]** `terminal-notifier -title t -message m -appIcon file://…/hage-mark-512.png`: prints
  `[!] -appIcon is no longer supported and will be ignored.` and then the denial, exit 3.
  `-sender com.apple.Terminal`: the same for `-sender`. `-contentImage hage-mark-512.png` and
  `-contentImage /nonexistent.png`: no warning before the denial, exit 3. The denial comes
  first, so these runs do not show whether a missing image is reported.
- **[M]** A branded copy, built without Xcode or the terminal-notifier source:

  ```sh
  mkdir hage.iconset
  for s in 16 32 128 256 512; do
    sips -z $s $s hage-mark-512.png --out hage.iconset/icon_${s}x${s}.png
    d=$((s*2)); [ $d -le 512 ] && sips -z $d $d hage-mark-512.png --out hage.iconset/icon_${s}x${s}@2x.png
  done
  iconutil -c icns hage.iconset -o hage.icns
  cp -R "$(brew --prefix terminal-notifier)/terminal-notifier.app" hage-notifier.app
  cp hage.icns hage-notifier.app/Contents/Resources/ && rm hage-notifier.app/Contents/Resources/Terminal.icns
  /usr/libexec/PlistBuddy -c 'Set :CFBundleIdentifier dev.hage.notifier' \
    -c 'Set :CFBundleIconFile hage' -c 'Set :CFBundleName hage' hage-notifier.app/Contents/Info.plist
  codesign --force --deep -s - hage-notifier.app
  codesign --verify --strict --verbose=2 hage-notifier.app
  ```

  Result: `valid on disk`, `satisfies its Designated Requirement`, `Identifier=dev.hage.notifier`,
  `Signature=adhoc`. The `.icns` is 128,597 bytes. 512@2x (1024 px) was left out, because the
  source PNG is 512 px.
- **Not run:** a post from `hage-notifier.app`. Its first post asks the user to allow
  notifications for the new bundle id. Nobody was there to answer, so the on-screen icon, the
  app name in the banner and a click on `-open` are not measured. To see them, run
  `hage-notifier.app/Contents/MacOS/terminal-notifier -title hage -message test -open https://example.com`
  and answer the prompt.
- **[S]** `StandardAdditions.sdef`, command `display notification` (`sysonotf`): direct
  parameter (body text), `with title`, `subtitle`, `sound name`. No other parameter.
