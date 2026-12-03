// The Clients page: the library of shoots at the top, and inside a client its
// folders, People and Moments, and photos. Opening a photo hands over to the
// editor (app.js); see bridge.js. The markup and class names are the ones
// editor.css already styles.
import { forwardRef, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { Button } from '@ezinputs/ui/Button';
import { Chip } from '@ezinputs/ui/Chip';
import { shapeForKey } from '@ezinputs/ui/ShapeBadge';
import { PageBadge } from '../PageBadge.jsx';
import {
    api, askYesNo, cleanupClient, clientsChanged, editPhoto, encPath, faceEl, hero, heroes, isoDay, modal, morphFace,
    openLightbox, peopleSaved, plural, registerPage, rolePicker, setBack, store, tell, toast, usePageShown, useSearch,
} from '../bridge.js';
import {
    LIB_FILTERS, crumbName, faceUrl, libPill, libState, libraryCards, longDate, nextStep, loadFolder, peopleFolder,
    plurPeople, shortDate, splitClientName, unpicked, uploadTarget,
} from './model.js';
import { FolderIcon, MomentsIcon, PeopleIcon, TILE_ICON } from './icons.jsx';

// Registered at load, so app.js can call it before React has mounted.
const bindPage = registerPage('clients');

const GRID_ZOOM = { min: 120, max: 420, step: 30, start: 190 };
const clampZoom = (px) => Math.max(GRID_ZOOM.min, Math.min(GRID_ZOOM.max, Math.round(px)));
const isPhoto = (f) => /\.jpe?g$/i.test(f.name) && !f.name.startsWith('.');
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes('Files');

// A dropped folder is walked for its files (readEntries hands them back in batches).
async function filesFromDrop(dt) {
    const out = [];
    const walk = async (entry) => {
        if (!entry || entry.name.startsWith('.')) return;
        if (entry.isFile) out.push(await new Promise((res, rej) => entry.file(res, rej)));
        else if (entry.isDirectory) {
            const reader = entry.createReader();
            for (;;) {
                const batch = await new Promise((res, rej) => reader.readEntries(res, rej));
                if (!batch.length) break;
                for (const e of batch) await walk(e);
            }
        }
    };
    const entries = [...dt.items].map((it) => it.webkitGetAsEntry && it.webkitGetAsEntry()).filter(Boolean);
    if (entries.length) for (const e of entries) await walk(e);
    else out.push(...dt.files);
    return out;
}

// Switching clients reloads the page (the editor loads one client at a time).
function reloadInto(page, extra = {}) {
    for (const [k, v] of Object.entries(extra)) store.set(k, v);
    store.set('page', page);
    location.hash = '';
    location.reload();
}

export function ClientsPage({ root }) {
    const shown = usePageShown('clients');
    const q = useSearch();
    const [clients, setClients] = useState({ clients: [], current: null });
    const [folder, setFolder] = useState(null);
    const [libFilter, setLibFilter] = useState(() => store.get('libFilter', 'all'));
    const [upload, setUpload] = useState(null);   // { text, frac } while copying
    const [dropping, setDropping] = useState(false);
    const [zoom, setZoom] = useState(() => clampZoom(Number(store.get('gridZoom', GRID_ZOOM.start))));

    // The latest values, for handlers app.js and the DOM call later.
    const live = useRef({});
    live.current = { clients, folder, q };
    const dropCard = useRef(null), grid = useRef(null);
    const uploading = useRef(false);

    const list = clients.clients;
    const shownPhotos = useCallback((f = live.current.folder, query = live.current.q) => {
        if (!f) return [];
        return query ? f.photos.filter((p) => p.name.toLowerCase().includes(query)) : f.photos;
    }, []);

    const loadClients = useCallback(async () => {
        const c = await api('/api/clients');
        setClients(c);
        live.current.clients = c;
        return c;
    }, []);

    // Open `path` ("" is the library), rendered before this resolves (so a
    // view transition can find the new tiles).
    const openFolder = useCallback(async (path) => {
        let f;
        try {
            f = path ? await loadFolder(path, live.current.clients.clients) : { path: '', folders: [], photos: [] };
        } catch {
            if (path) return openFolder('');
            return undefined;
        }
        store.set('folder', f.path);
        flushSync(() => setFolder(f));
        return undefined;
    }, []);

    const gridShown = (n) => {
        const h = innerHeight;
        return [...(grid.current?.querySelectorAll(':scope > button img') || [])].filter((im) => {
            const r = im.getBoundingClientRect();
            return r.bottom > 0 && r.top < h;
        }).slice(0, n);
    };
    const byPath = (p) => root.querySelector(`[data-path="${CSS.escape(p)}"]`);

    // Into a folder: the card or tile grows into the folder's page. Back out:
    // the page shrinks into the card or tile you came from. Originals' contact
    // sheet unfolds instead: its photos fly to the first ones in the grid.
    const goFolder = useCallback((path, from) => {
        const was = live.current.folder?.path || '', depth = path ? path.split('/').length : 0;
        const cells = (tile) => [...(tile?.querySelectorAll('.mosaic img') || [])];
        if (!from && was.startsWith(path ? path + '/' : '') && was !== path) {
            const child = was.split('/').slice(0, depth + 1).join('/');
            if (was === child && /\/Originals$/.test(child)) return heroes(gridShown(9), () => openFolder(path), () => cells(byPath(child)));
            return hero(dropCard.current, () => openFolder(path), () => byPath(child));
        }
        if (cells(from).length && /\/Originals$/.test(path)) {
            const open = async () => {   // the photos they land on, decoded (but not waiting long)
                await openFolder(path);
                await Promise.race([Promise.all(gridShown(9).map((im) => im.decode().catch(() => {}))), new Promise((r) => setTimeout(r, 250))]);
            };
            return heroes(cells(from), open, () => gridShown(9));
        }
        return hero(from, () => openFolder(path), () => dropCard.current);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [openFolder]);

    // What app.js calls: show the page (back where you were), and the tile a
    // photo shrinks back into from the editor.
    useLayoutEffect(() => {
        bindPage({
            async show() {
                if (!live.current.clients.clients.length) await loadClients().catch(() => {});
                await openFolder(store.get('folder', ''));
            },
            tileFor(name) {
                const f = live.current.folder;
                if (!name || !f) return null;
                if (f.virtual === 'moments') {
                    const i = f.moments?.moments?.findIndex((m) => (m.keys || []).includes(name)) ?? -1;
                    return i < 0 ? null : byPath(`${f.client}/@moments/${i + 1}`)?.querySelector('img') ?? null;
                }
                const i = shownPhotos().findIndex((p) => p.key === name);
                return i < 0 ? null : grid.current?.children[i]?.querySelector('img') ?? null;
            },
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);

    // Live updates (app.js passes them on): the list, and the folder you're in.
    useEffect(() => {
        const on = async (e) => {
            setClients(e.detail.clients);
            live.current.clients = e.detail.clients;
            const f = live.current.folder;
            if (!document.getElementById('page-clients')?.hidden && f?.path && !f.virtual) {
                const sheet = document.querySelector('.sheet'), y = sheet?.scrollTop;
                await openFolder(f.path);
                if (y != null && sheet) sheet.scrollTop = y;
            }
        };
        addEventListener('ps:clients', on);
        return () => removeEventListener('ps:clients', on);
    }, [openFolder]);

    // The header's back arrow goes up one level (inside a client).
    useEffect(() => {
        if (!shown || !folder) return;
        if (!folder.path) { setBack(null); return; }
        const parts = folder.path.split('/'), up = parts.slice(0, -1);
        const title = `Back to ${up.length ? crumbName(folder, parts, up[up.length - 1], up.length) : 'Clients'}`;
        setBack({ title, onClick: () => goFolder(up.join('/')) });
    }, [shown, folder, goFolder]);

    // ---- actions
    const saveClients = (c) => { setClients(c); live.current.clients = c; clientsChanged(c); };
    async function setMeta(name, change) {
        try {
            await api('/api/clients/meta', { name, ...change });
            saveClients(await api('/api/clients'));
        } catch { toast("Couldn't save that"); }
    }
    async function openClient(name, toReview, filter) {
        if (name !== clients.current) {
            await api('/api/clients/open', { name });
            store.set('photo', '');
        }
        if (filter) store.set('filter', filter);
        if (toReview) store.set('page', 'review');
        if (name !== clients.current || filter || toReview) { location.hash = ''; location.reload(); }
    }
    // Open a client and start Prepare (started on the server first; the editor shows its progress).
    async function prepareClient(name) {
        try {
            await api('/api/clients/open', { name });
            await api('/api/prepare', {});
        } catch { toast("Couldn't start Prepare"); return; }
        reloadInto('review', { filter: 'all', photo: '' });
    }
    // New client: name and session date make the folder name.
    async function newClient() {
        const preview = document.createElement('div');
        preview.className = 'preview';
        await modal({
            title: 'New client',
            text: 'Photo Studio makes a folder for this shoot and opens its Originals folder, ready for you to copy the photos in.',
            fields: [{ name: 'client', label: 'Client or family', placeholder: 'Garcia Family', required: true },
                { name: 'date', label: 'Session date', type: 'date', value: isoDay(new Date()), required: true }],
            ok: 'Create client',
            extra: preview,
            onInput: (inp) => {
                const n = inp.client.value.trim();
                preview.textContent = n ? 'Folder: ' : 'Folder name appears here.';
                if (n) { const b = document.createElement('b'); b.textContent = inp.date.value ? `${n} - ${inp.date.value}` : n; preview.appendChild(b); }
            },
            submit: async (v) => {
                if (!v.client) return 'Please enter a client or family name.';
                const name = v.date ? `${v.client} - ${v.date}` : v.client;
                const r = await fetch('/api/clients/new', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
                const j = await r.json().catch(() => ({}));
                if (!r.ok) return j.error || "Couldn't create that client";
                reloadInto('review', { photo: '', filter: 'all' });
                return undefined;
            },
        });
    }
    function cardStep(cl) {
        const [label, act] = nextStep(cl);
        const run = {
            add: () => goFolder(`${cl.name}/Originals`),
            prepare: () => prepareClient(cl.name),
            review: () => openClient(cl.name, true, 'best'),
            deliver: () => setMeta(cl.name, { delivered: true }),
        }[act];
        return [label, run];
    }

    // ---- adding photos (dropped, or picked)
    const picker = useRef(null);
    async function addPhotos(files) {
        const target = uploadTarget(live.current.folder);
        if (!target) { toast('Open a client (or its Originals folder) to add photos'); return; }
        if (uploading.current) { toast('Still copying the last photos'); return; }
        const photos = files.filter(isPhoto), others = files.length - photos.length;
        if (!photos.length) { toast(others ? 'Only JPEG photos can be added' : 'No photos found'); return; }
        uploading.current = true;
        let added = 0, skipped = 0, failed = 0;
        for (let i = 0; i < photos.length; i++) {
            setUpload({ text: `Copying ${i + 1} of ${photos.length}: ${photos[i].name}`, frac: i / photos.length });
            try {
                const r = await fetch(`/api/upload?path=${encodeURIComponent(target)}&name=${encodeURIComponent(photos[i].name)}`, { method: 'POST', body: photos[i] });
                const j = await r.json().catch(() => ({}));
                if (!r.ok) failed++; else if (j.skipped) skipped++; else added++;
            } catch { failed++; }
        }
        uploading.current = false;
        setUpload(null);
        const client = target.split('/')[0];
        let c = live.current.clients;
        try { c = await api('/api/clients'); saveClients(c); } catch { /* keep the last list */ }
        await openFolder(target);
        const bits = [`Added ${plural(added, 'photo')} to ${client}.`];
        if (skipped) bits.push(`${plural(skipped, 'photo')} ${skipped === 1 ? 'was' : 'were'} already there.`);
        if (others) bits.push(`${plural(others, 'file')} that ${others === 1 ? "isn't a JPEG was" : "aren't JPEGs were"} left out.`);
        if (failed) bits.push(`${plural(failed, 'photo')} couldn't be copied.`);
        const cl = c.clients?.find((x) => x.name === client);
        if (added && cl) {
            const go = await askYesNo('Photos added', bits.join('\n') + `\n\n${cl.prepared ? 'Prepare again to add starting edits for the new photos?' : 'Prepare the shoot now? It sorts scenes, adds starting edits and suggests Best Of picks.'}`, 'Prepare now');
            if (go) prepareClient(client);
        } else tell(added ? 'Photos added' : 'Nothing added', bits.join('\n'));
    }
    const addPhotosRef = useRef(addPhotos);
    addPhotosRef.current = addPhotos;
    useEffect(() => {
        let depth = 0;
        const enter = (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; setDropping(true); };
        const over = (e) => { if (hasFiles(e)) { e.preventDefault(); e.dataTransfer.dropEffect = uploadTarget(live.current.folder) ? 'copy' : 'none'; } };
        const leave = (e) => { if (hasFiles(e) && --depth <= 0) { depth = 0; setDropping(false); } };
        const drop = async (e) => {
            if (!hasFiles(e)) return;
            e.preventDefault(); depth = 0; setDropping(false);
            addPhotosRef.current(await filesFromDrop(e.dataTransfer));
        };
        // A photo dropped anywhere else would make the browser leave Photo Studio to show it.
        const guardOver = (e) => { if (hasFiles(e)) e.preventDefault(); };
        const guardDrop = (e) => { if (hasFiles(e) && !root.contains(e.target)) e.preventDefault(); };
        root.addEventListener('dragenter', enter);
        root.addEventListener('dragover', over);
        root.addEventListener('dragleave', leave);
        root.addEventListener('drop', drop);
        addEventListener('dragover', guardOver);
        addEventListener('drop', guardDrop);
        return () => {
            root.removeEventListener('dragenter', enter);
            root.removeEventListener('dragover', over);
            root.removeEventListener('dragleave', leave);
            root.removeEventListener('drop', drop);
            removeEventListener('dragover', guardOver);
            removeEventListener('drop', guardDrop);
        };
    }, [root]);

    const setGridZoom = (px) => { const v = clampZoom(px); setZoom(v); store.set('gridZoom', v); };

    if (!folder) return null;

    // ---- the page head: where you are, what this is, what you can do
    const top = !folder.path;
    const parts = top ? [] : folder.path.split('/');
    const cl = parts.length === 1 && list.find((c) => c.name === parts[0]);
    const here = folder.client && list.find((c) => c.name === folder.client);
    const target = uploadTarget(folder);

    const sub = (() => {
        if (top) return plural(list.length, 'client');
        const bits = [];
        if (cl) bits.push(...[cl.session && longDate(cl.session), plural(cl.count, 'photo')].filter(Boolean));
        else if (folder.virtual === 'moments') {
            if (folder.moments.ready) bits.push(plural(folder.folders.length, 'moment'));
            const open = folder.moments.ready ? unpicked(folder.moments) : 0;
            if (open) bits.push(`${open} without a Best Of`);
        } else if (folder.virtual && !folder.pid) bits.push(plurPeople(folder.folders.length));
        else if (folder.folders.length) bits.push(plural(folder.folders.length, 'folder'));
        if (folder.photos.length && !cl) bits.push(plural(folder.photos.length, 'photo'));
        return bits.join(' · ');
    })();

    const actions = (() => {
        if (!here) return [<Button key="new" variant="contained" onClick={newClient}>＋ New client</Button>];
        const out = [];
        const add = (label, primary, fn, title) => out.push(
            <Button key={label} variant={primary ? 'contained' : 'outlined'} onClick={fn} title={title}>{label}</Button>,
        );
        if (folder.photos.length) out.push(<GridZoom key="zoom" value={zoom} onChange={setGridZoom} />);
        if (here.count && !here.prepared) add('✨ Prepare', true, () => prepareClient(here.name));
        else if (here.new_photos) add(`✨ Prepare ${plural(here.new_photos, 'new photo')}`, true, () => prepareClient(here.name), 'Starting edits and Best Of picks for the photos added since the last Prepare; your picks stay');
        if (here.best) add(`Review Best Of (${here.best})`, here.prepared && !here.new_photos, () => openClient(here.name, true, 'best'));
        if (here.prepared) add(here.cleanup ? `🧹 Clean up (${here.cleanup})` : '🧹 Clean up', false, () => cleanupClient(here.name), 'Near-duplicates, blurry frames and closed eyes to set aside, after a quick review');
        if (here.count) add(`Review all (${here.count})`, false, () => openClient(here.name, true, 'all'));
        if (here.delivered) add('Not delivered', false, () => setMeta(here.name, { delivered: false }), `Marked delivered ${shortDate(here.delivered)}`);
        else if (libState(here) === 'ready') add('✓ Mark delivered', false, () => setMeta(here.name, { delivered: true }), 'Only a record; delivery itself stays up to you');
        if (target) add('Add photos…', false, () => picker.current?.click(), 'Or drag photos onto this page');
        if (!folder.virtual) add('Show in Finder', false, () => api('/api/folders/reveal', { path: folder.path }).catch(() => {}));
        return out;
    })();

    const tag = cl && splitClientName(cl.name).tag;
    return (
        <>
            <div className="page-head">
                {/* Inside a client the badge takes that client's own shape. */}
                <PageBadge shape={cl ? shapeForKey(cl.name) : 'cookie'}><FolderIcon /></PageBadge>
                <div className="head-text">
                    <nav className="crumbs" aria-label="Where you are" hidden={top}>
                        {['Clients', ...parts].slice(0, -1).map((n, i) => (
                            <span key={i} style={{ display: 'contents' }}>
                                <button type="button" onClick={() => goFolder(parts.slice(0, i).join('/'))}>{crumbName(folder, parts, n, i)}</button>
                                <span className="sep">›</span>
                            </span>
                        ))}
                    </nav>
                    <div className="head-line">
                        <h1>{top ? 'Clients' : crumbName(folder, parts, parts[parts.length - 1], parts.length)}{tag && <span className="lib-tag">{tag}</span>}</h1>
                        <span className="sub">{sub}</span>
                    </div>
                    {cl && <ClientStatus cl={cl} />}
                </div>
                <span className="spacer" />
                <div className="toolbar" style={{ margin: 0 }}>{actions}</div>
            </div>

            {top ? (
                <Library
                    clients={list} q={q} filter={libFilter}
                    setFilter={(f) => { store.set('libFilter', f); setLibFilter(f); }}
                    open={(cl, card) => goFolder(cl.name, card)}
                    step={cardStep}
                    undeliver={(cl) => setMeta(cl.name, { delivered: false })}
                    newClient={newClient}
                />
            ) : (
                <div className="folders-grid">
                    <div className={`drop-card${dropping ? ' dropping' : ''}`} ref={dropCard}>
                        <Coverage cl={cl} path={folder.path} go={goFolder} />
                        {folder.virtual === 'people' && folder.pid && (
                            <PersonBar folder={folder} onSaved={(data) => { setFolder(peopleFolder(folder.path, folder.client, folder.pid, data)); peopleSaved(folder.client, data); }} />
                        )}
                        <div className={`tiles${folder.virtual === 'moments' ? ' moments' : ''}`}>
                            {folder.folders.map((f) => (
                                <FolderTile
                                    key={f.path} f={f}
                                    onOpen={(btn) => (f.open
                                        ? editPhoto(folder.client, { key: f.open.key }, f.open.tab, btn.querySelector('.cover img'))
                                        : goFolder(f.path, btn))}
                                />
                            ))}
                        </div>
                        <PhotoGrid
                            ref={grid} folder={folder} photos={shownPhotos(folder, q)} zoom={zoom}
                            canAdd={!!target} pick={() => picker.current?.click()}
                            open={(p, i, img) => (p.key
                                ? editPhoto(folder.client, p, undefined, img)
                                : openLightbox(folder.client, shownPhotos(), i, img, (j) => grid.current?.children[j]?.querySelector('img') ?? null))}
                        />
                        <div className="drop-veil" aria-hidden="true">
                            <div><b>Drop photos to add them</b><span>{target ? `into ${target.split('/').slice(0, 2).join(' › ')}` : 'Open a client first'}</span></div>
                        </div>
                        {upload && (
                            <div className="upload-bar">
                                <span>{upload.text}</span>
                                <div className="track"><i style={{ width: `${upload.frac * 100}%` }} /></div>
                            </div>
                        )}
                        <input
                            ref={picker} type="file" accept=".jpg,.jpeg,image/jpeg" multiple hidden
                            onChange={(e) => { const f = [...e.target.files]; e.target.value = ''; addPhotos(f); }}
                        />
                    </div>
                </div>
            )}
        </>
    );
}

// Inside a client, under its name: the same stage and progress as its card.
function ClientStatus({ cl }) {
    const [label, tone] = libPill(cl);
    return (
        <div className="client-status">
            <span className="pill" data-tone={tone}>{label}</span>
            <span className="status">
                {cl.delivered ? `Delivered ${shortDate(cl.delivered)}`
                    : cl.prepared && cl.best ? <><b className="num">{Math.min(cl.best_edited || 0, cl.best)}</b> of {cl.best} Best Of edited · {cl.exported} exported</> : null}
            </span>
        </div>
    );
}

// The top of the page: one card per shoot, filtered by stage.
function Library({ clients, q, filter, setFilter, open, step, undeliver, newClient }) {
    const f = LIB_FILTERS.some(([id]) => id === filter) ? filter : 'all';
    const { count, shown } = libraryCards(clients, q, f);
    return (
        <div className="library">
            <div className="chips lib-filters" role="group" aria-label="Show">
                {LIB_FILTERS.map(([id, label]) => (
                    <Chip
                        key={id} variant="outlined" selected={id === f} onClick={() => setFilter(id)}
                        label={<>{label}<b className="chip-count">{count[id] || 0}</b></>}
                    />
                ))}
            </div>
            <div className="lib-grid">
                {shown.map((cl) => <LibCard key={cl.name} cl={cl} open={open} step={step} undeliver={undeliver} />)}
                {!shown.length && (q || f !== 'all') && (
                    <p className="status lib-empty">
                        {q ? 'No clients match your search.' : f === 'delivered' ? 'Nothing delivered yet.' : f === 'ready' ? 'Nothing ready to deliver yet.' : 'Nothing in progress.'}
                    </p>
                )}
                {!q && (f === 'all' || f === 'active') && (
                    <button type="button" className="lib-add" onClick={newClient}>
                        <span className="plus">＋</span><b>New client</b><span>A name and the session date, then add the photos</span>
                    </button>
                )}
            </div>
        </div>
    );
}

// A shoot's card. With a cover photo the whole card opens the client; without
// one (no photos yet) its next step is a button.
function LibCard({ cl, open, step, undeliver }) {
    const { title, tag } = splitClientName(cl.name);
    const [pill, tone] = libPill(cl);
    const ref = useRef(null);
    let progress = null;
    if (cl.delivered) {
        progress = <div className="lib-progress done"><div className="bar"><i /></div><div className="lib-prog-text">Delivered {shortDate(cl.delivered)} · {cl.exported} exported</div></div>;
    } else if (cl.prepared && cl.best) {
        const ready = libState(cl) === 'ready';
        const n = ready ? cl.best : Math.min(cl.best_edited || 0, cl.best);
        progress = (
            <div className="lib-progress">
                <div className="bar"><i style={{ width: `${Math.round(100 * n / cl.best)}%` }} /></div>
                <div className="lib-prog-text">
                    {ready ? <>All <b className="num">{cl.best}</b> Best Of exported</>
                        : <><b className="num">{n}</b> of {cl.best} Best Of edited{cl.exported ? ` · ${cl.exported} exported` : ''}</>}
                </div>
            </div>
        );
    }
    const [label, run] = cl.cover ? [] : step(cl);
    return (
        <article
            ref={ref} className={`lib-card ${cl.cover ? 'photo' : 'blank'}`} data-path={cl.name}
            onClick={(e) => { if (!e.target.closest('button:not(.lib-title)')) open(cl, ref.current); }}
        >
            <div className="lib-cover">
                {cl.cover ? <img alt="" loading="lazy" src={`/file-card/${encPath(`${cl.name}/Originals/${cl.cover}`)}`} /> : <MomentsIcon />}
                <div className="lib-top"><span className="pill" data-tone={tone}>{pill}</span><span className="spacer" /></div>
                <div className="lib-cap">
                    <h3><button type="button" className="lib-title" title={cl.name}>{title}{tag && <span className="lib-tag">{tag}</span>}</button></h3>
                    <div className="lib-meta">{[cl.session && longDate(cl.session), plural(cl.count, 'photo')].filter(Boolean).join(' · ')}</div>
                    {progress}
                    {!cl.cover && (
                        <div className="lib-actions">
                            {cl.delivered
                                ? <Button variant="outlined" onClick={() => undeliver(cl)}>Not delivered</Button>
                                : <Button variant="tonal" onClick={run}>{label}</Button>}
                        </div>
                    )}
                </div>
            </div>
        </article>
    );
}

// Who or what is missing from Best Of (inside a client with picks). A person
// opens their page; nothing missing is one quiet line.
function Coverage({ cl, path, go }) {
    const [c, setC] = useState(null);
    useEffect(() => {
        setC(null);
        if (!cl || !cl.best) return undefined;
        let gone = false;
        api(`/api/coverage?client=${encodeURIComponent(cl.name)}`).then((d) => { if (!gone && d.ready) setC(d); }).catch(() => {});
        return () => { gone = true; };
    }, [cl?.name, cl?.best, path]);   // eslint-disable-line react-hooks/exhaustive-deps
    if (!c) return null;
    if (!c.issues.length) return <div className="coverage ok">✓ Everyone is in Best Of{c.people ? ` (${plurPeople(c.people)})` : ''}</div>;
    return (
        <div className="coverage">
            <b>Before you deliver</b>
            {c.issues.map((i) => (i.pid
                ? <button key={i.text} type="button" className="cov-item" title="Show their photos" onClick={(e) => go(`${cl.name}/@people/${i.pid}`, e.currentTarget)}>{i.text}</button>
                : <span key={i.text} className="cov-item">{i.text}</span>))}
        </div>
    );
}

// On a person's page: their face, name and who they are.
function PersonBar({ folder, onSaved }) {
    const q = folder.people.people.find((x) => x.id === folder.pid) || { name: '', role: '' };
    const face = useRef(null), role = useRef(null);
    const [name, setName] = useState(q.name);
    const pid = `${folder.client}/${folder.pid}`;
    useEffect(() => setName(q.name), [q.name, pid]);

    const save = async (change) => {
        try { onSaved(await api('/api/people', { client: folder.client, id: folder.pid, ...change })); }
        catch { toast("Couldn't save that name"); }
    };
    // The face takes its role's shape (morphing when the role changes).
    useEffect(() => {
        const slot = face.current, had = slot?.firstChild;
        if (!slot) return;
        if (had && had.dataset.pid === pid) morphFace(had, q.role);
        else { const el = faceEl(faceUrl(folder.client, folder.pid, 160), q.role, pid); if (el) slot.replaceChildren(el); }
    }, [pid, q.role, folder.client, folder.pid]);
    useEffect(() => {
        const el = rolePicker(q.role, (v) => { if (face.current?.firstChild) morphFace(face.current.firstChild, v); save({ role: v }); });
        if (el && role.current) role.current.replaceChildren(el);
    }, [pid, q.role]);   // eslint-disable-line react-hooks/exhaustive-deps

    return (
        <div className="person-bar">
            <span className="face-slot" ref={face} />
            <input
                value={name} placeholder={`Person ${folder.pid.slice(1)}`} aria-label="Name"
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); e.stopPropagation(); }}
                onBlur={() => { if (name !== q.name) save({ name }); }}
            />
            <span ref={role} />
            <span className="status">Names and roles fill in group suggestions.</span>
        </div>
    );
}

function FolderTile({ f, onOpen }) {
    const Icon = TILE_ICON[f.icon] || (f.coverUrl ? PeopleIcon : FolderIcon);
    const mosaic = f.mosaic && f.mosaic.urls.length > 1 ? f.mosaic : null;
    const cls = [f.todo && 'todo', (f.cover || f.coverUrl) && 'photo', f.print && 'print'].filter(Boolean).join(' ');
    return (
        <button type="button" className={cls || undefined} data-path={f.path} onClick={(e) => onOpen(e.currentTarget)}>
            <div className="cover">
                {mosaic ? (
                    // People's faces (one face blown up looked soft), Originals' contact sheet.
                    <div className="mosaic" style={{ gridTemplateColumns: `repeat(${mosaic.cols}, 1fr)`, gridTemplateRows: `repeat(${Math.ceil(mosaic.urls.length / mosaic.cols)}, 1fr)` }}>
                        {mosaic.urls.map((u) => <div key={u}><img alt="" loading="lazy" src={u} /></div>)}
                    </div>
                ) : f.cover || f.coverUrl ? <img alt="" loading="lazy" src={f.coverUrl || `/file-thumb/${encPath(f.cover)}`} /> : <FolderIcon />}
                {f.flag && <span className="flag">{f.flag}</span>}
            </div>
            <div className="info">
                <Icon />
                <div><div className="t">{f.name}</div><div className="s">{f.sub || (f.photos ? plural(f.photos, 'photo') : 'Empty')}</div></div>
            </div>
        </button>
    );
}


const PhotoGrid = forwardRef(function PhotoGrid({ folder, photos, zoom, canAdd, pick, open }, ref) {
    let empty = null;
    if (!photos.length) {
        if (folder.virtual === 'moments' && !folder.moments.ready) empty = <div className="folder-empty">No photos in this client yet.</div>;
        else if (folder.virtual === 'people' && !folder.people.ready) empty = <div className="folder-empty">Run ✨ Prepare again (Export › Shoot in the editor) to find who's in each photo.</div>;
        else if (!folder.photos.length && canAdd && !folder.folders.some((f) => f.photos)) {   // an empty client or Originals
            empty = (
                <div className="drop-empty">
                    <b>Drag photos here</b>JPEG photos or a whole folder from your camera card. They're copied into Originals; your files stay where they are.<br />
                    <Button variant="contained" onClick={pick}>Choose photos…</Button>
                </div>
            );
        } else if (!folder.folders.length) empty = <div className="folder-empty">{folder.photos.length ? 'No photos match your search.' : 'This folder is empty.'}</div>;
    }
    return (
        <div className="pgrid" ref={ref} style={{ '--tile': `${zoom}px` }}>
            {empty || photos.map((p, i) => (
                <button key={p.path} type="button" title={p.name} onClick={(e) => open(p, i, e.currentTarget.querySelector('img'))}>
                    {/* The first ones in at once (they're what the contact sheet unfolds into). */}
                    <img alt="" loading={i < 24 ? 'eager' : 'lazy'} src={`/file-thumb/${encPath(p.path)}`} />
                    <span>{p.name}</span>
                </button>
            ))}
        </div>
    );
});

// Photo grid zoom: − / slider / +, sets how wide the tiles are.
function GridZoom({ value, onChange }) {
    return (
        <div className="zoom grid-zoom">
            <button type="button" title="Smaller photos" aria-label="Smaller photos" onClick={() => onChange(value - GRID_ZOOM.step)}>−</button>
            <input type="range" min={GRID_ZOOM.min} max={GRID_ZOOM.max} step="10" aria-label="Photo size" value={value} onChange={(e) => onChange(Number(e.target.value))} />
            <button type="button" title="Bigger photos" aria-label="Bigger photos" onClick={() => onChange(value + GRID_ZOOM.step)}>+</button>
        </div>
    );
}
