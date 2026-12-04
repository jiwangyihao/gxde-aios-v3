#!/usr/bin/env node
// Native DSH seed/read clients and passive witnesses. Only the Qt clients reorder.
import {createHash, randomUUID} from 'node:crypto';
import {channel} from 'node:diagnostics_channel';
import {once} from 'node:events';
import {appendFileSync, closeSync, openSync, readFileSync, readdirSync, realpathSync} from 'node:fs';
import {lstat, mkdir, readFile, readdir, readlink, realpath, writeFile} from 'node:fs/promises';
import {createRequire, registerHooks, syncBuiltinESMExports} from 'node:module';
import {networkInterfaces} from 'node:os';
import {isAbsolute, join, relative, sep} from 'node:path';
import {createInterface} from 'node:readline';
import {setTimeout as delay} from 'node:timers/promises';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {gunzipSync} from 'node:zlib';
import net from 'node:net';
import dns from 'node:dns';
import dgram from 'node:dgram';
import childProcess from 'node:child_process';

const output = process.stdout.write.bind(process.stdout);
const diagnostic = process.stderr.write.bind(process.stderr);
// Native logs can contain login capabilities. Only the private ready frame carries one.
const quiet = (_chunk, encoding, callback) => {
  const done = typeof encoding === 'function' ? encoding : callback;
  if (done) queueMicrotask(done);
  return true;
};
process.stdout.write = quiet;
process.stderr.write = quiet;

