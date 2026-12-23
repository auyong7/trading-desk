import "@testing-library/jest-dom/vitest";

// jsdom doesn't implement matchMedia — polyfill it so components using the
// useMediaQuery hook (responsive chart/layout tweaks) don't crash in tests.
if (!window.matchMedia) {
  window.matchMedia = (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
    dispatchEvent: () => false,
  }) as unknown as MediaQueryList;
}

// jsdom doesn't implement ResizeObserver — polyfill it so components that
// measure their own layout (e.g. Section's header stacking) don't crash.
if (!window.ResizeObserver) {
  window.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
}
