export const SITE_INPUT_PREFIXES = [
  'website/src/', 'website/public/', 'website/scripts/',
  'website/worker/', 'website/.openai/', 'packages/demo/covers/',
  'packages/demo/renderer/src/cover-library/',
  'packages/demo/renderer/src/projects/walkthrough-video/presentation/',
];

export const SITE_INPUT_FILES = new Set([
  'website/package.json', 'website/package-lock.json', 'website/index.html',
  'website/vite.config.js', 'website/vite.config.mjs', 'website/vite.config.ts',
  'website/vercel.json', 'website/.npmrc', 'website/.vercelignore',
  'package.json', 'package-lock.json', '.npmrc', '.vercelignore', '.gitattributes', '.gitmodules',
]);

export function isSiteInput(repoRelativePosixPath) {
  return SITE_INPUT_FILES.has(repoRelativePosixPath) ||
    SITE_INPUT_PREFIXES.some(prefix => repoRelativePosixPath.startsWith(prefix));
}
