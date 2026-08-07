import { useCallback, useState } from "react";

import { Chat } from "../components/Chat";
import { Login } from "../components/Login";
import { loadSession, saveDraft, saveSession, type Session } from "../storage";

export function ChatPage() {
  const [session, setSession] = useState(loadSession);
  const [notice, setNotice] = useState<string | null>(null);

  const change = useCallback((next: Session | null, message: string | null = null) => {
    saveSession(next);
    if (!next) saveDraft(null);
    setSession(next);
    setNotice(message);
  }, []);
  const sessionLost = useCallback((message: string) => change(null, message), [change]);

  return session ? (
    <Chat
      key={session.conversationId}
      session={session}
      onLogout={() => change(null)}
      onSessionLost={sessionLost}
    />
  ) : (
    <Login notice={notice} onLogin={change} />
  );
}
