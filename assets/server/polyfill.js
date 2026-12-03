// The embedded V8 (mini-racer) has no browser or node globals.
const noop = () => {};
if (typeof globalThis.console === "undefined") {
  globalThis.console = { log: noop, info: noop, warn: noop, error: noop, debug: noop };
}
