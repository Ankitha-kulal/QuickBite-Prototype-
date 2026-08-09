// Follows the system theme until the viewer picks one.

export type Theme = "light" | "dark";

const KEY = "quickbite.theme";
const dark = () => window.matchMedia("(prefers-color-scheme: dark)");

function chosen(): Theme | null {
  try {
    const value = localStorage.getItem(KEY);
    return value === "light" || value === "dark" ? value : null;
  } catch {
    return null;
  }
}

const apply = (theme: Theme) => {
  document.documentElement.dataset.theme = theme;
};

export const currentTheme = (): Theme =>
  document.documentElement.dataset.theme === "dark" ? "dark" : "light";

export function initTheme() {
  apply(chosen() ?? (dark().matches ? "dark" : "light"));
  dark().addEventListener("change", (event) => {
    if (!chosen()) apply(event.matches ? "dark" : "light");
  });
}

export function setTheme(theme: Theme) {
  apply(theme);
  try {
    localStorage.setItem(KEY, theme);
  } catch {
    // The choice lasts for this page load.
  }
}
