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

Select this optional bundle by its package name in the local DSH profile.
DSH reads `dsh.bundle.platforms` and `dsh.bundle.patch` from the installed
manifest. The supplied overlay selects the official registry and one Linux
provider. Do not insert a second registry/provider on top of those rows. The
stock overlay uses `/usr/bin/gxde-computer-use`; for another installation
prefix, the trusted launcher must set the provider row's `config.helperPath`
to that installation's absolute executable path. Missing or unusable helpers
fail provider activation; there is no PATH search. Discovery is not consent.
Do not select this bundle for remote pairing or on a non-Linux host.

The package metadata field `gxdeComputerUse.launchBinding: 1` advertises
support for managed admission; it does not enable the provider.

The GXDE managed launcher supplies a frozen, per-host `gxdeComputerUse` record
on the root `launchEnvironment` snapshot before loading entries. Every provider
activation, including an included or reloaded entry, requires version 1, explicit
`enabled: true`, and a helper whose real path and SHA-256 match `helperPath` and
`helperSha256` in that record. A present but invalid record grants nothing.
Stock DSH without that field retains the explicit local installation behavior.
This checks the installed file at activation; it does not grant a window lease.
In an isolated test profile, run `node test/managed-admission.mjs HOST_PREFIX HELPER`
to check the installed provider with the host's native Include and reload API
without dispatching desktop operations.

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
requesting agent. Observation is not permission to input. Ambiguous or
unsupported window operations must stay unavailable. A stop is terminal for
that provider lifetime: no automatic restart, renew or remote reset. A tool
receipt reporting dispatch is not proof of what an application received.

The private installed-host test in the source checkout uses the released DSH
loader and native tool executor, the actual supervised helper, and the
project's two-window fixture. See `test/installed-host.sh` for its inputs.
It requires an isolated Linux graphical test environment, not a logged-in
user's desktop, external model, or a remote service.
