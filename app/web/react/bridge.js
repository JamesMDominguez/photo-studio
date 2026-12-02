// How the React pages talk to app.js while both run on one page.
//
// app.js owns the shell (rail, header, pages, toasts, the modal) and puts a
// small API on window.photoStudio. It also announces two things as window
// events: `ps:page` when a page is shown ({ id }), and `ps:theme` when the
// appearance changes ({ theme }). Nothing here reaches into app.js's DOM.
import { useEffect, useState } from 'react';

const studio = () => window.photoStudio;

export const toast = (msg) => studio()?.toast(msg);
export const askYesNo = (title, text, ok, danger) => studio()?.askYesNo(title, text, ok, danger) ?? Promise.resolve(false);
export const setTheme = (t) => studio()?.setTheme(t);
/** The editor caches whether fine edges are installed; tell it to ask again. */
export const fineChanged = () => studio()?.fineChanged();

export async function api(path, body) {
    const r = await fetch(path, body === undefined ? undefined : {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`${path}: ${r.status}`);
    return r.json();
}

/** Whether page `id` is the one showing; follows app.js's showPage. */
export function usePageShown(id) {
    const section = () => document.getElementById(`page-${id}`);
    const [shown, setShown] = useState(() => !!section() && !section().hidden);
    useEffect(() => {
        const on = (e) => setShown(e.detail.id === id);
        addEventListener('ps:page', on);
        setShown(!!section() && !section().hidden);   // shown before this mounted
        return () => removeEventListener('ps:page', on);
    }, [id]);
    return shown;
}

/** The appearance now: light, dark or auto (Match Mac). */
export function useTheme() {
    const [theme, set] = useState(() => document.documentElement.dataset.theme || 'light');
    useEffect(() => {
        const on = (e) => set(e.detail.theme);
        addEventListener('ps:theme', on);
        return () => removeEventListener('ps:theme', on);
    }, []);
    return theme;
}

export const isoDay = (d) => d.toLocaleDateString('en-CA');
export const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
