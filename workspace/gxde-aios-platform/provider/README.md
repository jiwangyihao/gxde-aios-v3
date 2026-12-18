# GXDE Linux Computer Use provider

A Linux bundle for the released DSH Computer Use registry. The package is
`gxde-dsh-computer-use`; its registered provider name is `gxde-computer-use-linux`.
The official `@deepseek-ai/dsh-computer-use@0.2.2-rc.1` owns the single provider
slot. It does not define a desktop RPC. The provider registers the window tools
with the host's existing DSH tools service on the same Cordis 4.1.0 instance.

## Install and discover

Run `npm ci` and `npm pack` here in the source checkout. The implementation is
ES modules (Node 22 or later); prepack materializes the shared safety declaration
inside the tarball. No native binary, tests, alternate registry or user profile
is inside the package. Install the tarball in the trusted local DSH runtime,
with the peer versions from this package's manifest. Install the companion
`gxde-computer-use` executable from the same GXDE build separately.

The helper can also be built alone from the checkout, without the desktop shell:

```sh
cmake -S ../dsh-computer-use-linux -B build -DCMAKE_INSTALL_PREFIX="$prefix"
cmake --build build --target gxde-computer-use
cmake --install build
```

Set `prefix` to a private absolute install directory. This build uses the v1
headers in `workspace/contracts` (override with `-DGXDE_CONTRACTS_DIR=...`),
Qt 6.8+, XCB, xkbcommon, ICU and PipeWire. The installed safety launcher invokes
`gxde-computer-use --safety`; keep its bin directory on the local desktop PATH.

Select this optional bundle by its package name in the local DSH profile.
DSH reads `dsh.bundle.platforms` and `dsh.bundle.patch` from the installed
manifest. The supplied overlay selects the official registry and one Linux
provider. Do not insert a second registry/provider on top of those rows. The
stock overlay uses `/usr/bin/gxde-computer-use`; for another installation
prefix, the trusted launcher must set the provider row's `config.helperPath`
to that installation's absolute executable path. Missing or unusable helpers
fail provider activation; there is no PATH search. Discovery is not consent.
Do not select this bundle for remote pairing or on a non-Linux host.

For a stock DSH host without an existing Computer Use row, run
`node bridge.mjs --list` from the installed provider. Discovery resolves local
entry points and peers without importing drivers; `installedUnverified` is
not a usable session. To select the local package, pass the JSON overlay from
`node bridge.mjs --select gxde-dsh-computer-use /usr/bin/gxde-computer-use`
to the host for this launch only, **instead of** the bundle. The equivalent
API is `selectBridge(packageName, {from, helperPath})` from the `/bridge`
export; `from` is the host's absolute package.json path. This mode reserves
the official slot, verifies the protocol and queries native window channels
before publishing tools. It neither returns window titles during discovery
nor requests a lease. Unload the provider to revoke it. A missing, stopped
or unresponsive backend does not leave an active registration. Managed GXDE
launchers still require their own explicit `--computer-use` binding.

The package metadata field `gxdeComputerUse.launchBinding: 1` advertises
support for managed admission; it does not enable the provider.

The GXDE managed launcher supplies a frozen, per-host `gxdeComputerUse` record
on the root `launchEnvironment` snapshot before loading entries. Every provider
activation, including an included or reloaded entry, requires version 1, explicit
`enabled: true`, and a helper whose real path and SHA-256 match `helperPath` and
`helperSha256` in that record. A present but invalid record grants nothing.
Stock DSH without that field retains the explicit local installation behavior.
This checks the installed file at activation; it does not grant a window lease.
In an isolated Linux test profile, run `npm run test:installed -- HOST_PREFIX HELPER`
from this checkout. `HOST_PREFIX` must have the tarball and the matching DSH
app-boot, launch-environment, tools, tool-executor-native and system-prompt
packages installed. This loads the shipped patch and exercises Include reload
without opening a display.
The first actual tool call checks the helper's v1 identity and local-only reset
policy before sending any window request. No config option grants permission.

## Native boundary

