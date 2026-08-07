import type { Message } from "../api";
import { InfoIcon, Logo } from "./icons";
import { SentPhoto } from "./SentPhoto";
import { Timestamp } from "./Timestamp";

interface Props {
  message: Message;
  token: string;
  onUnauthorized: () => void;
}

export function MessageItem({ message, token, onUnauthorized }: Props) {
  // The banner takes the place of the reply bubble.
  if (message.notice) {
    return (
      <li className="notice">
        <InfoIcon />
        <div>
          <p>{message.notice.message}</p>
          <Timestamp value={message.created_at} />
        </div>
      </li>
    );
  }

  const assistant = message.role === "assistant";
  const photos = message.attachment_ids ?? [];
  return (
    <li className={`message ${message.role}`}>
      {assistant && <Logo />}
      <div className="stack">
        <div className="bubble">
          <span className="visually-hidden">{assistant ? "Assistant:" : "You:"}</span>
          {photos.length > 0 && (
            <div className="sent-photos">
              {photos.map((id, index) => (
                <SentPhoto
                  key={id}
                  token={token}
                  attachmentId={id}
                  number={index + 1}
                  onUnauthorized={onUnauthorized}
                />
              ))}
            </div>
          )}
          {message.text && <p>{message.text}</p>}
          {message.citations.length > 0 && (
            <ul className="citations" aria-label="Sources">
              {message.citations.map((citation, index) => (
                <li key={`${citation.clause_id}-${index}`}>
                  {citation.title} ({citation.clause_id})
                </li>
              ))}
            </ul>
          )}
        </div>
        <div className="meta">
          {message.case && <span>Case {message.case.case_id}</span>}
          <Timestamp value={message.created_at} />
        </div>
      </div>
    </li>
  );
}
