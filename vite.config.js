// Builds Photo Studio's React pages into app/web/dist, as ONE script and ONE
// stylesheet with fixed names: editor.html links them directly, and server.py
// serves /web/dist/<file> and reloads open pages when they change (so
// `npm run dev` gives the same live updates as editing app.js).
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig(({ mode }) => ({
    plugins: [react()],
    publicDir: false,
    base: './',   // assets (the fonts) are found beside react.css, not at the site root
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
                // The stylesheet keeps its fixed name; the fonts keep theirs (inter-*.woff2, …).
                assetFileNames: (a) => ((a.names?.[0] || a.name || '').endsWith('.css') ? 'react[extname]' : '[name][extname]'),
                inlineDynamicImports: true,
            },
        },
    },
}));
