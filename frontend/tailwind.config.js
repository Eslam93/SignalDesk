/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // Brand terracotta retuned for a dark surface — brighter, warmer
        brand: {
          DEFAULT: "#fb923c",
          light: "#fdba74",
          dark: "#ea580c",
        },
        // Cool cyan accent for UPDATE decisions (distinct from brand)
        cool: {
          DEFAULT: "#22d3ee",
          dim: "#0891b2",
        },
      },
      fontFamily: {
        display: ['"Instrument Serif"', "ui-serif", "Georgia", "serif"],
        sans: [
          "Inter",
          "ui-sans-serif",
          "system-ui",
          "-apple-system",
          '"Segoe UI"',
          "Roboto",
          "sans-serif",
        ],
        mono: [
          '"JetBrains Mono"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "Consolas",
          "monospace",
        ],
      },
      boxShadow: {
        glow: "0 0 0 1px rgba(251, 146, 60, 0.15), 0 8px 24px -12px rgba(251, 146, 60, 0.25)",
      },
    },
  },
  plugins: [],
}