One provider lifetime owns one lazy child, started without a shell as
`gxde-computer-use --supervised`. The private v1 channel is newline-delimited
JSON on stdin/stdout: `{id,method,params}` → `{id,result}` or
`{id,error:{code,message}}`. Independent `{event:"safety",value}` notifications
carry only version 1, state, level and expiry. Diagnostics do not belong on
stdout. fd 3 is stop-only. EOF on ordinary disposal or cancellation retires
only that helper. An explicit stop sends a byte to interrupt pending input
and runs the same installed executable with the --stop option, even if no
supervised child exists. Success requires a zero exit and quiescence of the
old child. New helpers remain blocked until a user confirms reset in the
native safety window. DSH has no grant, confirmation or reset RPC.

The native local dialog grants a time-limited lease for one selected window;
each input needs a separate native confirmation. DSH binds the lease to the
requesting live Agent, not its reusable session ID. Agent disposal releases an
idle lease or stops pending work. Provider unload cancels and drains image
admission and waits for any issued stop, even when no supervised child ran.
Persistence failure still rejects the stop request; only after settlement can
another provider take the slot. Observation is not permission to input.
Ambiguous or unsupported window operations must stay unavailable. A stop is terminal for
that provider lifetime: no automatic restart, renew or remote reset. A tool
receipt reporting dispatch is not proof of what an application received.

The private installed-host test in the source checkout uses the released DSH
loader and native tool executor, the actual supervised helper, and the
project's two-window fixture. See `test/installed-host.sh` for its inputs.
It requires an isolated Linux graphical test environment, not a logged-in
user's desktop, external model, or a remote service.

## Other local DSH installations

`node bridge.mjs` inspects package metadata only. On Intel/Apple silicon macOS
prefer `@deepseek-ai/dsh-cua-bundle@0.2.2-rc.1` and its optional native
`@deepseek-ai/dsh-experimental-cua-macos` provider. On x64/arm64 Windows the
matching adapter is `@deepseek-ai/dsh-experimental-computer-use-cua-driver-native`
with `@trycua/cua-driver@0.28.0`, not a newer `dsh-cua-windows` from another
release line. `node bridge.mjs --patch` prints a **disabled** provider overlay
for a direct installation with the official registry. Do not combine it with
another provider, registry or the macOS bundle. These adapters cannot enforce
an application-name list; the bridge refuses to translate one into grants.

Only when the official adapter is absent can the bridge suggest the pinned
community alternatives `dsh-computer-use-windows` or `dsh-codex-computer-use`.
Pass explicit application names instead of `--patch` to prepare their disabled
rows. Discovery does not import an SDK, bootstrap software or change permissions.

Windows uses the `gxde-dsh-windows-consent@1.0.0` bundle in the sibling
`windows-consent` directory. The disabled Windows overlay selects that guard,
not the unguarded official adapter. Install it with the pinned official peers
in the same private local runtime. Never enable the official adapter alongside
it: the guard loads that adapter itself and shares its exclusive registry.
macOS and the community alternatives do not supply GXDE's local stop/window
lease; do not use those routes for managed GXDE control or remote operation.

### N06 Windows acceptance

Windows does not require an OS grant/revoke transition. `check_permissions`
is diagnostic only. A local native owner must approve one exact HWND/PID for
1–300000 ms; observation cannot input. No answer, expiry, revocation, destroyed
or recreated target, dead safety channel and another Agent all deny. A new
lifecycle session cannot restore a lease. Only bounded background window
inspection/click/text are supported; desktop scope and foreground fallback
are rejected, not silently widened. The native local UI owns grant and revoke;
tool arguments and configuration cannot approve or reset it.

`Ctrl+Alt+Shift+Escape` or the native emergency button latches the provider
stopped and aborts the official SDK's in-flight operation. Hotkey registration
failure denies permission. Stop never replays input or automatically resumes;
already delivered text is not rolled back. Verify target output and quiescence,
not just a successful tool receipt. `end_session` and process termination are
not emergency-stop evidence. Real owner consent and a physical key press are
manual acceptance steps, never automated clicks or injected hotkeys. Use only
owned synthetic windows and private profiles. See `windows-consent/test` for
the regression and device entry points; no daily desktop capture is required.
