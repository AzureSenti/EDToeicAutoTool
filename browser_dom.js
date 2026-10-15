function(mode, options, secrets) {
    // Traverse rendered DOM, open shadow roots and same-origin frames. Never read cookies/storage.
    const roots = [], elements = [], seen = new Set();
    const visible = el => !!(el.getClientRects().length) &&
        el.ownerDocument.defaultView.getComputedStyle(el).visibility !== 'hidden';
    function visit(root) {
        if (!root || seen.has(root)) return;
        seen.add(root); roots.push(root);
        for (const el of root.querySelectorAll('*')) {
            elements.push(el);
            if (el.shadowRoot && visible(el)) visit(el.shadowRoot);
            if (el.tagName === 'IFRAME' && visible(el)) {
                try { visit(el.contentDocument); } catch (_) {}
            }
        }
    }
    visit(document);
    const shown = elements.filter(visible);
    const matches = selector => selector ? shown.filter(el => el.matches(selector)) : [];
    const label = el => (el.innerText || el.textContent || el.getAttribute('aria-label') ||
        el.getAttribute('title') || el.value || '').trim().replace(/\s+/g, ' ');
    const allPasswords = shown.filter(el => el.tagName === 'INPUT' && el.type === 'password' && !el.disabled);
    // The public TOEIC form also renders a password decoy named "aganistAutoComplete".
    // Prefer its verified real field; keep the generic fallback strict for other login layouts.
    const sitePasswords = allPasswords.filter(el => el.id === 'siteLogin__password');
    const passwords = sitePasswords.length ? sitePasswords : allPasswords;
    const password = passwords.length === 1 ? passwords[0] : null;
    const userInputs = shown.filter(el => el.tagName === 'INPUT' && /^(text|email)$/.test(el.type) && !el.disabled &&
        (!password || el.ownerDocument === password.ownerDocument));
    const named = userInputs.filter(el => /user|account|member/i.test(el.name + ' ' + el.id + ' ' + el.autocomplete));
    const users = named.length ? named : userInputs;
    const username = users.length === 1 ? users[0] : null;
    const buttons = shown.filter(el => /^(BUTTON|INPUT|A)$/.test(el.tagName) && !el.disabled &&
        (/^(log\s*in|sign\s*in)$/i.test(label(el)) || /^(btn|button)?login$/i.test(el.id)) &&
        (!password || el.ownerDocument === password.ownerDocument));
    const submit = buttons.length === 1 ? buttons[0] : null;
    if (mode === 'clear') {
        for (const el of (passwords.length ? [username, ...passwords] : []).filter(Boolean)) {
            if (options.origins.includes(el.ownerDocument.location.origin)) el.value = '';
        }
        return {cleared: true};
    }
    if (mode === 'submit') {
        if (!options.origins.includes(location.origin)) return {submitted: false, code: 'untrusted_origin'};
        if (!username || !password || !submit) return {submitted: false, code: 'ambiguous_controls'};
        const doc = password.ownerDocument;
        if (!options.origins.includes(doc.location.origin)) return {submitted: false, code: 'untrusted_frame'};
        if (!/login|signin|sign-in/i.test(doc.location.pathname + doc.location.hash) &&
            !/member login/i.test(doc.body.innerText)) return {submitted: false, code: 'not_login'};
        if (username.form !== password.form || (submit.form && submit.form !== password.form)) {
            return {submitted: false, code: 'different_forms'};
        }
        const form = password.form;
        const destination = submit.getAttribute('formaction') || (form && form.getAttribute('action'));
        if (destination && !options.origins.includes(new URL(destination, doc.baseURI).origin)) {
            return {submitted: false, code: 'untrusted_form_action'};
        }
        const initialURL = doc.location.href;
        const setter = Object.getOwnPropertyDescriptor(doc.defaultView.HTMLInputElement.prototype, 'value').set;
        for (const [el, value] of [[username, secrets.username], [password, secrets.password]]) {
            setter.call(el, value);
            el.dispatchEvent(new doc.defaultView.Event('input', {bubbles: true, composed: true}));
            el.dispatchEvent(new doc.defaultView.Event('change', {bubbles: true, composed: true}));
        }
        if (doc.location.href !== initialURL || !submit.isConnected ||
            username.value !== secrets.username || password.value !== secrets.password) {
            username.value = ''; password.value = '';
            return {submitted: false, code: 'form_changed'};
        }
        submit.click();
        return {submitted: true, code: 'submitted'};
    }
    const texts = [];
    for (const root of roots) {
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
        let node;
        while ((node = walker.nextNode())) {
            const el = node.parentElement;
            if (el && !/^(SCRIPT|STYLE|NOSCRIPT|TEXTAREA)$/.test(el.tagName) && visible(el)) {
                const text = node.textContent.trim();
                if (text) texts.push(text);
            }
        }
    }
    const text = texts.join('\n').slice(0, 100000);
    const headings = shown.filter(el => /^(H1|H2|H3)$/.test(el.tagName) || el.getAttribute('aria-current') === 'page').map(label);
    const unitElements = options.unitSelector ? matches(options.unitSelector) :
        shown.filter(el => /^(H1|H2|H3)$/.test(el.tagName) ||
            el.getAttribute('aria-current') === 'page' || el.getAttribute('aria-selected') === 'true');
    let units = [...new Set(unitElements.map(label).filter(t => options.unitSelector || /^unit\s+\d+\b/i.test(t)))];
    let activeUnits = shown.filter(el => el.matches('[data-unit-id], article, [role="listitem"], .unit, .unit-card'))
        .map(label).filter(t => /\bunit\s+\d+\b/i.test(t) && /in progress|current unit|continue|resume/i.test(t) && t.length < 600);
    // A dashboard card can render "Unit 4", "Dining Out" and Continue in separate nodes.
    // Associate them through the smallest shared container, never through global page text.
    const unitCards = [];
    const titleSelector = 'h1,h2,h3,h4,[role="heading"],[class*="title" i],[class*="heading" i],[class*="unit" i][class*="name" i]';
    const parentOf = el => el.parentElement || (el.getRootNode && el.getRootNode().host) || null;
    const descendantOf = (el, container) => {
        for (let node = el; node; node = parentOf(node)) if (node === container) return true;
        return false;
    };
    const continueControls = shown.filter(el => el.matches('button,a,input,[role="button"]') &&
        !el.disabled && el.getAttribute('aria-disabled') !== 'true' &&
        /^(continue|resume)(?:\s+(?:learning|unit|lesson))?$/i.test(label(el)));
    for (const control of continueControls) {
        for (let container = parentOf(control), depth = 0;
             container && depth < 8 && !/^(BODY|HTML)$/.test(container.tagName);
             container = parentOf(container), depth++) {
            const contents = shown.filter(el => descendantOf(el, container));
            // Include direct text on non-leaf elements (e.g. Unit <b>4</b>), once each.
            const combined = contents.flatMap(el => [...el.childNodes]
                .filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent.trim())).join(' ');
            const numbers = [...new Set([...combined.matchAll(/\bunit\s+(\d+)\b/gi)].map(m => String(Number(m[1]))))];
            if (numbers.length > 1) break;
            if (numbers.length !== 1) continue;
            const titles = [...new Set(contents.filter(el => el.matches(titleSelector)).map(label)
                .filter(t => t && t.length < 180 && !/^unit\s+\d+\s*[:.-]?$/i.test(t) &&
                    !/^(continue|resume|my courses|current unit|in progress)$/i.test(t)))];
            if (titles.length !== 1) continue;
            const title = titles[0].replace(/^unit\s+\d+\s*[:.-]?\s*/i, '');
            unitCards.push({number: numbers[0], title, label: `Unit ${numbers[0]}: ${title}`, source: 'continue-card'});
            break;
        }
    }
    const currentUnitCards = [...new Map(unitCards.map(card => [card.label, card])).values()];
    if (currentUnitCards.length) {
        activeUnits = [...new Set(currentUnitCards.map(card => card.label))];
        // Number-only headings on other available cards are not current unit evidence.
        if (!options.unitSelector) units = [];
    }
    // Site adapter based on the rendered TOEIC UI. These are UI labels/classes,
    // never Angular state, answer keys, cookies or application endpoints.
    const siteHost = location.hostname === 'edtoeic.engdis.com';
    const first = selector => shown.find(el => el.matches(selector));
    const uiText = selector => { const el = first(selector); return el ? label(el) : ''; };
    const canonicalUnit = value => {
        const match = value.match(/^unit\s+(\d+)\s*:\s*([^|\n]+?)(?:\s*\|\s*)?$/i);
        return match ? {number: String(Number(match[1])), title: match[2].trim(),
            label: `Unit ${Number(match[1])}: ${match[2].trim()}`} : null;
    };
    const shortestUnitIn = container => {
        if (!container) return null;
        const values = [container, ...container.querySelectorAll('*')].filter(visible)
            .map(label).filter(t => /^unit\s+\d+\s*:/i.test(t)).sort((a, b) => a.length - b.length);
        // A nested span may contain only "Unit 4:"; continue to its full label.
        return values.map(canonicalUnit).find(Boolean) || null;
    };
    const courseMenu = siteHost ? first('#learning__dropDownListW_lessons') : null;
    const lessonTitle = siteHost ? uiText('#learning__dropDownListTitleW_lessons .learning__dropDownListTitle') ||
        uiText('#learning__dropDownListTitleW_lessons') : '';
    const stepTitle = siteHost ? uiText('#learning__dropDownListTitleW_steps .learning__dropDownListTitle') ||
        uiText('#learning__dropDownListTitleW_steps') : '';
    const menuUnit = shortestUnitIn(courseMenu);
    const carousel = siteHost && first('.carouselCaptions--show');
    const carouselUnit = shortestUnitIn(carousel);
    if (!options.unitSelector && menuUnit) units = [menuUnit.label];
    if (carouselUnit) {
        currentUnitCards.splice(0, currentUnitCards.length, {...carouselUnit, source: 'toeic-current-carousel'});
        activeUnits = [carouselUnit.label];
        if (!options.unitSelector && !menuUnit) units = [];
    }
    const progressStatus = el => {
        if (el.querySelector('.progressBar__progress--done')) return 'completed';
        if (el.querySelector('.progressBar__progress--inProgress')) return 'in_progress';
        if (el.querySelector('.progressBar__progress--notStarted')) return 'not_started';
        return 'unknown';
    };
    const lessonRows = courseMenu ? [...courseMenu.querySelectorAll('.learning__dropDownList_item--withSkill')] : [];
    const lessons = lessonRows.map(el => ({
        title: label(el.querySelector('.learning__dropDownList_itemNameText') || el),
        skill: (el.querySelector('.learning__dropDownList_itemSkill')?.innerText || '').trim(),
        status: progressStatus(el), current: el.classList.contains('learning__dropDownList_item--current'),
    }));
    const unitTestRow = courseMenu?.querySelector('.learning__dropDownList_unitTest');
    const unitTestText = unitTestRow ? label(unitTestRow) : '';
    const unitTest = !unitTestRow ? {status: 'unknown'} :
        [...unitTestRow.querySelectorAll('a,button')].filter(visible).some(el => /^view results$/i.test(label(el)))
            ? {status: 'completed', text: unitTestText} :
        /\bstart\b/i.test(unitTestText) ? {status: 'not_started', text: unitTestText} :
        {status: progressStatus(unitTestRow), text: unitTestText};
    const right = siteHost && first('#rightDiv');
    const onScreen = el => {
        if (!visible(el)) return false;
        const r = el.getBoundingClientRect(), win = el.ownerDocument.defaultView;
        return r.bottom > 0 && r.right > 0 && r.top < win.innerHeight && r.left < win.innerWidth;
    };
    // Derived from the current rendered structure; no attributes are injected.
    const renderedSelector = el => {
        const parts = [];
        for (let node = el; node && node !== right; node = node.parentElement) {
            const siblings = [...node.parentElement.children].filter(other => other.tagName === node.tagName);
            parts.unshift(node.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')');
        }
        return '#rightDiv > ' + parts.join(' > ');
    };
    const dropdownNodes = right ? [...right.querySelectorAll('.prFITB__DDLOptionsW')].filter(visible) : [];
    const dropdowns = dropdownNodes.map((el, index) => {
        const selected = el.querySelector('.DDLOptions__selected');
        const choices = [...el.querySelectorAll('.DDLOptions__listItem')].filter(onScreen).map(label);
        return {
            // Missing/duplicate DOM IDs cannot identify a blank. The local key
            // and 1-based number refer only to this observed question.
            id: el.id && dropdownNodes.filter(other => other.id === el.id).length === 1 ? el.id : `dropdown:${index + 1}`,
            domId: el.id || '', number: index + 1, selector: renderedSelector(el),
            aliases: [...new Set([el, ...el.querySelectorAll('[id]')].filter(visible)
                .map(node => node.id).filter(Boolean))],
            selected: selected ? label(selected) : '', display: label(el),
            correct: el.classList.contains('prFITB__DDLOptionsW--correct'),
            options: choices, open: choices.length > 0, frame: right.ownerDocument !== document,
        };
    });
    // A drop zone can contain its definition/heading before any answer is placed.
    // Only rendered answer tiles establish occupancy, not the container's text.
    const tileSelector = '.dnditem,.wordBankTile';
    const zoneSelector = '.dndZone,.TTpanswerDiv.droptarget';
    const tilesIn = container => [...container.querySelectorAll(tileSelector)].filter(visible)
        .filter(el => !el.querySelector(tileSelector) && !el.closest('.ui-draggable-dragging'));
    const bankAncestor = el => el.closest('#bankContainer,.prMT_T2T__wordsBankWrapper,[id^="bank_"],#TTpTablePlaceHolder,.wordsBankWrapper');
    const zoneNodes = right ? [...right.querySelectorAll(zoneSelector)].filter(visible)
        .filter(el => !bankAncestor(el) && !el.querySelector(zoneSelector)) : [];
    // Legacy tiles remain under the bank in DOM after dropping. The site marks
    // them wordBankTilePlaced and positions them over the destination blank.
    // Associate only a placed tile whose rendered center belongs to ONE blank.
    const legacyPlacements = new Map();
    for (const tile of right ? [...right.querySelectorAll('.wordBankTilePlaced')].filter(visible) : []) {
        const r = tile.getBoundingClientRect(), x = r.left + r.width / 2, y = r.top + r.height / 2;
        const owners = zoneNodes.filter(zone => {
            if (!zone.matches('.TTpanswerDiv.droptarget')) return false;
            const z = zone.getBoundingClientRect();
            return x >= z.left && x <= z.right && y >= z.top && y <= z.bottom;
        });
        if (owners.length === 1) {
            const items = legacyPlacements.get(owners[0]) || [];
            items.push({id: tile.id || '', text: label(tile)});
            legacyPlacements.set(owners[0], items);
        }
    }
    // Generate a selector from the CURRENT rendered structure, without adding
    // attributes to the page or assuming that all bank wrappers are .dndZone.
    const dragSelector = renderedSelector;
    const staticDragText = container => {
        const walker = container.ownerDocument.createTreeWalker(container, NodeFilter.SHOW_TEXT);
        const parts = []; let node;
        while ((node = walker.nextNode())) {
            const el = node.parentElement;
            if (el && visible(el) && !el.closest(tileSelector) && !/^(SCRIPT|STYLE|NOSCRIPT)$/.test(el.tagName)) {
                const value = node.textContent.trim();
                if (value) parts.push(value);
            }
        }
        return parts.join(' ').replace(/\s+/g, ' ').trim();
    };
    const dropZones = zoneNodes.map((el, index) => {
        const items = tilesIn(el).map(tile => ({id: tile.id || '', text: label(tile)}));
        items.push(...(legacyPlacements.get(el) || []));
        // Legacy cloze blanks have no IDs and render the dropped word directly.
        // They begin with whitespace only; surrounding sentence text is outside.
        if (!items.length && el.matches('.TTpanswerDiv.droptarget') && label(el))
            items.push({id: '', text: label(el)});
        const rowPrompt = el.closest('.prMT_T2T__answersRow')?.querySelector('.prMT_T2T__answersText');
        return {id: el.id || `dropzone:${index + 1}`, domId: el.id || '', selector: dragSelector(el), prompt: rowPrompt && visible(rowPrompt) ? label(rowPrompt) : staticDragText(el), display: label(el),
            text: items.map(item => item.text).join(' '), items, filled: items.length > 0};
    });
    const bankTiles = right ? tilesIn(right).filter(el => bankAncestor(el) ||
        !zoneNodes.some(zone => zone.contains(el))).map(el => ({id: el.id || '', text: label(el),
            selector: dragSelector(el), key: el.id || dragSelector(el)})) : [];
    const inputs = right ? [...right.querySelectorAll('input,textarea')].filter(visible)
        .filter(el => el.type !== 'password').map(el => ({id: el.id, name: el.name, type: el.type,
            value: el.value, checked: !!el.checked, disabled: !!el.disabled})) : [];
    // Counters can split the current number, slash and total across spans.
    // Read their rendered parent text; never mistake a fraction in the question
    // or a hidden picker item for the navigation counter.
    const counterCandidates = siteHost ? shown.filter(el =>
        !el.matches('html,body') && !el.closest('#rightDiv,#learning__dropDownListW_lessons') &&
        el.closest('[id^="learning__"],[class*="learning__"]'))
        .map(el => ({text: (el.innerText || '').trim().replace(/\s+/g, ' '),
            id: el.id || '', tag: el.tagName.toLowerCase()}))
        .filter(item => /^\d+\s*\/\s*\d+$/.test(item.text)) : [];
    const counterValues = [...new Set(counterCandidates.map(item => item.text.replace(/\s/g, '')))];
    const questionNumber = counterValues.length === 1 ? counterValues[0] : '';
    const currentTasks = matches('#learning__tasksNav_pager .learning__tasksNav_task--current');
    const currentTask = currentTasks.length === 1 ? currentTasks[0] : null;
    const dragActivity = dropZones.length || bankTiles.length ? {
        active: true, prompt: right ? staticDragText(right) : '',
        taskProgress: currentTask ? (currentTask.classList.contains('learning__tasksNav_task--done') ? 'completed' : 'incomplete') : 'unknown',
        taskLabel: currentTask ? label(currentTask) : '',
        filledTargets: dropZones.filter(zone => zone.filled).length, totalTargets: dropZones.length,
        frame: right?.ownerDocument !== document,
    } : null;
    const reminder = shown.find(el => el.id === 'btnCancel' && /stay in this step/i.test(label(el)));
    const reminderText = reminder ? reminder.ownerDocument.body.innerText.trim() : '';
    const notification = location.origin === 'https://ednotificationcenter2.engdis.com' &&
        first('.notificationsCenter_hideSlide[title="Hide message"]');
    const resultText = siteHost ? uiText('#testAnswers .learning__testScoreResult') : '';
    const hasLearningShell = !!lessonTitle && !!stepTitle && !!menuUnit;
    // Observed standalone Unit Test popup; its origin differs from the lesson.
    // The visible wrapper + heading establish identity, never the URL alone.
    const testWrapper = first('#toeicTestWrapper');
    const testHeading = testWrapper && [...testWrapper.querySelectorAll('h1')].filter(visible)
        .map(label).find(t => /\bUnit Test\s*-\s*Unit\s+\d+\b/i.test(t));
    const testNumber = testHeading?.match(/\bUnit Test\s*-\s*Unit\s+(\d+)\b/i)?.[1];
    const testQuestion = testNumber ? text.match(/\bQuestions?\s+(\d+)(?:\s*[-–]\s*(\d+))?\s+of\s+(\d+)/i) : null;
    const testPanels = testNumber ? matches('#appletDiv [id]').filter(el => /^q\d+$/.test(el.id)) : [];
    const unitTestPage = testNumber ? {
        unit: `Unit ${Number(testNumber)}`, heading: testHeading,
        welcome: /Welcome to the Unit Test/i.test(text),
        text: testWrapper.innerText.trim(),
        question: testQuestion ? testQuestion[1] : '',
        questionEnd: testQuestion ? Number(testQuestion[2] || testQuestion[1]) : null,
        questionTotal: testQuestion ? Number(testQuestion[3]) : null,
        answerPanels: testPanels.map(el => el.id),
        answers: testPanels.map(el => ({id: el.id, selected: [...el.querySelectorAll('input')]
            .filter(visible).map(input => ({type: input.type, checked: !!input.checked}))})),
        questionReady: !testQuestion || testPanels.some(el => el.id === `q${Number(testQuestion[1])}`),
    } : null;
    if (unitTestPage && !options.unitSelector) units = [unitTestPage.unit];
    const isTest = !!(unitTestPage?.question || (hasLearningShell && /test/i.test(stepTitle) && !resultText));
    const describeControl = el => ({id: el.id || '', label: label(el), tag: el.tagName.toLowerCase(),
        type: el.getAttribute('type') || ''});
    const enabled = el => !el.disabled && el.getAttribute('aria-disabled') !== 'true' &&
        !/(?:^|\s)\S*--disabled(?:\s|$)/.test(el.className?.baseVal ?? el.className ?? '');
    // Submit in the numbered navigation is available before the final question.
    // Its presence is never evidence that all questions have been answered.
    const lessonCounter = questionNumber.match(/^(\d+)\s*\/\s*(\d+)$/);
    const pagerItems = isTest ? matches('#learning__tasksNav_pager .learning__tasksNav_task').map(el => {
        const numberText = [...el.querySelectorAll('span')].filter(visible).map(label).find(t => /^\d+$/.test(t)) || label(el);
        const status = [el, ...el.querySelectorAll('[title],[aria-label]')].filter(visible)
            .map(item => (item.getAttribute('title') || '') + ' ' + (item.getAttribute('aria-label') || '')).join(' ');
        return {number: /^\d+$/.test(numberText) ? Number(numberText) : null,
            current: el.classList.contains('learning__tasksNav_task--current'),
            completed: el.classList.contains('learning__tasksNav_task--done'),
            // Absence of a done class alone is not proof of a missing Test answer.
            unanswered: /\bunanswered\b|\bnot (?:completed|answered|started)\b|\bincomplete\b/i.test(status)};
    }).filter(item => item.number !== null) : [];
    const navCaption = el => (el.innerText?.trim() || el.getAttribute('aria-label') ||
        el.getAttribute('title') || (el.matches('input[type="button"],input[type="submit"]') ? el.value : '') || '')
        .trim().replace(/\s+/g, ' ');
    const navKind = el => /^next(?: question)?$/i.test(navCaption(el)) ? 'next' :
        /^(submit|finish)(?: test)?$/i.test(navCaption(el)) || el.id === 'learning__tasksNav_s' ? 'submit' : 'unknown';
    const navSelector = el => {
        if (el.ownerDocument !== document || el.getRootNode() !== document) return null;
        if (el.id && document.querySelectorAll('[id=' + JSON.stringify(el.id) + ']').length === 1)
            return '[id=' + JSON.stringify(el.id) + ']';
        const parts = [];
        for (let node = el; node && node.parentElement; node = node.parentElement) {
            const siblings = [...node.parentElement.children].filter(other => other.tagName === node.tagName);
            parts.unshift(node.tagName.toLowerCase() + ':nth-of-type(' + (siblings.indexOf(node) + 1) + ')');
        }
        return 'html > ' + parts.join(' > ');
    };
    // Recognize actual labeled controls even when the lesson uses another ID.
    // Answer panels and dialogs are not Test navigation areas.
    const navNodes = isTest ? shown.filter(el => enabled(el) && onScreen(el) && (
        (siteHost && ['learning__nextItem', 'learning__nextItemLink', 'learning__tasksNav_s'].includes(el.id)) ||
        (el.matches('button,a,input[type="button"],input[type="submit"],[role="button"]') &&
            !el.closest('#rightDiv,#testAnswers,[role="dialog"],#colorbox') && navKind(el) !== 'unknown')
    )) : [];
    // A wrapper and its nested link describe one button, not two candidates.
    const navigationControls = navNodes.filter(el => !navNodes.some(other => other !== el &&
        el.contains(other) && navKind(el) === navKind(other))).map(el => {
        const r = el.getBoundingClientRect();
        const hit = el.ownerDocument.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return {...describeControl(el), label: navCaption(el), kind: navKind(el), selector: navSelector(el),
            region: el.closest('#learning__nextItem,#learning__nextItemLink') ? 'main' :
                el.closest('#learning__tasksNav_pager,#learning__tasksNav_s') ? 'picker' : 'other',
            reachable: !!hit && (hit === el || el.contains(hit))};
    });
    const testNavigation = isTest ? {
        current: unitTestPage ? Number(unitTestPage.question) || null : lessonCounter ? Number(lessonCounter[1]) : null,
        end: unitTestPage ? unitTestPage.questionEnd : lessonCounter ? Number(lessonCounter[1]) : null,
        total: unitTestPage ? unitTestPage.questionTotal : lessonCounter ? Number(lessonCounter[2]) : null,
        counterEvidence: unitTestPage ? [] : counterCandidates,
        controls: navigationControls, pager: pagerItems,
    } : null;
    // Inspect the rendered warning, including the same-origin Colorbox iframe.
    // Never turn the warning's OK/Submit button into a completion shortcut.
    const incompletePattern = /(?:haven['’]t|have not|not)\s+answered\s+all\s+(?:of\s+)?(?:the\s+)?(?:test\s+)?questions|\bunanswered\s+(?:test\s+)?questions/i;
    const dialogRoots = [...new Set([
        ...shown.filter(el => el.matches('[role="dialog"],#colorbox,#cboxLoadedContent')),
        ...shown.filter(el => el.id === 'btnOk' || el.id === 'btnCancel').map(el =>
            el.closest('[role="dialog"],#cboxLoadedContent,#colorbox') || el.ownerDocument.body),
    ])].filter(el => visible(el) && incompletePattern.test(el.innerText || ''))
        .sort((a, b) => (a.innerText || '').length - (b.innerText || '').length);
    const warningRoot = dialogRoots[0];
    const cancelControls = warningRoot ? [...warningRoot.querySelectorAll('button,a,input,[role="button"]')]
        .filter(el => visible(el) && enabled(el) && el.id !== 'btnOk' &&
            /^(cancel|no|stay(?: in this (?:step|test))?|(?:return|back) to (?:the )?test|continue (?:answering|test|the test))$/i.test(label(el))) : [];
    const incompleteSubmission = warningRoot ? {
        text: warningRoot.innerText.trim().slice(0, 1800),
        cancel: cancelControls.length === 1 ? describeControl(cancelControls[0]) : null,
    } : null;
    // Answer data is useful only when every option can be tied to a visible group.
    const answerRoot = right || testWrapper;
    const answerInputs = answerRoot ? [...answerRoot.querySelectorAll('input[type="radio"],input[type="checkbox"]')]
        .filter(visible) : [];
    const answerGroup = el => {
        const numbered = el.id.match(/^question-(\d+)_answer-/);
        if (numbered) return 'question-' + numbered[1];
        for (let node = el.parentElement; node && answerRoot.contains(node); node = node.parentElement)
            if (/^q\d+$/.test(node.id)) return node.id;
        return el.name || '';
    };
    const answerChoices = answerInputs.map(el => {
        const group = answerGroup(el);
        const labels = [...(el.labels || [])].filter(visible);
        const option = labels.length === 1 ? labels[0] :
            el.closest('.lessonMultipleAnswer,.prMCQ__answer');
        let context = option || el.parentElement;
        for (let parent = context?.parentElement; parent && answerRoot.contains(parent); parent = parent.parentElement) {
            const members = answerInputs.filter(input => parent.contains(input));
            if (members.some(input => answerGroup(input) !== group)) break;
            context = parent;
            if (parent === answerRoot) break;
        }
        return {id: el.id, group, type: el.type, text: option ? label(option) : '',
            checked: !!el.checked, disabled: !!el.disabled,
            context: (context?.innerText || '').trim().slice(0, 10000)};
    });
    const site = {
        learning: hasLearningShell, lesson: lessonTitle, step: stepTitle,
        unit: menuUnit?.label || carouselUnit?.label || '', lessons, unitTest,
        question: questionNumber, questionText: right ? right.innerText.trim() : '',
        dropdowns, dropZones, bankTiles, dragActivity, inputs, answerChoices, reminder: reminderText,
        testScore: resultText, unitTestPage, testNavigation, incompleteSubmission,
        transcript: {
            available: siteHost && !!first('#seeAll'),
            open: siteHost && !!first('#textContainer'),
            text: siteHost ? uiText('#textContainer') : '',
        },
        // A result is a lesson test result, not a unit completion signal.
        notificationDismiss: notification ? '.notificationsCenter_hideSlide[title="Hide message"]' : '',
        loading: !!first('#mediaLoadPanel'),
    };
    const conflict = /(?:user|account).{0,40}already logged|already logged (?:in|into)|another (?:active )?session/i.test(text);
    const error = /invalid (?:user|password|credentials)|incorrect (?:user|password)|access denied|session (?:expired|invalid)|server error/i.test(text);
    const login = passwords.length > 0 || /(?:^|[\/#])(?:login|signin|sign-in)(?:\.(?:aspx?|html?))?(?:[\/?#]|$)/i.test(location.pathname + location.hash);
    const brand = /toeic|edusoft|english discoveries/i.test(document.title + '\n' + text);
    const learning = !!unitTestPage || hasLearningShell || !!carouselUnit || /my courses|my learning|continue learning|log\s*out|sign\s*out|dashboard/i.test(text) ||
        (/unit\s+\d+/i.test(text) && shown.some(el => /^(BUTTON|A|INPUT)$/.test(el.tagName) &&
            /^(check(?: answer)?|next|continue|resume)$/i.test(label(el))));
    return {
        url: location.href, title: document.title, text, headings, units, activeUnits, currentUnitCards, site,
        ready_state: document.readyState, visible_elements: shown.length,
        control_counts: {username: users.length, password: passwords.length, password_total: allPasswords.length, submit: buttons.length},
        login, conflict, error, controls: {username: !!username, password: !!password, submit: !!submit},
        authenticated: /^https?:$/.test(location.protocol) && !login && !conflict && !error &&
            (options.authenticatedSelector ? matches(options.authenticatedSelector).length > 0 : !!unitTestPage || brand && learning),
        completion: matches(options.completionSelector).map(label),
        scroll: shown.filter(el => el.scrollTop || el.scrollLeft).map(el => [el.scrollTop, el.scrollLeft]),
        checked: shown.filter(el => el.checked || el.getAttribute('aria-selected') === 'true').map(el => el.id || label(el)),
        links: shown.filter(el => el.tagName === 'A' && el.href).map(el => ({url: el.href, label: label(el)}))
    };
}
