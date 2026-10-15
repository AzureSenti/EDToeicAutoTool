// Local synthetic WAV and HTML only; no account, internet or model calls.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const http = require('node:http');
const {chromium} = require('playwright');
const script = fs.readFileSync(path.join(__dirname, '..', 'audio_dom.js'), 'utf8');
const wav = Buffer.alloc(44 + 8000);
wav.write('RIFF', 0); wav.writeUInt32LE(wav.length - 8, 4); wav.write('WAVEfmt ', 8);
wav.writeUInt32LE(16, 16); wav.writeUInt16LE(1, 20); wav.writeUInt16LE(1, 22);
wav.writeUInt32LE(16000, 24); wav.writeUInt32LE(32000, 28);
wav.writeUInt16LE(2, 32); wav.writeUInt16LE(16, 34);
wav.write('data', 36); wav.writeUInt32LE(8000, 40);
for (let i = 0; i < 4000; i++) wav.writeInt16LE(Math.round(1000 * Math.sin(i * 0.17)), 44 + 2 * i);

(async () => {
    const server = http.createServer((req, res) => {
        if (req.url === '/clip.wav') {
            res.writeHead(200, {'Content-Type': 'audio/wav', 'Content-Length': wav.length}); res.end(wav);
        } else { res.writeHead(200, {'Content-Type': 'text/html'}); res.end('<body><button>Play</button></body>'); }
    });
    await new Promise(resolve => server.listen(0, '127.0.0.1', resolve));
    const origin = `http://127.0.0.1:${server.address().port}`;
    let browser;
    try {
        browser = await chromium.launch({headless: true,
            executablePath: process.env.TOEIC_TEST_CHROME || 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'});
        const page = await browser.newPage();
        await page.goto(origin);
        const call = (mode, options={}) => page.evaluate(`(${script})(${JSON.stringify(mode)},${JSON.stringify(options)})`);
        await page.setContent('<button>Play</button><audio src="/clip.wav" preload="metadata"></audio>' +
            '<div style="display:none"><audio src="/old.wav"></audio></div>' +
            '<video style="display:none" src="/hidden.mp4"></video>');
        const items = await call('list');
        assert.equal(items.length, 1);
        assert.equal(items[0].url, origin + '/clip.wav');
        const data = await call('fetch', {number: 1, expectedURL: items[0].url, maxBytes: 12000});
        assert.deepEqual(Buffer.from(data.data, 'base64'), wav);
        assert.equal(await page.locator('audio').first().evaluate(el => el.paused), true);
        console.log('PASS reads full WAV without Play; ignores old hidden lesson media');

        const changed = await call('fetch', {number: 1, expectedURL: origin + '/other.wav', maxBytes: 12000});
        assert.equal(changed.error, 'media_changed');
        const large = await call('fetch', {number: 1, expectedURL: items[0].url, maxBytes: 10});
        assert.equal(large.error, 'media_too_large');
        console.log('PASS changed source and oversize media rejected');

        await page.locator('audio').first().evaluate(async el => {
            const blob = await (await fetch(el.src)).blob();
            el.src = URL.createObjectURL(blob);
            await new Promise(resolve => el.addEventListener('loadedmetadata', resolve, {once:true}));
        });
        const blobs = await call('list');
        const blobData = await call('fetch', {number: 1, expectedURL: blobs[0].url, maxBytes: 12000});
        assert.deepEqual(Buffer.from(blobData.data, 'base64'), wav);
        console.log('PASS ordinary Blob audio supported');

        const cdp = await page.context().newCDPSession(page);
        const {frameTree} = await cdp.send('Page.getFrameTree');
        const {resource} = await cdp.send('Network.loadNetworkResource', {
            frameId: frameTree.frame.id, url: origin + '/clip.wav',
            options: {disableCache:false, includeCredentials:false}});
        assert.equal(resource.success, true);
        let bytes = Buffer.alloc(0);
        try {
            while (true) {
                const part = await cdp.send('IO.read', {handle:resource.stream, size:1024});
                bytes = Buffer.concat([bytes, Buffer.from(part.data, part.base64Encoded ? 'base64' : 'utf8')]);
                if (part.eof) break;
            }
        } finally { await cdp.send('IO.close', {handle:resource.stream}); }
        assert.deepEqual(bytes, wav);
        console.log('PASS installed Chrome CDP anonymous media stream produces complete bytes');
    } finally {
        if (browser) await browser.close();
        server.closeAllConnections();
        await new Promise(resolve => server.close(resolve));
    }
})().catch(error => {console.error(error); process.exitCode = 1;});
