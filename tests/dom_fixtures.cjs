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
        console.log(`${passed} DOM fixture tests passed`);
    } finally {
        await browser.close();
    }
})().catch(error => { console.error(error); process.exitCode=1; });
