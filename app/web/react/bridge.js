// How the React pages talk to app.js while both run on one page.
//
// app.js owns the shell (rail, header, the editor, Clean up, the lightbox,
// toasts and dialogs) and puts an API on window.photoStudio. It announces
// changes as window events:
//   ps:page    { id }       a page was shown
//   ps:theme   { theme }    the appearance changed
//   ps:search  { q }        the header search box changed
//   ps:clients { clients }  the clients list changed (live updates from the server)
// A React page that app.js has to reach (the Clients page: the editor's Back
// shrinks the photo into its tile) registers itself with registerPage.
// Nothing here reaches into app.js's DOM except through these.
import { useEffect, useState } from 'react';

const studio = () => window.photoStudio;

export const toast = (msg) => studio()?.toast(msg);
export const askYesNo = (title, text, ok, danger) => studio()?.askYesNo(title, text, ok, danger) ?? Promise.resolve(false);
export const tell = (title, text) => studio()?.tell(title, text);
/** ui.js's modal({ title, text, fields, ok, onInput, submit, extra }). */
export const modal = (opts) => studio()?.modal(opts);
export const setTheme = (t) => studio()?.setTheme(t);
/** The editor caches whether fine edges are installed; tell it to ask again. */
export const fineChanged = () => studio()?.fineChanged();

/** ui.js's view-transition helpers: `change` must have put the new DOM in place
 *  when its promise settles (use flushSync for React state). */
export const hero = (from, change, find) => studio()?.hero(from, change, find) ?? change();
export const heroes = (froms, change, find) => studio()?.heroes(froms, change, find) ?? change();

/** Open a photo of `client` in the editor (from: the tile's <img>, which grows into it). */
export const editPhoto = (client, photo, tab, from) => studio()?.editPhoto(client, photo, tab, from);
/** The lightbox: photos [{ name, path, key?, size? }], starting at i. thumbAt(i)
 *  is the tile <img> to grow from and shrink back into. */
export const openLightbox = (client, photos, i, from, thumbAt) => studio()?.openLightbox(client, photos, i, from, thumbAt);
export const cleanupClient = (name) => studio()?.cleanupClient(name);
/** The header's back arrow beside the search: { title, onClick }, or null to hide it. */
export const setBack = (spec) => studio()?.setBack(spec);
/** The editor keeps its own copy of the clients list and the people it shows. */
export const clientsChanged = (clients) => studio()?.clientsChanged(clients);
export const peopleSaved = (client, data) => studio()?.peopleSaved(client, data);
/** DOM pieces app.js draws (a role menu button, a face in its role's shape). */
export const rolePicker = (role, onPick) => studio()?.rolePicker(role, onPick);
export const faceEl = (src, role, pid) => studio()?.faceEl(src, role, pid);
export const morphFace = (el, role) => studio()?.morphFace(el, role);

/** Register a page app.js calls into. `impl` is filled in when the page mounts;
 *  calls made before that wait for it. */
export function registerPage(id) {
    let impl = null, ready;
    const mounted = new Promise((r) => { ready = r; });
    const pages = (studio().pages ||= {});
    pages[id] = {
        show: (...a) => mounted.then(() => impl.show(...a)),
        tileFor: (...a) => impl?.tileFor(...a) ?? null,
    };
    return (next) => { impl = next; ready(); };
}

export const store = {
    get(k, d) { try { return localStorage.getItem(k) ?? d; } catch { return d; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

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

/** What's typed in the header search box, trimmed and lower-case. */
export function useSearch() {
    const read = () => (document.getElementById('search')?.value || '').trim().toLowerCase();
    const [q, set] = useState(read);
    useEffect(() => {
        const on = (e) => set((e.detail.q || '').trim().toLowerCase());
        addEventListener('ps:search', on);
        return () => removeEventListener('ps:search', on);
    }, []);
    return q;
}

export const isoDay = (d) => d.toLocaleDateString('en-CA');
export const plural = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
export const encPath = (p) => p.split('/').map(encodeURIComponent).join('/');