const generation = Number(process.argv[2]);
const version = '0.2.2-rc.1';
const letters = ['A', 'B', 'C', 'D'];
const titles = {A: 'F124 Alpha', B: 'F124 Bravo', C: 'F124 Charlie', D: 'F124 Delta'};
const orderingMethod = 'workspace/insertSessionBefore';
// Release fingerprints come from public npm tarballs, not the installed runtime.
// Each archive's sha512 integrity and npm ECDSA registry signature were verified.
// A tree hashes sorted relative path + NUL + sha256(file bytes) + LF, for every
// published file. Only the installer's top-level node_modules directory is omitted.
const releaseSource = {
  registry: 'https://registry.npmjs.org',
  keys: 'https://registry.npmjs.org/-/npm/v1/keys',
  keyId: 'SHA256:DhQ8wR5APBvFHLF/+Tc+AYvPOdTpcIDqOhxsBHRwC7U',
};
// Values are [content-tree sha256, signed npm archive integrity].
const releaseInventory = {
  '@deepseek-ai/dsh': ['01c5ccbb46dd5969a8a30401975e75589b4da3c242eafa0d76264e624a033738', 'sha512-ijR9UEVYkG15Q/Q79JzvzLBzQOQfc63VLr9n6flpwHPhr5IKn2UxthnSoto/P9l7qGd7pPvI1Ra6TW7LH3oKpg=='],
  '@deepseek-ai/dsh-acp': ['b540bc03bcb8ad958b7d069c1a992a72efef840c821c91fb5c0a21656922ec5c', 'sha512-z0NCGE6JcxcCocwiq4pCAt7qb4OHkpuFjw8hd8GvF/dDt6aeVhCvPQ1t4YsHOlttKXRLK3xf1F/9m7TS/gFt9w=='],
  '@deepseek-ai/dsh-acp-app': ['e13ea65de00ca5de7c44e286b08bca19a5c33e375f0c09a6ff207f2a3bb22cf1', 'sha512-teIkdUO/6GRmrPxNEUNeF8D7/1rJcwHz8mnQiNP9qbcTSPxCxCWz67v0/7npreJ4P3bDRv59oTijjK5VADAMuQ=='],
  '@deepseek-ai/dsh-action-cards': ['3cfa37fa389144da12ff73a74ed94167772d3f523250dd45632715aa461f8837', 'sha512-WByA9PbbL+N6yKWaYzm+c54g/E9sI7RVB8bOoz3lle738aE55ayna4HeS0cEKivzEKjDiX92OcJG436aVNZWEg=='],
  '@deepseek-ai/dsh-agent': ['492d583bd7ed49a5bcc90213f1ff17d982ae5903a53bd626f3fbd7c5fd322184', 'sha512-3zNf9+SRLKkzItWN83OAZtG1M2TO3fPB6vi3w/Z44jiXJioz1WoZJj6qFYHwP57i+8RmMUOWP7OBPpV9m/Sqlw=='],
  '@deepseek-ai/dsh-agent-default-model': ['57d5a10666f7f1dee87a137847bcf5c85e8ba5b72e6ca66b8f59c652529d6d5d', 'sha512-qrZSubpzeoPdVW4TmH3tzNYCdbHUgN5Gdd7521bpBW3GDaE9oGaAGYtMFBiHC8pfXJ1xGHI+mVq55rBUJ8OB7A=='],
  '@deepseek-ai/dsh-agent-instructions': ['513020fb8998c3670faba97ffbb771506e485f29edce00953344e189ca38e78d', 'sha512-Ne/yOw5ba8ONbVnHjqMmXxTxyOxmFehFj/+OicMbDyFmnva9qpF3kfL+BXfLMFnS+dE5/b5/W0VUdG2e0DnjFg=='],
  '@deepseek-ai/dsh-agent-loop': ['f44ca6ff73b41648584ed983249dfb11e60a29ae7e507fb1b4da304443baf87e', 'sha512-LsmoSB/wckh2bNVMIKan+6G3QlAYM9Uhthh+9ti6N5AXqFqR7m7gWdEbQ/MWks9DgjWw/EP6x943UBga+TADCA=='],
  '@deepseek-ai/dsh-agent-preset': ['4a15176a2508fdf55281a767338df7d1d356276b55d13e03a878e3476402697b', 'sha512-C2wJs4pG0urJ+UWGRC7F2dPgP82wJvyNW+Psl14c6MUdrVyR/3hn3oTPNPixi5eOlTNH5yHwUf5DmQ6y+y/BIQ=='],
  '@deepseek-ai/dsh-agent-preset-registry': ['9c1d225330ac2a4effcd9ed2f31929373f717971153b83ea90beeca51c76b268', 'sha512-ODRb9BSGJ1OPsZvYSjsVwQkIV/Cr4GxbwJmAAMagtigVgWrF7rhpbRwHKoFNXb8qTOVVMToVQGP+6UTeINonMg=='],
  '@deepseek-ai/dsh-agent-tool-presentation': ['6e010addcf5f18775657cd5f1a04f03da6c3f8e91cfbd48368dc3ab63cb0251c', 'sha512-5/b4Vq2bQiuJkBffnQiq/U2TPjJbrD+k89nM+XfMoOT5Jd6fcq/U3GhJyMx46QfOSHOxDeW4TLeaTbnpT4kNkg=='],
  '@deepseek-ai/dsh-anonymous-user-id': ['cbf847ab99a060ca0f23d7f5b2cf3410478de69b69b482f25d3a8db6c4dea95f', 'sha512-k7Gz3mAuTsrQ4G3rAG9SCGErZqVryC8hetflMs9vblsZpAhjBY3DnCAtJALDKk9Kj/wzoCA88cja9Tkwiirzsw=='],
  '@deepseek-ai/dsh-api-account-controller': ['0f9eb7cd7090c93446a05384a99e1c4c0f3a1c9f5aec14a6bcbe72471e820b07', 'sha512-ioZxz7yllZ58t/QV1xoltuB/slN1x1ldw4vd1Vl0lAiAY2C/LuJULcQiP0SyqzGEZdy8om9wXBUNdqHZjL7gyA=='],
  '@deepseek-ai/dsh-api-gateway': ['94713145c2b440fbbe3f4e5960ec51bb69c89d120f34496014a54adc9e5e66de', 'sha512-pVBKLnxB9D3VrN3OfmpTLZir3UI2sTydbOjsHe6Ae6o0Zi3TBBAyMmz1BsLygUn11jDWYKwKywftOgskWm8zxg=='],
  '@deepseek-ai/dsh-api-job-controller': ['00c569f69b661b4cec45cef81cc483bf74f24b6931c6b0c02e0c58b3f51313ed', 'sha512-SJPBWnq03BV2AYE1MTLLP43ybe8oKa9mwSi7JCzdSvZ96mMoEOtZgEe/Y4mEUoZIJh106utPyJvQMCyq69OfQg=='],
  '@deepseek-ai/dsh-api-remote-access': ['bf16f2aa0bbe20b4f385bf0e61d7bdd8c58f23250c0b93c936f6a28da3543d86', 'sha512-UupADKJ/D6yyZKzvN6jyKrCzl8GXWgYxYoHQ00LEIYSmLUVmHXy6ABoeKkm2GIzcMLhWheEj01tvfynT0vhnNA=='],
  '@deepseek-ai/dsh-api-remotes': ['28073e109f39207055e592534c82fc8b1b97f13309b4a77380f36d32729c84a0', 'sha512-LuToAbdrMBlZP+VACF+HdWIIyrcl9vWTdOvpCyyle4piITpKGUBjn5CsB7smS21/2fLqtoW1vg6MS97rTE30fg=='],
  '@deepseek-ai/dsh-api-session-controller': ['373fedb2988e984c9a0ea08b32adeccb21df894da48463337a29e33f4eac5ccf', 'sha512-BtAWPuxMzaEKTQWR2D4vNbZf+3eJ9Zi9Y2XFx843SJF/nECakC+QVXeT3WB+YguU0i+9RqEf4Fy/R7nXNfJOyw=='],
  '@deepseek-ai/dsh-api-settings-controller': ['aa5b7d87afd3bf3b090ae167aa2be319ac79bb8208c3b875da539781714117cd', 'sha512-AQ6dw6IkHAF2ObpS36e/m7ogoQHuYBcHegb0xZ7oHvovno80pvsOJD23iypN6wkPRmRxm/x/WTtbzKgjddtX5A=='],
  '@deepseek-ai/dsh-api-terminal-controller': ['30abf50d759cec8e31a5dc252965bf015e0b9ff719e8d9d8111574af4a4945f8', 'sha512-Ls1rA8Q6dmhC9l4X1yYBRoS96APNqFmfNE6hfksP9YcwvfMbQGk8tHlFbfxZdzcyEjVhjuCE3ZVYREvGdlGK3A=='],
  '@deepseek-ai/dsh-api-workspace-controller': ['c2ed39d1ba90552be7bb4e6da92a90d4da10ba3a7b5b5093ca1ea7e6c9f3a6f0', 'sha512-X1Uvm8HTA1624di5CUAxZxz+4QLy46Q2SFajyU1tJt98wlfarrl3WwGYGXjmu/aF0mmUHekp56LXr2oXb7hEVg=='],
  '@deepseek-ai/dsh-api-workspace-files': ['3b626fc87487c3962874c03f15f3ee21ada61d4ba02f98e56c891a3446307789', 'sha512-jmZZQuTuY8fwvdY619bKaeLbfScFJNhZdsPesNFquI1OPR+QLmSBnTIEOr/oSowAc4OyYHFpH+sQXHv56qJBAA=='],
  '@deepseek-ai/dsh-app-boot': ['d789f169253dc2e34217c822b808bff4a134a361760056ad2e8e590ac288604d', 'sha512-eDGdx7SySAOtj7IFZtU/DVMXkfI+6skNeVTtujURtZUEA0ZNaOmUbwT+z4EsFjkg5x5o8PRwtnsDg+GKk+nn4Q=='],
  '@deepseek-ai/dsh-atomic-write': ['215aa70ef160a339495ca72f137e4a6aafa3b65eb87ea228916183931e8f27f5', 'sha512-P9Ys/iN0WL6th9jB2uOsiEXaR3Kb/oVbiI42VPFa+AxtIhj4vYF6Tx8MvvRSxzDDxNWPrR1dsAuhxtI2pT+MVQ=='],
  '@deepseek-ai/dsh-attachment': ['ca0146b05ee1381bccd86259f630af3a96ad66414365428f0bab17000b006afd', 'sha512-iXw72OnKY95NYN9a6nHse/b4LbTbpgINRV38zk1Q+7K0Qlm1qiMZ2NwGfW9Hz+ch6SBxI6L8NZiFeMnBjSR86A=='],
  '@deepseek-ai/dsh-attachment-local': ['d347b88ed7d0fa3e9e26e04e00232c0acd6fc1cfde2d2e4a0272e192489ab9f3', 'sha512-yPqKOcIkRYSzddwiuVul7PV7wzzlKSkqHqeEcWgSm2uA776bGiTNsrGZ/cyWIUvfyD++dBbcZKC762H86Gw4Lw=='],
  '@deepseek-ai/dsh-authorization': ['6396d037fcb39226daa0c73378667c9e61acbce57c69759eba7703cd68850aec', 'sha512-KS68ImrrBKlRbFF5O63qtm2Cqr9JASuv/ZgFLQawSaVDapK6159Cu/YqWzz6g7lBSeASO6tL3Q5+uIvlzKzscw=='],
  '@deepseek-ai/dsh-base': ['a66a51a87deb38caa6b128e1e9bddf74fd01dcec92a2d12022f1e90de7ac2cbf', 'sha512-PZZkUxBaZ8zjyZaAQ4/ZeHMyB8Mv+VSe5KUmRkmPwiuQ1rD5ZNE0DUemV4Eu1jGZ7v9TYHENUWlyzSy9NhDAkA=='],
  '@deepseek-ai/dsh-bash-local': ['4556ca0bcea06a3e6f0df40e913f6d348cc96e5e87df4f191fc4a551bd2be75c', 'sha512-IWqJ1I0ZRDu90PUVU+WRK/pa6JZoD9EBqS6t1HU7gHhaf6OJ10yaf5oJEFIXm1JytMCiSXnuZYNwkn5GJqsDhQ=='],
  '@deepseek-ai/dsh-bash-sandbox': ['a2462156a717c31d18a21a64fc068f2fc46d8ca310545c07ebc0f913639ec671', 'sha512-Ejg90UK4bruojxlPy2qhCWgpUXZR3LFr97CC6Y/ZKvIXeJ1RqTJ86aYT5NOd7mbkH54Rs4Dk4Vb/2mrcy90bwA=='],
  '@deepseek-ai/dsh-brand': ['a4ac604d652f9fdcc40f2166fbcd1b88741c9af7ddb350c439ec708dfc026534', 'sha512-ShGNEmNuEQA+bfkspWC2kGrdbrM4dFNhqlrNHIWsHO+PgVH1KoTKTLSraT1pt0A8YYk/moKE0gL2gY9dNBU+rw=='],
  '@deepseek-ai/dsh-chunked-list': ['88b89efa84ea8bbe91c23afd41ae6d290926abd544394221861e70423266a60c', 'sha512-j+dDDoMdsMbRzHQ1P6wn1otxDnt6YDUNfGh0SuW5vuCr0nJ3LJHCv2sLdXZFKSyPBIMiQToo5A9sD8ostZaV7g=='],
  '@deepseek-ai/dsh-client-connection': ['3c93a7940abac645b7c4b263336a03ca90ac53d8082fe6b5809452bebb65adb3', 'sha512-GuUgWVWP3+ngXcZhU9ctzVxD78owjP1JVIbXNIGJm2RW9avhBg3590x95EJNPD4YIFuOISg72q8pbXT4Nd1UMw=='],
  '@deepseek-ai/dsh-client-file-upload': ['e410e6a8cdfc8f4d9733f88cb63824a66d46a519f455a8a80f0bd93d414818c1', 'sha512-MipvUhc+bLgexDff+vFNUZodd3WQ9Q+OZnYW8kAv6MU6ieSRUeVxgGOlNsM5rKVZNjxDmmzXaXeXq2d5VnvTTA=='],
  '@deepseek-ai/dsh-client-hmr': ['a33633355c9f365f9a4928917ea3ee3e779b18e6c696a738c99fa922acdb397b', 'sha512-dlILPrsFR4bpNbdaPiJmoCsnjnC4Tf0PAXRMWGhCzL+kQqxh1jpYBq6lwBSwNkt0ZFihTsQ6nmhDy8l16H4NwA=='],
  '@deepseek-ai/dsh-client-locale': ['c8b13ff2faaed18de43cf44895117378ad8d3594079ad2bdb7f0bbf730573553', 'sha512-ng+uJSp7xNZiFZQaT3FC0GbYgLTMaZHIIxAzY14Fcn3nV8Dcrevl+IXryeSPElITUyxT+X7av2t16NvFGpvMMA=='],
  '@deepseek-ai/dsh-client-modules': ['6d976bd582d372ba7a383195ea3dd256b29776fbedce8ffff65c6007ad10d162', 'sha512-jNbGRb71sbYOwSKsC5Mf7XzEGInn2SUgnKApNoeTTlSwCUQ2h8BWb2NHijevcYEmvd/xBnYdMxU2DagFZ2+NvQ=='],
  '@deepseek-ai/dsh-client-product-analytics': ['81e7f9526cd3acb636fdc797d1f4b4a6e839687c7d6ff47748f7114d54f75213', 'sha512-/o3yb+pkMfSbzbqmSdfgx6pUupr8MrlNHkUC/SkFEaKz9rzSKQmBfPSttmsAe6LuW/dTOSF9EMoUBnmGtyQhEA=='],
  '@deepseek-ai/dsh-client-resources': ['9767dfcf43870ac4bb9e6cf7db1dd39f1f84def3464fb3d26fdb37c5bf1bb6a8', 'sha512-kZSHdtyOQdqU1v54eWtOu0ZO2g23WoH1fr8g+1hj4WAu9jgCPndbAqbX050N0XBKYvbNPUKUNOjzjC05/ENNOA=='],
  '@deepseek-ai/dsh-client-shortcuts': ['7a7163bd4d0d5b96f6836941b1fdab98579579a4a4e816b1730087af10dd22a7', 'sha512-fK45dfB10Lkc4Re5RsK8FIxNFid7I4hyMMPuRvwvJp2C/8yUWPiGrXYe2PhP9HRB6GptSHsuP8OVjWVBKSWvMA=='],
  '@deepseek-ai/dsh-client-ui-action-cards': ['21e35f37f888f63983bbb8a861cbc0461cb80c738a9bbcf419bb0b564336de2f', 'sha512-n43vDkIbRc+08givsxroJiwNenOxsvo6zGY8zJr57fCqLWR2oIF+uMexMG6O+IvtLYyPmzKGVkjEnllrs/ODzg=='],
  '@deepseek-ai/dsh-client-ui-agent-preset': ['021074f1e23802d24f79eac2f29cb756f660708c0ed4814d71f7271627d54236', 'sha512-Zc2O3ghexWSPOXVzKB651U45+bKfZsMCN3dtUTg3C9f7akPYffZyrv/MtkpvbqLfx9t7etLcnmJPoPJ92TaV4Q=='],
  '@deepseek-ai/dsh-client-ui-approval': ['fea7e5cb48130450f0f79c93bee55ce8ba5b161c504c46155714466a0875e99d', 'sha512-dbgCCt47dyIU2zkd47wORAoCUHJFyD37qfjpK5HVdxzYsrMK7R6a0k8IX5ct9rpsAW7CaDall5HmGOMaa9WPeg=='],
  '@deepseek-ai/dsh-client-ui-attachment': ['726fcee7a52a5be7f6323c839357d9a8b335298c11eab573daa500d5f80e1569', 'sha512-ZyDAkBLF0mjtOQOe3Qu+BNkB3JghLro/q247VLKugxnRfbMwRBr4LAXU4RzmrXpXpUyo/gxJczHIvoUO8fzWHw=='],
  '@deepseek-ai/dsh-client-ui-brand-official': ['3f8ca7a924373df125beb5b51ac89c202623bfff373a4ddcf3bb3c99c9eedb8d', 'sha512-sehw9bFbDjO9ct3pfg0A+mvY5ZTks+4Y5EaUaZmfpNp2QK++JO3CeZZruDM/GyvV1DByCrY86P1C6dR0vNg92g=='],
  '@deepseek-ai/dsh-client-ui-chat': ['99c28f22ab6a565df8551181becb3ba117b4e80b181851a877c8627ed62a5055', 'sha512-xyPgqo3h9J2gxVLBhRH7kag1MDhqgjQJagP+TSHSISJ8afMG6GtsmTeyArU5ITZeu8luNuWdb5jMBKmsjPOTLw=='],
  '@deepseek-ai/dsh-client-ui-commands': ['1656d0fc63a3b1e673e68319f34a70feb7534a85ae89abfadc16d89851d73980', 'sha512-Sic33XEXROUz6tWEhlZSGeAfV33wTsW57wzgK++1RuWGoTD2RhvS9ZRMgw/hcaaaQGaiWyCSuzLZOXfBOsSiYw=='],
  '@deepseek-ai/dsh-client-ui-context-menu': ['a6ebdd8fa82962d0c1ea97ef1ff1a24dd89006c58216c5232d3fcf9f5c46ddf5', 'sha512-KpLYhPFFRQ0IVNhfBfdcEGO7iWYrPX3kXfSqrsaleyV/MgmpNwhZy0kaFzU7eE0cz13Sa0UWqJb1YihmdwI5bA=='],
  '@deepseek-ai/dsh-client-ui-conversation': ['ac7d8d1c7a3c9a20da32db42c761e333f9d8b6ae8316c24095b0d9df8f8aff08', 'sha512-bxxnfa7meTpRAm6ErErSkVWi/IBVNt7LGg2StoH85wknvIn0jVShg6wqPwCbei6myR0/C5u17CjiBoCqAvsviA=='],
  '@deepseek-ai/dsh-client-ui-cordis': ['4c803e0b88eb5cf63e199099e6b1aeb4e453f381f3f54138f586dc91de23f19b', 'sha512-4ar1azxWbOUJxszUbqnH3CbBXTnbx4FOKqY1gBEE1x3IlCcsbEeRLOtO7vO7iammxtOPtxXr5+Z8PNi3n4Apsw=='],
  '@deepseek-ai/dsh-client-ui-creation-recommendations': ['c12eff56943fd6c5238c896d5bf118c1a955cd1bab4661f6371ab7dec23aa693', 'sha512-Hlef2B78JsshoPbLUG6BM7d4JS96EfTIpTsproUFeKqgTgXcO47oFNcHAT7yYV8QUJH+1nsVuWm0VRoLbIBGMw=='],
  '@deepseek-ai/dsh-client-ui-deliverables': ['576871d780464158151c9668c7a63933f9be752a5ca8a08c09958c4b943b79b9', 'sha512-gprlC8h1U4+Q/8X5rmw6M4JUOoi2dWoGao3QSb6gC/gQunKs6ByfzSy79VsAdFudLGoIa6RKb9/txZ3wGIVlcQ=='],
  '@deepseek-ai/dsh-client-ui-directory-picker-browse': ['69ff1dddee4a5802c8366d626955324127ba2ad4f6f22912148c0ffcf36a9ba2', 'sha512-H3Y8hAb/5TCh0rkqq1JDFDeBte8YWoyxB46rOjBTQIFW7gmaJnsBOTP8ObmR56Ndpzz8JkOySmVClXCDD8PJYA=='],
  '@deepseek-ai/dsh-client-ui-directory-picker-native': ['5fffecba2b622f56fbb5836c6a3b588a52c511c8029dbdf26ff5307978d3a377', 'sha512-yT3c5pNn50GVm18E/aJWxj2pgs9DUt2mFKBMlfLOwustRT2zLQtfTg4srW7QMS7Q1jBxjavX448UqdS8fX1TRw=='],
  '@deepseek-ai/dsh-client-ui-entry-customization': ['2f038d134c9ae6849a0ea108efa8add39e8f5f997204ed0b15bb0f16732b1f32', 'sha512-Z+rPAdAVLgjkz5byTWIKb9g37vGHHJkjYMtE2fACdaB5g9/DpSivvjSPcODZ5RGKpT95LURAVjmvg3uQNrK9QQ=='],
  '@deepseek-ai/dsh-client-ui-file-actions': ['6852a5391565dd6326b82545fe9a9a63d77cbbaa386b668d7d51a5b481ec990a', 'sha512-S+A/paMumirh2V89M/yOrmsCJELMaooAzqNC9k6bNWv36NFskYqBlF39lFFkdsYVtZki7nwo8DSwsiVI2PU5cA=='],
  '@deepseek-ai/dsh-client-ui-file-drag': ['1699f4a4fd33fcd1288687411cfd53a5cadddbe65df6b81a5cb0f86bfaad0f56', 'sha512-6+DjotDcgsNPuN2nhOSB7qx8s1heaI5vbmLbUTAbp4TsWufjIAnHuf8dXwpClXQhz/hfjsr1xgwlr3xjYSIIQg=='],
  '@deepseek-ai/dsh-client-ui-goal': ['ea2ee9ee5f88df96c323ffe4524105662c0424216ad104516942521ab2acc9a9', 'sha512-4d2VOrI/b2kiUwyI8WIKjr7KDOQNk1chCVb/dj9zBpm2YozFRN93J9dYuaTzA2fUbBfJMzwwsrcsz9IJtvRmrQ=='],
  '@deepseek-ai/dsh-client-ui-input-trigger': ['93d949108423390fc4ac29d2a6c48ae8e57b67c0466a3ff50e1fabfc65311836', 'sha512-4q9Nf1/1HG+s71FWCVQcOdvzA1zLIulnGVyE9+GeUuOZQXuDol0mKOQIURrg29ssP4wncDlt8gBGWbzmd/eWRQ=='],
  '@deepseek-ai/dsh-client-ui-jobs': ['d6c499194b28a5293c9fb99251431ddfe7cfc0a33b23855dd72e76c682cd7461', 'sha512-qhwPE5m/blL/AbMyDy+siJ7tG/qAIUcQKJYseYKg8UMZurfxZcz2XPyqiDtBl4Rc/o1S82O4Nj2DEkmWQMkpKA=='],
  '@deepseek-ai/dsh-client-ui-layout': ['9da061a5ca6d22c08fe61556b52b6e66de7988310f1d8f361713cef2631a614a', 'sha512-bH8Mz7LVfN5UDSQ9YnC2J480myiAzUm3CvyKBzF5jgmPCSB6bmANg4OduFdK/NWgt+vNBLAznBh3ZQgvVEtg3g=='],
  '@deepseek-ai/dsh-client-ui-message-feedback': ['9c24e165fbce44facc6f95f72079b7cc8eb4cc5cb1f4e70403e548d49f3a507f', 'sha512-cJ/OjLcdtwaL+FTO8TTpCGjw/GRK9lHcnTgA248ExLPaKeV4bim2tBvbim+Aw6ECVfW/G27V+suqnCn+0j0BpQ=='],
  '@deepseek-ai/dsh-client-ui-model-selection': ['a270f708dcc1e56b0266c323e8a4048462dde937f52841d2d8f782618384fc9f', 'sha512-F+Unm70Uy/zvRenqBh/pfcvZI2UkOC7UqKseuxpTTNk1Ly0L39qiHHhIOQUNDN0m4U1ocPFzDXD2ybm8GRnk6w=='],
  '@deepseek-ai/dsh-client-ui-open-in-app': ['98efca1078bbf199e51d49bfd8001d56b2a451699f008e5a894bea12682a544f', 'sha512-uM4fp07saXyyENTQ43IVsi6HBdSe8YCxye0Mgpw1zhuH2+tSnylgx7peaQh81eKWh+JCmdasqm18Jf0mBeqpFA=='],
  '@deepseek-ai/dsh-client-ui-permission-presets': ['332542fddf1b784e45fa6f9677e43133a3d87b88ac7a31e469c41bf19ef7a74f', 'sha512-IwWZb+w+n+KHc1hBGbLe0dsqoxkf637twc66y8AJ3qInGUoGVUl0VeH0DsrsqhIhO1L4k8xADtoR5zGyEXdaJw=='],
  '@deepseek-ai/dsh-client-ui-plan': ['c0bf146a7d191e2ddccbac8e6aad8f58137a43b80ba000f57d04659888449141', 'sha512-mFbTOYmGInSEFn5MoKIjkcpjTbsBHcJIOOTdp8vgR3YHdt10uu2DRSs43QR4YWFtrQMQgDyIiWVqcVfW+SyD9g=='],
  '@deepseek-ai/dsh-client-ui-plugin-manager': ['28e12ce3fa59a727f894fb3044098af5fed922f8a87034d009949fef49ee0403', 'sha512-7BK/GjW28g8eU2dY8AHx/mD2Hv+wZXAJ6XU/3j2D1Pef2eOyZyiO4o71rMPaQUBzMawujpoIQj/MgOvu3hHcIw=='],
  '@deepseek-ai/dsh-client-ui-plugin-market': ['61d941ecf59e5017ad4ca327b55f3da162ba2aa5b01a9531c8addeae75b8210c', 'sha512-NgYWTWZaVDXGfXbuUzHZna7saHJCdP4SFb4uOil/HV9fKSPKunkVTA6Y+JdkYFQVPSOIFuksyS7RPFFR0TZ1Wg=='],
  '@deepseek-ai/dsh-client-ui-plugin-recommendations': ['2a1c0d0b70209fd23180cdda685cb04b0e9f1dafe8fad84779951dba41a49aaa', 'sha512-wioUOf2kZx01scCuKf0BZsQIX/uWGSVBeJE05ZEDKYy2FPP4/6Mq++kGNJTrRWdGDoXrcTH1NDcjMs9cdrwBBw=='],
  '@deepseek-ai/dsh-client-ui-reference': ['ae4dbd2e4be3b175cbe8af9dba73f4062a161b10998f54c74407853c8ec19074', 'sha512-tKN0rtnHFf7SamZViH+taBOg1gB2B8g2tKIjKtN1O7xqQFp4aIo9KCtPnOg5xJaESfG5sYSI1a9WbzQPeQ/vFg=='],
  '@deepseek-ai/dsh-client-ui-renderer': ['b59ead70be9dfe8dbb818e13d4004f9016631856ca845df940469ae1ec6c9e88', 'sha512-99uRdt3Zf6SUmMSFrXKM8XsBJWwDKLt5S1n8Yb523520JZL/bhBUV4XTPnVQkQx76wMtDuK77Sh0JcHQRWngvA=='],
  '@deepseek-ai/dsh-client-ui-schedule': ['926aabba6f468ae63e3f3f86a5bb4e72498376f4b6487d81bc411abb4d2a4b8b', 'sha512-ndbR2pn+JyjlI+Sggw4n3WJpJDnp2g8I8/h8/Cw1LsQZ8Tzf/Mu3KRfOng8/mxyKcM/pNvGTZ1A8SIgL0qg/4A=='],
  '@deepseek-ai/dsh-client-ui-secret-mask': ['4490ddc1a3c7e579e9771108175399aad2daaf2e6405971523d31dc6e00595dd', 'sha512-HOl/rWWE11mEWzdblDxJv9yL0/gilocxlcTNeSbfWTuZsQrB8StLCoxwfCVU3sHnSJGcObzcHGbChI687RTz6Q=='],
  '@deepseek-ai/dsh-client-ui-session': ['431ec3f9c81a5ecee1814ac98e977b4eef2f839b41c51553280c15a607f161ea', 'sha512-hha57a0toGwI14X7RNM3hxkb2v4Kg6uJek1wthgDGC5znV4DKXE/dmNS+Riq4yhhEnmZQQVMSNp9MT2fmcfZGg=='],
  '@deepseek-ai/dsh-client-ui-settings': ['9cc9c1d3b4ac191c71edf9096fc8238eb29a79dc24aa5d82fdeac8b26960c4e9', 'sha512-GyFmfYY08ls7uaQwVn7VWs4fJXiRTttI90sLLoGnOfime/RsoNtvFfjV6P9I2zqd+kyhm162/PlZOwxzkkLhLA=='],
  '@deepseek-ai/dsh-client-ui-settings-account': ['917cd9dd00add04fa3d1ba059839caed04704387a830e2318b9a980319dc125c', 'sha512-lqUd3fEaEYB9q9qCM7dXxS0VWn2Hmya0YHEdvvKc/8bcWO0HRqYncvE9MS4k734oEPMrq/K3L+BjjxCPO2aMWQ=='],
  '@deepseek-ai/dsh-client-ui-settings-agent-loop': ['70c81815f6d5a96ae16dc000cfae576e66fade16c5e3322520abd9aa66c78e20', 'sha512-707xs86CO8e4jG/nyAwaZDLZdQ5J42VQ7yKJeahCGfy8HzIhr+G0JKvbs62YbXAGc3eZJgk+5GMaeL/grGXs2Q=='],
  '@deepseek-ai/dsh-client-ui-settings-general': ['21199d5ead54080f5a0fc99ec65958616678006af33b605c5bb6de1991cb8d19', 'sha512-ht85MVguw3SPqmpf33TCihJ36dxjiJLDgBT5LUc7zNyYbh0P4bsdVMnRa2X3O/5OtUkWbKb4gNcgZ6e1707cfw=='],
  '@deepseek-ai/dsh-client-ui-settings-models': ['770312603d4ec5b4932b1544d4dd344d0dc69ff61c4b2d42d18c2acc70c9a80e', 'sha512-fIcIYmuAuDY9KE+hbWXjUISARBLalViNu7PCtbUsXVjw0nC5uAMLnr377kw6W3Pzgc59C5tOe44Jc6bTNiqdEw=='],
  '@deepseek-ai/dsh-client-ui-settings-plugin-inventory': ['30b6798456e3dd688f8a2e4f7212c35788d5a3736dfd32e506b9060c05e305c8', 'sha512-BqSkQ0xFkfd6vmYpRhfrdhmByIfELhxRrQ/5lj8bHF5iPl/u5X+BDnTjW88Kbo3yWVUVQjvVDZzblqXU5xxH2w=='],
  '@deepseek-ai/dsh-client-ui-settings-plugins': ['b0f507501ee314a5917ca5df6fedfedec48a48162bee43da2c47e6f4341285bc', 'sha512-IK1ecussCVsvup+B74YHyurck7NsDqGRk/sbISmFM3J4MYQgs+xLjOrNB6nW5L+XdR5PZ1gBrYLrPDcm/a9oYw=='],
  '@deepseek-ai/dsh-client-ui-settings-session-log': ['bf92768d5054f969c295a7945d4bef044ca65ab3921ded75c2ac6dbcd2769ee8', 'sha512-JMys/mV+jteqLgya5OL3ZjxBwiTojGp78EM+p+jOQXoL9wwar+mhErAb83KMePawxVKjDG2VBtr63zhgj89sXA=='],
  '@deepseek-ai/dsh-client-ui-settings-shell': ['08f907d8a4b81bf624e04bc4257d567e376a7cc149213e5adbc67e907a47da9f', 'sha512-qBKoAhf0zdm3Gy4m3TdiRO5UdbwYs0Zv25G6hsypORbBBfOFLnxYXEKFB/hCZHH7tz5kQKvUGB8lLdByKea8lw=='],
  '@deepseek-ai/dsh-client-ui-settings-subagent': ['050c5900b6a2a8efb25b89c385cb155151c6dbb8fd4f039b6ceabf8e0218344e', 'sha512-9QPBffR7mO62k8bXIMDBL9bzeb2skiYUmIaeM1in33vlhSIcip00Kd8Cr2NI8JnVa6HZi6dvbgGJxbINulKBnw=='],
  '@deepseek-ai/dsh-client-ui-settings-web-search': ['cefa4ea7680c585fa05fb2736521830336295f5b1876952f565d1b2037182907', 'sha512-Z+CSuK0nM+fk57jqPPso9uyCugBnqFHEvQDg0GDxSecBh04rJJbgh4X4k+zCOzIxq5C2DRF3JgXNsUmBnICHoQ=='],
  '@deepseek-ai/dsh-client-ui-shortcuts': ['0063980e1e81cdf666ae8d9d04bd61ba004da1d611a65f220036a8400bfd46dd', 'sha512-EY5sNY6d5TMwrshFITBnQw9JFG1BMNblXJNKS1P6e4EKiPrnYn6brydhjz6i7BiJ4yfgSFwmbh9jvqZ3BZbd3A=='],
  '@deepseek-ai/dsh-client-ui-sidebar': ['5bd74f52d96e113d92271504ffef1fc545ba7f120717cf25f553528c209906ed', 'sha512-B/DAOv6HU0IUtTMsOCY/c0O3IUV+8tbVzss9A5YhvBoLbVtJbB1kkTtu0lhrXk4KW9l9aAed3JoTZMzrMkrhsg=='],
  '@deepseek-ai/dsh-client-ui-sidebar-browser': ['7e21073b764b040a65cd8631dba88ac44133449f8271e075a58d1e9e0a9db251', 'sha512-ordH3iiw+8WYbFQIk9GOggCcMcc4uzjN30qpiHQmv/wPlz1KKH3g7aJJz903/gJ+TAm/49XxZtrH/mfuws24Ag=='],
  '@deepseek-ai/dsh-client-ui-sidebar-documentpreview': ['63d5bdadb720b8afd1281c158ebe55ee6cdb15efb613c5939b162f0db984a0db', 'sha512-Ozkd9K4SRHBenwdD9ULHRNKJ1RiWQmA7vkMvR9eEt4AlBDk8vTCknXvfy+15o+0sMEOvZFbTZvj/r7Kji0Mx+g=='],
  '@deepseek-ai/dsh-client-ui-sidebar-files': ['c4da7dd60f79e275b3adee14753f07f1bf181b6a325a5dd78b0ec048dddd1fa5', 'sha512-Vykr8fdFAdV8MIb34kuiZIVljLOwRA2AMoRXGKrC0UzG/jXakcEFAyW0N/DA/Ab9WVn9wHqjZn2KIfZ3nRbHBw=='],
  '@deepseek-ai/dsh-client-ui-sidebar-right': ['cf1b7d4c37ed534563470c6c1c4b7beb4d52bf24c37d70b00834ee778252ec7f', 'sha512-YBp8SbsvrBW3PtYCEHHssteCHbTie6zRDv8N6MXW55h3fkme5tYeDhjDINFnFrexRQPlGQJR7fWBLtgeD4nkkQ=='],
  '@deepseek-ai/dsh-client-ui-sidebar-terminal': ['044ce141ea3d6ebe2fff6d85a2b4f825087b455e9bbe98b0770e7532a671d207', 'sha512-TC/ocPw+ik/BAXvP384UJOq8KNcZwNuG4XUYpJa+KmyX+OLIOYE8R3PC6dWbqSMWl1K7Gs3oKZoQ/hSLf1Q/DQ=='],
  '@deepseek-ai/dsh-client-ui-skill': ['ef64cc4120231215e1123051cc828d4e29874fc0cc4eaf18715b8286a53a73d0', 'sha512-1yVRyDt4yoJHz8gBUvsH4tp8Rq+kvoOUfxdZ4k5HV7cdbxd9S6WF1T+AJ2JJiBaM8T7TECIdk5SOriGyeCBB5w=='],
  '@deepseek-ai/dsh-client-ui-subagent': ['0be13406f2cddd4181b49f6fab129c526092ca9acb06eac9585cbfe8ad8e98b8', 'sha512-tg9bsNiGB7VFxvYdui3Gec7qL4vRvtRdyFGTZRvMOH8CMaybJdWM2IAjrVq1GbjLwArjuxYLBbps4WrcsLL0PA=='],
  '@deepseek-ai/dsh-client-ui-theme': ['858f6bf19e03b4c2837f5dd9e5aad3e7d310beaa0081518e31588416e43ba265', 'sha512-iKBf0sBBO0eNddoJoo8j9uu7DPsq9+jimjWVx61GWpf1xuIRDFUShPhVpUCVLLTdn7xpMrj4hgf6VnFg2ivH2w=='],
  '@deepseek-ai/dsh-client-ui-tool': ['7150bdc50509f67b1642ce291a7f5ad5194a966ee6733a71afd64cd61d579f55', 'sha512-3mKhYw9FCdaBoiVkxnDEpInhf97sHoLFyM8phGkLtoW/VJn/RxakejnGw3VQOS8mv3RI2O/x9+J4FPQ8Mj4vFQ=='],
  '@deepseek-ai/dsh-client-ui-trajectory': ['5075a043d9e3a249266202db15b2b5031b4ba362573df3e9e51d4f46a64c4e57', 'sha512-I2nVYuu4eN5dCr1uzquUUxE6o7xXSs4XT8H10g/ffoOsbY5XFDhZFMzWW4G0yFN6zr4v2pJShFZ0VBPwVXFj8A=='],
  '@deepseek-ai/dsh-client-ui-user-questions': ['f0805e6313c743654766c27cc7c73f40621018d2f7aa89a2c11bfb0edf6fb77d', 'sha512-k5YmTQ8PYVAOyp81rw52LUwbe1sGj3rXU+Vh94c84q/R/fB9ZOA+hIu9eyGBWcLLKfiVeHxCUSLiBbW+AhzPvA=='],
  '@deepseek-ai/dsh-client-ui-workflow-run': ['22efaa2c39547a753f75f2fcce2242b163c315ec0648d3943db9f8ed1ba4c677', 'sha512-+TfCkYR3HHPI9gPYNAglUwKPUmpI3V1WbPS3tXZdW5kOuTVs/i5IHIjgjOnLT8A+Vre4vJHqXA8gv1Lmb4xuCA=='],
  '@deepseek-ai/dsh-client-ui-workspace': ['494238ecdb8445bf63e201486d085c04950cf74f60619b07904e3ccb4837a717', 'sha512-bNMWv2VyMNOLom5sxZv0AArhEQVphAeFGy+PYWQz/X+8vQhcfEoCHFleUmQzXKnmZM4GZFbNOU+K6rW4znxstA=='],
  '@deepseek-ai/dsh-cmdline': ['59f4ab85cbb777b0d901a14954cdd1b37d327f1b40678127bb90fe2985d2ab1b', 'sha512-vuXhqq0cW/VpH/IsK6S10BoG8qZYoskwIVW6j2iI+L3qwRGuXV2uhv1T9FiELfVYIsabof5+auUwn7EYfY76xQ=='],
  '@deepseek-ai/dsh-command-compact': ['f03ea0325f6bd695608c7f31714f7f7ca1f2c6ac599b24262fa4113c126faf84', 'sha512-XSvUxzQDJRDXgoUwfrW/Py1UKzEWyuOJDzY2s2XuvB+kbTgdr0g/zgvlPylqCeHKoyJxsecZd6irQXOr8U1YbA=='],
  '@deepseek-ai/dsh-command-feedback': ['0ca994c5de03dc2a76ad96f73ff9c5c0c6ff60414ad5166e16f5a5e89d5e8ea7', 'sha512-Z2HeCM6TGxcYovfism+hs2pnlsvcrJhPwt5JmPxyM1p7VASmhYkx3FhbhGH9QGI26iiJ7RTjO9TyXFMKsOJarQ=='],
  '@deepseek-ai/dsh-command-goal': ['c9b5a5208d129e58af85656ad2050251804d0c857f7e5a4bd2c81bf0138bb1fc', 'sha512-aRav2zs8EPD7AuHBqTdAFaaKtC7gas4uaN/OSO4aJRhMtaxRZ1Cjb3XfRUnYhJSQqeFVXM0CQUi5LmKs5d74aQ=='],
  '@deepseek-ai/dsh-commands': ['f90cb90810e377e096f6d34ab39d7dbdabba908a39f96ae6c7ff461b29beb9e4', 'sha512-k09pXprTPRbSwMzsbt0o0bFuD4RQQgjQ1lusL12zQ9H59FhurJj8yogaEpz35+H6/VTVr6qG20je2pdvZ++DuA=='],
  '@deepseek-ai/dsh-compaction': ['c24be699b494f6e4d000ab3de18aa61756fade6378bcad75fdaef5f09d625463', 'sha512-KWn/GpZ5adrSkS4O6U25gvVdtNG4D8tZ/xdUCsIEftveCJvT4R0s38PPcmIALS92jxHjrrCa6msVanW3lh1S1Q=='],
  '@deepseek-ai/dsh-compaction-basic': ['319890a972c5c6e1ffb6b107827f69eb7a7e4478cbac01917273590dbfaa4a2c', 'sha512-ShIWhiSXhUgIWe+mn9bAXqyPXyFWFIDLl46Z/ZW/TVVjbNd6ClvpDcLnmIJk91aCi3/7HjFDSOff5m9isqvzkg=='],
  '@deepseek-ai/dsh-compaction-image-offload': ['3479925a14ef639361e8284fa63b89018782f8fba77b780fb81e0247883c3095', 'sha512-xnGqqDYiM1zLqkvuRWzZdXCvjTbE2m1ia8T+T9Xd/LeE+p0yNvru3xjLLcaJdta13mBXldCDiZDXYeA30yy0gw=='],
  '@deepseek-ai/dsh-compaction-tool-result-pruner': ['03b5fd1adc5074efb0c4847d264f9fa75b9b18e35ec74b9d450b28a70916ae2f', 'sha512-A5wAxL2yd/CpJ4eIqNfOWOqNZccAONTyGM5eQn0Tjw9+Wcvu5vEnpAVe90z89MZK6NTbJEMMwQmrWsqL1dfM2w=='],
  '@deepseek-ai/dsh-config-editor': ['723bc8d53000b8da750f5638f338cf72edd9ffeaf1d51d3403e0803dde55fcff', 'sha512-RDuZgYqq7GtGSzlGgVvLS7ScLhkyvevWoyZaPywnEYDGgiar/EGbozJ+2LvzlSeNqDg9cJOkXu0fEuRQTmOmuA=='],
  '@deepseek-ai/dsh-cordis-client-runner': ['6b04ad2c956a1c57d0042bda8f3ab64470154a93dec9cdfdb473c26f2c0f4768', 'sha512-AEyfXGRvmJxvkAI0PKIkR5K1F8b87IcBxQI9At4FIGcb1ackzWa2zAweuuMaRbg5xIR7Kz11DSYUjhQ02ngChA=='],
  '@deepseek-ai/dsh-cordis-host-runner': ['7746fc67b17a9df4111aab0fa57366138726fd13a101bfea7e807c791effc05f', 'sha512-e+92CtfJqM+5GG7okK97Uc2XMVkdEWg/D0cIIFuX/KWqX842A8aRy1eDElMCqO+6JVwdqGWZ9OOztMqqh31TbQ=='],
  '@deepseek-ai/dsh-creation-recommendations': ['938a935247f115646f2b34c22f839217fb8f7dad394f4575f4850f8924abd28d', 'sha512-3JtBLXALOohc1FXALrT0hbKQQKDzVKOkpbj5Iq+1IFLzJCI3FuLO1RM8cunF8/Lsw47ZvJVlnrKmmM7nA342Mw=='],
  '@deepseek-ai/dsh-credentials': ['9d587a4e7be017f318dc41117b12ead5c48767259c4a2a296990f7027eaff726', 'sha512-yo6G/wjwFhykAFXJhRdxh+LosWoq5ULYf+zFG9Wreyf6oDQHGP+OHk13+XboNWBkqsUhz/LdWNRwuwFjc/1xwg=='],
  '@deepseek-ai/dsh-credentials-local': ['1ea3f10fefe00702e29c34f0e08255d967038d750a4c22dd0a9a94ec04e4f9d6', 'sha512-WwcTx8BE7WAFu+Zug0jt7d9C+DnnWy0Cs8o2yttxgdNBlAlT2KQesz4bCPKytDyPsaP7uOOnq4LQE+lBNUpFOw=='],
  '@deepseek-ai/dsh-deepseek-account': ['355332e7300b5fd1ac9500d664b30c0d7ab7a36bb4b8214e1a74d60298e8ff8c', 'sha512-qZI3S06Nk6uwWNpZ3xRSJX4p0DLzu86rlS81fyI/q/zBOkwDMZD2aBEQd/y5hoWPPVSe0qZj7iiOJZIt5l7pSA=='],
  '@deepseek-ai/dsh-deepseek-account-platform': ['509fc366d2591060a06be88202fdc4f301aef7a4ddc5d933288041a8639c205c', 'sha512-WlaiEThGHIJt272YSS1LF/hh6b/sOmi/TDMctpzgsbNLQ22YJDoft3sAT0fm8GetOuti+RT5bFtUkZ+izcU6cQ=='],
  '@deepseek-ai/dsh-deepseek-llm-api-extensions': ['e8ab106349745f3f19d2ffb54686a19a894ce5eb04d99ad8b2df7ec5725895ea', 'sha512-FFB11ipvdANjYPNZX6LwIRY6NSJFIOAr8GMpqiXy72Cn4zxujtJYawOPDlHzJqXXWtjfRoUClcMrZiCzT+0EaQ=='],
  '@deepseek-ai/dsh-deliverable-file-references': ['3ccad133ec9f33f1404d2a8fb09a87663660b999997cde83d86c444f947ab04f', 'sha512-r8eAuN430ekeWKqHRaK72THpJrp/WVq9lBkEqlUYZ84ZIeUDZjJ0KR+IiM0ChTfxzI/U1uAIYSWk3QQFuTvS6A=='],
  '@deepseek-ai/dsh-deque': ['cf7d448e1cdc436a254496cfc42144ca1728a47be55a23a4194c34194464fa18', 'sha512-ciG0ce4egv5qfLDLrrAHmUnlTXPqjW6jvsYTcoiDLM7LzZymFvk4chWV3GMV7VpHAzxzkT2wcdjnjSoTp2wdOg=='],
  '@deepseek-ai/dsh-experimental-agent-team': ['40a212c1a2300e4ef1577747d25358c1ab88498104072683298f0e8bb1082c48', 'sha512-CQ3AntAEnrUEgnDZRs1lfp9B6xycL6gnK0SRkgPePw8iKt9C/6bzX8M2cbPUbTltLuBI1GQxkAaQBGE4ZzvCmA=='],
  '@deepseek-ai/dsh-experimental-agent-team-profile': ['45e55624c83ee0499d2f2263e54c4bd21828d4fce56b7678e27a6869c682f13b', 'sha512-d6KFlTsLMZxvo3TKYosGfLhqh9nI+LkAmSB3sNHRidxG7IjnUr2ZNqXUusCbEAQIj4C8X6nEecszOD8I3MvwyA=='],
  '@deepseek-ai/dsh-experimental-api-speech-to-text': ['945243fd66875f39cbb59a38cb1d9c2bc661a1012cd29ff23f26ea0299bfe4f4', 'sha512-ULQNqAhr/Q7MmInAFRJ/6G1yggDb3wpevRskouZUIUyCul8C32rOKhfVkipQmJmJ1D5r8EIRYAemZAZjJDyLIA=='],
  '@deepseek-ai/dsh-experimental-auto-review': ['a8f4e337021678c01e7c6dfeb546cc102b206f0c500ec180294dfdc2a1696273', 'sha512-U+cWd+mwkVgvmArM7oBpP5QRoe0m18oTi/JuXKOd6grQVsG5RXN5gboahH6yams8eid1jYCyz0zqci7A/Eqodw=='],
  '@deepseek-ai/dsh-experimental-badge-skill-bundle': ['afedaaadd1bc0562cb9e79f6f95c3b06ddec2726386b34c19c24a1d60507d7a4', 'sha512-8nYlHpphYD4KGFqpUJi9YsSO6ZprrVgyJbT/9jq4spjnQyQyoH6VK3X2qHBkDDg1U4u8KLVOGf7bwOS1zDkw2g=='],
  '@deepseek-ai/dsh-experimental-client-ui-agent-team': ['b3fa234855626d19babb75db4d7d562ef9c4de06010df6de61c52d23cb7b6fc5', 'sha512-SRCMDumUmdazJwu28/BiELlLU2YwXE1svMMqmCUMMjPqdOOeyHjzOk+9igJB7tHdzgCNrEp+tiR3oQ6TaHzYqg=='],
  '@deepseek-ai/dsh-experimental-client-ui-cot-translation': ['267125e2f404a174b5e2044a8b72bc29e492a6eef80327d042b84953ccd4eed3', 'sha512-rN6pYwu2vssh06ogDEggGvsxflhSy1SooT/EDEE8D9kGP1NZ82YgwOEOclwprITT8ds+6vFST+7KUMONJh/vLA=='],
  '@deepseek-ai/dsh-experimental-client-ui-forge': ['f5e0264a55b2f4cf498be7999c6afba5d05d64cae54db4217c93155eb898487b', 'sha512-QvrSRUqAa2tL8FDi+kXM6kU/pJT5XaHUe0USTHKbTInZQp4+0JLfnuq1AvzfYaBq5IoQmdNMLK8Fgq7iE+PxAg=='],
  '@deepseek-ai/dsh-experimental-client-ui-stats': ['4891b8fdbecc2a7a8de0f7a88250d82f124c90e72116c89d7c6e2af80c1b1607', 'sha512-OZKpBdZuH4T5qZwgkThomuAenYUbYIUk6b2IDboP8uEzFyDjvognJH9v2oonfr+5yEj3zN2DngWmO1T2Qx1Xtg=='],
  '@deepseek-ai/dsh-experimental-client-ui-voice-input': ['dbed83bb48d9439f3be8313a9fc7a1beb7a4c5fb952b93688a9811d73d862272', 'sha512-KCByUkvnOwqms9ZBizTjSC4+KZVFySt+6VsAU9M4cJ4K1ihiPqYURRFDwB2C+J5OT7d8dyVfHi5/220L3hzX+Q=='],
  '@deepseek-ai/dsh-experimental-cot-translation-bundle': ['93ea3e6735d02503b40b131c76ece5d2f738dc0c2bba0c3ac556c91a869c8a31', 'sha512-5HOquL3iKidlJATbd9LqlLaz682QcyQuR8VLTEJbEwgcq6KL0hCJZ47WHF9XNkTM4McdFrd2TEPSDUl3yXNKIw=='],
  '@deepseek-ai/dsh-experimental-forge': ['943544427ddcdf864ff09a85986ee6d3fb2019dd32316a49beb56c46cf7ed15e', 'sha512-onlvUcaI1tzrc8qLjMTU6mAxXScml3GwBZsiAhRWgS47U4C0fY0OULqwgJxCPkakNfTkrkJFdGVxRk4NB2d2Ug=='],
  '@deepseek-ai/dsh-experimental-forge-bundle': ['f8c1c761855022ff0660676d11583a405a4c86e7004d0818b85b4b2621b0964a', 'sha512-8TjfM4OqN7tv8px/cp39TbaIMzTB5+3JrQDqeMJGNo56TxROeU9WuiUp0y6Bb0n2Y2EHZDsLp6eFAOoXFIJgFQ=='],
  '@deepseek-ai/dsh-experimental-forge-github': ['6d08d9e35bb5895fbd33645f27f32170b140bad829c5ac6145cbd1e8e6d990cd', 'sha512-KcMSYrQDh625jAHUhxcBzzLnNsjBlBdC2YDYsafEQ/Jz6OC9Xa44/EAdDn0MIgBQGpLWyYZMrgw78kelJj3lXw=='],
  '@deepseek-ai/dsh-experimental-forge-session': ['57801a2d0551aeddf3e69af930756e04f411f61d961eeb997242fba7bc372660', 'sha512-pgEznY/AMUSBe87GGDLeqMLInYQtcMSI7WDHfrRowjTCrGEMm6IMKjPrIGKGGPljM5SZ7LeJD9PZl4MKArcYGg=='],
  '@deepseek-ai/dsh-experimental-inspector': ['652b9e14af5b620684bfa31ee6bd588984a934c3001a29d0af0eeadec75660d2', 'sha512-yNnMBjCLNLKjM0XZR4/ARHxO7zT4iLrHp6FKP+VSXhCB2Ntc/ig67eMdwcMpS5wNBbaX/lLtfNx8DKZd8NSBTQ=='],
  '@deepseek-ai/dsh-experimental-inspector-profile': ['a724d4c70991ac3bccb08cbf19d46759484cb53866e2b446bfa8fd7bf19e7773', 'sha512-YJdvzFBXcR+i52GkRHXxaDPbyI0n3ERFt1gA9TMl0trtjb60SdfJWsW3v0J8Cb/qbYhcbEOCctQuWtm1sClmJg=='],
  '@deepseek-ai/dsh-experimental-liveshare': ['020c39ae7b821616416a7ebbdf9cb811e6c6c596f406e11f5164bd7d269c8fb4', 'sha512-+pW32aC5VDFJqFKe2s6dyWawWOF2caqQ5Vc2iBhS8TuYmQgqoqIeSX79FInw8lI5e4sNQOvgzPbUopsceF4WLA=='],
  '@deepseek-ai/dsh-experimental-liveshare-protocol': ['14e28c57d4e43ba2331e7b0d610f99c52013a8e34a85e5bdbebe75de6cba800f', 'sha512-Vd/xy4yrQqqqymFjBwMza6dYGOkQyxidjH6YORZktFoqVtfegysAvdnTiDTAtnZvMWfFP6m5j8oASU37H1j4ZQ=='],
  '@deepseek-ai/dsh-experimental-plugin-market-bundle': ['f08a07d53b34566fac4eaaf8e72b4edb816b76d30fee6d5e800fae93a1af9e9b', 'sha512-PQjJkfffU2rYdkbAd0Y26me8bfrf5MEBMgQGf+a8BEq6Dc31iCWWNcRd9mV1S1Tnzq4ANXjOaoHOJFVfu9KM/w=='],
  '@deepseek-ai/dsh-experimental-ralph-bundle': ['3fbc7375eb8bf22adcf06483b8069108767e17e13f78b831797a77c86fa36705', 'sha512-Q+TVB4P8WUozZxEpM3rCQYmm7VMsL+fDzo1PPlP2qoLWCYKTj+/S9o7M6PvkNLmY3vHKVSpM/WozSD3zwkQHZw=='],
  '@deepseek-ai/dsh-experimental-session-inspector': ['2735a30aaf5a7826b94b7bf5629f5b03f0067a2a1782a50642d4a7ada972094c', 'sha512-wQICLHlVDVZVWQVdQUi/OzwNg4FzF54qI9yNM8+uDbHE3NAg/lViV1jvFVCIgiBG2UnRfWDZ97TzjUrpRTYzng=='],
  '@deepseek-ai/dsh-experimental-session-search': ['4047d93b1496872d6d34fa2700eea8c42fa96c11853168af6be646159866787f', 'sha512-FroSkf06spXdPqGTAhMQRolD41QcQLyT7XFHHiawWByUmm7/AF6OPu1LUDVpKJ0ugVVmfGik3a3rhI6QT/4qFQ=='],
  '@deepseek-ai/dsh-experimental-session-titles-bundle': ['5c5ab97930fd1ba4fd316dcf8727a014bbdbe49a9f2c8b69ef6528efd4107b1b', 'sha512-QRSjCm7ftZy56GfhzTS/B9+bauAcIvZfdzJUY9Pbfxk/nwVXR5/7ma/OAdtO/nLhLJR5e3X4sl8gv76azSx++w=='],
  '@deepseek-ai/dsh-experimental-speech-to-text': ['cf8060febab1eb7bc048d5300e4b325fcb0909fb13b7afa73185f72dd294e955', 'sha512-f+SiT5LQai0HkXx6Tpxk4fh/3FeE6olLVF9IPb4/ZpQQ9uW8QONuCmcQElFLR16wE+LM2b63ZTmkyTLEBg3Txg=='],
  '@deepseek-ai/dsh-experimental-speech-to-text-sensevoice': ['7cd3b74dbe683db1ea4c522a7959a6e14cb97e6e6a18b9d993ebf03721cd88e4', 'sha512-ZrHJQXfKWSe6yYRJAutr7aq1z12jzrfZxckY/7cYCmG/tQom00H1tFhAcMlGuUq0dfDEbb6jszUaJDBpdGyXYQ=='],
  '@deepseek-ai/dsh-experimental-terminal-bundle': ['fd58088a5960a9bfabd2f614a9f3f62ebc29e81cffde4c73f5dc305136b0514f', 'sha512-GV6TmR8JQxWqTZUZQkBk+QEHFSfp5YhAp3Ll3VyqnuMxsrBPchha/U/zCwg5gr3xS5Emw8m7VeHQcHfhILg7EA=='],
  '@deepseek-ai/dsh-experimental-tool-agent-team': ['5333183fd5f5585a6e1e99d208c4e471093189f78badd612a85967794d4c3af7', 'sha512-DCQkIJ5IYy2mOupY8pphQ5jsBKEkpFf1YgWF/Z7s9TmKqJ+tSbj3TVy4v0R4f12bXKftd59Rpp2czotqLY2KDA=='],
  '@deepseek-ai/dsh-experimental-tool-worktree': ['3736c9a3a0a068bb54ac988377520858ac3bed67f07336af1ba5f71255eac712', 'sha512-9ir0TFYajFpN9FNZf+JX4ZOinYT5L1ckSm9/qM9Dfssv8b5SagL1wRGsY5HlS/eVLjLc0qDRMT5C3Fh8uDfolQ=='],
  '@deepseek-ai/dsh-experimental-translator': ['802247617105524e72fb6aba057f4cf0b44de2985fdfcd9fc7b703799f77d71d', 'sha512-OJZ6Arwe4BrlajCYQ9jYZp/qh9Xc5NpOnuJ6Cm7D3xQFtszCq08JM3hZWHqPk/Nq8N7IinnVYRCKS6b9VFoD+w=='],
  '@deepseek-ai/dsh-experimental-voice-input-bundle': ['17c32a158df818e72b9e9cc8aaa992832be9ae5cac71922761a8f0e6b07f975a', 'sha512-BAU792GWz8bZaVLy/4F+I39J+IkQq4+1Sr2ozqa2r5oQI1yKfV9FmuOQ5le1w4qBz42Ql1dXKi2jg7FgQRayxw=='],
  '@deepseek-ai/dsh-experimental-worktree': ['8b2845b74dcde43cbd3a122973fd27a0fde682db40c8fe0ddea99a6b9385c33d', 'sha512-QyRzyP2rzB6MMfLNEIUVTapvOj95HClE+ABD0TkqRZ1N+DfQf/5y5wBW7I9SxK4lgjpM/h/J1hpJRwXubgslig=='],
  '@deepseek-ai/dsh-file-reference': ['0726033fba33b3986c0a9e02e8591808c6ec121c3ddb750b4278d4ce5a7ab68c', 'sha512-6EtD7oQWkhyaeYwh9b2udyG0/YaGi5RQx5y6pbBwwXAiFqigq0Lg16aXSlbEntjqAfKpIsy2UlNjkpSk8i2HSg=='],
  '@deepseek-ai/dsh-file-reference-local': ['9351d4b37990fd2f57a4afbeae35d36c5de1e4ff3fc844691e56b7f61aed9d14', 'sha512-PDG+c7YRlXQ6WpulX9U8JwjhM22w6YlJZ/FhbziiHmPT3QLGgEyJ9zTNz+NDZ78ZpvHmr2RniZiAxpmZZAkXwA=='],
  '@deepseek-ai/dsh-fs': ['b33cc66a85ae9d164085a5a4b46c95671964c5b833ea4b53b14a5068ec1ee030', 'sha512-sbr+u+3dG4KAUdY7FoMLJg/gSE39gvgBMwmvVeR/6acNrlHaIducvnuxRUYAq2V0+NOVnG8fA9sdfBq2uGAfUw=='],
  '@deepseek-ai/dsh-fs-local': ['e9592f713e2a5849510c0c40e087a822cf8f28a19b03858ec2ccdbff1887983b', 'sha512-tibC9z4YJx7C6DhiWmTc9AYeF+GSh22XVaaDdumwTgBgvFuiNITNGn3E0DTL3skugB3MKnvAvrjybdveNQ7MmQ=='],
  '@deepseek-ai/dsh-fs-observation-policy': ['bc57e9dc123307ffea09c15091f47c9190a647b15e59d9f3cdf241020ae44564', 'sha512-4dU6Iosd6938nlU0zWEpnP7WJnVvQVr0tlOgQ2s2xN3HBB+TVPZGcpX1XUnWPRhIseIf/6xTiT6NFzKO0FcVFA=='],
  '@deepseek-ai/dsh-fs-patch': ['a6e917a9ee2fd8a601139baee4cd015a1456128be256656e744c5832145f3c23', 'sha512-I9uMZxHl+aB5zHzb4Je8PIT32+BMco6iC6nn0tMGa5SvfwPt8WO0Bj/HZIVqOhZIhVVtNL3aiA6YL/vxPB8dPg=='],
  '@deepseek-ai/dsh-fs-sandbox': ['4a3a84e471f8597714d5c865f57b5c4f34747635643eecd72b7b0d3fb812531c', 'sha512-fV1d8AuCoqePhjAj8MuoId4VrIJV2VN94/vh0I+frkP6FIGdgwROoA9u86/JPZVC6mbVB14eOTOWTaPI9Cf4nQ=='],
  '@deepseek-ai/dsh-goal': ['58f960b27794081ad98aca8d2fdf2b4b2c60b09d76ded6a2e8b258b87719b247', 'sha512-a3fGpLeXd5SF5vxNviX/w5UhzLaslUmN5As7Dk/SwkcyP1lUJK1BOZjpyNJxqz9OpAOdZygS9IqOWLkA+GPPjA=='],
  '@deepseek-ai/dsh-goal-round-driver': ['7040a4c8b8ed17b05b7e82e673558ab69617edd1223086b6b1f63d3ad6e64523', 'sha512-MF21SC+hBYd7xGj/lc8c4zeZzB8i5IBWBzFmhKSWx0qzBFASiiMkKiOtpDXNsiNFhNsLPnOgFDD5AzLA8fnGcg=='],
  '@deepseek-ai/dsh-harness-dev-context': ['f547454717b8d112a54b096988249cdd5a65830abf7fc2e7d2e47899bcf227ed', 'sha512-3dMi2WDWn2n7+NZ3UVMOT+dwn/KxkQfwMaKJUJ7P8IDxgLzTmq9vW9bI3kWOHRgdEeL0Qzzmo27EH+WmW2sxDQ=='],
  '@deepseek-ai/dsh-headless': ['7f40fc7a85496989e1211fea11d0bebd96c1994b80b74bbc9408ad3b9f3309cf', 'sha512-4UgsIFkrPJBauSMNGXd7EJ/ype8oI2bnhB/gdZ/w45VEVSVRF+8jhzW3D12oh406RUSzepN3NaG5PT1MSzMxoA=='],
  '@deepseek-ai/dsh-hmr': ['448e6d1ebe6fc9fc7a5b14719744e520f18031dc5a98f0a543c3f4a517eb2b1b', 'sha512-IgBhmIwWQWxBVO0dGjNwIYlWxLRIIFFt0JEEWVjj2Ctwiz3ek2Nr+guF/5qEWuwAU1dCupRrgHDzTPGJM0eckw=='],
  '@deepseek-ai/dsh-home-paths': ['f8e73eb57f15814d35c57d66f375e2d00020098265ded395cc1d10e6ff8f0b56', 'sha512-aSmGSng1Esg6RWkJtskFAU600qDmazzuto/QT0f2Tf3+qDS4yDTM68/YeWn/Jc5JxwvTJTc17njKCyRSXJhTrw=='],
  '@deepseek-ai/dsh-host-directory-picker': ['5b8161bcd7a3e0419d7b6eb9f7886e70d7d8fe570e133e3b95bcbf50fd4f219e', 'sha512-nJ8GMq9vy6kwusJYaFPtUV+cp7B808sgvIZ1B297HudFq4FcmBvfZeA4r8QeiEZcNoHOjFlUOiRDAyB+eLZp1A=='],
  '@deepseek-ai/dsh-host-directory-picker-auto': ['7677ab804817bb717cc5ed76634562b5a1efd24b57afdbf6d0a8736a1fc90c72', 'sha512-lh0CZudPoz1nh5a5qDmTa3A4omB7qLIWKAtCT7YsWTnjATVIfp3Qe9MuYi8fnlyFnAJ8eOn7FrijiwbJ/UXLKw=='],
  '@deepseek-ai/dsh-host-directory-picker-browse': ['fb8a6753bd5f15dcb2aee89f1323cbbc678e32f9f9e2ebed8054e1cfbd22a59c', 'sha512-qBOW8jMpOAEMEKF+9OPBzF/JcIFlHHEAe9q7cuCpodZrh901OiJOfPmr0lMCN9r5oBEc6sBjcRMbFteslILlSw=='],
  '@deepseek-ai/dsh-host-directory-picker-native': ['1d07dcdef5968f42ed6a6fcfecc1082fd48b545648def0753d5294061d187eaa', 'sha512-fSRlAqsR91+zacr86w9g5RFqVSZUHZWHnmxoz+rrPu1czdVLUEoe+SXIu2Fm0s1rTmk4a31y9l5Swd0yOqHpqA=='],
  '@deepseek-ai/dsh-host-frontend-static': ['c76d08374acc5652023a7e743e07d4ad63643aaab8b3102f6273bf1a7d8b0dc1', 'sha512-AVNZ0DJyI7aRXDNMokVhoV2EZaY2HxvOLHcJm5WfVQkSHK/SrA/5kb9xOFR0QN4PClftkEFG2a1IahCjZHg7Og=='],
  '@deepseek-ai/dsh-host-open-in-app': ['bae715bb66f1299867f5956fdb93ce053cff20b930c989ff6b0eae4362919990', 'sha512-Sg8IvpBi5bADgIonrwlWrpFxKJ5RLWXTL02oNgvkCOP36774sk0KAF0BhyYYX9KEWI4ZjrQYxzjaOwBx9//Lag=='],
  '@deepseek-ai/dsh-host-plugin-inventory': ['1e0cb6aec0f9dd5340756f09ddd6582ac42bd3cfc1a8e181f0d4cb7f37f6ed7d', 'sha512-Ok/uqKaXnOH0MPZkz3VmnlIgmiKcB5GqjGU3vL0vd1yZ/7+VV8AllaQbMPN/YBbKPdRna0thRRQtLHNqOTEy9Q=='],
  '@deepseek-ai/dsh-host-product-telemetry-otel': ['33da87790696d9d2d4b83d237f7836c1f4e53e3bf8312673dc9d02a67bf5f768', 'sha512-770EF+KP1KcJEghUke5E+8cLxs90kXPWrqTAPzPVg6s9mZPE5I++0mofU1aXnWlzV51406wnp0G9kMzTU3jUXQ=='],
  '@deepseek-ai/dsh-host-webserver': ['fedd6e7aa6476811b912ea9b55312d9b298cdf53a892d47ff04b185733d3f44b', 'sha512-+H7hrb6h/6OKjfQrvfryJuL4Ouka/Fj6LyTIxy5Pwsp/x5zyHEcwpYs+pBqJVKwa6c0IKJeSKKXUWKYjUYk9+Q=='],
  '@deepseek-ai/dsh-http-proxy': ['57af674f386fbedf3d2d954181e9c86f6f58ca320a14b9938a95f9b1ce2faada', 'sha512-D2kdq55p1UdrgW2vquUELqfyRl3oAb4lyUXKEPn3TsPzx8BRgXlVic/mxbgvncY7DXlw25dXJg9RG4/7iur9dw=='],
  '@deepseek-ai/dsh-jobs': ['0e90b4d21b26d4a76be48a4e2bbf02fed326b7c3afe1383562d9762dba34a69f', 'sha512-g/Ztd+Eb1S8gghwspjCcZikpeB4j+VstjLcuSVBpOG5xlnk5Xt+TJaKdxjnLvK9Mt70fmOgbiSoy8IXK2Qi53A=='],
  '@deepseek-ai/dsh-jobs-local': ['57d1fbd7542bdf562d657eaea4727137c72d13a72c39fcdc1cf74d3fbd67c0a2', 'sha512-iUS4emixa5jJ7jjI426jJw9rbp+c4875R77yp7g3rwEw7WNJkp1icG/jVGoRSJ7N5nSez8zbVxD1bSrrxn5b9A=='],
  '@deepseek-ai/dsh-launch-environment': ['db11b77be9d62b7faa11a86125ee04cf0b428eb8fd170d69f34aa697a4f4d0e4', 'sha512-LntAXt+qEUXnGsbUAs/2VAGcEf368ONvySagv/88amGkv+o0vYumZNX8JiAP+bxtVwnbspBg3jGlvdLyYPft8w=='],
  '@deepseek-ai/dsh-lazy-require': ['83d93bb794ed4beec5ee5510d91d6926e9cb73953306b39bc348550a8076fc0c', 'sha512-icLIohT9YaeF51votWR63lDM3xTPc8Mj0IsDI9CGDgTzcVgkSaAZv1q5YK+KfG7msV/mEyq9cU5zIk6Rlz8H0A=='],
  '@deepseek-ai/dsh-llm': ['bd209be9311ed581db44ed01aaf904c5e77128faee978865d1a5ff529758f8ed', 'sha512-XeEvH+6bpkjx0E2P1B5ZE+WWa+VHp4DimQaJDKNUZEFouqHMuN1B61TIz6IzUquRxa/6X4yJy+qXQ9WwAeMw5w=='],
  '@deepseek-ai/dsh-llm-deepseek': ['7eafe112f4f2de7825fbf555ae32829ca8451ac673bfce3bbf678632a44a93c6', 'sha512-2UUrLCg8Hmjr1V06z1dARWMMvTaSIf+mjVUDoG7SQK/oqqMjJggryZhltLUfGPceTvEDN7HPbhYLe5aOBvWzwQ=='],
  '@deepseek-ai/dsh-llm-deepseek-account': ['4a6eaa13babf324b803b2c26bb82dd71b91c80a71d3cab4e13c1b508c0f40a69', 'sha512-0Le27/OA0k0lulPLp080F/VyVQKeztZMI8sTg5RbCjbRYlKv5ntsmPPWKJE4hbd5JH2i2m4Sf7yYJg3EAJSxOw=='],
  '@deepseek-ai/dsh-llm-deepseek-api-key': ['a32cf930ab2f95eb699dd183f7dd29e3b4af52ebc1cb6ead4e66b2ee0c24b8e4', 'sha512-rei2mgTS6Ov7ukhjz8Fv/a8oA/THqA9Awf+oviLraV5eTdMKWO8Csvxd9g4OIsHtf4rV9TCBn3Wg3CIMl/7ceg=='],
  '@deepseek-ai/dsh-llm-pi-ai': ['4190949f5af098b20c3111d1b70366d7cf7eb6bcc02f75d5f0c7f49b9837bfce', 'sha512-druY5fR7w3NVBLQ88Jrh19sxOA7KTk5tzv57sCH8Awj9Zr7MzEzUb8XuQPDgCXmsWmZrKlKbKC6JUg9guVi34A=='],
  '@deepseek-ai/dsh-llm-retry': ['7056683d563eac0ef55471c78df8a796ef00f9d3a88944574b065125851d896b', 'sha512-B8tHQuC0BGRNUIJ0uLU0oE0ntDEqLaJ2WMXEDkxhJBI2+wREHxPgpB9gdUpr3fzKk6VDW0Db74ppixqhyZJ4Gw=='],
  '@deepseek-ai/dsh-mcp-client': ['63f03a8c8b80d76ef26c66def9f38ca3114be5971fad8a1f2091dd2f95515656', 'sha512-hPyBjoKNDMdTyM7PYNkcacMwJ7hpb/QMoIv3tnCgymvVghqdh/0SzHVd3koev8SIg79SKfPR4DPgGuar3zDzKA=='],
  '@deepseek-ai/dsh-mcp-resources': ['90bce18325efbf4f4214225842e2a96ee026c1b6f95ae2e9656318236f8148b8', 'sha512-GekslI8oaBaUVOwbzH4nSOciQTM07+Wqe4JTx9IWlRixPQXU219F/A9RBXmVDTmOXjNNUuumE5GRYRLr4Nj1Tw=='],
  '@deepseek-ai/dsh-message-feedback': ['848307d61c5137f5e40ec053768a2dae570ab4e186d91b78d0b5fd5cf610750d', 'sha512-3CrgCRkQo99X8uLjDsJPQCz0zlBU8XfmyZk0EsEGUkWVRJjyv4g24ZHqNE6LKGSleLgY/SqyohvTutIKMxIUhA=='],
  '@deepseek-ai/dsh-message-quotes': ['41c4d0cbe66829880649cccedae1312acd7b3c25a9e1a7fbbe2d2f0f847b1d1c', 'sha512-S/n/vjgv+MEQ5aYPlZc/wZkSxxI7wmb/ASNRvFOgD64GEV3MMgx7PgAuvElGvL5R6gOyFpTtvHdQIpfRbwNvJg=='],
  '@deepseek-ai/dsh-native-command': ['6a0525557fd18056b90ec700bb23ffbfecca68c784fbfa0e4be34fc404061a09', 'sha512-/YZqJeZyd0omawJiXWZNn9ZECRdxWV4FOMPhoRQNxKlKvZwg7DZO6eRjzuRUogvbA9HlFFL7uJQgPA+OZf4C/Q=='],
  '@deepseek-ai/dsh-office-to-pdf': ['42e2e4d21929d302382c05b3f721ad060c47731de5e5a51e3b1cc6080a000aed', 'sha512-I2jNDO0ugZRdkWuKG/2/OUQqBeDZZ5TFiAMUKjUsEKlyQnbS+nJWo/38Zkj/H2VrIQjooFIB1nhvECKjjoT5/w=='],
  '@deepseek-ai/dsh-official-bundles': ['a2c3275f2e85fb4637e43cd8a45144b421d9c4983f3314ec8871b6d9cfd2377a', 'sha512-A9+tzsoc8V57HAblw7d6T6QDglSxSHUk/3fJGTnOnv4fI8VgQ4WpoK0J+uiBIA2KAPLOtj/x8itVfvxzyhz3fg=='],
  '@deepseek-ai/dsh-otel': ['dc88dac05ab6836ff194ec52fbb0f4d4424dcff95290695eee751962d117e6a6', 'sha512-PbPE13kevwp2w6KP74aguDaP+Ot9BbZDxAXkI7l9yTMhAYAW5067zZjb8D1YLu+PqrN+k4mPFFm7PejJLcDfUg=='],
  '@deepseek-ai/dsh-output-retention': ['34f4a9875fb7d3f98b09fedefac82aaaacc3b5f16954acec478bdac1119a3bd9', 'sha512-Xs/E82My0v24q/Ytq85Mc19MMlAaiHnvuomJnJygysequ+tijpPhL/iPur4UniDQkUV3ihTCav3iq+UrtDN8hA=='],
  '@deepseek-ai/dsh-package-manifest': ['c7d9b0c5a43521b2dd74f3a25bf9f6b015e50744e13cb41441ff4bbe96f30577', 'sha512-/Dz9+N+iMLu4QaXC28Miy1ClgZpHcWEq+B7+BQVwekdWwEPyFrPPjcl6slTXtq2ZlhOh/lNhXousZzyg7TsyKA=='],
  '@deepseek-ai/dsh-permission-presets': ['d762e3afec8086fb163fc96a981abdf6119bd7f75e9664599c216d05e59c217f', 'sha512-K+OxkJFs4HTo6rEk7ZxpHmQztL4S9BUqimWNFm8tAs8tJpcLQ2j6vCQrRdKOrNGj5bOROAVQKi31yJMuSVXBUQ=='],
  '@deepseek-ai/dsh-persona': ['bf3be91aff081a8efcf9dabfbe56e98057c5ede7b497a2e4bf6e8fd9c355adf3', 'sha512-uy2vZenm44NjP3ogc5rNtl9ous6BTh7jPfW0xuXg+0l2sGwF18ORf0LR/jeoJBUstiCEScTj9ijxz9mUptkGdA=='],
  '@deepseek-ai/dsh-personalized-recommendations': ['2e0afd742a57efbc0034535bfe0d2ce6a63aaa2a15a496e85a983040563e2378', 'sha512-j9qABeAjaCrSRH+UgQfJOSvi+cCbU6GYpTwjib/e0cyhZW+cu+6As5LMrZaxVAcfTdMGc7czqVBFC3YychP8/w=='],
  '@deepseek-ai/dsh-plan-mode': ['0690d0123501b83753dc6068e3af3fd66f93d0eac3f00b77d30d1897029aaf12', 'sha512-JwMJVCsEKMyJ+gNBak9MWAajTPo4Qkn/FJqJCPeMtQ1g6P+ABoKYzmWrYys/tOBJ0MzkKr75ZF1ZJOoTQHyH1g=='],
  '@deepseek-ai/dsh-plugin-detail': ['7e02167283a2d3ff5402b2497939cc4a90efe0c502620d7519d26bd15ba44a9c', 'sha512-wBtarx/4ysT0euiMZbZlZ962AlyDbpm/3j7KKf2JfZd1eozx+Pl+D+rRst7y3TAQHLRwaC879HpZccIjuXSA5g=='],
  '@deepseek-ai/dsh-plugin-manager': ['983eea3fafff8315e66b9062a7c156bfa8e2f63581bb2206860a3610830833cb', 'sha512-6C48x7f9H6OJecb0NrO//ccOE9/xoHPMTiW5yYAYXrsHqpneXMvVdjuOR/hbeKaBOUZQEjwHRM6wu2BX6jngrQ=='],
  '@deepseek-ai/dsh-plugin-market': ['42c6748c9905fc4e42f3593a4c20c7a95bbf349f2dd62f05b97261a1d8ad7584', 'sha512-CD9xI1cLf2u92CxvcEClYA5lULeby328SH7xOjinKL/k0HhGWQTpyA/XZdU0eq0o5ZZEzEy7B5P+ziGWQF6sxA=='],
  '@deepseek-ai/dsh-plugin-market-index': ['cceda658bf6c3e52ed1c1cd50b5eeef27359c5433284ff1dfabbae63551b5bef', 'sha512-wvt0zmNtg5kOx2WDRKiesFTlRS8Ev2WDVTIqoE2Up1VdIk2NMNyKbRocC/PMc8nTGiXzhHb4EUTqI8Y3FlXNSQ=='],
  '@deepseek-ai/dsh-plugin-package-inventory-deepseek': ['1de8f34d7f633830edef6a318bfd97763dfad526c44f71b50c6dc20668cb786e', 'sha512-E6msApr8rCTq2xJctsiPg732qhIv88cGKd8I5MQecOoLmK7uGb+YM7jnbECAuupkU917FrSPH4NSb6xYCO6ZEQ=='],
  '@deepseek-ai/dsh-plugin-recommendations': ['e7dcc24715429b948ad8befc4675737e8726a9bc24e08ae39d77cc7c34d09c2a', 'sha512-AluNe3fDmMXBw/1ysJm5Y7onscNm5v8Av0w3f4aw/ecePn31VpnxcGqWu6fjeLjzgykAklFXRKkHify7+D8kJA=='],
  '@deepseek-ai/dsh-ptc-runtime': ['be4d66b5ae94b09b1380155167b863e5c91dbf65874e60d34fa906d959567260', 'sha512-kDWLKDgNWLZLp/m/pBsL90yPh2NPzzZjxVk/M4u+Ra3riKtlCwOt3//0eoXC7HExyhKsotjeQY3UyxBehnsVrA=='],
  '@deepseek-ai/dsh-ptc-runtime-node': ['f4b37f330dcc19ec1cf02485d3bf3b8dcfa32b56f67b22e9f14eb68d04952f2f', 'sha512-0WI2uZHoTv9YgTza9Qpao7WYjUb1o+5R7tt7spSemF9k6uXNthd9jZL1zEPh5X0T49bdUngjgmqCePUWq244Hg=='],
  '@deepseek-ai/dsh-pwsh-local': ['69f38278f75320104bffc083d78174a109d21840fad83673bce1b9b17952ed88', 'sha512-Hi5WHSW05bnpJtTop8tJqEWIbY1YQvplAPguNryBQpDSvLlSzPFAFYuNVEm27iyb2kK/ksqoFRCeYni0NdFBUw=='],
  '@deepseek-ai/dsh-pwsh-sandbox': ['29554a0637d7ed3472b85dc9d1b6e2ae9e40a0f4ab0a22e21ab84fca6cfccd1e', 'sha512-u5UwicTdss4W7ibMpnU0UFjik+tp5lf4sma65NOcGBkfa84QFTWd0RMywJq3MgG3T1UBsscxCcsZQ8V/zl7U2w=='],
  '@deepseek-ai/dsh-repeat-tool-reminder': ['a3a0d5da359c2520075d4d1422254fce8038939cb79f13d8bc82f2d1a35d6d4f', 'sha512-EAmGJJAaoRi72HrAyVEz2v03BTsWnHc7wCBgqcAFYyuND3Qj/6WhMsIsuirNJ5JY2iT0KzBvmQgDEfp2PHaIVg=='],
  '@deepseek-ai/dsh-sandbox': ['fc71b0ec51fc42fccc591949442d46c335c4ac759b50bd824375acce03324247', 'sha512-rCZHKvyIxbQjYbmZa0LmNomBukrIOLPeecNKs7R0JAbOfixHOXBaSaYrHZa+M0a2hTLqPS73WPEoyto+7yTLNQ=='],
  '@deepseek-ai/dsh-sandbox-local': ['146f89084ddd01ec9a471b1562e7a5f7d61af8312ec46cfb952728c3d037c6fd', 'sha512-yzZveerb/wJrZy5UAGtwYjbMa4ISHn+tnpVPS5eH/QgddOCu9xhGo1vBpmS0Ok3tgpMRqhJ/m+cK0mNvdjWbGw=='],
  '@deepseek-ai/dsh-sandbox-policy': ['ce9b406f95be629c91945238e9d97bd0b88e19ffe338560a75d73025fe601350', 'sha512-6wQTMIewCYpw98Mne78a0Muf5Mov5BqvR5RmIx6ifhNCPU6efueL27KuJhrOqNS/BgWrhleNdtn1E9bu+S829w=='],
  '@deepseek-ai/dsh-sandbox-windows-acl': ['b0356aa313fb41e2e77e5cd9bb4d457a61591914eb4101b59dc9110b0a86e669', 'sha512-j3V5hlLT2okIk/pJ5y5gZDoS0tvLCMYdcq6pYrZiXXff3yoyyto0vbeZvDs5ote4DYk/0+7lxmqVmT8Ccr3lcQ=='],
  '@deepseek-ai/dsh-schedule': ['e4f2966d3ddcd3cfaa0ff56c77ef0c4ad6983fca6a0ed4137fb9c58389988d9c', 'sha512-W83Zx76rCWqHPvc7BVX0J8/eokBknjGh5hmcisC4co4pE9mnSFZ8P6VZ/0BRyGTBPpvspOKalL4XH3WXAsNtMg=='],
  '@deepseek-ai/dsh-scope': ['a221bb3107c0b2fd7c228b9852ec92b002006421efb3a51df544985e00951afe', 'sha512-FOJbXYvrskIcrb/4eVMMQfp0kaReTSBtIry2KsGNURb0OJfelqeSKaB1MsQQq/sOxbt3nPJIN9HY00SwmrTk3Q=='],
  '@deepseek-ai/dsh-sdk-app': ['8c3d278628e45e88480400509fe8265263cf1ae128a3fbfa1bc7b6ae8417c034', 'sha512-auxahOMuizVNMSIlfVFzX4mJXvU2OptI/oz+HvWsoydelkroOvI6rzTNAV8b0FoFQukHSnyzhLxPri6U2l5OoQ=='],
  '@deepseek-ai/dsh-sdk-jsonrpc-server': ['590337f4c393b6fb161d04b366a3456d60ed2e6827b2f9d865ab97381a7063ba', 'sha512-5x1B8WzCYmwoVyCP5PU6CYPek1ESuuy2Ft8dAq4Hi1XYrmwc5NvL4lhVKyWVoVGEO/vbADVSzxC+QnoJfcd6Jw=='],
  '@deepseek-ai/dsh-sdk-minimal': ['be7678d73ae25592803f6c503d00064e28c26d7a2153eb598561164f961430b5', 'sha512-odhi8NyOY7hpa5q1LhEzK1HO1I6a5tTcgHHxsYagYrpt3xh346t0jCa2S4WhQgJ89ppfeL9U4rWMPNc+9MU+jA=='],
  '@deepseek-ai/dsh-sdk-protocol': ['c4a93bac42f421aa970b2d1bbda97f4dbd5417a61b99f56f40023e2da6a4a755', 'sha512-SqLD1kzppEX/tx61a1IpsZ7as/OXooCkKmBI+GC4zTKOfDXOOuK4dB8cDp41/fBVjF3yeyvyrMgpUqLV6umIMw=='],
  '@deepseek-ai/dsh-session': ['6d2af395e894661b1f7d6c985c9c65caf9137dc0f7ea01e9b34a8fa1e426831d', 'sha512-e0zx9HFNn8EyqrymGQS85SjKOyr61//ChTgIVDlCBSZvBB723fuXyi9LiHIIuPTlkgmWJl3gm5J51ebEXew7PQ=='],
  '@deepseek-ai/dsh-session-checkpoint-policy': ['35bd910d7800af2e6344567532519c8a56b1d0261db0dec397381ef7413e6e7b', 'sha512-c45GJzkMH8ScsFdqzBsiQwuvXE5edXELgToZ9ZmzGMVmmMjwn5+4UXK/sYFTrqnzcZcOvMiT8whJmyD3Ns1A1Q=='],
  '@deepseek-ai/dsh-session-format': ['cb2c359718fd1b1a20d9f3def17267be861f2eb76979db07064732016bc5a1f3', 'sha512-FGFj2z3Fj1E/OiXwTGF8EpvdU0so6mByohR1crQFiV/DPJ7XwzjdSNNevqLMoNZeaCCvwVmoK4TmggPyv6INsQ=='],
  '@deepseek-ai/dsh-session-format-catalog': ['94633317fe04c5fb92a5e91b7632e621231095ccc8ce0c02e75f0b0e5f802f83', 'sha512-KuNxsJID39plUYnsq/HHtk0h2Tm7BrzLgQPCTRynTO541xFO7W7RmHPekr1hDDGFbS76omfKN/JV0pCHKuJbpA=='],
  '@deepseek-ai/dsh-session-format-v0-to-v1': ['710d2355bc8067e323320ce7e2e5f83e2f033c67e7f0dc18977a0d9260dacce3', 'sha512-93MSPI7CpTm6CTZUnxZKSkgBbK4bhm7cX8leQHoaYKOcMpBD/asuD5bNw9MpKgf2eOhmrZfCO/R5rTtC9oh5Tw=='],
  '@deepseek-ai/dsh-session-format-v1-to-v2': ['8c262d265b42c88d1d0348ddac7d4f496958ef6e3d3dbeeb543a30324bcf1b84', 'sha512-qesNQviPvz1JmY1HajN1CoGHcY1oL0tkCx8rlyH+/BMJdH+NgbeAoP04mdSomGXGb96F/cZdTIM49hEbM4T7EA=='],
  '@deepseek-ai/dsh-session-format-v2-to-v3': ['a96e32cadbbfa4b7841d51bbd0d62393f245db94568249360751d6bad8450dfb', 'sha512-rpB50olNFwTrII9V+6l/FyF6EbKrzkizCVeDOQs3QIo/FtGAdzxK40h82ZsdEaV+ln0ylf35oWOnNCD7/tGuSA=='],
  '@deepseek-ai/dsh-session-format-v3-to-v4': ['0605b754313b0c4fc3d6856e05c2fac50d3db606d8f65bfc7702ead0678487b5', 'sha512-zmIkGb4SW03VxMtWxZmr9t9Q4Bs5mK9APrKJccZMyThdnX/ZFbvE0t/q/AyI/lkhAY9DGf8uPIddl1vIUO8hlg=='],
  '@deepseek-ai/dsh-session-log-deepseek': ['486108c6ab33c107349aa9878ef7ff4319259dd7fe519f3ba37e5a0602f9ae77', 'sha512-OALj4AJLQNTBAXYP9lqp8ipzdKbIxelyueVk678NA0o8QIeGo5mbVLJtQjauPt2QDuTAG6W+4nMkjVJ/F4rP6Q=='],
  '@deepseek-ai/dsh-session-log-export': ['265e1e12b8b8212899d3c0c6c80e9c09a8493570d4bcb13a50fbae15b9f729f4', 'sha512-LpR+XtIKlTlBzC58wmitpSa3+f96lo1IEusV6JvY3B+R2c0Z6uPoGZesVH/R1s6MGuF6sBFfyh/Kwub2btyy6g=='],
  '@deepseek-ai/dsh-session-persistence': ['50bac66419303988211e3c00c7c2987e3351921ef01cda5c646210295ab384b8', 'sha512-0Pl9K14QKaFARcwdSJTUa0XusXlFYNAnlIdlL9s3AlWIaYOwUO6kp5pw+tcQBD80sTq8dA414j9TTJS6hszovg=='],
  '@deepseek-ai/dsh-session-persistence-jsonl': ['bd6878ab2efbf5d17c29f870a1107c2a36b8c7a686e5320ec19eae035ccbf52d', 'sha512-HZTI2tikM6osoH+b6OlDppQYMDy6UVn0/s/XRX3TnvbOgO27FmXMlKy93Ma5GgiqWWugzsqyzruB7t1Y3SPS3Q=='],
  '@deepseek-ai/dsh-session-projection': ['975c6d920b1fae79b5be8298d91ae5989d19659ae10c9a39869ae7419093f59c', 'sha512-+wGhr1kVdhYv7E355HJUCq+foG1Dt40ehGULCdCxT46we6S1Ie2d1yUH18VvVCsEw0eM1ATe241mx3UCUMDYWQ=='],
  '@deepseek-ai/dsh-session-projection-cache': ['0bb33cb2241c4860519a7a4cbe8eb35806240eb38314c06b92440dde50b7a6b2', 'sha512-8k6DnBZ3tW6ApUwi8IB5LBGEYQE4EKevjZCsNezJkSctNfgXOE4veq52tSlZTMejUD7Weg9PBdHihsrKgMJwmw=='],
  '@deepseek-ai/dsh-session-query': ['2abd03ed0c0c7575c3d16ac08a7d5b5bd56fceabc4c6ce6c7728355e778bf535', 'sha512-KOFf95Oybp+YVnnmmxQHgwS6x0NqqWpk4G/LqNEo5rRw9FIyv0QoZnYOP+DepVXuw6vM722/uhsTVWb0TsXgTA=='],
  '@deepseek-ai/dsh-session-query-sqlite': ['5577e3c7355a849b7d4c448cc570cade44da697573f85d017e432771c06b9700', 'sha512-yAo2bNh4Jj2EQQFGXeC5kiBzTA0RC79SYftOPu+wHcxFzv9QBS/YxMINdBLgMq8ZrzgVwfYY9/ppc3l7v4Pejw=='],
  '@deepseek-ai/dsh-session-reference': ['07270befdfe193c2ce593d217c9b46c849e7ad354d9e416c013d3e8a80fc7161', 'sha512-HqpaCx522LGOic++4VmdGI/Aomf3/Bmb/K7K2TKN3pSvUCD7sYWV3LVti+yqb9FtshUGyQvypVHBYAYzK8CP9Q=='],
  '@deepseek-ai/dsh-session-stats': ['20e4ec1fde1a83a5de0cf276444b30cf456a91dfe14bc854fe857e04fde31833', 'sha512-mxzJy5QgWO1v4QPi4f+Lf7XtJptKiosJqtZtIV6tKqjzBiimMKt0sTVXXZ7W01TV1bRq2VUYSGxyb+EVOfTRdQ=='],
  '@deepseek-ai/dsh-session-telemetry': ['1c10add814ac0de5f900f386643ed8da00d95d03281db070547f0b3a82924794', 'sha512-6wOQugbClC5YiLv2E0MIWyf18lpPcJnZKwbNRmKmlOt4f6iDHFz8Erwk7Uz7s9wJT7I6By4/lXgsoXVWltGhhw=='],
  '@deepseek-ai/dsh-session-telemetry-otel': ['eac235045dc3f9e24d1e5331fd02d8d15fd61ab2aa5029fd6d5dab00205f717a', 'sha512-iUWpi6blZmIPKVMViHr+x7IeXWxIWGMlXYB0t4gphIAvRcXoSRCJm4PVtfbE7HE+S07Wa2JUIU8JcbTM12j9JA=='],
  '@deepseek-ai/dsh-session-title': ['3240a3603afadbf736be27a0693b8cd6b318e8f4b40f90f3bd22ae7f9a7606f9', 'sha512-v8qHB0FIN6Fgc/YuXk3HYfC03/yndLj76J1VSEmdI0Jn+lb8IAQ+uryrRmDBdyx91b6w3HikczsBJM4/r5ZpQQ=='],
  '@deepseek-ai/dsh-session-title-all-prompts-llm': ['ecb3e0f4e71d03479f694c10c5b9b1456f602d2f2b965b05e5792ff029e0fe89', 'sha512-FhCAjy6mhnopK0RXYMqxupkBqBqoXNxZdYR6hpmaAFEU2ThrdSt0XRkQWcaGBGD9OMopr0WzFyT5laMYRrsoPQ=='],
  '@deepseek-ai/dsh-session-title-first-prompt-llm': ['793220875f0372dea09db1475df1ac177fa1932fe2c849e75f2adcd9cb9b3795', 'sha512-ksPSv0BA5is0uelVjFZXQ+RcxWkfn+PyDiRJoxnRzyngaywWA/WM4MXPQ54gumBgeCIKtSrCqBW8wsP4T2LJHg=='],
  '@deepseek-ai/dsh-session-title-llm': ['6578b5efbf448f0ea2c6fa0da37a02ed9767474fd8d5ebda737fa20a271abbce', 'sha512-KZtqltluCl2rbZO+atcyMm66C1vdYz9b74R6l8VecLXEUxE282rINxF8faHJFXdNDiytJvwtIUqYX79wuK25ng=='],
  '@deepseek-ai/dsh-session-turn-outline': ['946451dba947bfedc3b1362d1055564dfa643c1a1effa57c000b145ec192f10a', 'sha512-jpKogdsAcJvBZqEqmvMh1O40eJuvpwNNUBETiOBr9MFpY1m7wi+vgRlLnoBLH4nW9Fx3G4M4yEEa9R/m5HsETA=='],
  '@deepseek-ai/dsh-settings': ['9fd7256e032eea7e77f4448741bb402cc55d00f0f6bfbfe29ef05aeed03c863f', 'sha512-Wyec4ea7GeZjN/ktXXzm0BO1Im3e1e0Rsq5cYGDkN6cZfLZLz40BeHSw3Erg7Rrangl14ZW5FuZ4s5gvlSlSLA=='],
  '@deepseek-ai/dsh-shell': ['9945a82095818132b27d1111e6c68f29098432ba7278ae66aca29675fe1cc0ec', 'sha512-og8EmLkhEp4iW5I0okDVhOtFDkeaN9nGGmg4QHi6htZixi/b+8sVVYKeL11OJWZGtSsGTu0pKAag3m72nMHX1g=='],
  '@deepseek-ai/dsh-shell-env': ['fa37d37ee568eddd2af728e2139f161dbd88c10f1a1f212eff07014c017730b9', 'sha512-u9427e5t58FOpbNgRpVIruAz9U3D7stLZdqZaMVKZzUfZB44imdzaQwn1OgaLAFSPNUxZGYTl7c69U9IARNSfw=='],
  '@deepseek-ai/dsh-skill': ['88c0adf8ba79567695426bf8ddb2ec4e50a3c99a6cfdefc65104926c1c43b659', 'sha512-r6qDlYolb37EQM4tHcKVfZ/92/HlfAf7+KXAWBXjNRbTP21jVMLCt6WlZLsMYUQ5i2ApwwIgZ18glQ1RrYcP/A=='],
  '@deepseek-ai/dsh-skill-badge': ['871a8d68dca1b5e013d742bc674dac0f7517ff31433a1d4d0361055e46c60720', 'sha512-qSyUKo63Jc0NNnjfcME2eKPPzCfOVkmjVv3Z80VbPKLujEHhAt1R1lbofkxRNRfL39rFWxfdunRgl5lO740g5w=='],
  '@deepseek-ai/dsh-skill-filesystem': ['ce2113e0f709e99ef63c8bfe5829092252c6ab42cc6f4c9c737046262b3a4680', 'sha512-L9iizLHhKbjx5ipHuCzhzgvLaUFyGPK9zv9yildV62BZADSBTdxcX4JO0hopJigHZtsdJp1qAw34e4R0hQrdoA=='],
  '@deepseek-ai/dsh-skill-office': ['f96ead7fa7b15bb786a5562c6625e283ee23875657e598fd560938ebc8783f0a', 'sha512-6qqJ1hSej35wZ/Pnsx61VDH5+EMf63HoA1NAwR40Ziuag/5sV0Psb0vweYQaYISdB55BLIQEwIJYfA3GQ1thQw=='],
  '@deepseek-ai/dsh-spill': ['6e8aa888182a640d89044b0ef76225021fd06d1ba03890d75bf733e96edecb51', 'sha512-QPYtbv4Hf9Cry3TpQd2Iy8dseoKLpuacPK1HsmiB9CK/E34VAPyuoWa7lAWqLrf4/0IhxNxm3x+RXR29Yhumqg=='],
  '@deepseek-ai/dsh-spill-local': ['cebc7aeebb13cd7bf945b2d2a62e5e6ab359d49a95b37ac73e6d593e031612bc', 'sha512-qlaO76R6b5KDrrhoDmOZVxvjvd8ZpApLVsS347ke1MHmtVjQaigE20MK9BYpKS3jyyJxHWbpKtCJJvk+GKwanA=='],
  '@deepseek-ai/dsh-spill-policy': ['363e116a23a8969dc9902f5812c4aa339601f87912fd25d2c8493fb25ab8b21e', 'sha512-EURrxhTI684UBTXbBllzn7EgLcBvo6QIFtaURK6yhQ4DI+xyErGWeQNZqRfvvIXDvL/eez60gqdiiK0xUwktvw=='],
  '@deepseek-ai/dsh-storage': ['708a8a2a37c901d357111163357ba39f6abba8aa78d6f9f9af3b8e5c1edd190f', 'sha512-RkzCMDdp5dGV35lAz2ps6JP/+8L2XaFLsCfdeV461dOaA4V5AvHWIP35IIk2xdEuPEWcU93ukZnCFoaT9To0ow=='],
  '@deepseek-ai/dsh-storage-domain': ['061c33914d7948915de2f2bcf3a4e7b87dbc616cb9b5671c7067aa0bf2a7dcdc', 'sha512-W/hwyekWgvHCPLlbYPSHVUYZNIOM0zP96WgIIPG3ZVMGoNn7VuoE7X/3/Jo5uANoS2UqZk+Ey7zc1Tx3sYRqxQ=='],
  '@deepseek-ai/dsh-storage-json': ['d3dc54d3b9c1cc51f8bdbde386373b3a666dbae804f99daf97fa9d78c39affc0', 'sha512-T0u7Xi9zVwPsuEZYPZiCFHp+ekZk5L2/IQWrd+dwywwL5spEYORP2xzlkQUKuXg2xW9kgFP/mQPSmiN5cUm1yA=='],
  '@deepseek-ai/dsh-subagent': ['c6baf698f50205639ad58905636e298874a56936f082c662f153e096511ddba5', 'sha512-UeWI8SlxUgPvIwv0ABo/5UauOAC6NyfE8V4sUUkUSqYpZ6I+Des4eI0NTasDf7+bF4Q6/5AIjZczvusWZ3O4wQ=='],
  '@deepseek-ai/dsh-subagent-fork-in-process': ['7c08aafc451e270d83d3c119f8872b48a2167a6e8fae06c8d1e337e12053dbd2', 'sha512-rm6QvxdX2I2adVrN8nXNOcU8v8DnpQ0UAoiWUy+ogbPCNtyIYVMoxUa6p3jicPTbwkx53GBb2NY4KPmgFaPfeA=='],
  '@deepseek-ai/dsh-subagent-spawn-in-process': ['875468746cd61c595eb0163fdb6fbd57c36fa9db030a0211f4dd963371299960', 'sha512-POmSdiPjE00iEV9kndQ5yrj4Rkg2H1PcVAXQ9F7PBqe858UuTf8m6nASHPufiw9oMBeIIN7+I8Oj9YaN/z+A3A=='],
  '@deepseek-ai/dsh-subprocess': ['5a0fe488299263352554035812ca483341a54944f4672c26094f8462d3ee3c91', 'sha512-lek59y5RSqoyGua7Rta+7WF7ErDV8pUNCIq17M/tyS2Htgwpyq7Ayx5PjByOwsNVklFqcdbzhMjpA5MpA4GxVQ=='],
  '@deepseek-ai/dsh-subprocess-local': ['2da55ffa63717a396e5b6b9d910fd05473025f42f5038b731444db52ac63a637', 'sha512-/fakFwvyt20BMZTD+Dm89uHyFFMHZzWPmvHWDj/m7Q8wpgeWxX2lFtS2nVFVaqZBmgGUWkUr4tPGPa6a0gLyMw=='],
  '@deepseek-ai/dsh-system-prompt': ['dee0e8cf0d6955fcd460a35a006460a32448423d8376d5914ee195da28aa59a1', 'sha512-1p9imdrenPnJTkLb6Coq+ELBDjngblM/YGP1Pa/xf1oisjLHcCoK2n9kkOUTIfgvoFtqWfxZJNZeKef71ZmlrA=='],
  '@deepseek-ai/dsh-terminal': ['1d1d41b39ad864096445704ad865fb544206d2158000b7e145170d19875c321e', 'sha512-sLkimFNn+1kQQz55y0NJN6dlehot2JwJWn9r4H2+NRIYVM5Npzhsq3amuvi0XNEf8qeF2F8zCW/mWVyvvhDsYA=='],
  '@deepseek-ai/dsh-terminal-bash': ['cffd4cf49bc999a713d35b608f50469f1112da644ef74a929e0849fbb49f4a46', 'sha512-9/VwHfdGgS9dsivQG0Sj59CSAkrpm/WCcMnTncr/OR1AVHAVAlD9RRqDLbFQAhIqvdlCyEX9ONVjmeLJraWZCQ=='],
  '@deepseek-ai/dsh-time-context': ['6d631a4ba62115903e8b51021382c8f36651a6ca98d5c122e4bee855e16365db', 'sha512-mEGUldSyv4ixwYT60DxVlzijqoj+LOAM0vsQ39zhfMt1IYoPPi1m8JwJabG9sst4zsNSxtIi73KYJPeNyQ/xlw=='],
  '@deepseek-ai/dsh-timeout': ['b21a629a8d540b8ca146d10e645505ecea6c6605672d6b7736d9ddd95f6f89f5', 'sha512-dn5eQbPjdQIH2WrVXyQjxgsxkB006+O8OhclMQZtIZnUjWaqxtBmot0wSdyrPxrULyXxiHmmdRCeLruZBO0n0Q=='],
  '@deepseek-ai/dsh-tmux-context': ['0008f60632a95acefd89fb2672508f83240a7cbd5bbc4ce437c7f3abe35ff816', 'sha512-31Azl22Aln8bqNzNn223GDr/O9ZJbSqe/PdctEMv71j9tAaAzrVpyG8T78SrMYuDdUQ1c07+ce6giieWR1dqmA=='],
  '@deepseek-ai/dsh-token-meter': ['a1b64b37ffbf986756967ba0cb79fcefc61928486de1ed47871d0884755a2180', 'sha512-Q9hkNw8uLig/fvgJkJzeY5fQOcKw2KZ/bCfnUKr1hSHHGHDb0qUZCcdnwBmjdIx8XbuWj4raCJmM4Qu1NwaX2A=='],
  '@deepseek-ai/dsh-tool-ask-user': ['61e1a226359cc79fa18eecea1b0581c937d12ac910fac4844931fe9ac2a30bdc', 'sha512-mmc5/5v+5lkOonvClxCWHUzxqU6kPnLi+eS3NXbNN9gxP/xIOHLkzFVGynR2zEv18U+N+TMZQIV+mTJaZoNtTA=='],
  '@deepseek-ai/dsh-tool-bash': ['6ce390f1cdb6bcf029830d98434bc8716cdb4efcf3ede7be29c287a7230a41de', 'sha512-y8o6BFzYIYn+KYd5ImjWb0ym4gZqEoOGcCaP5M2yMjNNnNXZR9IgwlCpcgeh54E02Fsy+TeJc44ujdfHGH6PLQ=='],
  '@deepseek-ai/dsh-tool-bash-persistent': ['c2a67ca9d6d43b2c7c28c4a8ac879306017e8fd3c1cc8c7418e686759f21df32', 'sha512-iem8Q+D1nMVPbQMayqo7q/AaxXfUsMJFWFfyiRp8efg9Bqy6lsMW3EMbLhcOYw+8+18OIA487xC2nPQtn8pPbA=='],
  '@deepseek-ai/dsh-tool-call-timeout-policy': ['2aba2101d640384b87d430bbe507b2c5f43caaadf10ca0ecc31c605915cb7248', 'sha512-V7OGI6APMi5cPexleCqQtSxCxyN9HjDMceg19tH9yGbzSzAc6XncW894t0s3Q9nVUFbWUMNA3JJi7JBfiZYjdw=='],
  '@deepseek-ai/dsh-tool-cordis': ['d7acd39217cc23e41651f2970a070e0fa63f05039ac232b89a2cf9c89bf8f3df', 'sha512-Gwi+q3UqBykizhGo8h7v1A2sLTASUOph5jihJz98qK2SdSUcRZffuPBLYhpMD0IpiDPdnlVcJN3zksL28pYHOQ=='],
  '@deepseek-ai/dsh-tool-executor-native': ['f3b700b50d58f3b8cfa35530f648f929812af76f23a93f9c8379fb3cee596a85', 'sha512-GOpzjU0igQpQKTnup7lg6Vn1275yn8vcVAli0S7y1ZnkIMucsmcKTEY/tT0dPR3Bg1gca+XRcFidWKjuxVTfPw=='],
  '@deepseek-ai/dsh-tool-executor-ptc': ['2c63eea4c588b33ef24081d68b0c1821c6d405bbc915bd47fdb682875339d00b', 'sha512-IXV0NUknOav/Nb0gC441+496q+gIil0/+Q/rPBzP3KopU/0GdDdvq18/O8QIo1Eix5DoXXS3cyiUjadc491ukg=='],
  '@deepseek-ai/dsh-tool-fs': ['153467113bb186a11c4acca69b81804f4a1ea452114e5119a3bfae6b4c1f3690', 'sha512-9Js1AJCBV8GiI6k7KorTB5psRq6pwMomhHk6PGgdc0RTa5GLQ3kO8GBU7kRE7yC/sicirsk9Co8C27Oj4Yuxvg=='],
  '@deepseek-ai/dsh-tool-fs-search': ['7f2a930fb71f9ed4aff27026d4725db75d0c8f48e0450520f71cc4720977b064', 'sha512-cx7B3xnzf63x1M18sf6y6UQ4aRbLryhG5Bt7F0DKVGSKamHi6odC79nlCx/RdT9M8xrCytt+i1Cza9mMC+Jm/g=='],
  '@deepseek-ai/dsh-tool-goal': ['3ddd16ee157dfb8f8c72eb5481ad49cae680d3d4b7bc9d7b4ce1fe675e5fdc46', 'sha512-AJdUqtSAB3hL7a/iql7bpaeECdywuu0aEIGjbpoff0vneeAWcKMhh9vIZbuKNLN1HBkAULLmAgQyVXWzX5+eCQ=='],
  '@deepseek-ai/dsh-tool-jobs': ['2b619159cb704b4c7336af9857ce3ef6f91ce57b09ea60dd0080f3916c6879b8', 'sha512-PMeRR5WTedMoPuqHSOF6lBYM0gEIkPFeb/5K1Q1Pn7Jq1pMnRvwCjX+6HWj+JeARBnnHPIbypk0tNod0d90sew=='],
  '@deepseek-ai/dsh-tool-present': ['a98314951ae163b48b085c0e5db74a0b526069cb88a61268db7717cbbe61427f', 'sha512-/zZh91m3q1ePZT7tiVmPuS6NpmYQMi3qyqJrosUFoDDF/pYgKeqtffVGIenrGjemuKSik8Ic/3vmVznFpijNbg=='],
  '@deepseek-ai/dsh-tool-pwsh': ['809638b36bb5f7bf5d29e27ed4e13f2973e577595ff347a3118bd890dc105e1b', 'sha512-Da6ELF6KjXsB2WrnOsYZmSo0wYlux2W3eyQQ7S3bnnsATXCL+rMjnY1IePQ7q99Ae1Schymk34EvaBwnskierw=='],
  '@deepseek-ai/dsh-tool-pwsh-persistent': ['3697a0506ff5bde64c167813fa440654e5894ce4576ca5e3f82904606058365c', 'sha512-T12tSDArX9JHnwgbBcYWSshLRVb43q4ctY564We6joun/9FmYsUPryphPumh2X5c85gp4nuTRHDzw+uXE6NydQ=='],
  '@deepseek-ai/dsh-tool-ralph': ['1460330392cf9de6f2a5c3f5021a169d4caa42e4490d50f90b7562d24671e43c', 'sha512-ySEr5jwKycC+2/kzNedZKl46GGoQN6FzVpK021Lae6q+csqAjTdi1I55j462cL8w4ZgVzviiHGf84K68rftwYw=='],
  '@deepseek-ai/dsh-tool-schedule': ['1b36a54f303c1c672398773c36af3865b4edbf9512891e3f8944e02bd4216938', 'sha512-cB+FMLzsXg3orjRRmOS2XmaaPu+8AAFCgcus1NmONTOhSLORwSrIgdo3h7gHyiUHPxKefknp45aIQ8r//QCRyA=='],
  '@deepseek-ai/dsh-tool-session-query': ['b55476ea10ec746212e25b5316f91dc7eaae9f1772f048423b5194628d004c24', 'sha512-ORrXhjYrqLR4Xkgwm3xpbTWg3a4p8tNswUr4RDUGP3teJOfPvBJAM04ua7ad1kOrKHATRBPU7aRdpjkzTFgY7Q=='],
  '@deepseek-ai/dsh-tool-skill': ['dc4644659d9d08d19a0bb7ed5147dd3fe41a41f9d255c45d4f62726ff27518fa', 'sha512-tsLsMoudviQqVYlGFk44o24U43sQ/TpO8Y/BUJ8Hq3bePLGF9TMB//x3jBn3rerRmOQVwa72/7cSjhmd/dTF2w=='],
  '@deepseek-ai/dsh-tool-str-replace-editor': ['c1f48928cb5023ecf3fc3d7a64bf2ac954823ba91acc57449c42f2645f918ff1', 'sha512-sFTdGxFXOyZ21QqMDkqLmhHMmSqb1tKceNENXAne1IgthqgdJO1ys4bqK74gFK4m+EBMliCCpeLe1GKioNt88Q=='],
  '@deepseek-ai/dsh-tool-subagent': ['0e46700605956637553a8e0eff95e3f9a535a6b1b6ac62ac18aa791cb96792ec', 'sha512-q0bq6taXvKjEH4Q1gSkMBSLsnL9+FtzKgViw5gs780BHmmPXVIm/daWxs7hagvn78tpjsux5J8VMqf11vqncIw=='],
  '@deepseek-ai/dsh-tool-subagent-control': ['bb00ae2351407284d47e9ec52f2378c60a1f0f1f54a697ca0413d0e326bcb20a', 'sha512-UsJRZpjwpo8Y/HG7yMZvmXHCVCcwBEC/7EF6LbeayNuwPIUsbmuOD4vzZleULZs6SYLn3ywjthuUPG31WB+HKQ=='],
  '@deepseek-ai/dsh-tool-terminal': ['57c614250531c1efb943e32bdf69b3b8b6be9384e8b11ed0d7dd2b90798704df', 'sha512-ow//BW86hLqverJvRkHOx+Z7U9ENmvrU4pdCNwHtL7F8kyzZw751Axs/pFvwIJ8GvqwilbpMWEdcD2zXYvaHeQ=='],
  '@deepseek-ai/dsh-tool-todo': ['2fc9616978830e29cfe4a0261153b15cfb707b96fd07d3d356180192ee3a5ed4', 'sha512-APubdzuWEL+9mXwKe7OCiHMAN8wPzOpWPXo5viB43ykMCrjwyoprf3cSZjrwhIGuUDEhUz3dGWKQHq78rbuURA=='],
  '@deepseek-ai/dsh-tool-web': ['fb0a8e14a8b3a1be427efa9b32eb08539193382be5fe91c13c77fbea4720599c', 'sha512-600qjCKB8N2Aq47xul4E7i+0jNlABuiGcbmvjMBeREHA9naVZuHAVu2Ay8pAVrb1wAGCx0g81Oi8RdLtiIiGvQ=='],
  '@deepseek-ai/dsh-tool-workflow': ['35e0988acc68fb2498c3403d014dc6f5f666d0a83970d7af7ee8c188ea5696db', 'sha512-0HPpgrzDcsAl3t3rX71zYzwElGTefFj+qGeU5eKrjUKwhr6lR+UwtXCgQlxtlC8jxmTBiSFDFsjAszlqxf2g1g=='],
  '@deepseek-ai/dsh-tool-working-directory': ['456dc4e528d059848dbe1ad3b0de88fe12a0d2dab160d83fbbfb2c33f0523bf3', 'sha512-i9hSDS0nwpctlaiJlqMnPKNEqFHraId1VJP4/fK26Tb5L1lzJYGjBfnmGqcgQrALndhzABCKveKMq1PFHec0xQ=='],
  '@deepseek-ai/dsh-tool-workspace-dependencies': ['f0b4b8dbd5ecdbe559382d856c95ddf0f0538fdef77a6b7c2d0382f199cd83b0', 'sha512-PJQhHMgjxeX6PJXpRG2yzULK42JUVEyileiLh5EFjN+NZIRpPkjOdtgHExotdzQMD+4eX5FSPKXPZjpuqqmTGA=='],
  '@deepseek-ai/dsh-tools': ['84c750c0ce43c9135889c1e29d84ff0dcba5e14abb779a32b510caa6ce5fefa7', 'sha512-svB49dLPCHkKHgGwik3dTvEH0sL1vKwIzlQgqjE4qzEqFbSEROW8fByk3g2y2lxDv8TqgEUa0Vp2qFrVbm2lfw=='],
  '@deepseek-ai/dsh-typert-loader': ['afbdddacb39a013eaf0d410a4a2ab9583f7bf0d7b4ddc5e242ca5b755e1bc758', 'sha512-Ehv+HPFoF+DpaLOrQdDW8WIedpzcZlAKAni87sPovYrn49tiExJ5xz/nt3nHtVVuKgEBMpyfLOknoB0z62h7Sw=='],
  '@deepseek-ai/dsh-typert-protocol': ['353f1156de2fadca908951c5b07e827a49e044b392fc6e461bf444286fdd8be4', 'sha512-TrasPUFkoUafa9gAALMRYy2skAiM1nQ9qmmbgWF8FyHyIQsMTK4BTW8g4JcRnS0+y9YTIk2OytRT2ps9NGzI9A=='],
  '@deepseek-ai/dsh-typert-registry': ['a00b79d827f6a5e96d61f9273816585e9e37210acf358ab4e7437cf7bb245dcb', 'sha512-rc4uZ17kD+fe2Cbk57S9OcSHfTI9Nui7HLymVodSfMr6uhRrImhoUFMBghgQeh1CGoUX2zJMr5+g4R0S86Ndcw=='],
  '@deepseek-ai/dsh-user-approval': ['affe5cb1769f81604bb2115533eedc267f9e065b5f901b50e2fe708b2d76a7d2', 'sha512-zH3TXxkzwIxIlHZfqqjv/lzDr/kOGkKk3BHPEwkyRyaJNi+dx68LiMgmzylYBVziHgqyGtYcYmbOutGCzJoCUA=='],
  '@deepseek-ai/dsh-user-questions': ['884661a72a9673437273152b29a92485dba9c743490c14609a229346f23a3a6c', 'sha512-COY40boWZ7XEszSvMGZ4CY5ze5ujCdA+Trtqx5C6ioqWzH9e8YbkY7AxyCOadxVO++5zAsqvsAfq65cZUPIMGA=='],
  '@deepseek-ai/dsh-util-code-language': ['3b1578e94e4f99c47fc02e298966ea8f956569f28947798a241b158832582e04', 'sha512-kVV4DspSt7ryQzoO65lI1yb5a7ViCYfT4KsZmeZfw9P0erlN+UmmNcqVtpeBLIP4faPHl328wWQnGsBPke+Zzg=='],
  '@deepseek-ai/dsh-util-crypto': ['4e95fb31058e9d9a40dc9fc73cbed26b8805a488e8e5aad1be074af4523831b6', 'sha512-I9Nhh3/64HPzjdR/mUt0J534FYHgodMUe0coXtA91+kxGcJQcSHOYouewv4hf0NWw0BuLh5zihTdtldZtobOWA=='],
  '@deepseek-ai/dsh-util-time': ['7de4dadec36150b12952ca98446a3d4daf0f17f5272306a1e4cbf1b0914286fa', 'sha512-41h2iC0vuNncEYCCa/C+NcPaHk6157Xaih1ldVveTkbD2jCFvzDIyFz6kDaV4xtR5GicCiR4X1XXVBvzohCNaQ=='],
  '@deepseek-ai/dsh-util-values': ['87cca0530e03d08b4a771a3090cbb9566c5f08f54d856afb87f7a506772a4fd2', 'sha512-UN4B/Fa9zAunYN3UuXDQ3QknxF/lMKNwTu2WxXKKEC+Ejz745po7I/JmsVFVa7+socfuwwTmVrfSsddRVU+lew=='],
  '@deepseek-ai/dsh-util-workspace-path': ['36b05d6dd0d12da7bdaa9bf96528e0b25eefd0f2a43b3484c9d0424a68409164', 'sha512-Xd276NSb4nasYk41gYgoRxaQ9DckTVX/+Y2hUPye8a3St5bu8XUTt+mBRtkrOMD+p8+0kCnCEemIrItYqFaIUw=='],
  '@deepseek-ai/dsh-web': ['add77ee026a4cb5e90a116780967310621e7e5299a88743535890b4920360ab0', 'sha512-WTIQxGBuwsBI/VMl9Fnh8cjSMxkmkivPPGVQLbETpgTw1qRlUUuYqovAQjYN7aFddCFGQL9NE78ISBjDLXt1TQ=='],
  '@deepseek-ai/dsh-web-app': ['d5ea22dcab4466119ce3968893955f993a0f8a6a61ce1403c89ea71633f53dee', 'sha512-Kke1tUc79v8o/RfO3KwBi6WWpCDoivskuUys9wArRARoPXG7BzUZA7bVnKWlEqYCh4EecXXu5esYdeevcWCrDg=='],
  '@deepseek-ai/dsh-web-deepseek-api': ['ee52aab93b8bea41a7242fcd4ce98977261251f458c63939dbd2b665b848c3e3', 'sha512-VtM7/AQKh4dgePz3bbR75qMqr316HFv1QxKvKieiODyfqA9zni8mLP5wAR/xO9uLywVsSmkJ8BQWVnEI85efhA=='],
  '@deepseek-ai/dsh-web-fetch-http': ['935420f256d7bdefd6b919f33b94d80ad5231d095f1a629e86e00675e5415317', 'sha512-3rMViGbwI0pgSPNYUfffTNO1TVmL9dOJ1646np8QLGQvYpXoXxKGXDSyg3Hh/uTAkanbll7C9wUWW03Csqzu1g=='],
  '@deepseek-ai/dsh-web-frontend': ['704626363e219a26f9a97392705f513e9db598627a511d9d1cfb33545128a4d9', 'sha512-SfyhRONcLlAI8xM0KOtqboK7IZFdJAKYBizoKsPMegtoFMdGrkNHg18xSlOTTHd7pkPLRhwRNVc55HPMQlUnxA=='],
  '@deepseek-ai/dsh-web-search-deepseek': ['a5d8aea5893ad07049942e02160f3282f207171bf22f10d4cf94581deaff87da', 'sha512-wTOUSDd4fqnJUZ0jnN3Vo4RU4OLxcapw4+fNVG8zVQnAJqACICOEaGSAoj/iCAKayDzLRyjoYpo8l4EVGNFcVQ=='],
  '@deepseek-ai/dsh-win32-process': ['55c582355186dede0fefca08f6d1066ea840b6d0c5f2b1782602f424d9bbb263', 'sha512-gFIGhQSnoQGZZ2oFkR5kEtTpgAS8CzI9+bVHDoyHF0ZAgb1DHMokK+xDGLNXziKqoKTvHtw75oML8YRUvb6a+A=='],
  '@deepseek-ai/dsh-workflow': ['be03cbd1a0ec90c1a0fc0fa3dff3a647f385910f255dc159f25f32e11faf1339', 'sha512-i/zShfrLd9R8Q9zeMlOuoNV98v9Y78ameo+hkMq+ikIlIH4YnOth6S8lkfK2wRJUPbAMBQqaGVlzblM8EZkwrg=='],
  '@deepseek-ai/dsh-workflow-ptc': ['21d81a168425a4f2a88d74f0b8a5d6b21d4e88fbaf3eb61401457afe5cde28b4', 'sha512-xGnnv+VWUcq1+vh0m7YHXMthL4oV2dVYe9m/wEE6RGf+dPIuO0gu61ZZnsD+qJBQ0WR1IV2pkj04sOhhen9Mow=='],
  '@deepseek-ai/dsh-working-directory': ['b0725fd3f7d6646a7920a6c4d486ceda70c3eefd8281b09ba67425e1d4263373', 'sha512-z0K5TEUz755hk6HL82IFjFosVge3J9jGUlDved7ZlJ4TKylC09psP/BrVit9L28HCNnyWNO525jt7G9bv0/XNA=='],
  '@deepseek-ai/dsh-workspace': ['203dc114e888409ca828cb88fde4ec969f668d47e0914ba9c1884cc5bd2a5f47', 'sha512-zLxakuwRwuVagCeGpKN4zzXF0+GByJp5PH3gFlFFRIAiCb4+oU62uR3pbG19HmFqjye4d+aYhFcA/bALPjpxLg=='],
  '@deepseek-ai/dsh-workspace-changes': ['80037784facc3e8bd9cf8737a98618b0a91f2efda33ba027ad0ebe5839769e44', 'sha512-XtbofZd095CAbqXRPZTxyCzcq/0bM+U4gRzO7Zqhg0WNRq6gZUmNIEK/FBGvg21bYOG/GNq5K/UJwjebr9SVQg=='],
};
const requiredComponents = [
  '@deepseek-ai/dsh-workspace/lib/index.js',
  '@deepseek-ai/dsh-storage-domain/lib/index.js',
  '@deepseek-ai/dsh-api-workspace-controller/lib/index.js',
  '@deepseek-ai/dsh-api-workspace-controller/lib/typert.host.js',
  '@deepseek-ai/dsh-api-session-controller/lib/index.js',
  '@deepseek-ai/dsh-api-session-controller/lib/typert.host.js',
  '@deepseek-ai/dsh-app-boot/lib/index.js',
  '@deepseek-ai/dsh/lib/profile-boot.js',
  '@deepseek-ai/dsh/lib/profile-boot-e2mS45fC.js',
];
const disabled = [
  'session-title-llm', 'llm-pi-ai', 'llm-deepseek', 'llm-deepseek-account',
  'web-search-deepseek', 'web-deepseek-api', 'web-fetch-http',
  'session-telemetry-otel', 'desktop-product-telemetry', 'product-analytics',
  'schedule', 'ui-schedule', 'directory-picker', 'open-in-app', 'ui-sidebar-browser',
  'workspace-changes', 'tool-working-directory', 'preset-minimal', 'preset-ptc', 'preset-cordis',
];
// Public profile configuration only; no package source or Remote contract is changed.
const configuration = [
  ...disabled.map(id => ({id, disabled: true})),
  {id: 'web-runtime', config: {openBrowser: false, printUrl: false, surfaceContext: false}},
  {id: 'session-controller', config: {nativeOpen: false}},
  {insert: [{id: 'f124-order-preset', name: '@deepseek-ai/dsh-agent-preset',
    config: {id: 'f124-order', plugins: []}}]},
];
const readMethods = new Set([
  'session/list', 'session/events', 'session/page', 'session/projections',
  'session/modelCatalog', 'session/search', 'workspace/follow',
]);
const seedMethods = new Set(['workspace/create', 'session/create', 'session/rename']);
const digest = value => createHash('sha256').update(value).digest('hex');
const equivalent = (left, right) => JSON.stringify(left) === JSON.stringify(right);
const privateValues = new Set();
const ownedRequests = new Map();
const loaded = new Map(), loadedPackages = new Map(), verifiedPackages = new Map();
const writes = [], seed = [], observer = [], mutations = [], workspaceChanges = [], sessionEvents = [];
const otherDomainChanges = Object.create(null);
const pending = new Set();
const admitted = new WeakMap();
const releases = [];
let stage = 'environment', evidenceFd, evidenceSequence = 0, httpSequence = 0;
let host, fence, hooks, input, socket, stopHttp, fixture, origin, beforeBoot, coldBaseline;
let feedState, feedSequence = 0, captureFailure, feedFailure, normalShutdown = false, seedComplete = false;
let modelCalls = 0, toolCalls = 0, toolResults = 0;

