import { create } from "zustand";

export type Theme = "light" | "dark";

/** index.html reads this too, so that a dark page does not start white. */
const STORAGE_KEY = "ontodraft-theme";
const system = window.matchMedia("(prefers-color-scheme: dark)");

/** The theme a person chose here, or null while the system decides. */
function chosenTheme(): Theme | null {
  try {
    const stored = localStorage.getItem(STORAGE_KEY);
    return stored === "light" || stored === "dark" ? stored : null;
  } catch {
    return null; // The browser blocks storage.
  }
}

const currentTheme = (): Theme => chosenTheme() ?? (system.matches ? "dark" : "light");

export const useTheme = create<{ theme: Theme; setTheme: (theme: Theme) => void }>((set) => ({
  theme: currentTheme(),
  setTheme: (theme) => {
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      // The choice then lasts until the page is loaded again.
    }
    set({ theme });
  },
}));

function show(theme: Theme) {
  document.documentElement.classList.toggle("dark", theme === "dark");
}

show(useTheme.getState().theme);
useTheme.subscribe(({ theme }) => show(theme));
system.addEventListener("change", () => {
  if (!chosenTheme()) useTheme.setState({ theme: currentTheme() });
});
// Another tab changed it.
window.addEventListener("storage", (event) => {
  if (event.key === STORAGE_KEY || event.key === null) useTheme.setState({ theme: currentTheme() });
});
