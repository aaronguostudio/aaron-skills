import assert from 'node:assert/strict';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';
import { build } from 'vite';
import { isSiteInput } from '../scripts/site-inputs.mjs';

const websiteRoot = fileURLToPath(new URL('../', import.meta.url));
const repoRoot = fileURLToPath(new URL('../../', import.meta.url));
const rendererPackages = new Set(['remotion', 'hyperframes', 'bun']);

test('the website production build uses deployable inputs', async t => {
  const modulePaths = new Set();
  await build({
    root: websiteRoot,
    configFile: path.join(websiteRoot, 'vite.config.mjs'),
    build: { write: false },
    logLevel: 'silent',
    plugins: [{
      name: 'collect-site-inputs',
      buildEnd() {
        for (const id of this.getModuleIds()) {
          if (id.startsWith('\0')) continue;
          const [filename] = id.split('?', 1);
          modulePaths.add(path.relative(repoRoot, filename).split(path.sep).join('/'));
        }
      },
    }],
  });

  const untrackedInputs = [];
  const outsideDependencies = [];
  const rendererDependencies = [];
  for (const modulePath of [...modulePaths].sort()) {
    const segments = modulePath.split('/');
    const dependencyIndex = segments.lastIndexOf('node_modules');
    if (dependencyIndex === -1) {
      if (!isSiteInput(modulePath)) untrackedInputs.push(modulePath);
      continue;
    }

    const packageStart = dependencyIndex + 1;
    const packageLength = segments[packageStart].startsWith('@') ? 2 : 1;
    const packageName = segments.slice(packageStart, packageStart + packageLength).join('/');
    const dependency = `${packageName} (${modulePath})`;
    if (!modulePath.startsWith('website/node_modules/')) outsideDependencies.push(dependency);
    if (rendererPackages.has(packageName) || packageName.startsWith('@remotion/')) {
      rendererDependencies.push(dependency);
    }
  }

  await t.test('source files trigger a production rebuild when changed', () => {
    assert.ok(untrackedInputs.length === 0, [
      'Add each directory to SITE_INPUT_PREFIXES in website/scripts/site-inputs.mjs so path-aware production deploys rebuild when it changes:',
      ...untrackedInputs,
    ].join('\n'));
  });

  await t.test('dependencies resolve from the website install', () => {
    assert.ok(outsideDependencies.length === 0, [
      'Vercel installs only website/package.json dependencies; import from a module that does not need it, or add it to website/package.json:',
      ...outsideDependencies,
    ].join('\n'));
  });

  await t.test('no Film renderer runtime is loaded', () => {
    assert.ok(rendererDependencies.length === 0, [
      "The website must build and run without Film's renderer runtime; share code with Film through modules that do not import it and inject player-specific parts (as CoverDesign takes renderImage and annotation takes renderLogo):",
      ...rendererDependencies,
    ].join('\n'));
  });
});
