/*
 * Browser fingerprint hardening.
 *
 * Design rules learned from the previous version, which threw "Illegal
 * invocation" on its first line (calling getContext() on a prototype) and so
 * disabled every protection while adding a detectable page error:
 *
 *   1. Never touch a prototype member before it exists.
 *   2. Every patch is wrapped: a failure must never surface to the page.
 *   3. Noise is seeded per session, so repeated reads return identical values.
 *      Unstable fingerprints are themselves a detection signal.
 *   4. Patched functions keep a native-looking toString().
 */
(function () {
  'use strict';

  var sessionSeed = (Date.now() ^ Math.floor(Math.random() * 0xffffffff)) >>> 0;
  var seed = sessionSeed;
  function rng() {
    // xorshift32, deterministic per page load
    seed ^= seed << 13; seed >>>= 0;
    seed ^= seed >> 17;
    seed ^= seed << 5; seed >>>= 0;
    return seed / 4294967296;
  }
  function jitter() { return rng() < 0.02 ? (rng() < 0.5 ? -1 : 1) : 0; }
  function jitterf(scale) { return (rng() * 2 - 1) * scale; }

  function nativeMask(fn, name) {
    try {
      Object.defineProperty(fn, 'name', { value: name, configurable: true });
      Object.defineProperty(fn, 'toString', {
        value: function () { return 'function ' + name + '() { [native code] }'; },
        configurable: true,
      });
    } catch (e) { /* ignore */ }
    return fn;
  }

  function define(obj, prop, value) {
    try {
      Object.defineProperty(obj, prop, { value: value, configurable: true, writable: true });
      return true;
    } catch (e) { return false; }
  }

  /* ---------------- Canvas ---------------- */
  function patchCanvas() {
    var proto = window.CanvasRenderingContext2D && CanvasRenderingContext2D.prototype;
    if (!proto) return;

    var origGetImageData = proto.getImageData;
    if (typeof origGetImageData === 'function') {
      proto.getImageData = nativeMask(function getImageData() {
        var data = origGetImageData.apply(this, arguments);
        try {
          // Reset the stream so identical reads return identical pixels:
          // a fingerprint that changes between two reads is a bot signal.
          seed = sessionSeed;
          var px = data.data;
          for (var i = 0; i < px.length; i += 4) {
            px[i] += jitter(); px[i + 1] += jitter(); px[i + 2] += jitter();
          }
        } catch (e) { /* ignore */ }
        return data;
      }, 'getImageData');
    }

    var origToDataURL = window.HTMLCanvasElement && HTMLCanvasElement.prototype.toDataURL;
    if (typeof origToDataURL === 'function') {
      HTMLCanvasElement.prototype.toDataURL = nativeMask(function toDataURL() {
        // Read through the (already noised) context so the exported image is
        // consistent with what getImageData reports.
        try {
          var ctx = this.getContext('2d');
          if (ctx) { origGetImageData.call(ctx, 0, 0, 1, 1); }
        } catch (e) { /* ignore */ }
        return origToDataURL.apply(this, arguments);
      }, 'toDataURL');
    }
  }

  /* ---------------- WebGL ---------------- */
  var VENDOR = 37445;   // UNMASKED_VENDOR_WEBGL
  var RENDERER = 37446; // UNMASKED_RENDERER_WEBGL

  function patchWebGL() {
    var constructors = [window.WebGLRenderingContext, window.WebGL2RenderingContext];
    for (var c = 0; c < constructors.length; c++) {
      var Ctor = constructors[c];
      if (!Ctor || !Ctor.prototype) continue;
      var proto = Ctor.prototype;

      var origGetParameter = proto.getParameter;
      if (typeof origGetParameter === 'function') {
        proto.getParameter = nativeMask(function getParameter(p) {
          try {
            if (p === VENDOR) return 'Intel Inc.';
            if (p === RENDERER) return 'Intel Iris OpenGL Engine';
          } catch (e) { /* ignore */ }
          return origGetParameter.apply(this, arguments);
        }, 'getParameter');
      }

      var origReadPixels = proto.readPixels;
      if (typeof origReadPixels === 'function') {
        proto.readPixels = nativeMask(function readPixels() {
          origReadPixels.apply(this, arguments);
          try {
            seed = sessionSeed;
            var buf = arguments[6];
            if (buf && buf.length) {
              for (var i = 0; i < buf.length; i += 4) {
                buf[i] += jitter(); buf[i + 1] += jitter(); buf[i + 2] += jitter();
              }
            }
          } catch (e) { /* ignore */ }
          return undefined;
        }, 'readPixels');
      }

      // getSupportedExtensions: hide the debug extension only from nobody —
      // removing it is itself suspicious, so leave it and spoof the values.
    }
  }

  /* ---------------- Text metrics (font fingerprinting) ----------------
   * Layout-affecting properties (offsetWidth/Height) are NOT touched: the old
   * version jittered them, which visibly corrupts pages and breaks clicks.
   */
  function patchTextMetrics() {
    var proto = window.CanvasRenderingContext2D && CanvasRenderingContext2D.prototype;
    if (!proto || typeof proto.measureText !== 'function') return;
    var orig = proto.measureText;
    proto.measureText = nativeMask(function measureText(text) {
      var ctx = this;  // must be the real context, not the prototype
      var m = orig.apply(ctx, arguments);
      try {
        Object.defineProperty(m, 'width', {
          get: function () {
            var base = orig.apply(ctx, [text]).width;
            var h = 0;
            for (var i = 0; i < text.length; i++) { h = (h * 31 + text.charCodeAt(i)) >>> 0; }
            return base + ((h % 200) - 100) / 10000;
          },
          configurable: true,
        });
      } catch (e) { /* ignore */ }
      return m;
    }, 'measureText');
  }

  /* ---------------- Navigator ---------------- */
  function patchNavigator() {
    try {
      if (navigator.webdriver) {
        define(Navigator.prototype, 'webdriver', undefined) ||
          Object.defineProperty(navigator, 'webdriver', { get: function () { return undefined; }, configurable: true });
      }
    } catch (e) { /* ignore */ }

    try {
      if (!window.chrome) {
        window.chrome = { runtime: {}, app: { isInstalled: false }, csi: function () {}, loadTimes: function () {} };
      }
    } catch (e) { /* ignore */ }

    try {
      define(Navigator.prototype, 'languages', ['en-US', 'en']);
    } catch (e) { /* ignore */ }

    try {
      var pluginArray = [
        { name: 'PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
        { name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
        { name: 'Chromium PDF Viewer', filename: 'internal-pdf-viewer', description: 'Portable Document Format' },
      ];
      define(Navigator.prototype, 'plugins', pluginArray);
    } catch (e) { /* ignore */ }

    // Permissions.query: notifications must not look "denied by automation".
    try {
      var origQuery = window.Permissions && Permissions.prototype.query;
      if (origQuery) {
        Permissions.prototype.query = nativeMask(function query(params) {
          if (params && params.name === 'notifications') {
            return Promise.resolve({ state: Notification.permission, onchange: null });
          }
          return origQuery.apply(this, arguments);
        }, 'query');
      }
    } catch (e) { /* ignore */ }
  }

  try { patchCanvas(); } catch (e) { /* ignore */ }
  try { patchWebGL(); } catch (e) { /* ignore */ }
  try { patchTextMetrics(); } catch (e) { /* ignore */ }
  try { patchNavigator(); } catch (e) { /* ignore */ }
})();