function check(condition, code, fields = {}) {
  if (!condition) throw Object.assign(new Error(code), {witnessCode: code, ...fields});
}
function encode(value) {
  const text = JSON.stringify(value);
  check(!/(?:[?&]token=|dsh-auth-|Bearer\s)/i.test(text), 'secret-in-evidence');
  for (const secret of privateValues) check(!text.includes(secret), 'capability-in-evidence');
  return text;
}
function record(kind, fields = {}) {
  appendFileSync(evidenceFd, encode({kind, generation, pid: process.pid, sequence: ++evidenceSequence, ...fields}) + '\n');
}
function send(value) { output(encode(value) + '\n'); }
function rememberSecret(value) {
  if (typeof value === 'string' && value.length >= 8) privateValues.add(value);
}
function witnessError(error) {
  captureFailure ??= error.witnessCode ?? 'witness-capture-failed';
}
function projection(row) {
  check(row && Array.isArray(row.sessionIds) && row.sessionIds.every(id => typeof id === 'string' && id), 'workspace-membership-shape');
  check(new Set(row.sessionIds).size === row.sessionIds.length, 'duplicate-workspace-member');
  const order = [...row.sessionIds];
  return {order, sessionIds: order};
}
function sameMembers(ids) {
  return equivalent([...ids].sort(), Object.values(fixture.ids).sort());
}
async function privateDirectory(path) {
  check(isAbsolute(path) && await realpath(path) === path, 'noncanonical-private-directory');
  const stat = await lstat(path);
  check(stat.isDirectory() && !stat.isSymbolicLink() && stat.uid === process.getuid() && !(stat.mode & 0o077), 'unowned-private-directory');
}

