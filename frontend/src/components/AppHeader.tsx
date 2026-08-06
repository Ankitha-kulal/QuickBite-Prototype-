import type { ReactNode } from "react";

import { Logo } from "./icons";
import { ThemeToggle } from "./ThemeToggle";

interface Props {
  title: string;
  subtitle: ReactNode;
  children?: ReactNode;
}

export function AppHeader({ title, subtitle, children }: Props) {
  return (
    <header className="app-header">
      <Logo />
      <div className="app-title">
        <h1>{title}</h1>
        <p>{subtitle}</p>
      </div>
      <ThemeToggle />
      {children}
    </header>
  );
}
