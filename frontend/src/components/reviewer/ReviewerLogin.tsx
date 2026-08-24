import { useState, type FormEvent } from "react";

import { ApiError } from "../../api";
import { createReviewerSession } from "../../reviewerApi";
import { useCooldown } from "../../useCooldown";
import { Logo } from "../icons";
import { ThemeToggle } from "../ThemeToggle";

interface Props {
  notice: string | null;
  onLogin: (token: string) => void;
}

export function ReviewerLogin({ notice, onLogin }: Props) {
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cooldown, startCooldown] = useCooldown();

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!password || busy || cooldown > 0) return;
    setBusy(true);
    setError(null);
    try {
      onLogin((await createReviewerSession(password)).token);
    } catch (cause) {
      const failure = cause instanceof ApiError ? cause : null;
      if (failure?.retryAfter != null) startCooldown(failure.retryAfter);
      else if (failure?.status === 401 || failure?.status === 403) setError("Wrong password.");
      else setError(failure?.message ?? "Login failed.");
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="card">
        <Logo />
        <h1>Reviewer console</h1>
        {notice && (
          <p className="session-notice" role="status">
            {notice}
          </p>
        )}
        <form className="fields" onSubmit={submit}>
          <label htmlFor="password">Reviewer password</label>
          <input
            id="password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoFocus
          />
          <button type="submit" className="primary" disabled={!password || busy || cooldown > 0}>
            Log in
          </button>
        </form>
        <p role="alert" className="error">
          {cooldown > 0 ? `Too many attempts. Try again in ${cooldown} s.` : error}
        </p>
        <ThemeToggle />
      </div>
    </main>
  );
}
