// Offline Chromium fixture tests: all HTTPS requests are fulfilled locally; no account or model calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');
const domFunction = fs.readFileSync(path.join(__dirname, '..', 'browser_dom.js'), 'utf8');
const options = {origins: ['https://toeic.test'], unitSelector: '', completionSelector: '', authenticatedSelector: ''};

(async () => {
    const browser = await chromium.launch({headless: true,
        executablePath: process.env.TOEIC_TEST_CHROME || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'});
    let passed = 0;
    try {
        const context = await browser.newContext();
        await context.route('**/*', route => route.fulfill({contentType: 'text/html', body: '<title>TOEIC</title><body></body>'}));
        const page = await context.newPage();
        const cdp = await context.newCDPSession(page);
        await cdp.send('Browser.setPermission', {permission: {name: 'microphone'}, setting: 'denied'});
        async function probe(mode = 'inspect', extra = {}) {
            return page.evaluate(`(${domFunction})(${JSON.stringify(mode)}, ${JSON.stringify({...options, ...extra})}, {username:'fixture-user',password:'fixture-password'})`);
        }
        async function test(name, body) { await body(); passed++; console.log('PASS ' + name); }
        async function set(html, origin='https://toeic.test/login') {
            await page.goto(origin);
            await page.setContent('<title>TOEIC</title>' + html);
        }
        const form = '<h1>Member Login</h1><form onsubmit="event.preventDefault(); window.submits=(window.submits||0)+1"><input name="userName"><input type="password"><button type="submit">Login</button></form>';
        await test('login.aspx recognized before fields have loaded', async () => {
            await set('', 'https://toeic.test/login.aspx?dist=1');
            const state = await probe();
            assert.equal(state.login, true);
            assert.deepEqual(state.controls, {username:false,password:false,submit:false});
            await set('', 'https://toeic.test/login-history');
            assert.equal((await probe()).login, false);
        });
        await test('real TOEIC password is selected instead of autocomplete decoy', async () => {
            await set('<h1>Member Login</h1><form onsubmit="event.preventDefault(); window.submits=(window.submits||0)+1">' +
                '<input type="password" name="aganistAutoComplete">' +
                '<input id="siteLogin__username" name="userName">' +
                '<input id="siteLogin__password" name="password" type="password">' +
                '<input id="submit1" type="submit" value="Login"></form>', 'https://toeic.test/login.aspx');
            const state = await probe();
            assert.equal(state.login, true);
            assert.deepEqual(state.controls, {username:true,password:true,submit:true});
            assert.equal(state.control_counts.password_total, 2);
            assert.equal(state.control_counts.password, 1);
            assert.equal((await probe('submit')).submitted, true);
            assert.equal(await page.locator('#siteLogin__password').inputValue(), 'fixture-password');
            assert.equal(await page.locator('[name=aganistAutoComplete]').inputValue(), '');
            assert.equal(await page.evaluate('window.submits'), 1);
        });
        await test('atomic native login submits once', async () => {
            await set(form);
            assert.equal((await probe()).login, true);
            assert.equal((await probe('submit')).submitted, true);
            assert.equal(await page.evaluate('window.submits'), 1);
            assert.equal(await page.locator('[type=password]').inputValue(), 'fixture-password');
            const snapshot = JSON.stringify(await probe());
            assert.equal(snapshot.includes('fixture-password'), false);
            assert.equal(snapshot.includes('fixture-user'), false);
            await probe('clear');
            assert.equal(await page.locator('[type=password]').inputValue(), '');
        });
        await test('shadow DOM login controls', async () => {
            await set('<h1>Member Login</h1><div id="user"></div><div id="password"></div><div id="button"></div>');
            await page.evaluate(() => {
                document.querySelector('#user').attachShadow({mode:'open'}).innerHTML='<input name="userName">';
                document.querySelector('#password').attachShadow({mode:'open'}).innerHTML='<input type="password">';
                document.querySelector('#button').attachShadow({mode:'open'}).innerHTML='<button>Login</button>';
            });
            assert.deepEqual((await probe()).controls, {username:true,password:true,submit:true});
            assert.equal((await probe('submit')).submitted, true);
        });
        await test('untrusted origin and untrusted form action are refused', async () => {
            await set(form, 'https://phishing.test/login');
            assert.equal((await probe('submit')).submitted, false);
            assert.equal(await page.locator('[type=password]').inputValue(), '');
            await set(form.replace('<form ', '<form action="https://phishing.test/collect" '));
            assert.equal((await probe('submit')).submitted, false);
            assert.equal(await page.locator('[type=password]').inputValue(), '');
        });
        await test('ambiguous controls fail closed', async () => {
            await set(form + '<input type="password">');
            assert.equal((await probe('submit')).submitted, false);
        });
        await test('dashboard requires positive evidence; unrelated TOEIC article rejected', async () => {
            await set('<h1>My Courses</h1><button>Continue learning</button>', 'https://toeic.test/app');
            assert.equal((await probe()).authenticated, true);
            await set('<h1>Unit 1</h1><p>A TOEIC article</p>', 'https://toeic.test/article');
            assert.equal((await probe()).authenticated, false);
        });
        await test('session warning and invalid login rejected', async () => {
            await set('<h1>Dashboard</h1>This user is already logged into the system');
            assert.equal((await probe()).conflict, true);
            assert.equal((await probe()).authenticated, false);
            await set(form + 'Invalid password');
            assert.equal((await probe()).error, true);
        });
        await test('SPA hash login and current unit/completion selectors', async () => {
            await set('<h1>Member Login</h1>', 'https://toeic.test/app#/login');
            assert.equal((await probe()).login, true);
            await set('<h1>Unit 7: Meetings</h1><button>CHECK</button><div id="done">Unit complete</div>', 'https://toeic.test/app#/lesson');
            const result = await probe('inspect', {completionSelector:'#done'});
            assert.equal(result.authenticated, true);
            assert.deepEqual(result.units, ['Unit 7: Meetings']);
            assert.deepEqual(result.completion, ['Unit complete']);
        });
        await test('clear does not touch exercise answer input', async () => {
            await set('<h1>Unit 7</h1><input value="answer"><button>CHECK</button>', 'https://toeic.test/app');
            await probe('clear');
            assert.equal(await page.locator('input').inputValue(), 'answer');
        });
        await test('split unit number/title on a custom dashboard card', async () => {
            await set('<div class="dashboard"><div class="home__details">' +
                '<span>Unit <b>4</b></span><div class="home__detailsTitle">Dining Out</div>' +
                '<div><button>Continue</button></div></div>' +
                '<div><h2>Unit 5</h2><h3>Travel</h3><button>Start</button></div></div>', 'https://toeic.test/app#/home');
            const state = await probe();
            assert.deepEqual(state.currentUnitCards, [{number:'4',title:'Dining Out',label:'Unit 4: Dining Out',source:'continue-card'}]);
            assert.deepEqual(state.activeUnits, ['Unit 4: Dining Out']);
            assert.deepEqual(state.units, []);
        });
        await test('two resumable cards remain two candidates', async () => {
            await set('<div><section><p>Unit 4</p><h2>Dining Out</h2><button>Continue</button></section>' +
                '<section><p>Unit 5</p><h2>Travel</h2><button>Resume</button></section></div>', 'https://toeic.test/app#/home');
            assert.deepEqual((await probe()).activeUnits, ['Unit 4: Dining Out', 'Unit 5: Travel']);
        });
        await test('unrelated heading cannot supply the title of a resumable card', async () => {
            await set('<h1>Dining Out</h1><div><p>Unit 4</p><button>Continue</button></div>', 'https://toeic.test/app#/home');
            assert.deepEqual((await probe()).currentUnitCards, []);
        });
        await test('hidden cards are not resume candidates', async () => {
            await set('<div style="display:none"><p>Unit 5</p><h2>Travel</h2><button>Continue</button></div>' +
                '<div><p>Unit 4</p><h2>Dining Out</h2><button>Continue</button></div>', 'https://toeic.test/app#/home');
            assert.deepEqual((await probe()).activeUnits, ['Unit 4: Dining Out']);
        });
        await test('standalone test with title Test is authenticated by visible wrapper and unit', async () => {
            await set('<title>Test</title><div id="toeicTestWrapper"><h1>Module 2: Intermediate Unit Test - Unit 4</h1>' +
                '<h2>Welcome to the Unit Test</h2><div class="StartBT"><a href="#anchor">Start</a></div></div>',
                'https://ets.toeicolpc.com/Runtime/Test.aspx');
            await page.evaluate(() => {document.title='Test';});
            const state = await probe();
            assert.equal(state.authenticated, true);
            assert.deepEqual(state.units, ['Unit 4']);
            assert.equal(state.site.unitTestPage.welcome, true);
            assert.deepEqual(state.completion, []);
            assert.equal(state.site.unitTest.status, 'unknown');
        });
        await test('test URL or generic heading alone does not prove test readiness', async () => {
            await set('<h1>Unit Test - Unit 4</h1>', 'https://ets.toeicolpc.com/Runtime/Test.aspx');
            assert.equal((await probe()).site.unitTestPage, null);
            assert.equal((await probe()).authenticated, false);
            await set('<div id="toeicTestWrapper" style="display:none"><h1>Unit Test - Unit 4</h1></div>',
                'https://ets.toeicolpc.com/Runtime/Test.aspx');
            assert.equal((await probe()).site.unitTestPage, null);
        });
        await test('test header cannot advance while its previous answer panel remains', async () => {
            const header = '<div id="toeicTestWrapper"><h1>Unit Test - Unit 4</h1>' +
                '<p>Listening Part 3 Question 7 - 9 of 30</p>';
            await set(header + '<div id="appletDiv"><div id="q6"><input type="radio"></div></div></div>',
                'https://ets.toeicolpc.com/Runtime/Test.aspx');
            assert.equal((await probe()).site.unitTestPage.questionReady, false);
            await page.locator('#q6').evaluate(el => {el.id='q7';});
            assert.equal((await probe()).site.unitTestPage.questionReady, true);
            await page.locator('input').check();
            assert.equal((await probe()).site.unitTestPage.answers[0].selected[0].checked, true);
        });
        await test('See Text transcript is recognized independently of See Answer', async () => {
            await set('<ul><li id="seeAll"><span style="display:none">See Text</span></li>' +
                '<li id="SeeAnswer">See Answer</li></ul><div id="textContainer" style="display:none">Visible lesson source</div>',
                'https://edtoeic.engdis.com/Runtime/learningArea.html');
            const state = await probe();
            assert.equal(state.site.transcript.available, true);
            assert.equal(state.site.transcript.open, false);
            assert.equal(state.site.transcript.text, '');
            await page.locator('#textContainer').evaluate(el => {el.style.display='block';});
            assert.equal((await probe()).site.transcript.text, 'Visible lesson source');
        });
        await test('saved Unit Test result is recognized in lesson menu without opening answer review', async () => {
            await set('<div id="learning__dropDownListW_lessons"><h2>Unit 5: Technology</h2>' +
                '<div class="learning__dropDownList_unitTest">Unit Test <a>View Results</a><a>Take again</a></div></div>',
                'https://edtoeic.engdis.com/Runtime/learningArea.html');
            assert.equal((await probe()).site.unitTest.status, 'completed');
        });
        const testShell = counter => '<div id="learning__dropDownListW_lessons"><h2>Unit 5: Technology</h2></div>' +
            '<div id="learning__dropDownListTitleW_lessons">Lesson 4: Preparing for Part 5</div>' +
            '<div id="learning__dropDownListTitleW_steps">Step 3: Test</div>' +
            '<div id="rightDiv">Delivery time <span>3 / 5</span><input value="orders"></div>' +
            '<nav class="learning__tasksNav">' + counter + '<a id="learning__nextItem">Next</a>' +
            '<a id="learning__tasksNav_s">Submit</a></nav>';
        const lessonURL = 'https://edtoeic.engdis.com/Runtime/learningArea.html';
        await test('split rendered counter is read; question fractions and hidden counters are excluded', async () => {
            await set(testShell('<div><span>1</span><span> / </span><span>5</span></div>' +
                '<div style="display:none">5 / 5</div>'), lessonURL);
            const site = (await probe()).site;
            assert.equal(site.question, '1/5');
            assert.equal(site.testNavigation.current, 1);
            assert.equal(site.testNavigation.total, 5);
            assert.ok(site.testNavigation.counterEvidence.some(item => item.text === '1 / 5'));
            assert.deepEqual(site.testNavigation.controls.map(item => item.kind), ['next', 'submit']);
        });
        await test('nested duplicate counter wrappers do not create ambiguity', async () => {
            await set(testShell('<div><div><span>2</span> / <span>5</span></div></div>'), lessonURL);
            assert.equal((await probe()).site.question, '2/5');
        });
        await test('conflicting rendered counters fail closed', async () => {
            await set(testShell('<div>1 / 5</div><div>5 / 5</div>'), lessonURL);
            const site = (await probe()).site;
            assert.equal(site.question, '');
            assert.equal(site.testNavigation.total, null);
            assert.equal(site.testNavigation.counterEvidence.length, 2);
        });
        await test('missing counter never inferred from question fraction or early Submit', async () => {
            await set(testShell(''), lessonURL);
            const nav = (await probe()).site.testNavigation;
            assert.equal(nav.current, null);
            assert.equal(nav.total, null);
            assert.ok(nav.controls.some(item => item.kind === 'submit'));
        });
        await test('unfamiliar Submit button has an actionable selector', async () => {
            await set(testShell('<div>5 / 5</div>').replace('<a id="learning__tasksNav_s">Submit</a>',
                '<button onclick="window.submitted=(window.submitted||0)+1">Submit</button>'), lessonURL);
            const controls = (await probe()).site.testNavigation.controls.filter(c => c.kind === 'submit');
            assert.equal(controls.length, 1);
            assert.equal(controls[0].reachable, true);
            await page.locator(controls[0].selector).click();
            assert.equal(await page.evaluate(() => window.submitted), 1);
        });
        await test('nested navigation wrapper yields only the inner button', async () => {
            await set(testShell('<div>5 / 5</div>').replace('<a id="learning__nextItem">Next</a>',
                '<div id="learning__nextItem"><a id="learning__nextItemLink">Submit</a></div>')
                .replace('<a id="learning__tasksNav_s">Submit</a>', ''), lessonURL);
            const controls = (await probe()).site.testNavigation.controls;
            assert.equal(controls.length, 1);
            assert.equal(controls[0].id, 'learning__nextItemLink');
            assert.equal(controls[0].kind, 'submit');
        });
        await test('hidden and answer-area Submit buttons are excluded', async () => {
            await set(testShell('<div>5 / 5</div>') + '<button style="display:none">Submit</button>', lessonURL);
            await page.locator('#rightDiv').evaluate(el => el.insertAdjacentHTML('beforeend', '<button>Submit</button>'));
            assert.equal((await probe()).site.testNavigation.controls.filter(c => c.kind === 'submit').length, 1);
        });
        await test('overlay-covered navigation is reported unreachable', async () => {
            await set(testShell('<div>5 / 5</div>') +
                '<div style="position:fixed;inset:0;z-index:999;background:white">Question picker</div>', lessonURL);
            assert.ok((await probe()).site.testNavigation.controls.every(c => c.reachable === false));
        });
        await test('legacy cloze exposes anonymous blanks and word bank; clicks do not fill them', async () => {
            await set(testShell('<div>3 / 4</div>'), lessonURL);
            await page.locator('#rightDiv').evaluate(el => {el.innerHTML =
                '<div class="TextDiv">I <span class="TTpanswerDiv droptarget">&nbsp; &nbsp;</span> if I ' +
                '<span class="TTpanswerDiv droptarget">&nbsp; &nbsp;</span> late tonight.</div>' +
                '<div class="wordsBankWrapper"><div id="TTpTablePlaceHolder"><div class="draggableContainer">' +
                '<div class="draggable wordBankTile">would go</div></div><div class="draggableContainer">' +
                '<div class="draggable wordBankTile">weren\'t working</div></div></div></div>';});
            const state = (await probe()).site;
            assert.deepEqual(state.dropZones.map(z => z.id), ['dropzone:1', 'dropzone:2']);
            assert.ok(state.dropZones.every(z => !z.filled && !z.text));
            assert.equal(state.bankTiles.length, 2);
            await page.locator('.wordBankTile').first().click();
            assert.equal((await probe()).site.dragActivity.filledTargets, 0);
            // Reproduce both DOM representations produced by legacy drag UIs.
            await page.locator('.droptarget').first().evaluate(el => {el.textContent = 'would go';});
            await page.locator('.droptarget').last().evaluate(el => {el.append(document.querySelectorAll('.wordBankTile')[1]);});
            const filled = (await probe()).site;
            assert.equal(filled.dragActivity.filledTargets, 2);
            assert.deepEqual(filled.dropZones.map(z => z.text), ['would go', "weren't working"]);
            assert.equal(filled.bankTiles.length, 1);
        });
        await test('legacy placed tile belongs to its rendered blank while DOM stays under bank', async () => {
            await set(testShell('<div>3 / 4</div>'), lessonURL);
            await page.locator('#rightDiv').evaluate(el => {el.innerHTML =
                '<span class="TTpanswerDiv droptarget" style="position:fixed;left:100px;top:100px;width:140px;height:24px"></span>' +
                '<span class="TTpanswerDiv droptarget" style="position:fixed;left:300px;top:100px;width:140px;height:24px"></span>' +
                '<div class="wordsBankWrapper"><div class="draggableContainer">' +
                '<div class="draggable wordBankTilePlaced" style="position:fixed;left:100px;top:100px;width:90px;height:28px">would go</div>' +
                '</div><div class="wordBankTile">can go</div></div>';});
            const state = (await probe()).site;
            assert.deepEqual(state.dropZones.map(z => z.text), ['would go', '']);
            assert.equal(state.bankTiles.length, 1);
            // A misplaced tile is not evidence that any blank is answered.
            await page.locator('.wordBankTilePlaced').evaluate(el => {el.style.top = '300px';});
            assert.equal((await probe()).site.dragActivity.filledTargets, 0);
        });
        await test('live radio selections include all question groups with per-option names', async () => {
            await set(testShell('<div>5 / 5</div>'), lessonURL);
            await page.locator('#rightDiv').evaluate(el => { el.innerHTML = [1,2,3,4].map(q =>
                [1,2,3].map(a => `<input type="radio" id="question-${q}_answer-${a}" name="question-${q}_answer-${a}">`).join('')).join(''); });
            await page.locator('#question-1_answer-2').check();
            const inputs = (await probe()).site.inputs;
            assert.equal(inputs.length, 12);
            assert.deepEqual(inputs.filter(item => item.checked).map(item => item.id), ['question-1_answer-2']);
            assert.equal(await page.locator('#question-1_answer-2').getAttribute('checked'), null);
            await page.locator('#question-2_answer-3').check();
            assert.equal((await probe()).site.inputs.filter(item => item.checked).length, 2);
        });
        await test('answer-data identities use full visible option groups without clicking or resetting answers', async () => {
            await set(testShell('<div>1 / 3</div>'), lessonURL);
            await page.locator('#rightDiv').evaluate(el => {el.innerHTML = [1,2].map(q =>
                `<section><h3>${q === 1 ? 'Where is the meeting?' : 'Who attends the meeting?'}</h3>` +
                ['Office','Restaurant','Park'].map((text, i) => `<input type="radio" id="question-${q}_answer-${i}" name="question-${q}_answer-${i}"><label for="question-${q}_answer-${i}">${text}</label>`).join('') + '</section>').join('') +
                '<button id="SeeAnswer" onclick="window.reveals=(window.reveals||0)+1">Show Answer</button>';});
            await page.locator('#question-1_answer-1').check();
            const state = (await probe()).site;
            assert.equal(state.answerChoices.length, 6);
            assert.deepEqual(state.answerChoices.slice(0,3).map(c => c.group), ['question-1','question-1','question-1']);
            assert.deepEqual(state.answerChoices.slice(0,3).map(c => c.text), ['Office','Restaurant','Park']);
            assert.ok(state.answerChoices[0].context.includes('Where is the meeting?'));
            assert.ok(!state.answerChoices[0].context.includes('Who attends'));
            assert.equal(state.answerChoices[1].checked, true);
            assert.equal(await page.locator('#question-1_answer-1').isChecked(), true);
            assert.equal(await page.evaluate('window.reveals || 0'), 0);
        });
        console.log(`${passed} DOM fixture tests passed`);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode=1; });
