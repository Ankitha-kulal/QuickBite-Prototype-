// Per-tab storage, so a reload keeps the login, conversation and unsent message.
// Every access is guarded: storage can be unavailable.

export interface Session {
  token: string;
  customerId: string;
  conversationId: string;
}

export interface Draft {
  conversationId: string;
  clientMessageId: string;
  text: string;
  /** Files cannot be stored; only uploaded photos survive a reload. */
  photos: { key: string; name: string; attachmentId: string | null }[];
}

const SESSION_KEY = "quickbite.session";
const DRAFT_KEY = "quickbite.draft";
const REVIEWER_KEY = "quickbite.reviewer";

function read<T>(key: string): T | null {
  try {
    const value = sessionStorage.getItem(key);
    return value ? (JSON.parse(value) as T) : null;
  } catch {
    return null;
  }
}

function write(key: string, value: unknown) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    // The app still works for this page load.
  }
}

export const loadSession = () => read<Session>(SESSION_KEY);
export const saveSession = (session: Session | null) => write(SESSION_KEY, session);
export const loadDraft = () => read<Draft>(DRAFT_KEY);
export const saveDraft = (draft: Draft | null) => write(DRAFT_KEY, draft);
export const loadReviewerToken = () => read<string>(REVIEWER_KEY);
export const saveReviewerToken = (token: string | null) => write(REVIEWER_KEY, token);
