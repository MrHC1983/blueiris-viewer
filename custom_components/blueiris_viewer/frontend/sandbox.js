/* UI3 preferences and its compatibility cookie live only in this frame.
 * Native storage/cookies remain inaccessible to the opaque document. No HA
 * tokens, cookies or parent messages are bridged into it.
 */
(() => {
  const storage = () => {
    const values = new Map();
    const methods = {
      getItem: (key) => values.get(String(key)) ?? null,
      setItem: (key, value) => { values.set(String(key), String(value)); },
      removeItem: (key) => { values.delete(String(key)); },
      clear: () => values.clear(),
      key: (index) => [...values.keys()][index] ?? null,
    };
    return new Proxy(methods, {
      get: (target, key) => key === "length" ? values.size : key in target ? target[key] : values.get(key),
      set: (_target, key, value) => { values.set(String(key), String(value)); return true; },
      deleteProperty: (_target, key) => { values.delete(String(key)); return true; },
      ownKeys: () => [...values.keys()],
      getOwnPropertyDescriptor: (_target, key) => values.has(key) ? { configurable: true, enumerable: true, value: values.get(key) } : undefined,
    });
  };
  Object.defineProperty(window, "localStorage", { value: storage() });
  Object.defineProperty(window, "sessionStorage", { value: storage() });
  // UI3 probes this getter at startup; native service workers are unavailable
  // in an opaque origin. Do not let that probe abort its remaining scripts.
  Object.defineProperty(navigator, "serviceWorker", { value: undefined });
  const cookies = new Map();
  Object.defineProperty(document, "cookie", {
    get: () => [...cookies].map(([key, value]) => `${key}=${value}`).join("; "),
    set: (value) => {
      const pair = String(value).split(";", 1)[0];
      const index = pair.indexOf("=");
      if (index > 0) cookies.set(pair.slice(0, index).trim(), pair.slice(index + 1));
    },
  });
})();
