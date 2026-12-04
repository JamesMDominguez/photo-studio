// Photo Studio's React pages, mounted into the page sections editor.html
// already has. app.js still runs everything else; see bridge.js for how the
// two talk. A page moves here by emptying its <section> in editor.html,
// deleting its code from app.js, and adding it to PAGES.
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';        // ezInputs' fonts (the kit's theme names them):
import '@fontsource-variable/newsreader';   // Inter for text, Newsreader for headings
import '@fontsource-variable/newsreader/wght-italic.css';
import '@ezinputs/ui/styles';
import '@ezinputs/ui/themes/ezinputs.css';   // ezInputs' look: colours, surfaces, fonts
import '@ezinputs/ui/appBar.css';   // the top bar: ezInputs' (editor.html wears its classes)
import { SettingsPage } from './SettingsPage.jsx';
import { ClientsPage } from './clients/ClientsPage.jsx';
import { AppRail } from './AppRail.jsx';
import { iconMarkup } from '@ezinputs/ui/iconMarkup';
import LightModeRounded from '@ezinputs/ui/icons/LightModeRounded';
import DarkModeRounded from '@ezinputs/ui/icons/DarkModeRounded';
import ContrastRounded from '@ezinputs/ui/icons/ContrastRounded';
import RefreshRounded from '@ezinputs/ui/icons/RefreshRounded';

const PAGES = {
    'page-clients': ClientsPage,
    'page-settings': SettingsPage,
};

for (const [id, Page] of Object.entries(PAGES)) {
    const el = document.getElementById(id);
    if (el) createRoot(el).render(<Page root={el} />);   // root: the section (drops, tiles by data-path)
}

// The rail, and the top bar's shared icons (the kit's, as in ezInputs), which
// app.js draws from window.photoStudio.barIcons.
createRoot(document.getElementById('rail')).render(<AppRail />);
window.photoStudio.barIcons = {
    light: iconMarkup(LightModeRounded),
    dark: iconMarkup(DarkModeRounded),
    auto: iconMarkup(ContrastRounded),
    refresh: iconMarkup(RefreshRounded),
};
window.photoStudio.redrawBar();
