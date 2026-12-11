/* Blue Iris Viewer custom panel. Authentication stays in Home Assistant.
 * This file never reads an access token, a BI password, or a BI session.
 */

class BlueIrisViewerPanel extends HTMLElement {
  constructor() {
    super();
    this._hass = null;
    this._panel = null;
    this._userId = null;
    this._entryId = null;
    this._connected = false;
    this._generation = 0;
    this._request = null;
    this._renewTimer = null;
    this._iframeUrl = null;
    this._leaseExpiresAt = 0;
    this._lastRenewedAt = 0;

    const root = this.attachShadow({ mode: "open" });
    root.innerHTML = `
      <style>
        :host {
          display: flex;
          flex-direction: column;
          height: 100%;
          min-height: 0;
          box-sizing: border-box;
          color: var(--primary-text-color, #212121);
          background: var(--primary-background-color, #fafafa);
          font-family: var(--paper-font-body1_-_font-family, Roboto, sans-serif);
        }
        header {
          display: flex;
          align-items: center;
          gap: 12px;
          min-height: 56px;
          padding: 0 16px;
          flex-shrink: 0;
          border-bottom: 1px solid var(--divider-color, #ddd);
          background: var(--app-header-background-color, var(--primary-background-color, #fafafa));
          color: var(--app-header-text-color, var(--primary-text-color, #212121));
        }
        h1 { margin: 0; font-size: 20px; font-weight: 400; flex: 1; }
        button {
          font: inherit;
          cursor: pointer;
          color: inherit;
          border: 0;
          background: none;
          border-radius: 8px;
        }
        button:focus-visible { outline: 2px solid var(--primary-color, #03a9f4); outline-offset: 2px; }
        button:disabled { cursor: default; opacity: 0.45; }
        .icon { width: 40px; height: 40px; display: grid; place-items: center; }
        .icon:hover { background: rgba(127, 127, 127, 0.15); }
        svg { width: 24px; height: 24px; fill: currentColor; }
        main { position: relative; display: flex; flex: 1; min-height: 0; }
        iframe { display: block; flex: 1; width: 100%; height: 100%; min-height: 0; border: 0; }
        .status { margin: auto; padding: 32px 24px; max-width: 440px; text-align: center; }
        .status p { margin: 0 0 16px; line-height: 1.5; }
        .retry { padding: 10px 20px; color: var(--primary-color, #03a9f4); border: 1px solid currentColor; }
        [hidden] { display: none !important; }
      </style>
      <header>
        <button id="menu" class="icon" type="button" aria-label="Open sidebar" hidden>
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 6h18v2H3zm0 5h18v2H3zm0 5h18v2H3z"></path></svg>
        </button>
        <h1 id="title">Blue Iris Viewer</h1>
        <button id="reload" class="icon" type="button" aria-label="Reload viewer" title="Reload viewer">
          <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17.65 6.35A7.95 7.95 0 0 0 12 4a8 8 0 1 0 7.93 9h-2.02A6 6 0 1 1 12 6c1.66 0 3.14.69 4.22 1.78L13 11h8V3z"></path></svg>
        </button>
      </header>
      <main>
        <div id="status" class="status" role="status" aria-live="polite">
          <p id="message">Connecting to Home Assistant…</p>
          <button id="retry" class="retry" type="button" hidden>Try again</button>
        </div>
        <iframe sandbox="allow-scripts" id="viewer" title="Blue Iris camera viewer" allow="autoplay; fullscreen" allowfullscreen referrerpolicy="no-referrer" hidden></iframe>
      </main>
    `;
    this._title = root.querySelector("#title");
    this._menu = root.querySelector("#menu");
    this._reload = root.querySelector("#reload");
    this._status = root.querySelector("#status");
    this._message = root.querySelector("#message");
    this._retry = root.querySelector("#retry");
    this._iframe = root.querySelector("#viewer");

    this._menu.addEventListener("click", () => {
      this.dispatchEvent(new CustomEvent("hass-toggle-menu", { bubbles: true, composed: true }));
    });
    this._reload.addEventListener("click", () => this._restart());
    this._retry.addEventListener("click", () => this._restart());
    this._onVisibilityChange = () => {
      if (!document.hidden && this._connected) {
        if (Date.now() >= this._leaseExpiresAt) this._clearFrame();
        if (Date.now() - this._lastRenewedAt >= 60000) this._bootstrap();
      }
    };
  }

  set hass(value) {
    const wasOffline = this._hass?.connected === false;
    const nextUserId = value?.user?.id ?? null;
    const userChanged = nextUserId !== this._userId;
    this._hass = value;
    this._userId = nextUserId;
    const isOffline = value?.connected === false;
    if (userChanged || (!wasOffline && isOffline)) {
      this._stop();
      this._showStatus(isOffline ? "Waiting for Home Assistant to reconnect…" : "Connecting to Blue Iris…");
    }
    if (userChanged || (wasOffline && !isOffline)) {
      this._bootstrap();
    }
  }

  set panel(value) {
    const nextEntryId = value?.config?.entry_id ?? null;
    const changed = nextEntryId !== this._entryId;
    this._panel = value;
    this._entryId = nextEntryId;
    const title = value?.config?.title || value?.title || "Blue Iris Viewer";
    this._title.textContent = typeof title === "string" ? title : "Blue Iris Viewer";
    if (changed) {
      this._stop();
      this._bootstrap();
    }
  }

