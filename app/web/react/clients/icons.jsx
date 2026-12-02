// The Clients page's line icons (editor.css sizes and colours `.i`).
export const FolderIcon = () => (
    <svg className="i" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" /></svg>
);
export const PeopleIcon = () => (
    <svg className="i" viewBox="0 0 24 24"><circle cx="9" cy="8" r="3.5" /><path d="M3 20c0-3.5 2.7-6 6-6s6 2.5 6 6M16 4.5a3.5 3.5 0 0 1 0 7M18 14c2 .6 3 2.8 3 6" /></svg>
);
export const MomentsIcon = () => (
    <svg className="i" viewBox="0 0 24 24"><rect x="7" y="7" width="14" height="12" rx="2" /><path d="M4 16V6a2 2 0 0 1 2-2h11" /></svg>
);
export const TILE_ICON = { people: PeopleIcon, moments: MomentsIcon };
