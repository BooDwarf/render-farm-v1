/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,ts,jsx,tsx}"],
  theme: {
    extend: {
      colors: {
        bg: "var(--bg)",
        surface: "var(--surface)",
        "surface-muted": "var(--surface-muted)",
        border: "var(--border)",
        "border-strong": "var(--border-strong)",
        text: "var(--text)",
        "text-2": "var(--text-2)",
        "text-3": "var(--text-3)",
        accent: "var(--accent)",
        "accent-hover": "var(--accent-hover)",
        "accent-tint": "var(--accent-tint)",
        "on-accent": "var(--on-accent)",
        success: "var(--success)",
        "success-tint": "var(--success-tint)",
        danger: "var(--danger)",
        "danger-tint": "var(--danger-tint)",
        "focus-ring": "var(--focus-ring)",
      },
      fontFamily: {
        sans: ['"Geist"', '"Instrument Sans"', "system-ui", "sans-serif"],
        mono: ['"Geist Mono"', "ui-monospace", "Menlo", "monospace"],
      },
      borderRadius: {
        bar: "2px",
        control: "6px",
        panel: "10px",
      },
      boxShadow: {
        popover: "0 4px 16px rgba(28, 27, 25, 0.08)",
      },
    },
  },
  plugins: [],
};
