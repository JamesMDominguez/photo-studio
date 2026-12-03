// The Settings page: app-wide choices (server.py settings_status) and what
// Photo Studio has learned (taste.py). The first page in React; the layout
// classes (card, set-row, tabs, taste-row) are editor.css's; buttons, the
// select and the page's badge are the @ezinputs/ui kit's. On/off stays
// editor.css's .switch, the same switch the Export tab uses: the kit's Switch
// has no M3 look yet and is smaller.
import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@ezinputs/ui/Button';
import { Select } from '@ezinputs/ui/Select';
import { MenuItem } from '@ezinputs/ui/Menu';
import { PageBadge } from './PageBadge.jsx';
import { api, askYesNo, fineChanged, isoDay, plural, setTheme, toast, usePageShown, useTheme } from './bridge.js';

const THEMES = [['light', 'Light'], ['dark', 'Dark'], ['auto', 'Match Mac']];
const WEB_SIZES = [1600, 2048, 2560, 3000, 4096];
// Also in app.js (the Export tab), where the same touches are set per client.
const TOUCH = [['smooth', 'Smooth skin'], ['teeth', 'Whiten teeth'], ['eyes', 'Brighten eyes'], ['blur', 'Lens blur']];

const GEAR = 'M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z';

function Row({ title, sub, subClass, children, className = 'set-row' }) {
    return (
        <div className={className}>
            <div className={subClass}><div className="t">{title}</div><div className="s">{sub}</div></div>
            {children}
        </div>
    );
}

function fineText(f) {
    const busy = f.state === 'downloading' || f.state === 'installing';
    if (f.installed) return 'Installed. Lens blur draws hair and edges more finely.';
    if (busy) return `${f.message} ${Math.round(f.progress * 100)}%`;
    if (!f.can_install) return 'Available in the Photo Studio app.';
    if (f.state === 'error') return `${f.message}.`;
    return `Finer edges around hair for Lens blur, about ${f.download_mb} MB.`;
}

function Appearance() {
    const theme = useTheme();
    return (
        <div className="card">
            <h3>Appearance</h3>
            <Row title="Look" sub="Match Mac follows your Mac's light or dark setting.">
                <div className="tabs" role="group" aria-label="Appearance">
                    {THEMES.map(([k, label]) => (
                        <button key={k} type="button" aria-pressed={theme === k} onClick={() => setTheme(k)}>{label}</button>
                    ))}
                </div>
            </Row>
        </div>
    );
}

function Delivery({ data, save }) {
    const { delivery, touch_defaults } = data;
    // The sliders show what's being dragged, not what the server last said.
    const [touch, setTouch] = useState(delivery.touch);
    const dragging = useRef(false);
    useEffect(() => { if (!dragging.current) setTouch(delivery.touch); }, [delivery.touch]);
    const sizes = WEB_SIZES.includes(delivery.web_size) ? WEB_SIZES : [...WEB_SIZES, delivery.web_size];

    return (
        <div className="card">
            <h3>Delivery defaults</h3>
            <p className="status set-note">For every client whose own Export settings you haven't changed.</p>
            <Row title="Web size" sub="Long edge of the sharing copies, in pixels.">
                <Select size="small" value={delivery.web_size} aria-label="Web size" onChange={(e) => save({ web_size: +e.target.value })}>
                    {sizes.map((s) => <MenuItem key={s} value={s}>{s}</MenuItem>)}
                </Select>
            </Row>
            <label className="set-row">
                <div><div className="t">Also make a zip</div><div className="s">One file of each set, next to the folder.</div></div>
                <input type="checkbox" className="switch" checked={!!delivery.zip} onChange={(e) => save({ zip: e.target.checked })} />
            </label>
            <Row className="set-row set-touch" title="Signature finishing touches" sub="How strong each touch starts out.">
                <div>
                    {TOUCH.map(([k, label]) => (
                        <div className="row" key={k}>
                            <label htmlFor={`set-touch-${k}`}>{label}</label>
                            <output>{touch[k]}</output>
                            <input
                                id={`set-touch-${k}`} type="range" min="0" max="100" step="1" aria-label={label}
                                value={touch[k] ?? 0}
                                onPointerDown={() => { dragging.current = true; }}
                                onPointerUp={() => { dragging.current = false; }}
                                onChange={(e) => {
                                    const next = { ...touch, [k]: +e.target.value };
                                    setTouch(next);
                                    save({ touch: next });
                                }}
                            />
                        </div>
                    ))}
                </div>
                <Button variant="outlined" onClick={() => save({ touch: touch_defaults })}>Back to Photo Studio's</Button>
            </Row>
        </div>
    );
}

function Backups({ data, act }) {
    const bk = data.backups;
    const [backingUp, setBackingUp] = useState(false);
    return (
        <div className="card">
            <h3>Backups</h3>
            <p className="status set-note">Each client's edits, picks and groups are copied once a day; the last {bk.kept} days are kept.</p>
            <Row subClass="set-path" title="Folder" sub={bk.folder + (bk.custom ? '' : ' (default)')}>
                <div className="toolbar">
                    <Button variant="outlined" onClick={() => api('/api/settings/reveal', { what: 'backups' }).catch(() => toast("Couldn't open that folder"))}>Show in Finder</Button>
                    <Button variant="outlined" onClick={() => act('choose')}>Change…</Button>
                    {bk.custom && <Button variant="outlined" onClick={() => act('reset', 'Backups go to the default folder')}>Use default</Button>}
                </div>
            </Row>
            <Row title="Back up now" sub={bk.last ? `Last backup ${bk.last === isoDay(new Date()) ? 'today' : bk.last}` : 'No backups yet'}>
                <Button
                    variant="outlined" disabled={backingUp}
                    onClick={async () => { setBackingUp(true); await act('now', 'Backed up'); setBackingUp(false); }}
                >Back up now</Button>
            </Row>
        </div>
    );
}