  set narrow(value) {
    this._menu.hidden = !value;
  }

  connectedCallback() {
    this._connected = true;
    document.addEventListener("visibilitychange", this._onVisibilityChange);
    this._bootstrap();
  }

  disconnectedCallback() {
    this._connected = false;
    document.removeEventListener("visibilitychange", this._onVisibilityChange);
    this._stop();
  }

  _clearFrame() {
    this._iframe.hidden = true;
    if (this._iframeUrl) this._iframe.src = "about:blank";
    this._iframeUrl = null;
    this._leaseExpiresAt = 0;
  }

  _stop() {
    this._generation += 1;
    if (this._renewTimer !== null) clearTimeout(this._renewTimer);
    this._renewTimer = null;
    this._request?.abort();
    this._request = null;
    this._clearFrame();
    this._reload.disabled = false;
  }

  _restart() {
    this._stop();
    this._bootstrap();
  }

  _showStatus(message, retry = false) {
    this._status.hidden = false;
    this._message.textContent = message;
    this._retry.hidden = !retry;
  }

  _scheduleRenewal(delay = 60000) {
    if (this._renewTimer !== null) clearTimeout(this._renewTimer);
    if (!this._connected) return;
    this._renewTimer = setTimeout(() => {
      this._renewTimer = null;
      this._bootstrap();
    }, delay);
  }

  _validateFrameUrl(value, entryId) {
    // The backend returns a clean local route. Reject credentials, signed URLs
    // and redirects to another origin even if a malformed response supplies one.
    if (typeof value !== "string" || !value.startsWith("/") || value.startsWith("//")) return null;
    const url = new URL(value, window.location.origin);
    const prefix = `/api/blueiris_viewer/${encodeURIComponent(entryId)}/proxy/`;
    if (!/^[0-9a-f]{64}\//.test(url.pathname.slice(prefix.length))) return null;
    if (url.origin !== window.location.origin || !url.pathname.startsWith(prefix) || url.username || url.password || url.hash) return null;
    const forbidden = new Set(["authsig", "access_token", "refresh_token", "token", "session", "user", "username", "pw", "password", "authorization"]);
    if ([...url.searchParams.keys()].some((key) => forbidden.has(key.toLowerCase()))) return null;
    return url.pathname + url.search;
  }

  async _bootstrap() {
    if (!this._connected || this._request || !this._hass || !this._userId || this._hass.connected === false) return;
    const entryId = this._entryId;
    if (typeof entryId !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(entryId)) {
      this._showStatus("Viewer configuration is unavailable.");
      return;
    }
    if (typeof this._hass.fetchWithAuth !== "function") {
      this._showStatus("This Home Assistant frontend does not support the viewer. Refresh Home Assistant after updating it.", true);
      return;
    }
    if (this._renewTimer !== null) clearTimeout(this._renewTimer);
    this._renewTimer = null;
    const generation = this._generation;
    const controller = new AbortController();
    this._request = controller;
    this._reload.disabled = true;
    if (!this._iframeUrl) this._showStatus("Connecting to Blue Iris…");
    let retryAutomatically = true;

    try {
      const response = await this._hass.fetchWithAuth(
        `/api/blueiris_viewer/${encodeURIComponent(entryId)}/session`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: "{}",
          cache: "no-store",
          signal: controller.signal,
        }
      );
      if (generation !== this._generation || !this._connected) return;
      if (!response.ok) {
        retryAutomatically = response.status !== 401 && response.status !== 403;
        this._clearFrame();
        const message = response.status === 403
          ? "This Home Assistant account does not have access to this viewer."
          : response.status === 401
            ? "Sign in to Home Assistant again to open this viewer."
            : "Blue Iris is temporarily unavailable. Try again shortly.";
        this._showStatus(message, true);
        return;
      }
      const result = await response.json();
      if (generation !== this._generation || !this._connected) return;
      const frameUrl = this._validateFrameUrl(result?.iframe_url, entryId);
      const expiresIn = Number(result?.expires_in);
      if (!frameUrl || !Number.isFinite(expiresIn) || expiresIn <= 0) {
        retryAutomatically = false;
        this._clearFrame();
        this._showStatus("Home Assistant returned an invalid viewer session. Check the integration configuration.", true);
        return;
      }
      // Renewal extends the frame capability without reloading or seeking video.
      if (frameUrl !== this._iframeUrl) {
        this._iframe.src = frameUrl;
        this._iframeUrl = frameUrl;
      }
      this._lastRenewedAt = Date.now();
      this._leaseExpiresAt = this._lastRenewedAt + expiresIn * 1000;
      this._iframe.hidden = false;
      this._status.hidden = true;
      this._scheduleRenewal(Math.min(60000, Math.max(1000, expiresIn * 1000 / 3)));
    } catch (error) {
      if (generation !== this._generation || !this._connected || controller.signal.aborted) return;
      this._clearFrame();
      // Avoid echoing fetch errors or backend response bodies into the page.
      this._showStatus("Unable to connect to the viewer. Check your connection and try again.", true);
    } finally {
      if (generation === this._generation && this._request === controller) {
        this._request = null;
        this._reload.disabled = false;
        if (retryAutomatically && this._renewTimer === null) this._scheduleRenewal();
      }
    }
  }
}

if (!customElements.get("blueiris-viewer-panel")) {
  customElements.define("blueiris-viewer-panel", BlueIrisViewerPanel);
}
