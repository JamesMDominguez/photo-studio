// The left rail: the kit's NavRail with the kit's Material icons, sized and
// coloured as ezInputs' rail (no overrides here, so it matches every app on
// the kit). app.js still decides which page shows: the rail asks it with
// showPage and follows its ps:page events.
import { useEffect, useState } from 'react';
import { NavRail, NavRailItem } from '@ezinputs/ui/NavRail';
import PhotoLibraryRounded from '@ezinputs/ui/icons/PhotoLibraryRounded';
import Settings from '@ezinputs/ui/icons/Settings';

const ITEMS = [
    { page: 'clients', label: 'Clients', Icon: PhotoLibraryRounded },
    { page: 'settings', label: 'Settings', Icon: Settings },
];

// The editor (review) belongs to Clients.
const railPage = (id) => (id === 'review' ? 'clients' : id);

export function AppRail() {
    const [open, setOpen] = useState(() => railPage(window.photoStudio?.currentPage?.() || 'clients'));
    useEffect(() => {
        const on = (e) => setOpen(railPage(e.detail.id));
        addEventListener('ps:page', on);
        return () => removeEventListener('ps:page', on);
    }, []);
    return (
        <NavRail aria-label="Sections">
            {ITEMS.map(({ page, label, Icon }) => (
                <NavRailItem key={page} label={label} icon={<Icon />} selected={open === page}
                    data-page={page} onClick={() => window.photoStudio?.showPage(page)} />
            ))}
        </NavRail>
    );
}
