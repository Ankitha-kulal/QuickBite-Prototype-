import { Logo } from "./icons";

export function TypingIndicator({ label }: { label: string }) {
  return (
    <div className="typing">
      <Logo />
      <div className="bubble">
        <span className="dots" aria-hidden="true">
          <i />
          <i />
          <i />
        </span>
        <span>{label}</span>
      </div>
    </div>
  );
}