// This is shared by the production load hook and the isolated integrity control.
function verifyPackage(modules, name) {
  const root = join(modules, name);
  const cached = verifiedPackages.get(root);
  if (cached) return cached;
  const expected = Object.hasOwn(releaseInventory, name) ? releaseInventory[name] : undefined;
  check(expected, 'unrecognized-official-package', {package: name});
  check(realpathSync(root) === root, 'noncanonical-official-package', {package: name});
  const files = new Map();
  let manifest;
  const scan = (directory, prefix = '') => {
    for (const entry of readdirSync(directory, {withFileTypes: true})) {
      if (!prefix && entry.name === 'node_modules') continue;
      const file = prefix + entry.name;
      check(!/[\0\n]/.test(file) && !entry.isSymbolicLink(), 'nonregular-official-file', {package: name});
      const path = join(directory, entry.name);
      if (entry.isDirectory()) scan(path, file + '/');
      else {
        check(entry.isFile(), 'nonregular-official-file', {package: name});
        const bytes = readFileSync(path);
        files.set(file, digest(bytes));
        if (file === 'package.json') manifest = JSON.parse(bytes);
      }
    }
  };
  scan(root);
  check(manifest?.name === name && manifest.version === version, 'loaded-package-version-mismatch', {package: name});
  const tree = createHash('sha256');
  for (const file of [...files.keys()].sort()) tree.update(file).update('\0').update(files.get(file)).update('\n');
  const treeSha256 = tree.digest('hex');
  check(treeSha256 === expected[0], 'official-package-tree-mismatch', {package: name, version: manifest.version});
  const info = {name, version: manifest.version, path: join(root, 'package.json'), sha256: files.get('package.json'),
    treeSha256, archiveIntegrity: expected[1], fileCount: files.size};
  const verified = {root, files, info};
  verifiedPackages.set(root, verified);
  return verified;
}

