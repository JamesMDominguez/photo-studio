// Photo Studio's React pages, mounted into the page sections editor.html
// already has. app.js still runs everything else; see bridge.js for how the
// two talk. A page moves here by emptying its <section> in editor.html,
// deleting its code from app.js, and adding it to PAGES.
import { createRoot } from 'react-dom/client';
import '@ezinputs/ui/styles';
import './kit-tokens.css';
import { SettingsPage } from './SettingsPage.jsx';
import { ClientsPage } from './clients/ClientsPage.jsx';

const PAGES = {
    'page-clients': ClientsPage,
    'page-settings': SettingsPage,
};

for (const [id, Page] of Object.entries(PAGES)) {
    const el = document.getElementById(id);
    if (el) createRoot(el).render(<Page root={el} />);   // root: the section (drops, tiles by data-path)
}
