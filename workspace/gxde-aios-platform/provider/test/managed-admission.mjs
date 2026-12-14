// node test/managed-admission.mjs <isolated installed host prefix> <installed Linux helper>
// Registration only: use private copies and do not call any desktop tool or stop service.
import assert from 'node:assert/strict'
import { hash } from 'node:crypto'
import { copyFile, mkdir, mkdtemp, readFile, realpath, rm, writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'

const [prefix, inputHelper] = process.argv.slice(2)
if (!prefix || !inputHelper) throw Error('Expected an installed host prefix and its local helper')
const anchor = pathToFileURL(join(resolve(prefix), 'package.json')).href
const requireHost = createRequire(anchor)
const { boot, initProfile, loadProfileDirectory } = await import(pathToFileURL(requireHost.resolve('@deepseek-ai/dsh-app-boot')))
const { createLaunchEnvironmentSnapshot } = await import(pathToFileURL(requireHost.resolve('@deepseek-ai/dsh-launch-environment')))
const pkg = 'gxde-dsh-computer-use'
const stock = createLaunchEnvironmentSnapshot([])
const managed = record => Object.freeze({ ...stock, gxdeComputerUse: record })
const writeRows = (path, rows) => writeFile(path, JSON.stringify(rows), { mode: 0o600 })

function registration(host, expected) {
  const registry = host.get('computerUse'), tools = host.get('tools')
  assert.ok(registry && tools, 'the official registry and tool service must be active')
  assert.equal(registry.providerName, expected ? 'gxde-computer-use-linux' : undefined)
  for (const tool of ['gxde_desktop_list', 'gxde_desktop_acquire']) assert.equal(Boolean(tools.get(tool)), expected)
  assert.equal(host.get('gxdeDesktopSafety')?.snapshot().state, expected ? 'idle' : undefined)
}

test('installed profile loads the bundle, one registry and its tool guidance without opening a display', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'gxde-bundle-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  const root = join(dir, 'root.json')
  await writeRows(root, ['system-prompt', 'tools', 'tool-executor-native'].map(id => ({ id, name:'@deepseek-ai/dsh-' + id })))
  initProfile(dir, [pkg])
  const profile = loadProfileDirectory('n06', dir, join(resolve(prefix), 'package.json'))
  assert.deepEqual(profile.skippedBundles, [])
  assert.deepEqual(profile.layers.map(layer => layer.packageDir), [await realpath(join(prefix,'node_modules',pkg))])
  const patch = { id:'gxde-computer-use-linux', config:{ helperPath:await realpath(inputHelper) } }
  const host = await boot('n06', root, [...profile.layers[0].patches, patch], undefined, anchor)
  const registry = host.get('computerUse'), tools = host.get('tools')
  try {
    registration(host, true)
    assert.throws(() => registry.register('second'), /already registered/)
    const { sections, tools: catalog } = await host.get('systemPrompt').assemble()
    const offered = catalog.filter(tool => tool.name.startsWith('gxde_desktop_')).map(tool => tool.name).sort()
    assert.deepEqual(offered, ['acquire','capabilities','capture','click_element','click_point','inspect','key','list','release','set_text']
      .map(method => 'gxde_desktop_' + method))
    assert.ok(sections.some(section => section.text.includes('gxde_desktop_acquire')))
  } finally { await host.fiber.dispose() }
  assert.equal(registry.providerName, undefined)
  assert.equal(tools.get('gxde_desktop_acquire'), undefined)
})

test('installed provider: late tool collision rolls back only the failed mount', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'gxde-rollback-'))
  t.after(() => rm(dir, { recursive:true, force:true }))
  const root = join(dir, 'root.json')
  await writeRows(root, ['system-prompt', 'tools', 'tool-executor-native', 'computer-use']
    .map(id => ({ id, name:'@deepseek-ai/dsh-' + id })))
  const host = await boot('n06-rollback', root, [], undefined, anchor)
  try {
    const provider = await import(pathToFileURL(requireHost.resolve(pkg)))
    const config = { helperPath:await realpath(inputHelper) }
    const tools = host.get('tools'), prompt = host.get('systemPrompt')
    const surface = async () => {
      const { sections, tools } = await prompt.assemble()
      return { sections:sections.map(s => s.name), tools:tools.map(t => t.name) }
    }
    const empty = await surface()
    // Keep a real installed definition registered independently, after its original owner unloads.
    const original = await host.plugin(provider, config)
    const installed = await surface()
    const key = tools.get('gxde_desktop_key')
    await original.dispose()
    const release = tools.register(key)
    const occupied = await surface()
    const failed = host.plugin(provider, config)
    await assert.rejects(failed.await(), /tool "gxde_desktop_key" is already registered/)
    registration(host, false)
    assert.equal(tools.get(key.name), key)
    assert.deepEqual(await surface(), occupied)

    await release()
    const replacement = await host.plugin(provider, config)
    const safety = host.get('gxdeDesktopSafety')
    await failed.dispose()
    registration(host, true)
    assert.equal(host.get('gxdeDesktopSafety'), safety)
    assert.notEqual(tools.get(key.name), key)
    assert.deepEqual(await surface(), installed)
    await replacement.dispose()
    registration(host, false)
    assert.deepEqual(await surface(), empty)
  } finally { await host.fiber.dispose() }
})