function checkIntegrity() {
  stage = 'integrity';
  check(process.argv.length === 5, 'expected-integrity-modules-and-package');
  const modules = process.argv[3], name = process.argv[4];
  check(isAbsolute(modules) && realpathSync(modules) === modules, 'noncanonical-integrity-runtime');
  const verified = verifyPackage(modules, name);
  send({integrity: true, version, releaseSource, package: verified.info});
}


function networkBoundary() {
  let allowedOrigin, blocked = 0;
  const undo = [];
  const deny = () => { blocked++; check(false, 'nonfixture-network-or-child'); };
  const replace = (object, key, wrap) => {
    const original = object[key];
    undo.push(() => { object[key] = original; });
    object[key] = wrap(original);
  };
  replace(globalThis, 'fetch', original => function(value, options) {
    const url = new URL(value instanceof Request ? value.url : value);
    if (url.origin !== allowedOrigin || url.username || url.password) return deny();
    return original(value, options);
  });
  replace(net.Socket.prototype, 'connect', original => function(...args) {
    const option = Array.isArray(args[0]) ? args[0][0] : args[0];
    const {host, port, path} = typeof option === 'object' && option !== null ? option : {host: args[1], port: option};
    if (path || host !== '127.0.0.1' || `http://127.0.0.1:${port}` !== allowedOrigin) return deny();
    return Reflect.apply(original, this, args);
  });
  for (const resolver of [dns, dns.promises]) {
    replace(resolver, 'lookup', original => function(host, ...args) {
      if (host !== '127.0.0.1') return deny();
      return original.call(this, host, ...args);
    });
    for (const key of Object.keys(resolver).filter(key => key.startsWith('resolve') || key === 'reverse'))
      replace(resolver, key, () => deny);
  }
  for (const key of ['connect', 'send']) replace(dgram.Socket.prototype, key, () => deny);
  for (const key of ['spawn', 'spawnSync', 'exec', 'execSync', 'execFile', 'execFileSync', 'fork'])
    replace(childProcess, key, () => deny);
  syncBuiltinESMExports();
  return {
    allow(value) { allowedOrigin = value; },
    get blocked() { return blocked; },
    restore() { for (const restore of undo.reverse()) restore(); syncBuiltinESMExports(); },
  };
}

