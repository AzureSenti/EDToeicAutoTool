async function(mode, options) {
    // Only actual media elements in the current document and visible frames.
    // No application state, network history, cookies, or answer keys.
    const media = [], seen = new Set();
    const visible = el => !!el.getClientRects().length &&
        el.ownerDocument.defaultView.getComputedStyle(el).visibility !== 'hidden';
    function visit(root) {
        if (!root || seen.has(root)) return;
        seen.add(root);
        for (const el of root.querySelectorAll('*')) {
            if (el.shadowRoot && visible(el)) visit(el.shadowRoot);
            if (el.tagName === 'IFRAME' && visible(el)) {
                try { visit(el.contentDocument); } catch (_) {}
            }
            if (!el.matches('audio,video') || !el.isConnected) continue;
            // Audio tags often have no rendered box; exclude hidden enclosing
            // lesson panels while allowing a hidden audio tag used by a player.
            if (el.tagName === 'VIDEO' && !visible(el)) continue;
            if (el.parentElement && !visible(el.parentElement)) continue;
            const url = el.currentSrc || el.src || el.querySelector('source[src]')?.src;
            if (url) media.push({el, url});
        }
    }
    visit(document);
    const entries = media.map(({el, url}, i) => ({
        number: i + 1, url, kind: el.tagName.toLowerCase(),
        label: (el.getAttribute('aria-label') || el.getAttribute('title') || el.tagName).slice(0, 160),
        duration: Number.isFinite(el.duration) ? el.duration : null,
        playing: !el.paused && !el.ended, ready: el.readyState >= 2,
    }));
    if (mode === 'list') return entries;
    const item = media[options.number - 1];
    if (!item || item.url !== options.expectedURL) return {error: 'media_changed'};
    if (mode !== 'fetch') return {error: 'unsupported_operation'};
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 15000);
    let reader;
    try {
        const response = await item.el.ownerDocument.defaultView.fetch(item.url, {
            signal: controller.signal, credentials: 'same-origin', redirect: 'error',
        });
        if (response.status !== 200 || !response.body) return {error: 'media_unavailable'};
        if (Number(response.headers.get('content-length')) > options.maxBytes) return {error: 'media_too_large'};
        reader = response.body.getReader();
        const parts = []; let length = 0;
        while (true) {
            const {value, done} = await reader.read();
            if (done) break;
            length += value.byteLength;
            if (length > options.maxBytes) return {error: 'media_too_large'};
            parts.push(value);
        }
        if (item.url !== (item.el.currentSrc || item.el.src || item.el.querySelector('source[src]')?.src))
            return {error: 'media_changed'};
        const bytes = new Uint8Array(length); let offset = 0;
        for (const part of parts) { bytes.set(part, offset); offset += part.length; }
        let binary = '';
        for (let start = 0; start < bytes.length; start += 16384)
            binary += String.fromCharCode(...bytes.subarray(start, start + 16384));
        return {data: btoa(binary), mime: response.headers.get('content-type') || ''};
    } catch (_) { return {error: 'media_fetch_failed'}; }
    finally { clearTimeout(timer); if (reader) await reader.cancel().catch(() => {}); }
}