test('installed provider: per-host activation through a native Include', async t => {
  const dir = await mkdtemp(join(tmpdir(), 'gxde-activation-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  const leaf = join(dir, 'extension.json'), root = join(dir, 'root.json')
  const selected = join(dir, 'selected', 'gxde-computer-use'), other = join(dir, 'other', 'gxde-computer-use')
  for (const prefix of ['selected','other']) await mkdir(join(dir, prefix))
  for (const dest of [selected, other]) await copyFile(inputHelper, dest)
  const choice = Object.freeze({ version: 1, enabled: true, helperPath: await realpath(selected),
    helperSha256: hash('sha256', await readFile(selected)) })
  assert.equal(requireHost(pkg + '/package.json').gxdeComputerUse.launchBinding, 1)
  const row = helperPath => ({ id: 'local-provider', name: pkg, config: { helperPath }, isolate: { launchEnvironment: true } })
  await writeRows(leaf, [row(selected)])
  await writeRows(root, [
    { id:'system-prompt', name:'@deepseek-ai/dsh-system-prompt' }, { id:'tools', name:'@deepseek-ai/dsh-tools' },
    { id:'registry', name:'@deepseek-ai/dsh-computer-use' },
    { id:'project-extensions', name:'cordis:include', config:{ path:pathToFileURL(leaf).href } },
  ])
  const open = snapshot => boot('n06-admission', root, [], ctx => { ctx.provide('launchEnvironment', snapshot) }, anchor)
  const withHost = async (snapshot, fn) => {
    const host = await open(snapshot)
    try { await fn(host) } finally { await host.fiber.dispose() }
  }
  const refresh = async host => {
    const include = host.loader.resolve('include:project-extensions').subtree
    await include.refresh(); await host.loader.await()
  }
  await t.test('two live roots preserve independent choices across Include reloads', async () => {
    await withHost(managed(choice), async allowed => {
      await withHost(managed(Object.freeze({version:1, enabled:false})), async denied => {
        const replace = async rows => {
          await writeRows(leaf, rows); await refresh(allowed); await refresh(denied)
        }
        registration(allowed, true); registration(denied, false)
        // Same filename and bytes, different installation path.
        await replace([row(other)]); registration(allowed, false); registration(denied, false)
        // Correct path, changed bytes in our private copy. Never change the installed input.
        await writeFile(selected, 'private non-program test input\n')
        await replace([row(selected)]); registration(allowed, false); registration(denied, false)
        await replace([]); await copyFile(inputHelper, selected)
        await replace([row(selected)]); registration(allowed, true); registration(denied, false)
      })
      registration(allowed, true)
    })
  })
  await t.test('stock launch requires an explicit usable local helper', async () => {
    await withHost(stock, async host => {
      registration(host, true)
      await writeRows(leaf, [row(undefined)]); await refresh(host); registration(host, false)
      await writeRows(leaf, [row(selected)]); await refresh(host); registration(host, true)
      await writeRows(leaf, [{ ...row(selected), config:{ helperPath:selected, autoApprove:true } }])
      await refresh(host); registration(host, false)
      await writeRows(leaf, [row(selected)]); await refresh(host); registration(host, true)
    })
  })
  for (const [label, record] of [
    ['present undefined', undefined], ['present null', null], ['mutable record', {...choice}],
    ['wrong version', Object.freeze({...choice, version:2})], ['non-boolean enable', Object.freeze({...choice, enabled:'true'})],
    ['no helper digest', Object.freeze({version:1,enabled:true,helperPath:choice.helperPath})],
  ]) await t.test(label + ' does not fall back to stock', () => withHost(managed(record), host => registration(host, false)))
})