// Observe below compression, before native routing, without consuming/replaying input,
// replacing responses, or issuing an ordering call on behalf of either desktop.
function installHttpWitness() {
  const starts = channel('http.server.request.start');
  const watch = ({request: req, response: res}) => {
    const pathname = req.url?.split('?', 1)[0];
    if (req.method !== 'POST' || !pathname?.startsWith('/api/')) return;
    const method = pathname.slice('/api/'.length);
    if (!method.startsWith('workspace/') && !method.startsWith('session/')) return;
    const entry = {method, httpMethod: req.method, path: pathname, requestSequence: ++httpSequence, duringSeed: !seedComplete};
    pending.add(entry);
    const requestChunks = [], responseChunks = [];
    let requestBytes = 0, responseBytes = 0;
    const limit = 1024 * 1024;
    const emit = req.emit, write = res.write, end = res.end;
    req.emit = function(event, ...args) {
      if (event === 'data') {
        const bytes = args[0];
        requestBytes += bytes.length;
        if (requestBytes <= limit) requestChunks.push(bytes);
      }
      return Reflect.apply(emit, this, [event, ...args]);
    };
    const capture = (chunk, encoding) => {
      if (chunk === undefined || chunk === null) return;
      const bytes = Buffer.isBuffer(chunk) ? chunk : Buffer.from(chunk, typeof encoding === 'string' ? encoding : undefined);
      responseBytes += bytes.length;
      if (responseBytes <= limit) responseChunks.push(bytes);
    };
    res.write = function(...args) { capture(args[0], args[1]); return Reflect.apply(write, this, args); };
    res.end = function(...args) { capture(args[0], args[1]); return Reflect.apply(end, this, args); };
    let finished = false;
    const finish = complete => {
      if (finished) return;
      finished = true;
      pending.delete(entry);
      req.emit = emit;
      try {
        check(requestBytes <= limit && responseBytes <= limit, 'wire-witness-limit');
        const body = JSON.parse(Buffer.concat(requestChunks, requestBytes).toString('utf8'));
        const bytes = Buffer.concat(responseChunks, responseBytes);
        const contentEncoding = res.getHeader('content-encoding') ?? 'identity';
        check(contentEncoding === 'identity' || contentEncoding === 'gzip', 'unknown-wire-content-encoding');
        const decoded = contentEncoding === 'gzip' ? gunzipSync(bytes, {maxOutputLength: limit}) : bytes;
        const response = complete && res.statusCode === 200 ? JSON.parse(decoded.toString('utf8')) : null;
        const owner = ownedRequests.get(body.rpcId);
        ownedRequests.delete(body.rpcId);
        const actor = owner?.actor ?? 'desktop';
        const admission = admitted.get(req);
        Object.assign(entry, {
          actor, request: body.payload?.args?.request ?? body.payload?.args?._request ?? null, body, rpcId: body.rpcId ?? null,
          responseRpcId: response?.rpcId ?? null, response, ok: response?.result?.ok === true,
          code: response?.result?.error?.code ?? null, http: res.statusCode,
          authenticated: admission?.authenticated === true, principal: admission?.principal ?? null, complete,
        });
        check(body.type === 'client-request' && body.method === method && typeof body.rpcId === 'string', 'wire-request-envelope');
        if (response !== null) check(response.type === 'server-response' && response.rpcId === body.rpcId, 'wire-response-correlation');
        if (owner) check(owner.method === method, 'observer-request-attribution');
        if (method === orderingMethod) {
          writes.push(entry);
          record('ordering-attempt', entry);
          check(actor === 'desktop', 'fixture-issued-ordering-write');
          check(entry.authenticated && entry.principal === 'owner', 'unsigned-ordering-request');
          const keys = Object.keys(entry.request ?? {}).sort();
          check(equivalent(keys, ['sessionId', 'workspaceId']) ||
            equivalent(keys, ['beforeSessionId', 'sessionId', 'workspaceId']), 'nonstock-ordering-fields');
        } else if (actor === 'seed') {
          seed.push(entry);
          record('seed-api', entry);
          check(generation === 1 && entry.duringSeed && seedMethods.has(method), 'seed-outside-setup');
        } else if (actor === 'observer') {
          observer.push(entry);
          record('observer-api', entry);
          check(method === 'session/list', 'observer-issued-mutation');
        }
        if (owner) check(entry.authenticated && entry.principal === 'owner', 'unsigned-fixture-request');
        if (!readMethods.has(method)) {
          mutations.push(entry);
          if (actor === 'desktop' && method !== orderingMethod) record('unexpected-mutation', entry);
        }
      } catch (error) { witnessError(error); }
    };
    res.once('finish', () => finish(true));
    res.once('close', () => finish(res.writableFinished));
  };
  starts.subscribe(watch);
  return () => starts.unsubscribe(watch);
}

