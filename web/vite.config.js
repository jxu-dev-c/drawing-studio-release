import { execFileSync } from 'node:child_process';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';

const git = (...args) => {
  try {
    return execFileSync('git', args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim();
  } catch {
    return ''; // Source archives and Docker builds have no repository.
  }
};
const build = {
  commit: git('rev-parse', 'HEAD'),
  number: Number(process.env.DRAWING_BUILD_NUMBER || 0),
  repository: process.env.GITHUB_REPOSITORY || '',
};

export default defineConfig(({ mode }) => {
  const isDemo = mode === 'demo' || process.env.VITE_DEMO_MODE === 'true';
  return {
    base: process.env.VITE_BASE_PATH || (isDemo ? './' : '/'),
    publicDir: isDemo ? 'demo-assets' : 'public',
    define: {
      __DEMO_MODE__: JSON.stringify(isDemo),
      __BUILD__: JSON.stringify(build),
    },
    plugins: [react(), tailwindcss()],
    server: {
      proxy: {
        '/api': { target: process.env.DRAWING_API_URL || 'http://127.0.0.1:8000', changeOrigin: true },
        '/comfy': { target: process.env.DRAWING_API_URL || 'http://127.0.0.1:8000', changeOrigin: true, ws: true },
      },
    },
  };
});