function Storage({ data, reload }) {
    const f = data.fine;
    const busy = f.state === 'downloading' || f.state === 'installing';
    return (
        <div className="card">
            <h3>Storage</h3>
            <Row subClass="set-path" title="Clients folder" sub={data.clients}>
                <Button variant="outlined" onClick={() => api('/api/settings/reveal', { what: 'clients' }).catch(() => toast("Couldn't open that folder"))}>Show in Finder</Button>
            </Row>
            <Row title="Fine edges" sub={fineText(f)}>
                {!(f.installed || busy || !f.can_install) && (
                    <Button
                        variant="outlined"
                        onClick={async () => {
                            try { await api('/api/extras/install', {}); } catch { return toast("Couldn't start the download"); }
                            fineChanged();
                            reload();
                        }}
                    >{f.state === 'error' ? 'Try again' : 'Download'}</Button>
                )}
            </Row>
        </div>
    );
}

function Taste({ shown }) {
    const [t, setT] = useState(null);
    const [learning, setLearning] = useState(false);
    useEffect(() => { if (shown) api('/api/taste').then(setT).catch(() => {}); }, [shown]);
    if (!t) return null;
    return (
        <div className="card taste-card set-wide">
            <div className="card-head">
                <div>
                    <h3>Your taste</h3>
                    <div className="status">
                        {t.when ? `Updated ${t.when}${t.decisions ? ` · ${plural(t.decisions, 'decision')} recorded since it started` : ''}` : 'Nothing learned yet'}
                    </div>
                </div>
                <span className="spacer" />
                <label className="mini-switch">
                    Use it for new shoots{' '}
                    <input
                        type="checkbox" className="switch" checked={!!t.on}
                        onChange={async (e) => {
                            const on = e.target.checked;
                            try {
                                setT(await api('/api/taste', { on }));
                                toast(on ? "New shoots will use what's learned" : "New shoots won't use what's learned");
                            } catch { toast("Couldn't change that"); }
                        }}
                    />
                </label>
            </div>
            <p className="status" style={{ margin: '0 0 6px' }}>
                What Photo Studio has learned from your own choices (your Best Of, Clean up and the edits you make after Prepare). It all stays on this Mac.
            </p>
            <div>
                {(t.lines || []).map((l) => (
                    <div key={l.what} className={`taste-row${l.used && t.on ? ' used' : ''}`}>
                        <span className="dot" />
                        <div><div className="t">{l.what}</div><div className="s">{l.text}</div></div>
                        <span className="tag">{l.used ? (t.on ? 'IN USE' : 'OFF') : 'LEARNING'}</span>
                    </div>
                ))}
            </div>
            <div className="toolbar" style={{ margin: '12px 0 0' }}>
                <Button
                    variant="outlined" disabled={learning}
                    onClick={async () => {
                        setLearning(true);
                        try { setT(await api('/api/taste/learn', {})); toast('Updated from all your clients'); } catch { toast("Couldn't learn right now"); }
                        setLearning(false);
                    }}
                >Learn now</Button>
                <Button
                    variant="outlined"
                    onClick={async () => {
                        if (!(await askYesNo("Forget what's learned?", "Photo Studio goes back to its built-in settings. Your photos, picks and edits aren't touched, and it can learn again from them with Learn now.", 'Forget', true))) return;
                        try { setT(await api('/api/taste/forget', {})); toast('Forgotten'); } catch { toast("Couldn't do that"); }
                    }}
                >Forget what's learned</Button>
            </div>
        </div>
    );
}

export function SettingsPage() {
    const shown = usePageShown('settings');
    const [data, setData] = useState(null);
    const saveTimer = useRef(0);

    const reload = useCallback(() => api('/api/settings').then(setData).catch(() => toast("Couldn't load settings")), []);
    useEffect(() => { if (shown) reload(); }, [shown, reload]);

    // While fine edges download, ask again each second (only while this page shows).
    const fineBusy = data && (data.fine.state === 'downloading' || data.fine.state === 'installing');
    useEffect(() => {
        if (!shown || !fineBusy) return undefined;
        const t = setTimeout(reload, 1000);
        return () => clearTimeout(t);
    }, [shown, fineBusy, data, reload]);

    // Delivery saves once the dragging or clicking stops for 400ms. Changes
    // made inside that window are merged, so a quick zip toggle after a size
    // pick sends both (app.js sent only the last).
    const pending = useRef({});
    const save = useCallback((change) => {
        setData((d) => (d ? { ...d, delivery: { ...d.delivery, ...change } } : d));
        pending.current = { ...pending.current, ...change };
        clearTimeout(saveTimer.current);
        saveTimer.current = setTimeout(() => {
            const all = pending.current;
            pending.current = {};
            api('/api/settings/delivery', all).then(setData).catch(() => toast("Couldn't save that"));
        }, 400);
    }, []);
    const act = useCallback(async (action, done) => {
        try { setData(await api('/api/settings/backups', { action })); if (done) toast(done); }
        catch { toast("Couldn't do that"); }
    }, []);

    return (
        <>
            <div className="page-head">
                <PageBadge shape="cookie"><svg className="i" viewBox="0 0 24 24"><circle cx="12" cy="12" r="3" /><path d={GEAR} /></svg></PageBadge>
                <h1>Settings</h1>
            </div>
            <div className="settings">
                <Appearance />
                {data && <Delivery data={data} save={save} />}
                {data && <Backups data={data} act={act} />}
                {data && <Storage data={data} reload={reload} />}
                <Taste shown={shown} />
            </div>
        </>
    );
}
