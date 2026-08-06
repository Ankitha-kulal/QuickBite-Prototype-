import { useState } from "react";

import { ApiError, createConversation, createSession } from "../api";
import type { Session } from "../storage";
import { useCooldown } from "../useCooldown";
import { Logo } from "./icons";
import { ThemeToggle } from "./ThemeToggle";

const SAMPLE_CUSTOMERS = ["CUST-1001", "CUST-2002"];

interface Props {
  notice: string | null;
  onLogin: (session: Session) => void;
}

export function Login({ notice, onLogin }: Props) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cooldown, startCooldown] = useCooldown();

  async function logIn(customerId: string) {
    setBusy(true);
    setError(null);
    try {
      const { token } = await createSession(customerId);
      const { conversation_id } = await createConversation(token);
      onLogin({ token, customerId, conversationId: conversation_id });
    } catch (cause) {
      const failure = cause instanceof ApiError ? cause : null;
      if (failure?.retryAfter != null) startCooldown(failure.retryAfter);
      else setError(failure?.message ?? "Login failed.");
      setBusy(false);
    }
  }

  return (
    <main className="login">
      <div className="card">
        <Logo />
        <h1>QuickBite Assistant</h1>
        <p className="tagline">Something wrong with your order? Let's sort it out.</p>
        {notice && (
          <p className="session-notice" role="status">
            {notice}
          </p>
        )}
        <p className="hint">Demo login. Pick a sample customer.</p>
        <div className="login-options">
          {SAMPLE_CUSTOMERS.map((id) => (
            <button
              key={id}
              type="button"
              className="primary"
              disabled={busy || cooldown > 0}
              onClick={() => logIn(id)}
            >
              Continue as {id}
            </button>
          ))}
        </div>
        <p role="alert" className="error">
          {cooldown > 0 ? `Too many attempts. Try again in ${cooldown} s.` : error}
        </p>
        <ThemeToggle />
      </div>
    </main>
  );
}
