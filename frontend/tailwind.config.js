/** @type {import('tailwindcss').Config} */

// Palette shades used by the app are backed by CSS variables (see index.css)
// so a `light` class on <html> can retheme everything without per-page edits.
const v = (name) => `rgb(var(${name}) / <alpha-value>)`;

export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        zinc: {
          100: v("--z-100"),
          200: v("--z-200"),
          300: v("--z-300"),
          400: v("--z-400"),
          500: v("--z-500"),
          600: v("--z-600"),
          700: v("--z-700"),
          800: v("--z-800"),
          900: v("--z-900"),
          950: v("--z-950"),
        },
        emerald: {
          100: v("--em-100"),
          300: v("--em-300"),
          400: v("--em-400"),
          500: v("--em-500"),
          600: v("--em-600"),
          700: v("--em-700"),
          800: v("--em-800"),
          900: v("--em-900"),
          950: v("--em-950"),
        },
        red: {
          300: v("--r-300"),
          400: v("--r-400"),
          700: v("--r-700"),
          800: v("--r-800"),
          900: v("--r-900"),
          950: v("--r-950"),
        },
        yellow: { 900: v("--y-900") },
        amber: { 400: v("--am-400") },
        bull: v("--bull"),
        bear: v("--bear"),
        caution: v("--caution"),
      },
    },
  },
  plugins: [],
};