async function diskState() {
  const path = join(process.env.DSH_HOME, 'storages', 'workspace.json');
  const bytes = await readFile(path);
  const document = JSON.parse(bytes);
  check(document.unit?.name === 'workspace' && document.unit.version === 2, 'unexpected-workspace-storage-format');
  check(equivalent(Object.keys(document.tables.workspaces), [fixture.workspaceId]), 'unexpected-disk-workspace');
  check(equivalent(document.global.workspaceIds, [fixture.workspaceId]), 'unexpected-disk-workspace-order');
  check(document.global.archivedSessionIds.length === 0 && document.global.pinnedSessionIds.length === 0, 'unexpected-archive-or-pin');
  check(document.global.pendingMutation === undefined, 'unfinished-workspace-mutation');
  const row = document.tables.workspaces[fixture.workspaceId];
  return {...projection(row), path, sha256: digest(bytes), row};
}
function authority() {
  const rows = host.ctx.workspaceRegistry.list();
  check(rows.length === 1 && rows[0].id === fixture.workspaceId, 'unexpected-native-workspace');
  return projection(rows[0]);
}
function liveSessionIds() { return host.ctx.sessions.list().map(session => session.id); }

async function authenticate(launchUrl) {
  const response = await fetch(launchUrl, {redirect: 'manual', signal: AbortSignal.timeout(5000)});
  const cookie = response.headers.getSetCookie().map(value => value.split(';', 1)[0]).find(value => value.startsWith('dsh-auth-'));
  check([302, 303].includes(response.status) && cookie, 'native-authentication-failed');
  rememberSecret(cookie);
  rememberSecret(cookie.slice(cookie.indexOf('=') + 1));
  await response.body?.cancel();
  return cookie;
}
function client(actor, cookie) {
  return async (method, request) => {
    check(actor === 'seed' ? generation === 1 && !seedComplete && seedMethods.has(method) :
      actor === 'observer' && method === 'session/list', 'non-read-observer-or-invalid-seed');
    const rpcId = randomUUID();
    ownedRequests.set(rpcId, {actor, method});
    const args = method === 'session/list' ? {_request: request} : {request};
    const body = {type: 'client-request', method, rpcId, payload: {args}};
    const response = await fetch(new URL('/api/' + method, origin), {
      method: 'POST', redirect: 'error', signal: AbortSignal.timeout(8000),
      headers: {cookie, 'content-type': 'application/json'}, body: JSON.stringify(body),
    });
    check(response.status === 200, 'native-rpc-http-failure');
    const frame = await response.json();
    check(frame.type === 'server-response' && frame.rpcId === rpcId, 'native-rpc-correlation');
    check(frame.result?.ok === true, 'native-rpc-refusal');
    return frame.result.value;
  };
}

