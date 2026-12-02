// Builds Photo Studio's React pages into app/web/dist, as ONE script and ONE
// stylesheet with fixed names: editor.html links them directly, and server.py
// serves /web/dist/<file> and reloads open pages when they change (so
// `npm run dev` gives the same live updates as editing app.js).
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
    plugins: [react()],
    publicDir: false,
    build: {
        outDir: 'app/web/dist',
        emptyOutDir: true,
        sourcemap: mode === 'development',
        minify: mode !== 'development',
        cssCodeSplit: false,
        rollupOptions: {
            input: 'app/web/react/main.jsx',
            output: {
                entryFileNames: 'react.js',
                assetFileNames: 'react[extname]',
                inlineDynamicImports: true,
            },
        },
    },
}));
