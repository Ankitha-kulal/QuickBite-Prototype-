import { useCallback, useEffect, useRef } from "react";

import type { Status } from "../api";
import type { Session } from "../storage";
import { useConversation } from "../useConversation";
import { AppHeader } from "./AppHeader";
import { Composer } from "./Composer";
import { Logo, LogoutIcon } from "./icons";
import { MessageItem } from "./MessageItem";
import { TypingIndicator } from "./TypingIndicator";

const STATUS_LABELS: Record<Status, string> = {
  answered: "Answered",
  awaiting_customer: "Waiting for your reply",
  investigating: "Investigating",
  awaiting_review: "Waiting for review",
  processing_refund: "Processing refund",
  resolved: "Resolved",
  handed_off: "Handed off to support",
};

/** Shown while the result of a status is still to come. */
const PROGRESS: Partial<Record<Status, string>> = {
  investigating: "Investigating your complaint",
  awaiting_review: "Waiting for a reviewer",
  processing_refund: "Processing your refund",
};

interface Props {
  session: Session;
  onLogout: () => void;
  onSessionLost: (notice: string) => void;
}

export function Chat({ session, onLogout, onSessionLost }: Props) {
  const chat = useConversation(session, onSessionLost);
  const history = useRef<HTMLDivElement>(null);
  const unauthorized = useCallback(
    () => onSessionLost("Your session expired. Log in again."),
    [onSessionLost],
  );

  const sending = chat.sending;
  let progress = chat.status ? PROGRESS[chat.status] : undefined;
  if (sending) {
    const photos = sending.photos.length === 1 ? "photo" : "photos";
    if (sending.uploading) progress = `Uploading ${photos}`;
    else if (sending.photos.length > 0) progress = `Reading your ${photos}`;
    else progress = "Assistant is typing";
    if (chat.slow) progress += ". Still working, please wait";
  }

  /** Whether the viewer is reading the newest messages. */
  const atEnd = useRef(true);

  // The stylesheet makes this smooth, unless reduced motion is asked for.
  useEffect(() => {
    const box = history.current;
    box?.scrollTo({ top: box.scrollHeight });
  }, [chat.messages.length, progress]);

  // The box shrinks as the composer grows; the newest message stays in sight.
  useEffect(() => {
    const box = history.current!;
    const observer = new ResizeObserver(() => {
      if (atEnd.current) box.scrollTo({ top: box.scrollHeight, behavior: "instant" });
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  function onScroll() {
    const box = history.current!;
    atEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  }

  return (
    <main className="chat">
      <AppHeader title="QuickBite Assistant" subtitle={<span>{session.customerId}</span>}>
        <button
          type="button"
          className="icon-button"
          aria-label="Log out"
          title="Log out"
          onClick={onLogout}
        >
          <LogoutIcon />
        </button>
      </AppHeader>

      <p className="chips" role="status">
        {chat.status && (
          <span className={`chip chip-status chip-${chat.status}`}>
            <span className="visually-hidden">Status: </span>
            {STATUS_LABELS[chat.status] ?? chat.status}
          </span>
        )}
        {chat.caseId && <span className="chip">Case {chat.caseId}</span>}
      </p>

      {/* Focusable so the history can be scrolled from the keyboard. */}
      <div
        className="history"
        ref={history}
        onScroll={onScroll}
        role="log"
        aria-label="Conversation"
        tabIndex={0}
      >
        {!chat.loaded && <p className="loading">Loading conversation...</p>}
        {chat.loaded && chat.messages.length === 0 && sending === null && (
          <div className="welcome">
            <Logo />
            <h2>Hi, what went wrong?</h2>
            <p>Tell us about the problem with your order. You can add photos of it too.</p>
            <p>Type a message to start.</p>
          </div>
        )}
        <ul className="messages">
          {chat.messages.map((message) => (
            <MessageItem
              key={message.message_id}
              message={message}
              token={session.token}
              onUnauthorized={unauthorized}
            />
          ))}
          {sending !== null && (
            <li className="message customer pending">
              <div className="stack">
                <div className="bubble">
                  <span className="visually-hidden">You:</span>
                  {sending.photos.length > 0 && (
                    <div className="sent-photos">
                      {sending.photos.map((photo, index) => (
                        <span className="sent-photo" key={photo.key}>
                          {photo.url ? (
                            <img src={photo.url} alt={`Photo ${index + 1} being sent`} />
                          ) : (
                            `Photo ${index + 1}`
                          )}
                        </span>
                      ))}
                    </div>
                  )}
                  {sending.text && <p>{sending.text}</p>}
                </div>
                <div className="meta">Sending...</div>
              </div>
            </li>
          )}
        </ul>
        {progress && <TypingIndicator label={progress} />}
      </div>

      <Composer chat={chat} />
    </main>
  );
}
