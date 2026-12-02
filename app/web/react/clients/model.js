// The Clients page's data: where each shoot stands, and the folders you can
// open (real ones from /api/folders, and the People and Moments pages built
// from what Prepare found). No React here; ClientsPage draws it.
import { api, encPath, plural } from '../bridge.js';

export const faceUrl = (client, id, size = 320) => `/face/${id}?client=${encodeURIComponent(client)}&size=${size}`;
export const ROLE_LABEL = { parent: 'Parent', child: 'Child', grandparent: 'Grandparent', other: 'Other family', ignore: 'Not in the family' };
export const personLabel = (data, id) => (data.people || []).find((q) => q.id === id)?.name || `Person ${id.slice(1)}`;
export const shortDate = (d) => new Date(d + 'T00:00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
export const longDate = (d) => new Date(d + 'T00:00:00').toLocaleDateString(undefined, { month: 'long', day: 'numeric', year: 'numeric' });
const people = (n) => plural(n, 'person').replace('persons', 'people');
export { people as plurPeople };

export const LIB_FILTERS = [['all', 'All'], ['active', 'In progress'], ['ready', 'Ready to deliver'], ['delivered', 'Delivered']];

export function libState(cl) {
    if (cl.delivered) return 'delivered';
    return cl.prepared && !cl.new_photos && !cl.stale && cl.best && cl.exported >= cl.best ? 'ready' : 'active';
}

/** "Garcia Family - 2026-11-02 (test)" → title "Garcia Family", tag "test" (the date is shown on its own). */
export function splitClientName(name) {
    const m = name.match(/^(.*?)\s*-\s*\d{4}-\d{2}-\d{2}\s*(?:\((.+)\))?\s*$/);
    return m && m[1] ? { title: m[1], tag: m[2] || '' } : { title: name, tag: '' };
}

/** [label, tone] for a client's status pill. */
export function libPill(cl) {
    if (cl.delivered) return ['Delivered', 'done'];
    if (!cl.count) return ['No photos yet', 'quiet'];
    if (!cl.prepared) return ['Needs Prepare', 'todo'];
    if (cl.new_photos) return [`${cl.new_photos} new to prepare`, 'todo'];
    if (cl.stale) return ['Re-export', 'todo'];
    return libState(cl) === 'ready' ? ['Ready to deliver', 'ready'] : ['Editing', 'work'];
}

/** The next step for a client with no cover photo yet: [label, action name]. */
export function nextStep(cl) {
    if (!cl.count) return ['Add photos', 'add'];
    if (!cl.prepared) return ['Prepare', 'prepare'];
    if (cl.new_photos) return [`Prepare ${cl.new_photos} new`, 'prepare'];
    if (cl.stale) return ['Re-export', 'review'];
    if (cl.exported < cl.best) return ['Review & export', 'review'];
    return ['Mark delivered', 'deliver'];
}

/** The library's cards: filtered by search and stage, in work order. */
export function libraryCards(clients, q, f) {
    const all = clients.filter((cl) => !q || cl.name.toLowerCase().includes(q));
    const count = { all: all.length };
    for (const cl of all) count[libState(cl)] = (count[libState(cl)] || 0) + 1;
    const order = { active: 0, ready: 1, delivered: 2 };
    const shown = all.filter((cl) => f === 'all' || libState(cl) === f).sort((a, b) =>
        order[libState(a)] - order[libState(b)]
        || (libState(a) === 'delivered' ? b.delivered.localeCompare(a.delivered) : (b.last_when || 0) - (a.last_when || 0) || (b.session || '').localeCompare(a.session || ''))
        || a.name.localeCompare(b.name));
    return { count, shown };
}

export const unpicked = (data) => data.moments.filter((m) => !m.best && m.aside < m.frames).length;

/** A moment's name: its group once people are tagged; before that, who's in it
 *  from the faces Prepare found ("Mom & Dad", "4 people", "Candid"). */
export function momentName(m, i, ppl) {
    if (m.group) return m.group;
    if (!ppl?.ready) return `Moment ${i + 1}`;
    const skip = new Set(ppl.people.filter((q) => q.role === 'ignore').map((q) => q.id));
    const ids = [...new Set((m.keys || []).flatMap((k) => ppl.photos[k] || []))].filter((id) => !skip.has(id));
    if (!ids.length) return 'Candid';   // no faces to the camera: a toss, a walk away
    const names = ids.map((id) => ppl.people.find((q) => q.id === id)?.name).filter(Boolean);
    if (names.length === ids.length && ids.length <= 3) return names.length === 1 ? names[0] : `${names.slice(0, -1).join(', ')} & ${names.at(-1)}`;
    return ids.length === 1 ? 'Just one person' : people(ids.length);
}

const loadPeople = (client) => api(`/api/people?client=${encodeURIComponent(client)}`).catch(() => ({ ready: false }));
const loadMoments = (client) => api(`/api/moments?client=${encodeURIComponent(client)}`).catch(() => ({ ready: false }));

export function peopleFolder(path, client, pid, data) {
    const f = { path, client, virtual: 'people', pid, people: data, folders: [], photos: [] };
    if (!data.ready) return f;
    if (pid) {
        f.photos = Object.entries(data.photos).filter(([, ids]) => ids.includes(pid))
            .sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }))
            .map(([key]) => ({ name: key, path: `${client}/Originals/${key}`, key, size: 0 }));
    } else {
        f.folders = data.people.map((q) => ({
            name: personLabel(data, q.id), path: `${client}/@people/${q.id}`, coverUrl: faceUrl(client, q.id), icon: 'people',
            sub: [ROLE_LABEL[q.role], `in ${plural(q.count, 'photo')}`].filter(Boolean).join(' · '),
        }));
    }
    return f;
}

