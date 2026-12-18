import { createRequire } from 'node:module'
import { accessSync, constants, readFileSync, statSync } from 'node:fs'
import { isAbsolute } from 'node:path'
import { pathToFileURL } from 'node:url'

const registry = '@deepseek-ai/dsh-computer-use'
const version = '0.2.2-rc.1'
const local = createRequire(import.meta.url)('./package.json')
const targets = [
  { platform: 'linux', arches: ['x64', 'arm64', 'ia32', 'arm', 'ppc64', 's390x', 'riscv64', 'loong64'],
    name: local.name, version: local.version, route: 'gxde-computer-use-linux',
    requirements: ['Absolute installed helperPath', 'Local window consent; every input requires separate confirmation'] },
  { platform: 'win32', arches: ['x64', 'arm64'], version, official: true,
    name: '@deepseek-ai/dsh-experimental-computer-use-cua-driver-native', route: 'cua-driver-native',
    requirements: ['@trycua/cua-driver@0.28.0 and matching Windows native SDK', 'gxde-dsh-windows-consent@1.0.0 local permission and stop UI', 'Interactive unlocked Windows session'] },
  { platform: 'darwin', arches: ['arm64', 'x64'], version, official: true,
    name: '@deepseek-ai/dsh-experimental-cua-macos', route: 'dsh-cua',
    requirements: ['@deepseek-ai/dsh-cua-bundle@0.2.2-rc.1 for the full permission UI', 'Accessibility, Screen Recording and DSH application grants'] },
  { platform: 'win32', arches: ['x64'], version: '0.2.1', name: 'dsh-computer-use-windows', route: 'community-native',
    requirements: ['Interactive unlocked Windows session', 'DSH approval service and an explicit application list'] },
  { platform: 'darwin', arches: ['arm64'], version: '0.1.0-experimental.5', name: 'dsh-codex-computer-use', route: 'signed-node-mcp',
    requirements: ['Separately installed signed runtime; no redistribution', 'Accessibility and Screen Recording grants'] },
]
const candidates = (platform, arch) => targets.filter(t => t.platform === platform && t.arches.includes(arch))
// Resolve published entries, never import a third-party plugin or start its driver during discovery.
export function discoverBridges({ platform=process.platform, arch=process.arch, from=import.meta.url }={}) {
  const host = createRequire(from)
  return candidates(platform, arch).map(t => {
    const linux = t.platform === 'linux'
    const info = { ...t, arch, gxdeWindowLease: linux, enabled: false }
    let path
    try { path = host.resolve(t.name + '/package.json') }
    catch (error) {
      if (error.code === 'MODULE_NOT_FOUND') return { ...info, state: 'notInstalled' }
      return { ...info, state: 'invalidInstallation' }
    }
    // Same-version copies of the registry still own different exclusive slots.
    try {
      const pkg = JSON.parse(readFileSync(path, 'utf8'))
      info.installedVersion = pkg.version
      if (pkg.name !== t.name || pkg.version !== t.version) return { ...info, state: 'versionMismatch' }
      host.resolve(t.name)
      if (linux || t.official) {
        const provider = createRequire(path)
        const peer = host.resolve(registry + '/package.json')
        if (pkg.peerDependencies?.[registry] !== version || provider.resolve(registry) !== host.resolve(registry) ||
            provider.resolve(registry + '/brand') !== host.resolve(registry + '/brand') ||
            JSON.parse(readFileSync(peer, 'utf8')).version !== version) return { ...info, state: 'incompatibleRegistry' }
        const cordis = '@deepseek-ai/cordis'
        if (provider.resolve(cordis) !== host.resolve(cordis) || createRequire(peer).resolve(cordis) !== host.resolve(cordis) ||
            JSON.parse(readFileSync(host.resolve(cordis + '/package.json'), 'utf8')).version !== local.peerDependencies[cordis])
          return { ...info, state: 'incompatibleCordis' }
        if (linux) {
          if (pkg.gxdeComputerUse?.launchBinding !== 1 || !pkg.dsh?.bundle?.platforms?.includes('linux'))
            return { ...info, state: 'invalidInstallation' }
          host.resolve(t.name + '/cordis.patch.yml')
        }
      }
      return { ...info, state: 'installedUnverified' }
    } catch { return { ...info, state: 'invalidInstallation' } }
  })
}
export function detectBridge(options = {}) {
  const all = discoverBridges(options)
  // A broken preferred adapter must not automatically enable a different one.
  return all.find(row => row.state !== 'notInstalled') ?? all[0] ??
    { state:'unsupported', platform:options.platform ?? process.platform, arch:options.arch ?? process.arch, enabled:false }
}

// Build one explicit, invocation-local Cordis overlay for a trusted local host. The
// provider checks host admission and a live channel before publishing any tools.
export function selectBridge(name, { from=import.meta.url, helperPath } = {}) {
  const selected = discoverBridges({ from }).find(row => row.name === name)
  if (!selected || selected.state !== 'installedUnverified') throw Error('Selected desktop backend is not installed or incompatible')
  if (!selected.gxdeWindowLease) throw Error('Selected desktop backend cannot enforce GXDE window consent and stop')
  if (typeof helperPath !== 'string' || !isAbsolute(helperPath)) throw TypeError('An absolute installed helperPath is required')
  if (!statSync(helperPath).isFile()) throw Error('Desktop helper must be a regular file')
  accessSync(helperPath, constants.X_OK)
  return [{ insert: [
    { id:'computer-use', name:registry },
    { id:selected.route, name:selected.name, config:{ helperPath, verifyBackend:true } },
  ] }]
}
export function bridgeConfiguration(detection, allowedApps) {
  const { platform, arch, name } = detection
  const t = candidates(platform, arch).find(t => t.name === name)
  if (!t || detection.state !== 'installedUnverified' || detection.installedVersion !== t.version)
    throw Error('Incompatible or missing platform bridge')
  if (platform === 'linux') throw Error('Select the local backend explicitly with its installed helperPath')
  // Neither official adapter enforces an app-name allowlist. Never silently discard a requested restriction.
  if (t.official) {
    if (allowedApps !== undefined) throw Error('This official provider cannot enforce an allowedApps name list')
    return [{ insert: [
      { id: 'cua-provider-registry', name: registry },
      { id: 'cua', name: platform === 'win32' ? 'gxde-dsh-windows-consent' : name,
        disabled: true, config: platform === 'darwin' ? { agentPreset: 'ptc' } : {} },
    ] }]
  }
  if (!Array.isArray(allowedApps) || !allowedApps.length || !allowedApps.every(app =>
    typeof app === 'string' && app.trim() === app && app.replace(/\.exe$/i, '').trim() && !app.includes('*')))
    throw Error('Explicitly name permitted local apps first')
  return [{ insert: [{ id: 'gxde-local-computer-use', name, disabled: true, config: platform === 'darwin'
    ? { allowedApps, permissionMode: 'prompt', mode: 'signed-node', autoSetup: false }
    : { allowedApps, requireApprovalForTyping: true } }] }]
}
if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const args = process.argv.slice(2)
  if ((args[0] === '--select' && args.length !== 3) || (args[0] === '--list' && args.length !== 1))
    throw Error('Usage: bridge.mjs --list | --select PACKAGE ABSOLUTE_HELPER')
  const result = args[0] === '--list' ? discoverBridges()
    : args[0] === '--select' ? selectBridge(args[1], { helperPath:args[2] })
    : !args.length ? detectBridge() : bridgeConfiguration(detectBridge(), args.length === 1 && args[0] === '--patch' ? undefined : args)
  console.log(JSON.stringify(result, null, 2))
}
