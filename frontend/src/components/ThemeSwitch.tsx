import { Moon, Sun } from "lucide-react";
import { useTheme } from "@/lib/theme";

/** Names the mode that a click changes to. */
export default function ThemeSwitch() {
  const { theme, setTheme } = useTheme();
  const other = theme === "dark" ? "light" : "dark";
  const Icon = other === "dark" ? Moon : Sun;

  return (
    <button
      type="button"
      onClick={() => setTheme(other)}
      className="flex w-full items-center gap-3 rounded-md px-3 py-2 text-sm font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      <Icon className="h-4 w-4" />
      {other === "dark" ? "Dark mode" : "Light mode"}
    </button>
  );
}