function momentsFolder(path, client, data, ppl) {
    const f = { path, client, virtual: 'moments', moments: data, folders: [], photos: [] };
    if (!data.ready) return f;
    f.folders = data.moments.map((m, i) => ({
        name: momentName(m, i, ppl), cover: `${client}/Originals/${m.cover}`, icon: 'moments',
        path: `${client}/@moments/${i + 1}`, todo: !m.best && m.aside < m.frames,
        sub: [plural(m.frames, 'frame'), m.best ? `★ ${m.best} Best Of` : m.aside < m.frames ? '' : 'All set aside'].filter(Boolean).join(' · '),
        flag: !m.best && m.aside < m.frames ? 'No Best Of yet' : '',
        open: { key: m.cover, tab: 'review' },   // a moment opens its cover in Review
    }));
    return f;
}

/** Everything the page shows for `path` ("" is the library). Throws if it's gone. */
export async function loadFolder(path, clients) {
    const pm = path.match(/^(.+?)\/@people(?:\/(p\d+))?$/), mo = path.match(/^(.+?)\/@moments$/);
    if (mo) {
        const [data, ppl] = await Promise.all([loadMoments(mo[1]), loadPeople(mo[1])]);
        return momentsFolder(path, mo[1], data, ppl);
    }
    if (pm) return peopleFolder(path, pm[1], pm[2], await loadPeople(pm[1]));

    const folder = await api(`/api/folders?path=${encodeURIComponent(path)}`);
    const parts = folder.path.split('/');
    if (parts.length !== 1 || !parts[0]) return folder;
    // Inside a client, People and Moments sit next to its real folders.
    const client = parts[0];
    const [data, mom] = await Promise.all([loadPeople(client), loadMoments(client)]);
    if (mom.ready && mom.moments.length) {
        const open = unpicked(mom);
        folder.folders.unshift({
            name: 'Moments', path: `${client}/@moments`, icon: 'moments',
            cover: `${client}/Originals/${(mom.moments.find((x) => x.best) || mom.moments[0]).cover}`,
            sub: `${plural(mom.moments.length, 'moment')}${open ? ` · ${open} without a Best Of` : ''}`,
        });
    }
    // Originals and Exports each get a look of their own (one photo each looked the same):
    // Originals is a contact sheet from across the shoot, Exports one finished print.
    const cl = clients.find((c) => c.name === client);
    for (const f of folder.folders) {
        if (f.name === 'Originals' && mom.ready && mom.moments.length >= 9) {
            const n = mom.moments.length, pick = [...Array(9)].map((_, i) => mom.moments[Math.round(i * (n - 1) / 8)].cover);
            f.mosaic = { urls: pick.map((k) => `/file-thumb/${encPath(`${client}/Originals/${k}`)}`), cols: 3 };
        }
        if (f.name === 'Exports' && f.cover) {
            f.print = true;
            f.flag = cl?.stale ? `${cl.stale} to re-export` : cl?.best && cl.exported >= cl.best ? 'Ready to send' : '';
        }
    }
    if (data.ready && data.people.length) {
        const named = data.people.filter((q) => q.name).length;
        const faces = data.people.filter((q) => q.role !== 'ignore').slice(0, 6).map((q) => faceUrl(client, q.id, 240));
        folder.folders.unshift({
            name: 'People', path: `${client}/@people`, coverUrl: faceUrl(client, data.people[0].id), icon: 'people', mosaic: { urls: faces, cols: 2 },
            sub: `${people(data.people.length)}${named < data.people.length ? ` · ${data.people.length - named} to name` : ''}`,
        });
    }
    return folder;
}

/** Where dropped photos go: a client's Originals (from the client or Originals), else nowhere. */
export function uploadTarget(folder) {
    if (!folder?.client || folder.virtual) return null;
    const parts = folder.path.split('/');
    if (parts.length === 1) return `${parts[0]}/Originals`;
    return parts[1] === 'Originals' ? folder.path : null;
}

/** The title for a crumb: the client's own name, People, Moments, a person's name. */
export function crumbName(folder, parts, n, i) {
    if (i === 1) return splitClientName(n).title;
    if (n === '@people') return 'People';
    if (n === '@moments') return 'Moments';
    if (folder.virtual && i === parts.length && folder.pid) return personLabel(folder.people, folder.pid);
    return n;
}
