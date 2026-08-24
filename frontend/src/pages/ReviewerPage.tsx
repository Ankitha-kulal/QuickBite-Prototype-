import { useCallback, useState } from "react";

import { Console } from "../components/reviewer/Console";
import { ReviewerLogin } from "../components/reviewer/ReviewerLogin";
import { loadReviewerToken, saveReviewerToken } from "../storage";

export function ReviewerPage() {
  const [token, setToken] = useState(loadReviewerToken);
  const [notice, setNotice] = useState<string | null>(null);

  const change = useCallback((next: string | null, message: string | null = null) => {
    saveReviewerToken(next);
    setToken(next);
    setNotice(message);
  }, []);
  const logout = useCallback((message: string | null) => change(null, message), [change]);

  return token ? (
    <Console token={token} onLogout={logout} />
  ) : (
    <ReviewerLogin notice={notice} onLogin={change} />
  );
}
