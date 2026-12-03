// The badge beside a page's title: the page's icon on one of the kit's
// shapes, in the accent's soft tone.
import { ShapeBadge } from '@ezinputs/ui/ShapeBadge';

export function PageBadge({ shape = 'cookie', children }) {
    return (
        <ShapeBadge className="page-badge" shape={shape} size={52} fill="var(--accent-soft)">
            {children}
        </ShapeBadge>
    );
}