async function openFeed(WebSocket, cookie) {
  const url = new URL('/api/remote.mux', origin);
  url.protocol = 'ws:';
  const streamId = randomUUID();
  socket = new WebSocket(url, {headers: {cookie, origin}, perMessageDeflate: false});
  socket.on('error', () => { feedFailure ??= 'native-feed-socket-error'; });
  socket.on('close', () => { if (!normalShutdown) feedFailure ??= 'native-feed-ended'; });
  socket.on('message', (bytes, binary) => {
    try {
      check(!binary, 'binary-workspace-feed');
      const frame = JSON.parse(bytes.toString('utf8'));
      check(frame.streamId === streamId && frame.type === 'item', 'native-workspace-feed-failure');
      const value = frame.value;
      record('workspace-feed', {feedSequence: ++feedSequence, frame});
      if (value.type === 'baseline' || value.type === 'replace') {
        check(value.value.items.length === 1, 'unexpected-feed-workspace');
        const row = value.value.items.find(row => row.workspaceId === fixture.workspaceId);
        check(value.value.archivedSessionIds.length === 0 && value.value.pinnedSessionIds.length === 0, 'unexpected-feed-pin-or-archive');
        feedState = projection(row);
      } else if (value.type === 'upsert') {
        check(value.workspace.workspaceId === fixture.workspaceId, 'unexpected-feed-upsert');
        feedState = projection(value.workspace);
      } else if (value.type === 'order') {
        check(equivalent(value.workspaceIds, [fixture.workspaceId]), 'unexpected-feed-workspace-order');
      } else check(false, 'unexpected-workspace-feed-change');
    } catch (error) { feedFailure ??= error.witnessCode ?? 'native-feed-decode-failed'; }
  });
  await once(socket, 'open', {signal: AbortSignal.timeout(5000)});
  const request = {type: 'open', streamId, endpoint: 'workspace/follow', payload: {args: {}}};
  socket.send(JSON.stringify(request));
  record('observer-stream-open', {request});
  releases.push(async () => {
    if (socket.readyState === WebSocket.OPEN) {
      socket.send(JSON.stringify({type: 'cancel', streamId}));
      const closed = once(socket, 'close', {signal: AbortSignal.timeout(3000)});
      socket.close(1000);
      await closed;
    }
  });
}

async function observe(phase, rpc) {
  check(/^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$/.test(phase), 'invalid-observe-phase');
  const liveBefore = liveSessionIds();
  // Stock DSH exposes session/list; workspace/follow supplies its workspace baseline.
  const list = await rpc('session/list', {});
  check(Array.isArray(list.items), 'native-session-list-shape');
  const sessionIds = list.items.map(item => item.sessionId);
  check(sameMembers(sessionIds) && new Set(sessionIds).size === letters.length, 'native-session-membership-changed');
  for (const letter of letters) {
    const item = list.items.find(item => item.sessionId === fixture.ids[letter]);
    check(item.projections?.values?.title === fixture.titles[letter], 'native-session-title-changed');
  }
  let disk, native, previous, settled = false;
  const deadline = Date.now() + 4000;
  while (Date.now() < deadline) {
    check(!captureFailure, captureFailure ?? 'wire-capture-failed');
    check(!feedFailure, feedFailure ?? 'feed-failed');
    native = authority();
    disk = await diskState();
    const stamp = JSON.stringify({native, sha256: disk.sha256, feedSequence, writes: writes.length, domainChanges: workspaceChanges.length});
    if (pending.size === 0 && equivalent(native, authority()) && equivalent(native, feedState) &&
        equivalent(native, projection(disk)) && stamp === previous) {
      settled = true;
      break;
    }
    previous = stamp;
    await delay(25);
  }
  check(settled, 'native-feed-disk-did-not-settle');
  check(sameMembers(native.sessionIds), 'native-workspace-membership-changed');
  const liveAfter = liveSessionIds();
  const snapshot = {
    phase, generation, workspaceId: fixture.workspaceId, order: native.order, sessionIds,
    native, feed: feedState, disk: {order: disk.order, sessionIds: disk.sessionIds, path: disk.path, sha256: disk.sha256},
    writes: [...writes], seedCount: seed.length, observerReadCount: observer.length,
    fixtureMutationCount: mutations.filter(entry => entry.actor !== 'desktop' && !entry.duringSeed).length,
    workspaceDomainChangeCount: workspaceChanges.length, workspaceDomainSequence: [...workspaceChanges],
    sessionEventCount: sessionEvents.length, otherDomainChanges: {...otherDomainChanges},
    unexpectedMutations: mutations.filter(entry => entry.actor !== 'seed' && entry.method !== orderingMethod),
    liveSessionIdsBefore: liveBefore, liveSessionIdsAfter: liveAfter, feedSequence, modelCalls, toolCalls, toolResults,
    blockedOperations: fence.blocked,
  };
  record('observation', snapshot);
  check(snapshot.unexpectedMutations.length === 0 && snapshot.fixtureMutationCount === 0 &&
    modelCalls === 0 && toolCalls === 0 && toolResults === 0 && fence.blocked === 0, 'unexpected-native-side-effect');
  if (generation === 2) {
    check(mutations.length === 0 && seed.length === 0 && writes.length === 0, 'cold-generation-mutated');
    check(workspaceChanges.length === 0 && sessionEvents.length === 0, 'cold-read-emitted-mutation');
    check(liveBefore.length === 0 && liveAfter.length === 0, 'cold-read-activated-session');
    check(disk.sha256 === beforeBoot.sha256, 'cold-workspace-disk-changed');
    if (coldBaseline) check(equivalent(native, coldBaseline), 'cold-first-read-order-changed');
    else coldBaseline = native;
  }
  return snapshot;
}

async function main() {
  check(process.argv.length === 3 && [1, 2].includes(generation), 'expected-generation-1-or-2');
  const [major, minor] = process.versions.node.split('.').map(Number);
  check(major > 24 || (major === 24 && minor >= 9), 'unsupported-native-node-version');
  check(process.env.M9_LANE === '/mnt' && process.env.HOME === '/mnt/profile/home' &&
    process.env.M9_TEST_HOME === process.env.HOME && process.env.DSH_HOME === '/mnt/profile/dsh', 'nonprivate-profile-environment');
  const sourceRoot = process.env.F124_SOURCE_ROOT, modules = process.env.F124_MODULES;
  const state = process.env.F124_STATE, run = process.env.F124_RUN;
  check(typeof sourceRoot === 'string' && isAbsolute(sourceRoot) && await realpath(sourceRoot) === sourceRoot, 'invalid-source-root');
  check(await realpath(fileURLToPath(import.meta.url)) === join(sourceRoot, 'gxde-aios-desktop/tests/session_drag_order/host.mjs'), 'wrong-host-source');
  check(modules === '/mnt/deps/node_modules' && await realpath(modules) === modules, 'wrong-runtime-modules');
  check((await realpath(process.execPath)).startsWith(modules + sep), 'node-outside-runtime');
  check(typeof state === 'string' && state.startsWith('/mnt/profile/') && state !== process.env.HOME && state !== process.env.DSH_HOME, 'invalid-private-state');
  check(typeof run === 'string' && run.startsWith('/mnt/evidence/'), 'invalid-evidence-directory');
  for (const path of [process.env.HOME, process.env.DSH_HOME, process.env.DSH_AGENTS_HOME, state, run]) await privateDirectory(path);
  const interfaces = networkInterfaces();
  check(Object.keys(interfaces).length === 1 && Object.hasOwn(interfaces, 'lo') &&
    interfaces.lo.every(address => address.internal), 'nonprivate-network-interface');
  check((await readFile('/proc/net/route', 'utf8')).trim().split('\n').slice(1).every(row => row.startsWith('lo\t')), 'external-network-route');
  process.umask(0o077);
  evidenceFd = openSync(join(run, `host-${generation}.jsonl`), 'wx', 0o600);
  process.once('exit', code => {
    record('process-exit', {code, normalShutdown});
    closeSync(evidenceFd);
  });
  const namespaces = Object.fromEntries(await Promise.all(['net', 'mnt', 'pid'].map(async name => [name, await readlink('/proc/self/ns/' + name)])));
  record('isolation', {namespaces, interfaces: Object.keys(interfaces), nodeVersion: process.version, nodePath: await realpath(process.execPath)});

  const workspace = join(state, 'workspace');
  const fixturePath = join(state, 'fixture.json'), closedPath = join(state, 'generation-1.closed.json');
  // Keep public launch configuration available to native profile recomposition.
  const configurationPath = join(state, 'host-settings.json');
  const configurationBytes = JSON.stringify(configuration) + '\n';
  if (generation === 1) {
    for (const path of [process.env.HOME, process.env.DSH_HOME, process.env.DSH_AGENTS_HOME, state])
      check((await readdir(path)).length === 0, 'nonvirgin-first-generation');
    await mkdir(workspace, {mode: 0o700});
    await writeFile(configurationPath, configurationBytes, {flag: 'wx', mode: 0o600});
  } else {
    check(await readFile(configurationPath, 'utf8') === configurationBytes, 'native-host-settings-changed');
    fixture = JSON.parse(await readFile(fixturePath, 'utf8'));
    check(fixture.schema === 1 && equivalent(fixture.titles, titles), 'invalid-retained-fixture');
    check(equivalent(Object.keys(fixture.ids), letters) && new Set(Object.values(fixture.ids)).size === letters.length, 'invalid-retained-identities');
    const closed = JSON.parse(await readFile(closedPath, 'utf8'));
    check(closed.normal === true && closed.origin === fixture.origin, 'first-generation-not-closed');
    beforeBoot = await diskState();
    check(beforeBoot.sha256 === closed.workspaceSha256, 'retained-disk-changed-between-generations');
    record('cold-before-native-boot', {origin: fixture.origin, workspaceId: fixture.workspaceId, disk: beforeBoot});
  }
  process.env.CHOKIDAR_USEPOLLING = 'true';
  process.env.DSH_TELEMETRY_DISABLED = '1';
  process.env.OTEL_SDK_DISABLED = 'true';
  for (const key of ['HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy', 'NODE_PATH', 'NODE_OPTIONS']) delete process.env[key];
  process.chdir(workspace);

  stage = 'provenance';
  hooks = registerHooks({load(url, context, nextLoad) {
    let path, file, verified;
    if (url.startsWith('file:')) {
      path = fileURLToPath(url);
      file = relative(modules, path);
      check(path.startsWith(modules + sep) && realpathSync(path) === path, 'loaded-module-outside-runtime');
      check(!/(?:^|\/)(?:gxde-[^/]+|dsh-go-bridge|dsh-schedule|dsh-llm-mock-server|dsh-llm-replay)\//.test(file), 'excluded-plugin-loaded');
      // A nested dependency belongs to its own package, not the enclosing DSH tree.
      const boundary = `${sep}node_modules${sep}`;
      const packageStart = path.lastIndexOf(boundary) + boundary.length;
      const match = /^(@deepseek-ai\/dsh(?:-[^/]+)?)\//.exec(path.slice(packageStart));
      if (match) verified = verifyPackage(path.slice(0, packageStart - 1), match[1]);
    }
    const result = nextLoad(url, context);
    if (verified) {
      const expected = verified.files.get(relative(verified.root, path));
      check(expected && result.source !== null && result.source !== undefined, 'component-load-source-unavailable');
      const sha256 = digest(result.source);
      check(sha256 === expected, 'loaded-component-hash-mismatch', {package: verified.info.name});
      const component = verified.info.name + '/' + relative(verified.root, path);
      loaded.set(file, {file, component, path, sha256, format: result.format});
      loadedPackages.set(verified.root, verified.info);
    }
    return result;
  }});
  fence = networkBoundary();
  stopHttp = installHttpWitness();
  const installed = createRequire(join(modules, '.f124-resolver.cjs'));
  const importInstalled = name => {
    const path = installed.resolve(name);
    check(path.startsWith(modules + sep), 'native-module-outside-runtime');
    return import(pathToFileURL(path).href);
  };

  stage = 'native-boot';
  const {loadLayeredEnv} = await importInstalled('@deepseek-ai/dsh-app-boot');
  const {prepareProfile, runProfile} = await importInstalled('@deepseek-ai/dsh/profile-boot');
  const profile = prepareProfile('web', false);
  check(profile.skippedBundles.length === 0, 'native-profile-bundle-missing');
  const profilePackages = profile.layers.map(layer => {
    const verified = verifyPackage(modules, layer.packageName);
    check(layer.packageDir === verified.root, 'profile-package-outside-runtime');
    return verified.info;
  });
  host = await runProfile({profile: 'web', environment: loadLayeredEnv('gxde-f124-drag'), patchFiles: [configurationPath],
    resolvedProfile: {profile, installAnchor: installed.resolve('@deepseek-ai/dsh/package.json')},
    args: ['--no-open', '--host', '127.0.0.1', '--port', generation === 1 ? '0' : new URL(fixture.origin).port]});
  check(host.ctx.workspaceRegistry && host.ctx.workspaceController && host.ctx.sessionController, 'native-services-missing');
  const advertised = new URL(host.ctx.webApp.getAdvertisedUrl());
  check(advertised.protocol === 'http:' && advertised.hostname === '127.0.0.1' && Number(advertised.port) > 0 &&
    !advertised.username && !advertised.password, 'nonloopback-native-listener');
  origin = advertised.origin;
  if (generation === 2) check(origin === fixture.origin, 'restart-origin-changed');
  fence.allow(origin);
  releases.push(host.ctx.on('connection/request', (req, _res, next) => {
    const admission = host.ctx.connection.admit(req);
    admitted.set(req, {authenticated: !('rejection' in admission), principal: admission.peer?.principal.kind ?? null});
    return next();
  }, {prepend: true}));
  releases.push(host.ctx.on('domain/changed', change => {
    try {
      if (change.domain === 'workspace') {
        const row = {observedSequence: workspaceChanges.length + 1, change};
        workspaceChanges.push(row);
        record('workspace-domain-change', row);
      } else otherDomainChanges[change.domain] = (otherDomainChanges[change.domain] ?? 0) + 1;
    } catch (error) { witnessError(error); }
  }));
  releases.push(host.ctx.on('session/event', (session, event) => {
    const row = {sessionId: session.id, type: event.type, seq: event.seq};
    sessionEvents.push(row);
    try { record('session-event', row); } catch (error) { witnessError(error); }
  }, {global: true}));
  releases.push(host.ctx.on('llm/stream', () => { modelCalls++; check(false, 'model-call-forbidden'); }, {global: true, prepend: true}));
  releases.push(host.ctx.on('tools/pre-execute', () => { toolCalls++; check(false, 'tool-call-forbidden'); }, {global: true, prepend: true}));
  releases.push(host.ctx.on('tools/result', () => { toolResults++; }, {global: true}));
  if (generation === 2) {
    check(liveSessionIds().length === 0, 'native-boot-activated-session');
    const afterBoot = await diskState();
    check(equivalent(afterBoot, beforeBoot), 'native-boot-rewrote-workspace');
    record('cold-before-desktop', {disk: afterBoot, native: authority(), liveSessionIds: [],
      workspaceDomainChangeCount: workspaceChanges.length, sessionEventCount: sessionEvents.length,
      observationBoundary: 'after-native-boot-before-authentication-and-desktop-start'});
  }
  const launchUrl = host.ctx.connection.authenticatedUrl(advertised.href);
  rememberSecret(launchUrl);
  for (const value of new URL(launchUrl).searchParams.values()) rememberSecret(value);

  if (generation === 1) {
    stage = 'authenticated-seed';
    check(host.ctx.workspaceRegistry.list().length === 0 && liveSessionIds().length === 0, 'native-profile-not-virgin');
    const seedRpc = client('seed', await authenticate(launchUrl));
    const created = await seedRpc('workspace/create', {path: workspace});
    check(created.created === true, 'seed-workspace-not-new');
    const ids = {};
    // Stock create attaches at the front; no ordering API is needed for the seed.
    for (const letter of [...letters].reverse()) {
      const session = await seedRpc('session/create', {workspaceId: created.workspace.workspaceId, agentPreset: 'f124-order'});
      ids[letter] = session.sessionId;
      const renamed = await seedRpc('session/rename', {sessionId: session.sessionId, title: titles[letter]});
      check(renamed.title === titles[letter], 'seed-title-refused');
    }
    check(Object.values(ids).every(id => typeof id === 'string' && id) && new Set(Object.values(ids)).size === letters.length, 'seed-identities-not-distinct');
    fixture = {schema: 1, origin, workspaceId: created.workspace.workspaceId,
      ids: Object.fromEntries(letters.map(letter => [letter, ids[letter]])), titles};
    check(equivalent(authority().order, letters.map(letter => ids[letter])), 'native-prepend-seed-order');
    // Retain identities and origin, never a substitute ordering ledger.
    await writeFile(fixturePath, encode(fixture) + '\n', {flag: 'wx', mode: 0o600});
  }
  seedComplete = true;
  stage = 'native-read-observer';
  const observerCookie = await authenticate(launchUrl);
  const observerRpc = client('observer', observerCookie);
  const {default: WebSocket} = await importInstalled('ws');
  await openFeed(WebSocket, observerCookie);
  const firstRead = await observe('startup', observerRpc);
  const components = new Map();
  for (const item of loaded.values()) components.set(item.component, item);
  check(requiredComponents.every(component => components.has(component)), 'official-component-not-loaded');
  record('provenance', {source: fileURLToPath(import.meta.url), hostSha256: digest(await readFile(fileURLToPath(import.meta.url))),
    modules, version, releaseSource, files: requiredComponents.map(component => components.get(component)),
    loaded: [...loaded.values()], loadedPackages: [...loadedPackages.values()], profilePackages,
    configuration, seedMethods: [...seedMethods], observerMethods: ['session/list', 'workspace/follow'],
    orderingWitness: 'passive-node-http-bytes-and-native-connection-admission', seedCount: seed.length,
    orderingSeedCount: writes.filter(entry => entry.actor === 'seed').length});
  record('ready', {workspaceId: fixture.workspaceId, ids: fixture.ids, titles: fixture.titles, origin,
    order: firstRead.order, writes: writes.length});
  // The sole capability-bearing IPC frame is not an evidence record; retain it in memory.
  output(JSON.stringify({ready: true, url: launchUrl, pid: process.pid, workspaceId: fixture.workspaceId,
    ids: fixture.ids, titles: fixture.titles}) + '\n');

  stage = 'commands';
  input = createInterface({input: process.stdin, crlfDelay: Infinity});
  let quit = false;
  for await (const text of input) {
    const request = JSON.parse(text);
    if (request.op === 'observe') {
      check(equivalent(Object.keys(request).sort(), ['op', 'phase']), 'invalid-observe-request');
      send(await observe(request.phase, observerRpc));
    } else {
      check(request.op === 'quit' && equivalent(Object.keys(request), ['op']), 'unknown-host-operation');
      quit = true;
      break;
    }
  }
  check(quit, 'host-input-closed-without-quit');
  stage = 'shutdown';
  const lastRead = await observe('before-quit', observerRpc);
  normalShutdown = true;
  for (const release of releases.splice(0).reverse()) await release();
  await host.shutdown.shutdown(0);
  check(!process.exitCode, 'native-shutdown-failed');
  host = undefined;
  const disk = await diskState();
  check(disk.sha256 === lastRead.disk.sha256, 'shutdown-rewrote-workspace');
  if (generation === 1) await writeFile(closedPath, encode({normal: true, origin, workspaceSha256: disk.sha256}) + '\n', {flag: 'wx', mode: 0o600});
  record('shutdown', {normal: true, disk, writes: writes.length, workspaceDomainChangeCount: workspaceChanges.length,
    sessionEventCount: sessionEvents.length, otherDomainChanges, blockedOperations: fence.blocked});
  send({bye: true});
}

try {
  if (process.argv[2] === '--check-integrity') checkIntegrity();
  else await main();
} catch (error) {
  normalShutdown = false;
  process.exitCode = 1;
  const failure = {error: true, generation, stage, code: error.witnessCode ?? 'native-host-failed',
    ...(error.package ? {package: error.package} : {}), ...(error.version ? {version: error.version} : {})};
  if (evidenceFd !== undefined) record('failure', failure);
  diagnostic(JSON.stringify(failure) + '\n');
} finally {
  input?.close();
  if (socket && socket.readyState !== 3) socket.terminate();
  for (const release of releases.splice(0).reverse()) {
    try { await release(); } catch { process.exitCode = 1; }
  }
  if (host) {
    try { await host.shutdown.shutdown(Number(process.exitCode ?? 1)); } catch { process.exitCode = 1; }
  }
  stopHttp?.();
  hooks?.deregister();
  fence?.restore();
}
