// Boot. Page modules register themselves on import (router.registerPage): import each one here,
// above initShell, so it is registered before the first view opens.
import './pages/library.js';
import './pages/overview.js';
import './pages/translate.js';
import './pages/review.js';
import './pages/providers.js';
import './pages/live.js';
import './pages/unity.js';
import './pages/mtool.js';
import './pages/settings.js';
import { initHelper } from './helper.js';
import { initShell } from './shell.js';
import { initStage } from './stage.js';

initStage();
initHelper();
initShell(document.getElementById('app'));
